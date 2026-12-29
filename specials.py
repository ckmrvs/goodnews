# -*- coding: utf-8 -*-
"""Особые посты: «Фото дня» каждый день и «Главное за неделю» по воскресеньям.

Каждый занимает место одного обычного поста. Если не вышло (нет красивого кадра,
модель не ответила), бот публикует обычную новость и пробует ещё раз в следующий запуск.
"""
import base64
import html
import io
import re
from datetime import datetime, timedelta, timezone

import feedparser
import requests
from PIL import Image

import config
import images
import llm
import prefilter

MSK = timezone(timedelta(hours=3))
UA = {"User-Agent": "goodnews-bot/1.0 (+https://github.com/ckmrvs/goodnews)"}
NASA_FEED = "https://www.nasa.gov/feeds/iotd-feed/"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
MAX_TRIES = 4                # сколько запусков подряд пробовать за один день
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря"]


# ------------------------------------------------------------------- расписание
def key(kind: str, now: datetime) -> str:
    return f"{kind} {now.astimezone(MSK):%Y-%m-%d}"


def due(state: dict, now: datetime) -> str:
    """Какой особый пост пора выпускать: "week", "photo" или ""."""
    local = now.astimezone(MSK)
    done = state.setdefault("specials", {})
    tries = done.setdefault("tries", {})

    def ready(kind: str, hours: tuple) -> bool:
        name = key(kind, now)
        return (hours[0] <= local.hour < hours[1] and done.get(kind) != name
                and tries.get(name, 0) < MAX_TRIES)

    if config.WEEK_DIGEST and local.weekday() == 6 and ready("week", config.WEEK_HOURS):
        return "week"
    if config.PHOTO_OF_DAY and ready("photo", config.PHOTO_HOURS):
        return "photo"
    return ""


def tried(state: dict, kind: str, now: datetime) -> None:
    done = state.setdefault("specials", {})
    name = key(kind, now)
    done["tries"] = {name: done.get("tries", {}).get(name, 0) + 1}


def finish(state: dict, kind: str, now: datetime) -> None:
    done = state.setdefault("specials", {})
    done[kind] = key(kind, now)
    done["last_at"] = now.astimezone(timezone.utc).isoformat(timespec="seconds")


