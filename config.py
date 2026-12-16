# -*- coding: utf-8 -*-
"""Настройки канала хороших новостей. Правьте этот файл — остальное трогать не нужно."""

# --- Источники (RSS). Можно добавлять/убирать строки. ---
# lang: "ru" — публикуем как есть, "en" — модель переводит заголовок и пишет текст по-русски.
SOURCES = [
    # российские
    {"name": "N+1",           "url": "https://nplus1.ru/rss"},
    {"name": "Naked Science", "url": "https://naked-science.ru/feed"},
    {"name": "ТАСС Наука",    "url": "https://nauka.tass.ru/rss/v2.xml"},
    {"name": "Такие дела",    "url": "https://takiedela.live/feed/"},
    {"name": "Hi-Tech Mail",  "url": "https://hi-tech.mail.ru/rss/all/"},
    {"name": "ТАСС",          "url": "https://tass.ru/rss/v2.xml"},
    {"name": "Лента.ру",      "url": "https://lenta.ru/rss/news"},
    # мировые
    {"name": "Good News Network", "url": "https://www.goodnewsnetwork.org/feed/", "lang": "en"},
    {"name": "Positive News",     "url": "https://www.positive.news/feed/",       "lang": "en"},
    {"name": "Phys.org",          "url": "https://phys.org/rss-feed/",            "lang": "en"},
    {"name": "Reasons to be Cheerful", "url": "https://reasonstobecheerful.world/feed/", "lang": "en"},
    {"name": "Science Daily",     "url": "https://www.sciencedaily.com/rss/top/science.xml", "lang": "en"},
]

# --- Сколько и как часто публиковать ---
MAX_POSTS_PER_RUN = 1        # максимум постов за один запуск
QUIET_HOURS = (23, 8)        # тихие часы по Москве: с 23:00 до 08:00 канал молчит
LOOKBACK_HOURS = 36          # новости старше — игнорируем
PAUSE_BETWEEN_POSTS = 3      # секунд между постами

# --- Этап 1: словарный фильтр (бесплатный) ---
PREFILTER_MIN = 1.0          # ниже этой оценки новость не доходит до LLM
LLM_CANDIDATES = 18          # сколько лучших кандидатов отдавать в LLM за запуск

# --- Этап 2: оценка моделью ---
USE_LLM = True               # False — работать только на словаре
LLM_MODEL = "gemini-3.5-flash-lite"
# если основная недоступна этому ключу, по очереди пробуются эти
LLM_FALLBACK_MODELS = ["gemini-3.1-flash-lite", "gemini-3.8-flash",
                       "gemini-2.5-flash-lite", "gemini-2.5-flash"]
LLM_MIN_SCORE = 7           # порог публикации по оценке модели (0–10)
FALLBACK_MIN_SCORE = 8.0    # порог, когда модель недоступна и работает словарь:
                            # высокий нарочно, чтобы без модели в канал шло только явное
LLM_MAX_TOKENS = 2000

# --- Оформление поста ---
SEND_PHOTO = True            # True — картинка с подписью, False — только текст
SHOW_SOURCE = True
SHOW_SCORE = False           # True — показывать оценку, удобно при отладке
HASHTAGS = ["#хорошиеновости"]

# --- Технические ---
STATE_FILE = "state.json"
STATE_KEEP = 800
REQUEST_TIMEOUT = 20
