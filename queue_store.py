# -*- coding: utf-8 -*-
"""Очередь хороших новостей: бот копит отобранное и публикует по одной,
чередуя категории. Если свежих новостей нет, берётся запас из очереди.
"""
import json
import re
from datetime import datetime, timedelta, timezone

import config
import dedup


# Однозначно космические слова в заголовке: такая новость всегда идёт в «космос»,
# даже если модель решила иначе. Слова вроде «звезда», «спутник» и «планета» сюда
# не входят: «звезда матча», «спутник жизни», «старейший житель планеты».
SPACE_RE = re.compile(
    r"\b(?:космос|космич|космодром|космонав|астронав|астроном(?!и?ческ\w* (?:цен|сумм))|астрофиз|роскосмос|"
    r"телескоп|галакти|астероид|экзопланет|туманност|марсоход|луноход|лунн\w+ (?:баз|модул|грунт|мисси)|"
    r"суперлун|метеорн\w+ поток|звездопад|ч[её]рн\w+ дыр|солнечной систем|ракет\w*[- ]носител|"
    r"многоразов\w+ ракет|ступен\w+ ракет|мкс\b|starship\b|falcon\b)"
    r"|\bна (?:луне|марсе|титане|венере|юпитере|сатурне)\b", re.I)


# спектакль или фильм про Луну — это культура, а не космос
ART_RE = re.compile(r"\b(?:спектакл|театр|фильм|кино|мультф|сериал|выставк|опер[аыу]\b|балет|роман\b)", re.I)


def fix_category(item: dict) -> None:
    title = item.get("title_ru") or item.get("title", "")
    if ART_RE.search(title):
        if item.get("category") == "космос":
            item["category"] = "культура"
    elif SPACE_RE.search(title):
        item["category"] = "космос"


def source_limit(name: str) -> int:
    for source in config.SOURCES:
        if source["name"] == name:
            return source.get("daily", config.SOURCE_DAILY_MAX)
    return config.SOURCE_DAILY_MAX


def item_topics(item: dict) -> list:
    text = f"{item.get('title_ru') or item.get('title', '')} {item.get('post') or ''}"
    return [name for name, pattern, _ in config.TOPIC_DAILY_MAX if re.search(pattern, text, re.I)]


def within_limits(items: list, published: list) -> list:
    """Новости, чей источник и тема ещё не выбрали лимит за последние сутки."""
    edge = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    sources, topics = {}, {}
    for post in published:
        if post.get("at", "") < edge:
            continue
        sources[post.get("source")] = sources.get(post.get("source"), 0) + 1
        for name in item_topics(post):
            topics[name] = topics.get(name, 0) + 1
    limits = {name: limit for name, _, limit in config.TOPIC_DAILY_MAX}
    return [i for i in items
            if sources.get(i["source"], 0) < source_limit(i["source"])
            and all(topics.get(t, 0) < limits[t] for t in item_topics(i))]


def drop_excess(items: list) -> tuple:
    """Не копит от источника больше, чем он успеет опубликовать до протухания."""
    days = config.QUEUE_TTL_HOURS / 24
    kept, count = set(), {}
    for item in sorted(items, key=lambda x: (x["score"], x["queued_at"]), reverse=True):
        name = item["source"]
        if count.get(name, 0) < source_limit(name) * days:
            count[name] = count.get(name, 0) + 1
            kept.add(item["id"])
    left = [i for i in items if i["id"] in kept]
    return left, len(items) - len(left)


def is_read(item: dict) -> bool:
    """Прочитана ли новость выпускающим редактором по нынешним правилам."""
    return "joy" in item and item.get("edition") == config.EDITION


def drop_gloomy(items: list, read) -> tuple:
    """Убирает из запаса посты, от которых не станет веселее.

    read — llm.read_mood. Оценка читателя заменяет первую оценку модели, поэтому
    вперёд выходят самые радостные. Возвращает (запас, [(что убрали, балл, почему)]).
    """
    removed = []
    for _ in range(config.REPEATS_BATCHES):
        new = [i for i in items if not is_read(i)][:config.REPEATS_BATCH]
        if not new:
            break
        moods = read(new)
        if not moods:
            break
        gone = set()
        for n, item in enumerate(new):
            if n not in moods:
                continue            # модель пропустила — спросим в следующий раз
            joy, good, sad, category = moods[n]
            item["joy"] = joy
            item["edition"] = config.EDITION
            if category in config.CATEGORIES:
                item["category"] = category
            fix_category(item)
            item["score"] = float(joy)
            if joy < config.MIN_JOY:
                removed.append((item.get("title_ru") or item["title"], joy, sad or good or "нечему радоваться"))
                gone.add(item["id"])
        items = [i for i in items if i["id"] not in gone]
    return items, removed


