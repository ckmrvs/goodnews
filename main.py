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

import subprocess

import feedparser
import requests

import config
import dedup
import images
import specials
import llm
import prefilter
import queue_store

BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# честное имя — для лент с пометкой "ua": "bot"
BOT_UA = "goodnews-bot/1.0 (+https://github.com/ckmrvs/goodnews; RSS reader)"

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
    state.setdefault("served", {})      # когда источник последний раз был у модели
    state.setdefault("stats", {})       # счётчик по источникам: день → источник → числа
    return state


def save_state(state: dict) -> None:
    state["seen_ids"] = state["seen_ids"][-config.STATE_KEEP:]
    state["fingerprints"] = state["fingerprints"][-config.STATE_KEEP:]
    state["retries"] = dict(list(state.get("retries", {}).items())[-200:])
    state["published"] = state["published"][-500:]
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


def clean_link(link: str) -> str:
    """Убирает из ссылки незаполненные метки рассылки вида ?id={{ subscriber.email }}."""
    return link.split("?", 1)[0] if "{{" in link or "%7B%7B" in link.upper() else link


def feed_error(e: Exception) -> str:
    """Понятная причина для отчёта: код ответа, если он был."""
    resp = getattr(e, "response", None)
    return f"HTTP {resp.status_code}" if resp is not None else type(e).__name__


def collect() -> list:
    now = datetime.now(timezone.utc)
    items = []
    for source in config.SOURCES:
        cutoff = now - timedelta(hours=source.get("hours", config.LOOKBACK_HOURS))
        raw = None
        for attempt in (1, 2):
            try:
                raw = requests.get(
                    source["url"],
                    timeout=config.REQUEST_TIMEOUT,
                    headers={"User-Agent": BOT_UA if source.get("ua") == "bot" else BROWSER_UA,
                             "Accept": "application/rss+xml, application/xml, text/xml, */*"},
                )
                raw.raise_for_status()
                break
            except requests.RequestException as e:
                last_error = e
                raw = None
                if attempt == 1:
                    time.sleep(2)

        try:
            if raw is None:
                raise last_error
            feed = feedparser.parse(raw.content)
        except requests.RequestException as e:
            print(f"  ! {source['name']}: не отвечает ({feed_error(e)})")
            REPORT["dead_feeds"].append(f"{source['name']} ({feed_error(e)})")
            continue

        count = 0
        for entry in feed.entries:
            published = entry_time(entry)
            if published < cutoff:
                continue
            title = (getattr(entry, "title", "") or "").strip()
            link = clean_link((getattr(entry, "link", "") or "").strip())
            if not title or not link:
                continue
            raw_summary = (getattr(entry, "summary", "") or "").strip()
            items.append({
                "id": clean_link((getattr(entry, "id", "") or link).strip()),
                "title": html.unescape(title),
                "summary": clean_summary(raw_summary),
                "image": extract_image(entry, raw_summary),
                "link": link,
                "source": source["name"],
                "lang": source.get("lang", "ru"),
                "category": source.get("cat", "общество"),
                "published": published.isoformat(),
            })
            count += 1
        REPORT["fresh"][source["name"]] = count
        print(f"  {source['name']}: {count} свежих")
    return items


# --------------------------------------------------------------------------- отбор
REPORT = {"model": "не вызывалась", "candidates": [], "dead_feeds": [], "fresh": {}}


def pick_candidates(items: list, state: dict, stock: dict, limit: int) -> list:
    """Делит места у модели между источниками по кругу.

    Раньше кандидатов сортировал словарь, но почти все заголовки получали ноль,
    и при равенстве всё забирали первые ленты из config.py. Теперь за круг каждый
    источник отдаёт одну новость. Первыми идут источники категорий, которых мало
    в запасе, затем те, кто дольше всех не был у модели.
    """
    lexicon_sources = {s["name"] for s in config.SOURCES if s.get("by_lexicon")}
    piles = {}
    for item in items:
        piles.setdefault(item["source"], []).append(item)
    for name, pile in piles.items():
        pile.sort(key=lambda x: x["published"], reverse=True)          # свежее — вперёд
        if name in lexicon_sources:
            pile.sort(key=lambda x: x["pre_score"], reverse=True)

    served = state.setdefault("served", {})

    def turn(name: str) -> tuple:
        thin = stock.get(piles[name][0]["category"], 0) < config.THIN_CATEGORY
        return (not thin, served.get(name, ""))

    order = sorted(piles, key=turn)
    picked = []
    while len(picked) < limit and any(piles.values()):
        for name in order:
            if piles[name] and len(picked) < limit:
                picked.append(piles[name].pop(0))
    return picked


