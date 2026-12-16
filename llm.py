# -*- coding: utf-8 -*-
"""Этап 2 — оценка моделью.

Один запрос на весь пакет кандидатов: модель ставит оценку позитивности,
пишет короткое пояснение и помечает дубли, которые словарь не распознал
(«разработали таблетку от рака» и «создали таблетку против рака»).
"""
import json
import os
import re
import urllib.error
import urllib.request

import config

API_URL = "https://api.anthropic.com/v1/messages"

SYSTEM_PROMPT = """Ты редактор телеграм-канала с хорошими новостями для широкой аудитории.
Оцениваешь новости по заголовкам и описаниям.

Оценка 0-10 — насколько новость подходит каналу:
10 — настоящая хорошая новость: кому-то помогли, кого-то спасли, вылечили болезнь,
     нашли пропавшего, важное открытие с понятной пользой, трогательная история, успех людей.
7-9 — хорошая и понятная новость, вызывает радость или интерес.
4-6 — нейтральная, любопытная, но не радостная.
0-3 — негатив, трагедия, политика, скандал, биржевые сводки, узкоспециальное,
     рекламное, кликбейт, а также «успех» на фоне чужой беды.

Правила:
- Снижай оценку за канцелярит, за новости понятные только специалистам,
  за корпоративные анонсы и за всё, что требует знания контекста конфликтов.
- Новость о лечении тяжёлой болезни — хорошая, даже если в заголовке есть слово «рак».
- Политика, военные темы, уголовные дела — не выше 2, какой бы ни была подача.

Дубли: если несколько новостей в списке об одном и том же событии, оставь лучшую,
остальным поставь "duplicate_of": индекс оставленной. Разные события одной темы — не дубли.

Ответ строго в JSON, без markdown:
{"items":[{"i":0,"score":8,"why":"краткое пояснение","duplicate_of":null}]}"""


def _request(payload: dict, api_key: str) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=data,
        headers={
            "content-type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("в ответе модели нет JSON")
    return json.loads(text[start:end + 1])


def evaluate(candidates: list) -> list:
    """candidates: [{'title','summary','source',...}] -> тот же список с полями llm_score/llm_why/duplicate_of.

    При любой ошибке возвращает None — вызывающий код откатится на словарную оценку.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key or not config.USE_LLM or not candidates:
        return None

    lines = []
    for i, c in enumerate(candidates):
        summary = (c.get("summary") or "")[:300]
        lines.append(f"[{i}] {c['title']}\nОписание: {summary}\nИсточник: {c['source']}")
    user_text = "Оцени новости:\n\n" + "\n\n".join(lines)

    payload = {
        "model": config.LLM_MODEL,
        "max_tokens": config.LLM_MAX_TOKENS,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": user_text}],
    }

    try:
        resp = _request(payload, api_key)
        text = "".join(b.get("text", "") for b in resp.get("content", []))
        parsed = _extract_json(text)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, json.JSONDecodeError, KeyError) as e:
        print(f"  ! оценка моделью не удалась ({type(e).__name__}: {e}), работаю по словарю")
        return None

    by_index = {}
    for item in parsed.get("items", []):
        try:
            by_index[int(item["i"])] = item
        except (KeyError, TypeError, ValueError):
            continue

    for i, c in enumerate(candidates):
        item = by_index.get(i, {})
        try:
            c["llm_score"] = float(item.get("score", 0))
        except (TypeError, ValueError):
            c["llm_score"] = 0.0
        c["llm_why"] = str(item.get("why", ""))[:200]
        dup = item.get("duplicate_of")
        c["duplicate_of"] = int(dup) if isinstance(dup, (int, float)) and int(dup) != i else None
    return candidates
