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
from difflib import SequenceMatcher

import re

import feedparser
import requests

import config
import dedup
import llm
import prefilter

TELEGRAM_MESSAGE = "https://api.telegram.org/bot{token}/sendMessage"
TELEGRAM_PHOTO = "https://api.telegram.org/bot{token}/sendPhoto"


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
TAG_RE = re.compile(r"<[^>]+>")
IMG_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.I)


def clean_summary(raw: str) -> str:
    """Убирает html-теги и повтор анонса, который многие ленты кладут в описание."""
    if not raw:
        return ""
    # ленты часто дают «анонс</p><p>тот же текст подробнее» — берём первый блок
    blocks = re.split(r"</(?:p|div)>|<br\s*/?>", raw, flags=re.I)
    cleaned = []
    for block in blocks:
        text = html.unescape(TAG_RE.sub(" ", block))
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 30:
            cleaned.append(text)
    if not cleaned:
        text = html.unescape(TAG_RE.sub(" ", raw))
        return re.sub(r"\s+", " ", text).strip()

    # выкидываем блоки, которые пересказывают уже сказанное
    def head(text: str) -> str:
        return " ".join(text.lower().split()[:5])

    result = [cleaned[0]]
    for text in cleaned[1:]:
        if any(head(text) == head(done) for done in result):
            continue
        if any(SequenceMatcher(None, text[:120].lower(), done[:120].lower()).ratio() > 0.6
               for done in result):
            continue
        result.append(text)
    return " ".join(result)


def extract_image(entry, raw_summary: str) -> str:
    """Ищет картинку новости: media:content, enclosure или первый img в описании."""
    for media in (getattr(entry, "media_content", None) or []):
        url = media.get("url", "")
        if url.startswith("http"):
            return url
    for media in (getattr(entry, "media_thumbnail", None) or []):
        url = media.get("url", "")
        if url.startswith("http"):
            return url
    for enc in (getattr(entry, "enclosures", None) or []):
        url = enc.get("href", "") or enc.get("url", "")
        if url.startswith("http") and "image" in (enc.get("type", "") or ""):
            return url
    found = IMG_RE.search(raw_summary or "")
    return found.group(1) if found else ""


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
            raw_summary = (getattr(entry, "summary", "") or "").strip()
            items.append({
                "id": (getattr(entry, "id", "") or link).strip(),
                "title": html.unescape(title),
                "summary": clean_summary(raw_summary),
                "image": extract_image(entry, raw_summary),
                "link": link,
                "source": source["name"],
                "lang": source.get("lang", "ru"),
                "published": published.isoformat(),
            })
            count += 1
        print(f"  {source['name']}: {count} свежих")
    return items


# --------------------------------------------------------------------------- отбор
REPORT = {"lines": [], "model": "не вызывалась", "candidates": []}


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
    REPORT["skipped"] = skipped
    REPORT["after_prefilter"] = len(unique)

    candidates = unique[:config.LLM_CANDIDATES]
    scored = llm.evaluate(candidates)

    REPORT["model"] = (f"НЕ РАБОТАЕТ ({llm.LAST_ERROR or 'причина неизвестна'}) — работал словарь"
                       if scored is None
                       else f"{(llm.MODEL_USED or [config.LLM_MODEL])[-1]}, "
                            f"оценено {len(candidates)}")

    if scored is None:
        # откат: работаем по словарю, порог пересчитываем из его шкалы
        for c in candidates:
            c["final_score"] = c["pre_score"]
            c["why"] = c["pre_reason"]
        # без модели переводить некому — иностранные новости ждут следующего запуска
        chosen = [c for c in candidates
                  if c["pre_score"] >= config.FALLBACK_MIN_SCORE and c.get("lang") != "en"]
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
            if c["llm_score"] < config.LLM_MIN_SCORE:
                continue
            if c.get("lang") == "en" and not c.get("title_ru"):
                print(f"  — пропускаю без перевода: {c['title'][:50]}")
                continue
            chosen.append(c)

    # всё, что уже оценено, второй раз в модель не отправляем
    for c in candidates:
        seen_ids.add(c["id"])

    REPORT["candidates"] = [
        {"score": c.get("final_score", c.get("pre_score", 0)),
         "title": c["title"], "source": c["source"],
         "why": c.get("why", ""), "dup": c.get("duplicate_of")}
        for c in (scored or candidates)
    ]

    chosen.sort(key=lambda x: x["final_score"], reverse=True)
    state["seen_ids"] = list(seen_ids)
    return chosen[:config.MAX_POSTS_PER_RUN]