def bump(state: dict, source: str, field: str) -> None:
    """Счётчик по источникам за последние дни: оценено, годных, опубликовано."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    stats = state.setdefault("stats", {})
    row = stats.setdefault(day, {}).setdefault(source, {})
    row[field] = row.get(field, 0) + 1
    for old in sorted(stats)[:-config.STATS_DAYS]:
        del stats[old]


def select(items: list, state: dict, stock: dict = None) -> list:
    """stock — сколько новостей каждой категории уже лежит в запасе."""
    seen_ids = set(state["seen_ids"])

    def remember(item_id: str) -> None:
        # порядок важен: при обрезке state.json забывать надо самое старое
        if item_id not in seen_ids:
            seen_ids.add(item_id)
            state["seen_ids"].append(item_id)

    known_fps = set(state["fingerprints"])
    # корни заголовков последних опубликованных — чтобы не повторить вчерашнюю новость
    published_roots = [set(r) for r in state.get("published_roots", [])]

    stage1 = []
    skipped = {"уже видели": 0, "стоп-слово": 0, "дубль": 0}
    in_batch = set()
    published_links = {p.get("link") for p in state.get("published", [])}

    for item in items:
        if item["id"] in seen_ids or item["link"] in published_links:
            skipped["уже видели"] += 1
            continue
        if item["id"] in in_batch:      # одна новость в двух рубриках издания
            skipped["дубль"] += 1
            continue
        in_batch.add(item["id"])
        fp = dedup.fingerprint(item["title"])
        if fp in known_fps:
            skipped["дубль"] += 1
            continue

        verdict = prefilter.score(item["title"], item["summary"])
        if verdict["blocked"]:
            skipped["стоп-слово"] += 1
            remember(item["id"])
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

    candidates = pick_candidates(unique, state, stock or {}, config.LLM_CANDIDATES)
    scored = llm.evaluate(candidates)
    postponed = set()            # текст не вышел — новость вернётся в следующий запуск
    state.setdefault("retries", {})

    REPORT["model"] = (f"НЕ РАБОТАЕТ ({llm.LAST_ERROR or 'причина неизвестна'}) — работал словарь"
                       if scored is None
                       else f"{(llm.MODEL_USED or [config.LLM_MODEL])[-1]}, "
                            f"оценено {len(candidates)}"
                            + (" — ОТВЕТ ОБРЕЗАН ПО ЛИМИТУ ТОКЕНОВ" if llm.TRUNCATED else ""))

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
        chosen, passed = [], []
        for i, c in enumerate(scored):
            if i in dropped:
                continue
            c["final_score"] = c["llm_score"]
            c["why"] = c["llm_why"]
            if c["llm_score"] < config.LLM_MIN_SCORE:
                continue
            passed.append(c)

        # хорошую новость с неудачным текстом не выбрасываем, а просим переписать
        failed = [c for c in passed if text_problem(c)]
        if failed:
            llm.rewrite([(c, text_problem(c)) for c in failed])
        fixed = 0
        for c in passed:
            problem = text_problem(c)
            if problem:
                tries = state["retries"].get(c["id"], 0) + 1
                if tries < config.TEXT_TRIES:
                    state["retries"][c["id"]] = tries
                    postponed.add(c["id"])
                    print(f"  — {problem}, попробую ещё раз: {c['title'][:50]}")
                else:
                    state["retries"].pop(c["id"], None)
                    print(f"  — пропускаю, {problem}: {c['title'][:50]}")
                continue
            state["retries"].pop(c["id"], None)
            fixed += c in failed
            # перевод мог вскрыть то, чего не было в оригинале:
            # "victim" по-английски словарь не знает, а "погибший" знает
            ru_check = prefilter.score(c.get("title_ru") or c["title"], c.get("post", ""))
            if ru_check["blocked"]:
                print(f"  — пропускаю, {ru_check['reason']}: "
                      f"{(c.get('title_ru') or c['title'])[:50]}")
                continue
            chosen.append(c)
        if failed:
            REPORT["rewritten"] = f"{fixed} из {len(failed)}"
            print(f"  Переписано текстов: {REPORT['rewritten']}")

    # всё, что уже оценено, второй раз в модель не отправляем;
    # если модель не ответила, непрочитанное подождёт следующего запуска
    for c in (chosen if scored is None else candidates):
        if c["id"] not in postponed:
            remember(c["id"])
    if scored is not None:
        moment = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for c in candidates:
            state.setdefault("served", {})[c["source"]] = moment
            bump(state, c["source"], "seen")
        for c in chosen:
            bump(state, c["source"], "good")

    REPORT["candidates"] = [
        {"score": c.get("final_score", c.get("pre_score", 0)),
         "title": c["title"], "source": c["source"],
         "why": c.get("why", ""), "dup": c.get("duplicate_of")}
        for c in (scored or candidates)
    ]

    chosen.sort(key=lambda x: x["final_score"], reverse=True)
    return chosen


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
    tags = list(config.HASHTAGS)
    if config.SHOW_CATEGORY and item.get("category"):
        tags.append("#" + item["category"].replace(" ", "_"))
    if tags:
        parts.append(" ".join(tags))
    return "\n\n".join(parts)


def _send(url: str, payload: dict, photo: tuple = None) -> tuple:
    """photo — (имя файла, содержимое): картинку загружаем сами, а не ссылкой."""
    try:
        if photo:
            resp = requests.post(url, data=payload, files={"photo": photo}, timeout=60)
        else:
            resp = requests.post(url, json=payload, timeout=config.REQUEST_TIMEOUT)
        if resp.status_code != 200:
            return False, f"{resp.status_code}: {resp.text[:160]}"
        try:                        # номер поста нужен для ссылок в итогах недели
            REPORT["message_id"] = resp.json()["result"]["message_id"]
        except (ValueError, KeyError, TypeError):
            REPORT["message_id"] = None
        return True, ""
    except requests.RequestException as e:
        return False, f"{type(e).__name__}: {e}"


def repeats_title(post: str, title: str) -> bool:
    """Пересказ, который дублирует заголовок, не несёт читателю ничего нового."""
    if not post or not title:
        return False
    first = re.split(r"(?<=[.!?])\s", post.strip())[0]
    a = " ".join(prefilter.tokens(first))
    b = " ".join(prefilter.tokens(title))
    if not a or not b:
        return False
    if SequenceMatcher(None, a, b).ratio() > 0.6:
        return True
    # или заголовок почти целиком содержится в первом предложении
    words_title = set(prefilter.tokens(title))
    words_first = set(prefilter.tokens(first))
    if len(words_title) >= 4 and len(words_title & words_first) / len(words_title) > 0.8:
        return True
    return False


def text_problem(item: dict) -> str:
    """Что не так с текстом поста. Пустая строка — всё в порядке."""
    title = item.get("title_ru") or item["title"]
    post = item.get("post", "").strip()
    if item.get("lang") == "en" and not item.get("title_ru"):
        return "нет перевода заголовка"
    if not looks_russian(title) or not looks_russian(post):
        return "текст не на русском"
    if not post:
        return "пустой текст"
    if len(title) > 140:
        return "заголовок длиннее 140 знаков"
    if repeats_title(post, title):
        return "текст повторяет заголовок"
    return ""


def looks_russian(text: str) -> bool:
    """Защита от непереведённых текстов: модель иногда копирует английское описание."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 20:
        return True                      # слишком коротко, чтобы судить
    cyrillic = sum(1 for c in letters if "а" <= c.lower() <= "я" or c.lower() == "ё")
    return cyrillic / len(letters) >= 0.6


