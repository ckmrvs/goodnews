# -*- coding: utf-8 -*-
"""Канал хороших новостей: сбор из RSS, отбор, публикация в Telegram.

Запуск:
    python main.py            — обычный прогон (публикует)
    python main.py --dry-run  — ничего не публикует, только показывает отобранное
"""
import argparse
import html
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import feedparser
import requests

import config
import dedup
import llm
import prefilter

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"


# --------------------------------------------------------------------------- состояние
def load_state() -> dict:
    try:
        with open(config.STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        state = {}
    state.setdefault("seen_ids", [])
    state.setdefault("fingerprints", [])
    state.setdefault("published", [])
    state.setdefault("published_roots", [])
    return state


def save_state(state: dict) -> None:
    state["seen_ids"] = state["seen_ids"][-config.STATE_KEEP:]
    state["fingerprints"] = state["fingerprints"][-config.STATE_KEEP:]
    state["published"] = state["published"][-200:]
    with open(config.STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- сбор
def entry_time(entry) -> datetime:
    for field in ("published_parsed", "updated_parsed"):
        value = getattr(entry, field, None)
        if value:
            return datetime(*value[:6], tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def collect() -> list:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=config.LOOKBACK_HOURS)
    items = []
    for source in config.SOURCES:
        try:
            raw = requests.get(
                source["url"],
                timeout=config.REQUEST_TIMEOUT,
                headers={"User-Agent": "good-news-bot/1.0"},
            )
            raw.raise_for_status()
            feed = feedparser.parse(raw.content)
        except requests.RequestException as e:
            print(f"  ! {source['name']}: не отвечает ({type(e).__name__})")
            continue

        count = 0
        for entry in feed.entries:
            published = entry_time(entry)
            if published < cutoff:
                continue
            title = (getattr(entry, "title", "") or "").strip()
            link = (getattr(entry, "link", "") or "").strip()
            if not title or not link:
                continue
            items.append({
                "id": (getattr(entry, "id", "") or link).strip(),
                "title": html.unescape(title),
                "summary": html.unescape((getattr(entry, "summary", "") or "").strip()),
                "link": link,
                "source": source["name"],
                "published": published.isoformat(),
            })
            count += 1
        print(f"  {source['name']}: {count} свежих")
    return items


# --------------------------------------------------------------------------- отбор
def select(items: list, state: dict) -> list:
    seen_ids = set(state["seen_ids"])
    known_fps = set(state["fingerprints"])
    # корни заголовков последних опубликованных — чтобы не повторить вчерашнюю новость
    published_roots = [set(r) for r in state.get("published_roots", [])]

    stage1 = []
    skipped = {"уже видели": 0, "стоп-слово": 0, "низкая оценка": 0, "дубль": 0}

    for item in items:
        if item["id"] in seen_ids:
            skipped["уже видели"] += 1
            continue
        fp = dedup.fingerprint(item["title"])
        if fp in known_fps:
            skipped["дубль"] += 1
            continue

        verdict = prefilter.score(item["title"], item["summary"])
        if verdict["blocked"]:
            skipped["стоп-слово"] += 1
            seen_ids.add(item["id"])
            continue
        if verdict["score"] < config.PREFILTER_MIN:
            skipped["низкая оценка"] += 1
            seen_ids.add(item["id"])
            continue

        item["pre_score"] = verdict["score"]
        item["pre_reason"] = verdict["reason"]
        item["fingerprint"] = fp
        stage1.append(item)

    # дедуп внутри текущей порции и против недавно опубликованного
    stage1.sort(key=lambda x: x["pre_score"], reverse=True)
    unique, seen_roots = [], list(published_roots)
    for item in stage1:
        if dedup.is_duplicate(item["title"], seen_roots):
            skipped["дубль"] += 1
            continue
        seen_roots.append(dedup.roots(item["title"]))
        unique.append(item)

    print("\n  Отсеяно: " + ", ".join(f"{k} — {v}" for k, v in skipped.items() if v))
    print(f"  Кандидатов после словаря: {len(unique)}")

    candidates = unique[:config.LLM_CANDIDATES]
    scored = llm.evaluate(candidates)

    if scored is None:
        # откат: работаем по словарю, порог пересчитываем из его шкалы
        for c in candidates:
            c["final_score"] = c["pre_score"]
            c["why"] = c["pre_reason"]
        chosen = [c for c in candidates if c["pre_score"] >= 4.0]
    else:
        dropped = {c_i for c_i, c in enumerate(scored) if c.get("duplicate_of") is not None}
        if dropped:
            print(f"  Модель отметила дублей: {len(dropped)}")
        chosen = []
        for i, c in enumerate(scored):
            if i in dropped:
                continue
            c["final_score"] = c["llm_score"]
            c["why"] = c["llm_why"]
            if c["llm_score"] >= config.LLM_MIN_SCORE:
                chosen.append(c)

    # всё, что уже оценено, второй раз в модель не отправляем
    for c in candidates:
        seen_ids.add(c["id"])

    chosen.sort(key=lambda x: x["final_score"], reverse=True)
    state["seen_ids"] = list(seen_ids)
    return chosen[:config.MAX_POSTS_PER_RUN]


# --------------------------------------------------------------------------- публикация
def format_post(item: dict) -> str:
    title = html.escape(item["title"])
    parts = [f"<b>{title}</b>"]

    summary = item.get("summary", "")
    if summary:
        summary = html.escape(" ".join(summary.split())[:400])
        parts.append(summary)

    tail = []
    if config.SHOW_SOURCE:
        tail.append(f'<a href="{html.escape(item["link"], quote=True)}">{html.escape(item["source"])}</a>')
    if config.SHOW_SCORE:
        tail.append(f'оценка {item["final_score"]:.0f}/10')
    if tail:
        parts.append(" · ".join(tail))
    if config.HASHTAGS:
        parts.append(" ".join(config.HASHTAGS))
    return "\n\n".join(parts)


def publish(text: str, token: str, chat_id: str) -> bool:
    try:
        resp = requests.post(
            TELEGRAM_API.format(token=token),
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "link_preview_options": {"prefer_small_media": True},
            },
            timeout=config.REQUEST_TIMEOUT,
        )
        if resp.status_code != 200:
            print(f"  ! Telegram ответил {resp.status_code}: {resp.text[:200]}")
            return False
        return True
    except requests.RequestException as e:
        print(f"  ! Telegram недоступен: {type(e).__name__}: {e}")
        return False


# --------------------------------------------------------------------------- main
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="не публиковать, только показать")
    args = parser.parse_args()

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not args.dry_run and not (token and chat_id):
        print("Нет TELEGRAM_BOT_TOKEN или TELEGRAM_CHAT_ID. Запустите с --dry-run или задайте секреты.")
        return 1

    print("Собираю новости:")
    items = collect()
    print(f"\nВсего свежих: {len(items)}")

    state = load_state()
    chosen = select(items, state)

    if not chosen:
        print("\nДостойных публикации новостей нет — это нормально, ждём следующего запуска.")
        save_state(state)
        return 0

    print(f"\nОтобрано {len(chosen)}:\n")
    for item in chosen:
        print(f"  [{item['final_score']:.0f}/10] {item['title']}")
        print(f"        {item.get('why', '')}")
        print(f"        {item['source']} · {item['link']}\n")

    if args.dry_run:
        print("--dry-run: ничего не опубликовано.")
        return 0

    sent = 0
    for i, item in enumerate(chosen):
        if publish(format_post(item), token, chat_id):
            sent += 1
            state["fingerprints"].append(item["fingerprint"])
            state["published_roots"].append(sorted(dedup.roots(item["title"])))
            state["published"].append({
                "title": item["title"],
                "link": item["link"],
                "score": item["final_score"],
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
        if i < len(chosen) - 1:
            time.sleep(config.PAUSE_BETWEEN_POSTS)

    state["published_roots"] = state["published_roots"][-200:]
    save_state(state)
    print(f"Опубликовано: {sent} из {len(chosen)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