def drop_repeats(items: list, published: list, find) -> tuple:
    """Убирает из запаса то, что по смыслу уже вышло или уже лежит в запасе.

    find — llm.find_repeats. Проверенные новости помечаются "checked", чтобы не
    платить за них дважды. Если модель не ответила, новость ждёт следующего запуска.
    Возвращает (запас, [(что убрали, на что похоже)]).
    """
    removed = []
    for _ in range(config.REPEATS_BATCHES):
        new = [i for i in items if not i.get("checked")][:config.REPEATS_BATCH]
        if not new:
            break
        known = published[-config.REPEATS_MEMORY:] + [i for i in items if i.get("checked")]
        found = find(new, known)
        if found is None:
            break
        gone = set()
        for n, item in enumerate(new):
            if n in found:
                removed.append((item.get("title_ru") or item["title"], found[n]))
                gone.add(item["id"])
            else:
                item["checked"] = True
        items = [i for i in items if i["id"] not in gone]
    return items, removed


def load() -> list:
    try:
        with open(config.QUEUE_FILE, encoding="utf-8") as f:
            items = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    return items if isinstance(items, list) else []


def save(items: list) -> None:
    with open(config.QUEUE_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)


def drop_stale(items: list) -> tuple:
    """Выбрасывает протухшее: новость трёхдневной давности уже не новость."""
    edge = datetime.now(timezone.utc) - timedelta(hours=config.QUEUE_TTL_HOURS)
    fresh = []
    for item in items:
        try:
            added = datetime.fromisoformat(item.get("queued_at", ""))
        except ValueError:
            continue
        if added.tzinfo is None:
            added = added.replace(tzinfo=timezone.utc)
        if added >= edge:
            fresh.append(item)
    return fresh, len(items) - len(fresh)


def add(items: list, candidates: list, published_roots: list = None) -> int:
    """Кладёт новые новости в очередь, пропуская те, что уже там лежат или вышли."""
    known_ids = {i["id"] for i in items}
    known_roots = [set(i.get("roots", [])) for i in items]
    if published_roots:
        known_roots = known_roots + [set(r) for r in published_roots]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    added = 0

    for c in candidates:
        if c["id"] in known_ids:
            continue
        if dedup.is_duplicate(c.get("title_ru") or c["title"], known_roots):
            continue
        fix_category(c)
        # по русскому заголовку: именно его увидит читатель, и именно
        # по нему видно, что два издания написали об одном событии
        roots = sorted(dedup.roots(c.get("title_ru") or c["title"]))
        items.append({
            "id": c["id"],
            "title": c["title"],
            "title_ru": c.get("title_ru", ""),
            "post": c.get("post", ""),
            "summary": c.get("summary", ""),
            "image": c.get("image", ""),
            "link": c["link"],
            "source": c["source"],
            "lang": c.get("lang", "ru"),
            "category": c.get("category", "общество"),
            "score": c.get("final_score", 0),
            "fingerprint": c.get("fingerprint", ""),
            "roots": roots,
            "queued_at": now,
        })
        known_ids.add(c["id"])
        known_roots.append(set(roots))
        added += 1

    # если запас переполнен, расстаёмся со слабейшими
    if len(items) > config.QUEUE_MAX:
        items.sort(key=lambda x: (x["score"], x["queued_at"]), reverse=True)
        del items[config.QUEUE_MAX:]
    return added


def next_category(last: str) -> list:
    """Порядок обхода категорий, начиная со следующей за опубликованной."""
    cats = list(config.CATEGORIES)
    if last in cats:
        start = cats.index(last) + 1
        cats = cats[start:] + cats[:start]
    return cats


def take(items: list, last_category: str, published: list = ()) -> tuple:
    """Берёт лучшую новость из очереди, соблюдая чередование категорий.

    Возвращает (новость, очередь без неё, как выбрана). Если в нужной категории
    пусто, идём к следующей — канал не должен молчать из-за одной пустой темы.
    """
    if not items:
        return None, items, "очередь пуста"

    # непроверенные на повтор и настроение — только если проверенных не осталось
    everything = items
    items = [i for i in everything if i.get("checked") and is_read(i)] or everything
    # лимиты источников и тем; если под них попало всё, канал важнее лимитов
    items = within_limits(items, published) or items

    for position, category in enumerate(next_category(last_category)):
        in_category = [i for i in items if i.get("category") == category]
        if not in_category:
            continue
        best = max(in_category, key=lambda x: (x["score"], x["queued_at"]))
        rest = [i for i in everything if i["id"] != best["id"]]
        how = (f"категория «{category}» по очереди" if position == 0
               else f"категория «{category}» — в предыдущих новостей не было")
        return best, rest, how

    # категории кончились — берём лучшее, что есть
    best = max(items, key=lambda x: (x["score"], x["queued_at"]))
    return best, [i for i in everything if i["id"] != best["id"]], "лучшее из очереди"


def by_category(items: list) -> dict:
    counts = {}
    for item in items:
        counts[item.get("category", "общество")] = counts.get(item.get("category", "общество"), 0) + 1
    return counts