# --------------------------------------------------------------------------- публикация
def trim(text: str, limit: int) -> str:
    """Обрезает по концу предложения, а не на полуслове."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in (". ", "! ", "? ", "… "):
        pos = cut.rfind(mark)
        if pos > limit * 0.5:
            return cut[:pos + 1].strip()
    pos = cut.rfind(" ")
    return (cut[:pos] if pos > 0 else cut).rstrip(" ,;:—-") + "…"


def format_post(item: dict) -> str:
    title = html.escape(item.get("title_ru") or item["title"])
    parts = [f"<b>{title}</b>"]

    # модель пишет суть сама; если её нет — аккуратно подрезаем описание ленты
    body = item.get("post") or trim(item.get("summary", ""), 300)
    if body:
        parts.append(html.escape(body))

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


def _send(url: str, payload: dict) -> tuple:
    try:
        resp = requests.post(url, json=payload, timeout=config.REQUEST_TIMEOUT)
        if resp.status_code != 200:
            return False, f"{resp.status_code}: {resp.text[:160]}"
        return True, ""
    except requests.RequestException as e:
        return False, f"{type(e).__name__}: {e}"


def publish(item: dict, token: str, chat_id: str) -> bool:
    """Картинка с подписью, если она есть; иначе текст без превью ссылки."""
    text = format_post(item)
    image = item.get("image", "")

    if image and config.SEND_PHOTO and len(text) <= 1024:
        ok, error = _send(TELEGRAM_PHOTO.format(token=token), {
            "chat_id": chat_id,
            "photo": image,
            "caption": text,
            "parse_mode": "HTML",
        })
        if ok:
            return True
        print(f"  ! картинка не отправилась ({error}), шлю текстом")

    ok, error = _send(TELEGRAM_MESSAGE.format(token=token), {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},   # без сниппета
    })
    if not ok:
        print(f"  ! Telegram: {error}")
    return ok


# --------------------------------------------------------------------------- main
def write_report(collected: int, chosen: list, sent: int) -> None:
    """Короткий отчёт о запуске — чтобы видеть, как бот рассуждал, не открывая логи."""
    now = datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")
    lines = [f"# Последний запуск — {now} МСК", ""]
    lines.append(f"- собрано свежих новостей: {collected}")
    skipped = REPORT.get("skipped", {})
    if skipped:
        lines.append("- отсеяно: " + ", ".join(f"{k} — {v}" for k, v in skipped.items() if v))
    lines.append(f"- дошло до оценки: {REPORT.get('after_prefilter', 0)}")
    lines.append(f"- модель: {REPORT['model']}")
    lines.append(f"- порог публикации: {config.LLM_MIN_SCORE}")
    lines.append(f"- опубликовано: {sent}")

    if REPORT["candidates"]:
        lines += ["", "## Что рассматривалось", "",
                  "| Оценка | Новость | Источник | Вердикт |", "|---:|---|---|---|"]
        for c in sorted(REPORT["candidates"], key=lambda x: x["score"], reverse=True):
            verdict = c["why"] or ""
            if c["dup"] is not None:
                verdict = "дубль другой новости"
            title = c["title"].replace("|", "/")[:90]
            lines.append(f'| {c["score"]:.0f} | {title} | {c["source"]} | {verdict[:80]} |')

    if chosen and not sent:
        lines += ["", "Отобранное не ушло в канал — смотрите ошибки Telegram в логе."]
    elif not chosen:
        lines += ["", "Ничего не дотянуло до порога. Это нормально: "
                      "значит, в этот час хороших новостей не было."]

    with open("last_run.md", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="не публиковать, только показать")
    args = parser.parse_args()

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not args.dry_run and not (token and chat_id):
        print("Нет TELEGRAM_BOT_TOKEN или TELEGRAM_CHAT_ID. Запустите с --dry-run или задайте секреты.")
        return 1

    msk = timezone(timedelta(hours=3))
    hour = datetime.now(msk).hour
    start, end = config.QUIET_HOURS
    quiet = (hour >= start or hour < end) if start > end else (start <= hour < end)
    if quiet and not args.dry_run:
        print(f"Сейчас {hour}:00 по Москве — тихие часы, канал спит. Выходим.")
        return 0

    print("Собираю новости:")
    items = collect()
    print(f"\nВсего свежих: {len(items)}")

    state = load_state()
    chosen = select(items, state)

    if not chosen:
        print("\nДостойных публикации новостей нет — это нормально, ждём следующего запуска.")
        write_report(len(items), chosen, 0)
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
        if publish(item, token, chat_id):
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
    write_report(len(items), chosen, sent)
    save_state(state)
    print(f"Опубликовано: {sent} из {len(chosen)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