def publish(item: dict, token: str, chat_id: str) -> str:
    """Отправляет пост. Возвращает "sent", "rejected" (новость негодная,
    выбросить) или "error" (связь подвела, попробуем позже)."""
    if not looks_russian(item.get("post", "")) or \
       not looks_russian(item.get("title_ru") or item.get("title", "")):
        print(f"  ! не публикую, текст не переведён: {item.get('title','')[:50]}")
        return "rejected"

    if not item.get("post", "").strip():
        print(f"  ! не публикую, пустой текст: {item.get('title','')[:50]}")
        return "rejected"

    if len(item.get("title_ru") or item.get("title", "")) > 140:
        print(f"  ! не публикую, заголовок длиннее 140 знаков: {item.get('title','')[:50]}")
        return "rejected"

    final = prefilter.score(item.get("title_ru") or item.get("title", ""),
                            item.get("post", ""))
    if final["blocked"]:
        print(f"  ! не публикую, {final['reason']}: "
              f"{(item.get('title_ru') or item.get('title',''))[:50]}")
        return "rejected"

    text = format_post(item)
    if config.SEND_PHOTO and len(text) <= 1024:
        photo, name, note = images.choose(item)
        REPORT["image"] = note if photo else f"без картинки ({note})"
        print(f"  Картинка: {REPORT['image']}")
    else:
        photo = None

    if photo:
        ok, error = _send(TELEGRAM_PHOTO.format(token=token), {
            "chat_id": chat_id,
            "caption": text,
            "parse_mode": "HTML",
        }, photo=(name, photo))
        if ok:
            return "sent"
        print(f"  ! картинка не отправилась ({error}), шлю текстом")
        REPORT["image"] = "без картинки (Telegram не принял)"

    ok, error = _send(TELEGRAM_MESSAGE.format(token=token), {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},   # без сниппета
    })
    if not ok:
        print(f"  ! Telegram: {error}")
        return "error"
    return "sent"


