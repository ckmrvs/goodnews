# -*- coding: utf-8 -*-
"""Этап 1 — бесплатный словарный фильтр.

Задача: отсеять очевидный негатив и скучное, чтобы в LLM уходило немного кандидатов.
Совпадение ищется по словам: шаблон "убил" ловит "убили"/"убила",
шаблон "ключев ставк" ловит "ключевой ставки".
"""
import re
from lexicon import HARD_BLOCK, SOFT_MINUS, POSITIVE, BORING


def normalize(text: str) -> str:
    text = (text or "").lower().replace("ё", "е")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[^а-яa-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokens(text: str) -> list:
    return normalize(text).split()


def _matches(words: list, pattern: str) -> bool:
    """Шаблон из одного или нескольких корней подряд.

    Корень с "=" впереди требует точного слова: "=умер" не поймает «умеренный».
    """
    parts = pattern.split()
    n = len(parts)
    for i in range(len(words) - n + 1):
        ok = True
        for k, part in enumerate(parts):
            word = words[i + k]
            if part.startswith("="):
                if word != part[1:]:
                    ok = False
                    break
            elif not word.startswith(part):
                ok = False
                break
        if ok:
            return True
    return False


def _hits(words: list, patterns) -> list:
    return [p for p in patterns if _matches(words, p)]


def score(title: str, summary: str = "") -> dict:
    """Возвращает {'score': float, 'blocked': bool, 'reason': str}."""
    title_w = tokens(title)
    full_w = tokens(title + " " + (summary or ""))
    full_n = " ".join(full_w)

    blocked = _hits(full_w, HARD_BLOCK)
    if blocked:
        return {"score": -99.0, "blocked": True, "reason": "стоп-слово: " + blocked[0]}

    pos_title = _hits(title_w, POSITIVE)
    pos_full = _hits(full_w, POSITIVE)
    minus = _hits(full_w, SOFT_MINUS)
    boring = _hits(full_w, BORING)

    value = 0.0
    value += 2.0 * len(pos_title)
    value += 0.7 * max(0, len(pos_full) - len(pos_title))
    value -= 1.5 * len(minus)
    value -= 2.5 * len(boring)

    # «лекарство от рака» и подобное: негативное слово рядом с лечением — это хорошо
    if re.search(r"(лекарств|вакцин|терапи|метод|препарат|тест)\w* (от|против|для)\b", full_n):
        value += 2.0

    reason = []
    if pos_title:
        reason.append("плюсы: " + ", ".join(pos_title[:3]))
    if minus:
        reason.append("минусы: " + ", ".join(minus[:3]))
    if boring:
        reason.append("скучное: " + boring[0])

    return {"score": round(value, 2), "blocked": False, "reason": "; ".join(reason) or "нейтрально"}
