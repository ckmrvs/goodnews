# -*- coding: utf-8 -*-
"""Настройки канала хороших новостей. Правьте этот файл — остальное трогать не нужно."""

# --- Категории. Бот публикует их по очереди, чтобы подряд не шла одна тема. ---
CATEGORIES = ["наука", "добрые дела", "животные", "технологии", "история",
              "медицина", "герои", "природа", "спорт", "космос", "общество",
              "культура", "дети"]
# Увеличьте, если меняли рубрики или правила: запас будет перечитан и разложен заново.
EDITION = 2

# --- Источники (RSS) ---
# lang: "ru" — публикуем как есть, "en" — модель переводит заголовок и пишет текст по-русски.
# cat — подсказка категории; окончательную ставит модель по содержанию новости.
# hours — своё окно свежести для лент, которые выходят редко (иначе LOOKBACK_HOURS).
# ua: "bot" — представляться ботом, а не браузером: часть сайтов пускает только так.
# daily — свой лимит постов в сутки (иначе SOURCE_DAILY_MAX).
# by_lexicon — внутри этой ленты сначала брать новости с плюсами словаря. Помогает
#   только в больших смешанных лентах (ТАСС, Лента); в остальных словарь не угадывает.
SOURCES = [
    # ——— Россия ———
    {"name": "N+1",            "url": "https://nplus1.ru/rss",                   "cat": "наука"},
    {"name": "Naked Science",  "url": "https://naked-science.ru/feed",           "cat": "наука"},
    {"name": "Такие дела",     "url": "https://takiedela.live/feed/",            "cat": "общество"},
    {"name": "Hi-Tech Mail",   "url": "https://hi-tech.mail.ru/rss/all/",        "cat": "технологии"},
    {"name": "ТАСС",           "url": "https://tass.ru/rss/v2.xml",              "cat": "общество", "by_lexicon": True},
    {"name": "Лента.ру",       "url": "https://lenta.ru/rss/news",               "cat": "общество", "by_lexicon": True},

    # ——— Хорошие новости со всего мира ———
    {"name": "Good News Network",      "url": "https://www.goodnewsnetwork.org/feed/",   "lang": "en", "cat": "общество"},
    {"name": "Reasons to be Cheerful", "url": "https://reasonstobecheerful.world/feed/", "lang": "en", "cat": "общество", "hours": 168},

    # ——— Крупные мировые СМИ ———
    {"name": "BBC",           "url": "https://feeds.bbci.co.uk/news/world/rss.xml",              "lang": "en", "cat": "общество"},
    {"name": "BBC Наука",     "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "lang": "en", "cat": "наука"},
    {"name": "Al Jazeera",    "url": "https://www.aljazeera.com/xml/rss/all.xml",                "lang": "en", "cat": "общество"},
    {"name": "Deutsche Welle", "url": "https://rss.dw.com/rdf/rss-en-all",                       "lang": "en", "cat": "общество"},
    {"name": "CBC",           "url": "https://www.cbc.ca/webfeed/rss/rss-world",                 "lang": "en", "cat": "общество"},
    {"name": "ABC Australia", "url": "https://www.abc.net.au/news/feed/51120/rss.xml",           "lang": "en", "cat": "общество"},
    {"name": "France 24",     "url": "https://www.france24.com/en/rss",                          "lang": "en", "cat": "общество"},
    {"name": "The Japan Times", "url": "https://www.japantimes.co.jp/feed/",                     "lang": "en", "cat": "общество"},
    {"name": "Times of India", "url": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms", "lang": "en", "cat": "общество", "daily": 2},
    {"name": "Africanews",    "url": "https://www.africanews.com/feed/rss",                      "lang": "en", "cat": "общество"},

    # ——— Наука и медицина ———
    {"name": "Science Daily", "url": "https://www.sciencedaily.com/rss/top/science.xml", "lang": "en", "cat": "наука"},
    {"name": "Phys.org",      "url": "https://phys.org/rss-feed/",                       "lang": "en", "cat": "наука"},
    {"name": "Medical Xpress", "url": "https://medicalxpress.com/rss-feed/",             "lang": "en", "cat": "наука"},
    {"name": "NASA",          "url": "https://www.nasa.gov/rss/dyn/breaking_news.rss",   "lang": "en", "cat": "космос"},
    {"name": "Science Daily Здоровье", "url": "https://www.sciencedaily.com/rss/health_medicine.xml", "lang": "en", "cat": "медицина"},
    {"name": "Space.com",     "url": "https://www.space.com/feeds/all",                  "lang": "en", "cat": "космос"},
    {"name": "ESA",           "url": "https://www.esa.int/rssfeed/TopNews",             "lang": "en", "cat": "космос", "hours": 168},

    # ——— Природа ———
    {"name": "Mongabay",      "url": "https://news.mongabay.com/feed/",                  "lang": "en", "cat": "природа", "hours": 72},
    {"name": "Good News Network Земля",    "url": "https://www.goodnewsnetwork.org/category/news/earth/feed/",   "lang": "en", "cat": "природа",  "hours": 168},
    {"name": "Good News Network Животные", "url": "https://www.goodnewsnetwork.org/category/news/animals/feed/", "lang": "en", "cat": "животные", "hours": 168},

    # ——— Дети ———
    {"name": "Good News Network Дети",     "url": "https://www.goodnewsnetwork.org/category/news/kids/feed/",    "lang": "en", "cat": "дети",     "hours": 168},

    # ——— Технологии ———
    {"name": "The Verge",     "url": "https://www.theverge.com/rss/index.xml",           "lang": "en", "cat": "технологии"},

    # ——— Спорт ———
    {"name": "BBC Sport",     "url": "https://feeds.bbci.co.uk/sport/rss.xml",           "lang": "en", "cat": "спорт"},
    {"name": "Спортс.ру",     "url": "https://www.sports.ru/rss/all_news.xml",               "cat": "спорт"},

    # ——— Культура ———
    {"name": "Smithsonian",   "url": "https://www.smithsonianmag.com/rss/latest_articles/", "lang": "en", "cat": "культура"},
    {"name": "Open Culture",  "url": "https://www.openculture.com/feed",                 "lang": "en", "cat": "культура", "hours": 72},
    {"name": "The Art Newspaper", "url": "https://www.theartnewspaper.com/rss.xml",      "lang": "en", "cat": "культура", "hours": 72},
    {"name": "Colossal",      "url": "https://www.thisiscolossal.com/feed/",             "lang": "en", "cat": "культура", "hours": 168},
    {"name": "My Modern Met", "url": "https://mymodernmet.com/feed/",                    "lang": "en", "cat": "культура", "hours": 72},
]

# --- Сколько и как часто публиковать ---
MAX_POSTS_PER_RUN = 1        # максимум постов за один запуск
MIN_MINUTES_BETWEEN_POSTS = 25   # не чаще этого; запуски идут каждые 15 минут,
                                 # лишние просто ничего не делают
QUIET_HOURS = None           # None — постим круглосуточно.
                             # Чтобы канал ночью молчал, поставьте, например, (23, 8)
LOOKBACK_HOURS = 36          # новости старше — игнорируем
PAUSE_BETWEEN_POSTS = 3      # секунд между постами

# --- Этап 1: словарный фильтр (бесплатный) ---
# Стоп-слова отсекают негатив. Баллы словаря на отбор не влияют: места у модели
# делятся между источниками по кругу (см. pick_candidates в main.py).
LLM_CANDIDATES = 25          # сколько новостей отдавать модели за запуск
TEXT_TRIES = 3               # сколько запусков подряд пытаться получить хороший текст
THIN_CATEGORY = 3            # меньше стольких новостей в запасе — категория «пустая»,
                             # её источники идут к модели первыми

# --- Этап 2: оценка моделью ---
USE_LLM = True               # False — работать только на словаре
# ключу этого проекта доступна 3.1-flash-lite (проверено 16.12)
LLM_MODEL = "gemini-3.1-flash-lite"
LLM_FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash",
                       "gemini-2.5-flash-lite", "gemini-2.5-flash"]
LLM_MIN_SCORE = 7            # порог публикации по оценке модели (0–10)
FALLBACK_MIN_SCORE = 8.0     # порог, когда модель недоступна и работает словарь
# Русский текст в токенах дорогой: на 25 новостей нужно ~8000.
# При нехватке ответ обрывается и поля склеиваются — берём с запасом.
LLM_MAX_TOKENS = 16000

# --- Очередь: бот копит хорошие новости про запас ---
QUEUE_FILE = "queue.json"
QUEUE_TTL_HOURS = 72         # новость старше этого срока выбрасывается из очереди
SOURCE_DAILY_MAX = 5         # не больше стольких постов в сутки из одного источника
# лимиты на тему, из какого бы издания она ни пришла: (название, признак, постов в сутки)
TOPIC_DAILY_MAX = [
    ("Индия", r"\bинди(?:[яию]|ей|йск\w*|йц\w*|ец|анк\w*)\b", 2),
]
MIN_JOY = 7                 # пост с меньшей оценкой читателя не выходит (0-10)
REPEATS_MEMORY = 300         # со сколькими последними постами сверять новость по смыслу
REPEATS_BATCH = 40           # сколько новостей проверять одним запросом
REPEATS_BATCHES = 3          # и сколько таких запросов делать за запуск
QUEUE_MAX = 120              # сколько новостей держать в запасе

# --- Особые посты (часы московские: с какого по какой) ---
CHANNEL = "onlygoodnewsallowed"   # адрес канала для ссылок на посты
PHOTO_OF_DAY = True
PHOTO_HOURS = (12, 22)
PHOTO_MIN_BEAUTY = 7         # кадр с меньшей оценкой не берём (0-10)
WEEK_DIGEST = True           # «Главное за неделю» по воскресеньям
WEEK_HOURS = (18, 23)
WEEK_SIZE = 5

# --- Оформление поста ---
SEND_PHOTO = True            # True — картинка с подписью, False — только текст
# картинка хуже этого в пост не идёт; если замены нет, пост выходит без неё
IMAGE_MIN_LONG = 640         # длинная сторона, точек
IMAGE_MIN_SHORT = 360        # короткая сторона
IMAGE_MAX_RATIO = 2.6        # во сколько раз одна сторона может быть длиннее другой
SHOW_SOURCE = True
SHOW_CATEGORY = True         # показывать категорию хэштегом
SHOW_SCORE = False
HASHTAGS = ["#хорошиеновости"]

# --- Технические ---
STATE_FILE = "state.json"
STATE_KEEP = 8000            # сколько просмотренных новостей помнить
STATS_DAYS = 7               # за сколько дней показывать счётчик по источникам
REQUEST_TIMEOUT = 20