# -------------------------------------------------------------------- фото дня
def plain(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def nasa_photos(now: datetime) -> list:
    """Снимки NASA — общественное достояние."""
    resp = requests.get(NASA_FEED, headers=UA, timeout=config.REQUEST_TIMEOUT)
    resp.raise_for_status()
    found = []
    for entry in feedparser.parse(resp.content).entries[:6]:
        url = next((e.get("href") for e in entry.get("enclosures", []) if e.get("href")), "")
        moment = entry.get("published_parsed")
        if not url or not moment or datetime(*moment[:6], tzinfo=timezone.utc) < now - timedelta(days=8):
            continue
        found.append({"id": entry.link, "link": entry.link, "url": url + "?w=1920",
                      "about": f"{plain(entry.title)}. {plain(entry.get('summary', ''))}",
                      "from": "NASA", "credit": "NASA", "license": "", "license_url": ""})
    return found


def commons_photos(now: datetime) -> list:
    """«Изображение дня» Викисклада: свободные лицензии, автора указываем."""
    found = []
    for back in range(8):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        resp = requests.get(COMMONS_API, headers=UA, timeout=config.REQUEST_TIMEOUT, params={
            "action": "query", "format": "json", "generator": "images",
            "titles": f"Template:Potd/{day}", "prop": "imageinfo",
            "iiprop": "url|mime|extmetadata", "iiurlwidth": 1600})
        resp.raise_for_status()
        for page in resp.json().get("query", {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = {k: plain(str(v.get("value", ""))) for k, v in info.get("extmetadata", {}).items()}
            free = re.match(r"(?:CC BY|CC0|Public domain)", meta.get("LicenseShortName", ""), re.I)
            if info.get("mime") != "image/jpeg" or not free or not meta.get("Artist"):
                continue
            found.append({"id": page["title"], "link": info["descriptionurl"],
                          "url": info.get("thumburl") or info["url"],
                          "about": meta.get("ImageDescription", "")[:500], "from": "Викисклад",
                          "credit": meta["Artist"][:80], "license": meta["LicenseShortName"],
                          "license_url": meta.get("LicenseUrl", "")})
    return found


def find_photo(state: dict, now: datetime):
    """Самый красивый свежий кадр: словарь с файлом и подписью или None."""
    used = set(state.get("specials", {}).get("photos", []))
    pool = []
    for collect in (nasa_photos, commons_photos):
        try:
            pool += [p for p in collect(now) if p["id"] not in used]
        except (requests.RequestException, ValueError, KeyError) as e:
            print(f"  ! {collect.__name__}: {type(e).__name__}")
    ready = []
    for photo in pool[:12]:
        try:
            data = images.download(photo["url"])
            img = Image.open(io.BytesIO(data))
            img.load()
            if images.problem(img):
                continue
            photo["file"], photo["name"] = images.pack(data, img)
            small = img.convert("RGB")
            small.thumbnail((768, 768))
            out = io.BytesIO()
            small.save(out, "JPEG", quality=80)
            photo["preview"] = base64.b64encode(out.getvalue()).decode()
            ready.append(photo)
        except (requests.RequestException, OSError, ValueError, Image.DecompressionBombError) as e:
            print(f"  ! фото не открылось ({type(e).__name__}): {photo['id'][:60]}")
    marks = llm.judge_photos(ready) if ready else None
    if not marks:
        return None
    last = state.get("specials", {}).get("photo_from", "")
    best, best_mark = None, 0
    for n, (beauty, title, caption) in marks.items():
        text = f"{title} {caption}"
        if beauty < config.PHOTO_MIN_BEAUTY or not title or not caption or len(text) > 400 \
                or not re.search("[а-яё]", caption, re.I) or prefilter.score(title, caption)["blocked"]:
            continue
        # чередуем космос NASA и земные кадры Викисклада
        mark = beauty - (2 if ready[n]["from"] == last else 0)
        if mark > best_mark:
            best, best_mark = ready[n], mark
            best["title"], best["caption"] = title, caption
        print(f"  · {beauty}/10 {ready[n]['from']}: {title}")
    return best


def photo_text(photo: dict) -> str:
    esc = lambda s: html.escape(s, quote=True)
    credit = f'<a href="{esc(photo["link"])}">{esc(photo["credit"])}</a>'
    if photo["from"] != "NASA":
        name = esc(photo["license"])
        if photo["license_url"].startswith("http"):
            name = f'<a href="{esc(photo["license_url"])}">{name}</a>'
        credit += f", {name}, Викисклад"
    return "\n\n".join([f"<b>Фото дня: {esc(photo['title'])}</b>", esc(photo["caption"]),
                        f"Фото: {credit}", " ".join(config.HASHTAGS + ["#фото_дня"])])


def remember_photo(state: dict, photo: dict, now: datetime, message_id) -> None:
    done = state.setdefault("specials", {})
    done["photos"] = (done.get("photos", []) + [photo["id"]])[-60:]
    done["photo_from"] = photo["from"]
    # в общий список, чтобы та же новость не вышла ещё и обычным постом
    state["published"].append({
        "title": photo["title"], "post": photo["caption"], "link": photo["link"],
        "source": "Фото дня", "score": 0, "category": "фото дня", "message_id": message_id,
        "at": now.astimezone(timezone.utc).isoformat(timespec="seconds")})


# ---------------------------------------------------------------- итоги недели
def find_week(state: dict, now: datetime) -> list:
    """Пять самых тёплых постов за семь дней: [(пост, строка о нём)]."""
    edge = (now - timedelta(days=7)).astimezone(timezone.utc).isoformat(timespec="seconds")
    posts = [p for p in state["published"]
             if p.get("at", "") >= edge and p.get("message_id") and p.get("score", 0) >= 8]
    if len(posts) < config.WEEK_SIZE:
        return []
    picks, seen = [], set()
    for n, line in llm.pick_week(posts, config.WEEK_SIZE) or []:
        if n not in seen and 10 <= len(line) <= 160 and re.search("[а-яё]", line, re.I) \
                and not prefilter.score(line, "")["blocked"]:
            seen.add(n)
            picks.append((posts[n], line))
    return picks[:config.WEEK_SIZE] if len(picks) >= config.WEEK_SIZE else []


def week_text(picks: list, now: datetime) -> str:
    end = now.astimezone(MSK)
    start = end - timedelta(days=6)
    first = f"{start.day}" if start.month == end.month else f"{start.day} {MONTHS[start.month - 1]}"
    parts = ["<b>Главное за неделю: пять тёплых историй</b>",
             f"{first} – {end.day} {MONTHS[end.month - 1]}"]
    for number, (post, line) in enumerate(picks, 1):
        link = f"https://t.me/{config.CHANNEL}/{post['message_id']}"
        parts.append(f'{number}. <a href="{link}">{html.escape(line)}</a>')
    parts.append(" ".join(config.HASHTAGS + ["#главное_за_неделю"]))
    return "\n\n".join(parts)


def week_photo(picks: list) -> tuple:
    """Картинка к итогам — от первой истории, у которой нашлась хорошая."""
    for post, _ in picks:
        data, name, _ = images.choose({"link": post["link"], "image": ""})
        if data:
            return name, data
    return None
