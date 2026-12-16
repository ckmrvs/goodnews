# -*- coding: utf-8 -*-
"""Поиск дублей: одна и та же новость в разных изданиях.

Три рубежа:
  1. точное совпадение ссылки/guid;
  2. отпечаток заголовка (значимые корни, отсортированные) — ловит перепечатки;
  3. сходство по перекрытию корней — ловит переформулировки вроде
     «Учёные вырастили зуб в лаборатории» и «В Японии впервые вырастили настоящий зуб».
"""
import hashlib
from prefilter import tokens

# Служебные слова и слова, которые есть в каждом втором заголовке.
STOP_ROOTS = {
    "в", "во", "на", "по", "за", "из", "от", "до", "к", "ко", "с", "со", "у", "о", "об",
    "для", "при", "над", "под", "про", "без", "чере", "межд",
    "и", "а", "но", "или", "что", "как", "же", "ли", "бы", "не", "ни", "то", "это", "его",
    "их", "ее", "был", "была", "было", "были", "буде",
    "може", "стал", "сооб", "заяв", "расс", "назв", "сами",
    "учен", "иссл", "спец", "эксп", "сотр",          # учёные, исследователи, специалисты
    "росс", "рф", "сша", "мире", "году", "года", "лет", "нов", "новы", "перв", "наст",
}

SIMILARITY_THRESHOLD = 0.6    # доля общих корней от более короткого заголовка
MIN_COMMON = 3                # при таком числе общих корней хватает порога выше
MIN_ROOTS = 2                 # заголовки короче просто не сравниваем
STRICT_SIMILARITY = 0.9       # для коротких заголовков (2 общих корня) — почти полное совпадение


def roots(title: str) -> set:
    """Значимые корни заголовка: слова от 5 букв, усечённые до 4 символов."""
    out = set()
    for w in tokens(title):
        if len(w) < 5:
            continue
        r = w[:4]
        if r in STOP_ROOTS:
            continue
        out.add(r)
    return out


def fingerprint(title: str) -> str:
    """Стабильный отпечаток заголовка — быстрый поиск дословных перепечаток."""
    key = " ".join(sorted(roots(title)))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def similarity(a: set, b: set) -> float:
    """Коэффициент перекрытия: не штрафует за разную длину заголовков."""
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def is_duplicate(title: str, known_roots: list) -> bool:
    """known_roots — список set'ов уже отобранных и ранее опубликованных новостей."""
    mine = roots(title)
    if len(mine) < MIN_ROOTS:
        return False
    for other in known_roots:
        common = len(mine & other)
        sim = similarity(mine, other)
        if common >= MIN_COMMON and sim >= SIMILARITY_THRESHOLD:
            return True
        if common == 2 and sim >= STRICT_SIMILARITY:
            return True
    return False