# --------------------------------------------------------------------------- main
def refresh_from_git() -> bool:
    """Подтягивает свежее состояние: параллельный запуск мог уже опубликовать.

    Возвращает True, если удалось обновиться.
    """
    try:
        done = subprocess.run(["git", "pull", "--rebase", "--quiet"],
                              capture_output=True, timeout=60)
        return done.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def already_published(item: dict) -> bool:
    """Не публиковалась ли эта новость только что другим запуском."""
    try:
        with open(config.STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    links = {p.get("link") for p in state.get("published", [])}
    if item.get("link") in links:
        return True
    roots = [set(r) for r in state.get("published_roots", [])]
    return dedup.is_duplicate(item.get("title_ru") or item["title"], roots)


def state_last_post_time():
    """Когда ушёл последний пост — чтобы держать паузу между публикациями."""
    try:
        with open(config.STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
        times = [p["at"] for p in state.get("published", [])[-1:]]
        times += [state.get("specials", {}).get("last_at", "")]
        if not any(times):
            return None
        moment = datetime.fromisoformat(max(times))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except (FileNotFoundError, json.JSONDecodeError, KeyError, ValueError, IndexError):
        return None


def source_table(state: dict) -> list:
    """Кто из источников кормит канал, а кто молчит."""
    total = {}
    for day in state.get("stats", {}).values():
        for name, row in day.items():
            mine = total.setdefault(name, {})
            for field, value in row.items():
                mine[field] = mine.get(field, 0) + value
    lines = ["", f"<details><summary>Источники за {config.STATS_DAYS} дней</summary>", "",
             "| Источник | Свежих сейчас | Оценено | Годных | Опубликовано |", "|---|---:|---:|---:|---:|"]
    names = [s["name"] for s in config.SOURCES]
    for name in sorted(names, key=lambda n: -total.get(n, {}).get("good", 0)):
        row = total.get(name, {})
        fresh = REPORT["fresh"].get(name, "—")
        lines.append(f"| {name} | {fresh} | {row.get('seen', 0)} | {row.get('good', 0)} | {row.get('posted', 0)} |")
    return lines + ["", "</details>"]


def write_report(collected: int, to_publish: list, sent: int, queue: list,
                 state: dict, path: str = "last_run.md") -> None:
    """Короткий отчёт о запуске — чтобы видеть, как бот рассуждал, не открывая логи."""
    now = datetime.now(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")
    lines = [f"# Последний запуск — {now} МСК", ""]
    lines.append(f"- собрано свежих новостей: {collected}")
    skipped = REPORT.get("skipped", {})
    if skipped:
        lines.append("- отсеяно: " + ", ".join(f"{k} — {v}" for k, v in skipped.items() if v))
    lines.append(f"- дошло до оценки: {REPORT.get('after_prefilter', 0)}")
    lines.append(f"- модель: {REPORT['model']}")
    if REPORT.get("rewritten"):
        lines.append(f"- переписано неудачных текстов: {REPORT['rewritten']}")
    if REPORT.get("gloomy"):
        lines.append(f"- не прошло проверку настроения: {len(REPORT['gloomy'])}")
        lines += [f"  - {t} ({j}) — {w}" for t, j, w in REPORT["gloomy"]]
    if REPORT.get("repeats"):
        lines.append(f"- убрано повторов: {len(REPORT['repeats'])}")
        lines += [f"  - {t} = {o}" for t, o in REPORT["repeats"]]
    lines.append(f"- добавлено в очередь: {REPORT.get('queue_added', 0)}"
                 + (f", протухло: {REPORT['queue_stale']}" if REPORT.get("queue_stale") else ""))
    lines.append(f"- опубликовано: {sent}, осталось в запасе: {REPORT.get('queue_left', len(queue))}")

    if to_publish:
        lines += ["", "## Что опубликовано", ""]
        for item in to_publish:
            title = item.get("title_ru") or item["title"]
            lines.append(f"- **{title}** ({item['source']}, {item.get('category','')}) — {item.get('how','')}")
        if REPORT.get("image"):
            lines.append(f"- картинка: {REPORT['image']}")

    if queue:
        counts = queue_store.by_category(queue)
        lines += ["", "## Запас по категориям", "",
                  ", ".join(f"{k} — {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1]))]
        lines += ["", "<details><summary>Что лежит в очереди</summary>", "",
                  "| Оценка | Новость | Категория | Источник |", "|---:|---|---|---|"]
        for item in sorted(queue, key=lambda x: x["score"], reverse=True)[:40]:
            title = (item.get("title_ru") or item["title"]).replace("|", "/")[:85]
            lines.append(f'| {item["score"]:.0f} | {title} | {item.get("category","")} | {item["source"]} |')
        lines += ["", "</details>"]

    if REPORT["candidates"]:
        lines += ["", "<details><summary>Что оценивалось в этот раз</summary>", "",
                  "| Оценка | Новость | Источник | Вердикт |", "|---:|---|---|---|"]
        for c in sorted(REPORT["candidates"], key=lambda x: x["score"], reverse=True):
            verdict = "дубль другой новости" if c["dup"] is not None else (c["why"] or "")
            title = c["title"].replace("|", "/")[:85]
            lines.append(f'| {c["score"]:.0f} | {title} | {c["source"]} | {verdict[:80]} |')
        lines += ["", "</details>"]

    lines += source_table(state)

    if REPORT["dead_feeds"]:
        lines += ["", "## Ленты, которые не ответили", "",
                  "Если лента в этом списке каждый раз, уберите её из `SOURCES` в `config.py`.", ""]
        lines += [f"- {feed}" for feed in REPORT["dead_feeds"]]

    if not sent and not to_publish and not queue:
        lines += ["", "Публиковать было нечего: ни свежих хороших новостей, ни запаса."]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def publish_special(kind: str, state: dict, now: datetime, token: str, chat_id: str, dry: bool) -> dict:
    """Выпускает «Фото дня» или «Главное за неделю». Пустой словарь — не вышло."""
    if kind == "photo":
        photo = specials.find_photo(state, now)
        if not photo:
            print("  Фото дня: подходящего кадра нет")
            return {}
        text, file = specials.photo_text(photo), (photo["name"], photo["file"])
        done = {"title": photo["title"], "source": photo["from"], "category": "фото дня", "how": "раз в день"}
    else:
        picks = specials.find_week(state, now)
        if not picks:
            print("  Главное за неделю: пять историй не набралось")
            return {}
        text, file = specials.week_text(picks, now), specials.week_photo(picks)
        done = {"title": "Главное за неделю", "source": "итоги", "category": "итоги недели", "how": "воскресенье"}
    print(f"\n--- {done['category']} ---\n{text}\n(картинка: {'есть' if file else 'нет'})\n---")
    if dry:
        return done

    ok, error = False, ""
    visible = html.unescape(re.sub(r"<[^>]+>", "", text))
    if file and len(visible) <= 1024:
        ok, error = _send(TELEGRAM_PHOTO.format(token=token),
                          {"chat_id": chat_id, "caption": text, "parse_mode": "HTML"}, photo=file)
    if not ok and kind == "week":       # фото дня без фото не имеет смысла
        ok, error = _send(TELEGRAM_MESSAGE.format(token=token), {
            "chat_id": chat_id, "text": text, "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True}})
    if not ok:
        print(f"  ! Telegram: {error}")
        return {}
    if kind == "photo":
        specials.remember_photo(state, photo, now, REPORT.get("message_id"))
    specials.finish(state, kind, now)
    return done


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="не публиковать, только показать")
    args = parser.parse_args()

    state = load_state()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not args.dry_run and not (token and chat_id):
        print("Нет TELEGRAM_BOT_TOKEN или TELEGRAM_CHAT_ID. Запустите с --dry-run или задайте секреты.")
        return 1

    if config.QUIET_HOURS and not args.dry_run:
        hour = datetime.now(timezone(timedelta(hours=3))).hour
        start, end = config.QUIET_HOURS
        quiet = (hour >= start or hour < end) if start > end else (start <= hour < end)
        if quiet:
            print(f"Сейчас {hour}:00 по Москве — тихие часы, канал спит. Выходим.")
            return 0

    # GitHub пропускает часть запусков по расписанию, поэтому будильник звонит часто,
    # а паузу между постами держим здесь.
    last_post = state_last_post_time()
    if last_post and not args.dry_run:
        passed = (datetime.now(timezone.utc) - last_post).total_seconds() / 60
        if passed < config.MIN_MINUTES_BETWEEN_POSTS:
            left = int(config.MIN_MINUTES_BETWEEN_POSTS - passed)
            print(f"С прошлого поста прошло {int(passed)} мин, ждём ещё {left}. Выходим.")
            return 0

    # особые посты: фото дня и итоги недели
    now = datetime.now(timezone.utc)
    if args.dry_run:
        for kind in ("photo", "week"):
            publish_special(kind, state, now, "", "", dry=True)
    elif specials.due(state, now):
        # параллельный запуск мог уже всё выпустить — сверяемся со свежим состоянием
        if refresh_from_git():
            state = load_state()
        last_post = state_last_post_time()
        if last_post and (now - last_post).total_seconds() / 60 < config.MIN_MINUTES_BETWEEN_POSTS:
            print("Другой запуск только что опубликовал. Выходим.")
            return 0
        kind = specials.due(state, now)
        if kind:
            specials.tried(state, kind, now)
            done = publish_special(kind, state, now, token, chat_id, dry=False)
            if done:
                save_state(state)
                write_report(0, [done], 1, queue_store.load(), state)
                return 0

    print("Собираю новости:")
    items = collect()
    print(f"\nВсего свежих: {len(items)}")

    queue = queue_store.load()
    queue, stale = queue_store.drop_stale(queue)
    fresh = select(items, state, queue_store.by_category(queue))

    # пополняем запас
    added = queue_store.add(queue, fresh, state.get("published_roots", []))
    for item in queue:
        queue_store.fix_category(item)
    queue, repeats = queue_store.drop_repeats(queue, state.get("published", []), llm.find_repeats)
    queue, gloomy = queue_store.drop_gloomy(queue, llm.read_mood)
    for title, joy, why in gloomy:
        print(f"  — не радует ({joy}): {title[:70]} · {why[:80]}")
    REPORT["gloomy"] = gloomy
    queue, extra = queue_store.drop_excess(queue)
    if extra:
        print(f"  — лишнее от одного источника: {extra}")
    for title, same in repeats:
        print(f"  — повтор: {title[:60]} = {same[:60]}")
    REPORT["repeats"] = repeats
    if stale:
        print(f"  Протухло в очереди: {stale}")
    print(f"  Добавлено в очередь: {added}, всего в запасе: {len(queue)}")
    REPORT["queue_added"] = added
    REPORT["queue_stale"] = stale

    if not queue:
        print("\nЗапас пуст и свежих хороших новостей нет — ждём следующего запуска.")
        REPORT["queue_left"] = 0
        write_report(len(items), [], 0, [], state,
                     "dry_run.md" if args.dry_run else "last_run.md")
        if args.dry_run:
            return 0
        queue_store.save(queue)
        save_state(state)
        return 0

    # берём из запаса, чередуя категории
    last_category = state.get("last_category", "")
    to_publish = []
    for _ in range(config.MAX_POSTS_PER_RUN):
        item, queue, how = queue_store.take(queue, last_category, state["published"])
        if not item:
            break
        item["how"] = how
        to_publish.append(item)
        last_category = item.get("category", "")

    print(f"\nК публикации {len(to_publish)}:\n")
    for item in to_publish:
        print(f"  [{item['score']:.0f}/10] {item.get('title_ru') or item['title']}")
        print(f"        {item['how']} · {item['source']}")
        if args.dry_run and config.SEND_PHOTO:
            photo, _, note = images.choose(item)
            print(f"        картинка: {note if photo else 'нет — ' + note}")
        print()

    if args.dry_run:
        REPORT["queue_left"] = len(queue)
        write_report(len(items), [], 0, queue, state, "dry_run.md")
        print("--dry-run: ничего не опубликовано, очередь не изменена. Отчёт — в dry_run.md")
        return 0

    # параллельный запуск мог опубликовать, пока мы собирали новости
    if refresh_from_git():
        last = state_last_post_time()
        if last:
            passed = (datetime.now(timezone.utc) - last).total_seconds() / 60
            if passed < config.MIN_MINUTES_BETWEEN_POSTS:
                print(f"Другой запуск только что опубликовал ({int(passed)} мин назад). Выходим.")
                return 0

        # Новость, которая уже выходила, выбрасываем из очереди и берём следующую.
        # Иначе она застревает в начале очереди и блокирует канал каждый запуск.
        dropped = 0
        while to_publish and already_published(to_publish[0]):
            stale = to_publish.pop(0)
            dropped += 1
            print(f"  — уже публиковалась, убираю из очереди: "
                  f"{(stale.get('title_ru') or stale['title'])[:60]}")
            item, queue, how = queue_store.take(queue, last_category, state["published"])
            if item:
                item["how"] = how
                to_publish.append(item)
                last_category = item.get("category", "")
        if dropped:
            REPORT["dropped_published"] = dropped

    sent, published, rejected = 0, [], 0
    attempts = 0
    while to_publish and sent < config.MAX_POSTS_PER_RUN and attempts < 8:
        item = to_publish.pop(0)
        attempts += 1
        result = publish(item, token, chat_id)

        if result == "rejected":
            # негодная новость: в очередь не возвращаем, иначе застрянет навсегда
            rejected += 1
            nxt, queue, how = queue_store.take(queue, last_category, state["published"])
            if nxt:
                nxt["how"] = how
                to_publish.append(nxt)
            continue
        if result == "error":
            queue.append(item)      # связь подвела — попробуем в следующий раз
            break
        if result == "sent":
            sent += 1
            published.append(item)
            state["fingerprints"].append(item.get("fingerprint", ""))
            state["published_roots"].append(item.get("roots", []))
            bump(state, item["source"], "posted")
            state["published"].append({
                "title": item.get("title_ru") or item["title"],
                "post": item.get("post", ""),
                "link": item["link"],
                "source": item["source"],
                "score": item["score"],
                "category": item.get("category", ""),
                "message_id": REPORT.get("message_id"),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })
            state["last_category"] = item.get("category", "")
            if sent < config.MAX_POSTS_PER_RUN:
                time.sleep(config.PAUSE_BETWEEN_POSTS)

    if rejected:
        print(f"  Выброшено негодных новостей: {rejected}")
        REPORT["rejected"] = rejected

    state["published_roots"] = state["published_roots"][-500:]
    REPORT["queue_left"] = len(queue)
    write_report(len(items), published, sent, queue, state)
    queue_store.save(queue)
    save_state(state)
    print(f"Опубликовано: {sent} из {len(to_publish)}. В запасе осталось: {len(queue)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
