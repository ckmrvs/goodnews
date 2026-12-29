# -*- coding: utf-8 -*-
"""Этап 2 — оценка моделью (Gemini).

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

LAST_ERROR = ""      # причина, если модель не ответила
MODEL_USED = []      # какая модель в итоге сработала
TRUNCATED = []       # ответ не поместился в лимит токенов

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"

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
- Хорошая новость — это о том, что ХОРОШЕГО УЖЕ СЛУЧИЛОСЬ. Советы, инструкции
  и предупреждения новостью не считаются, даже когда они полезные:
  «как распознать мошенников», «как защититься», «эксперт предупредил»,
  «россиянам рассказали/объяснили/напомнили», «назвали способы», «чем опасно»,
  «что делать, если» — не выше 3. Такая заметка держится на угрозе,
  а не на хорошем событии.
- Спорт — самая строгая рубрика. Засчитывается, только если новость интересна и тем, кто спортом не увлекается:
  рекорд, возвращение после тяжёлой травмы, история преодоления, победа любителей
  или детской команды, благотворительный матч, красивый поступок спортсмена.
  Дубли, хет-трики, выход в плей-офф, клубные серии и рекорды статистики, возвращение
  в состав после обычной травмы — тоже рядовое. Рядовые матчи, счёт тура, трансферы, цитаты тренеров и игроков, турнирные таблицы
  и призовые фонды — не выше 3, даже если там слово «победа».
- Спасение людей — хорошая новость только если спаслись все и никто не погиб.
  Если есть погибшие, пострадавшие или пропавшие — не выше 2, даже когда
  часть людей спасли и подача героическая. «Спасли 53 из 150» — это не наша новость,
  «вывели всех жильцов, никто не пострадал» — наша. Если из новости не понятно,
  обошлось ли без жертв, считай, что не обошлось.

Категория для каждой новости — ровно одно слово из списка: {categories}.
Бери по сути новости, а не по изданию: материал BBC про коралловый риф — это
«природа», а не «общество». Границы:

- медицина — лечение, лекарства, диагностика, здоровье, выздоровления, врачи.
  Если новость про болезнь и её лечение, это медицина, а не наука;
- космос — ВСЁ, что связано с космосом: ракеты и запуски, SpaceX и Starship, спутники,
  космонавты и МКС, телескопы, планеты, Луна, звёзды, астероиды, метеоры, техника
  и жильё для космоса. У космоса приоритет: это не технологии, не наука и не общество;
- животные — конкретные звери и птицы: спасения, редкие виды, истории с питомцами;
- природа — экология, климат, леса, океаны, заповедники, растения. Без животных
  в главной роли;
- история — всё древнее и старинное: археология, раскопки, древние города и рукописи,
  динозавры и окаменелости, реставрация старины, памятные находки прошлого;
- наука — всё остальное исследовательское: физика, химия, биология, психология;
- технологии — земная техника, изобретения, ИИ, транспорт, гаджеты, инженерия;
- герои — человек спас человека или рисковал ради других, и все живы: вытащили
  из огня, воды, лавины, нашли пропавшего. Спасение зверей — это животные;
- добрые дела — помощь и щедрость: пожертвования, подарки, волонтёры, бесплатные
  обеды, сбор вещей, поддержка нуждающихся, даже если помогает школьник или спортсмен;
- дети — школьники, студенты, учителя, образование, детские успехи и олимпиады;
- общество — города, быт, традиции, праздники, необычные судьбы.
  Сюда же всё, что не подошло другим;
- культура — искусство, музеи, кино, музыка, книги, архитектура, находки в искусстве;
- спорт — по строгому правилу выше.

Если новость подходит двум категориям, выбирай ту, что ближе к сути:
«вырастили зуб в лаборатории» — медицина, «нашли древний зуб» — история,
«спасли кита из сетей» — животные, «океан очистили от сетей» — природа.

Дубли: если несколько новостей в списке об одном и том же событии, оставь лучшую,
остальным поставь "duplicate_of": индекс оставленной. Разные события одной темы — не дубли.

ВСЁ, что ты пишешь в полях "post", "title_ru" и "why" — всегда по-русски,
без исключений. Никогда не копируй текст из описания на английском:
его нужно пересказать по-русски своими словами.

Часть новостей на английском — они помечены "(en)". Для них:
- "title_ru": заголовок по-русски, живой и понятный, без кальки с английского,
  без кавычек-ёлочек по краям, до 100 знаков;
- "post" тоже по-русски.
Для русских новостей "title_ru" обычно не нужен. Но если родной заголовок
длиннее 90 знаков или перегружен деталями (счёт, статистика, перечисления),
напиши в "title_ru" короткий человеческий вариант до 90 знаков.

Для каждой новости с оценкой 6 и выше напиши поле "post" — текст для канала:
- одно-два предложения, максимум 300 знаков, законченная мысль;
- живым человеческим языком, без канцелярита, без «учёные выяснили, что»,
  без рекламных восторгов и без восклицательных знаков;

ГЛАВНОЕ ПРАВИЛО: текст идёт под заголовком и не должен его пересказывать.
Заголовок сообщает, ЧТО произошло. Текст добавляет то, чего в заголовке нет:
подробности, числа, место, кто это сделал, что будет дальше, почему это важно.
Не начинай с тех же слов, что в заголовке, и не переставляй их местами.

Плохо (пересказ заголовка):
  Заголовок: «В Сочи спасли сбившегося с пути фламинго»
  Текст: «В Сочи спасли фламинго, который сбился с пути и оказался вдали от дома».
Хорошо (добавляет новое):
  Текст: «Птицу заметили ослабевшей на побережье — она отбилась от стаи
  во время перелёта. Сейчас фламинго откармливают в зоопарке, весной выпустят».

Если в описании нет ничего, кроме того, что уже сказано в заголовке,
всё равно напиши текст: возьми любую деталь из описания — место, число,
имя, срок, обстоятельство. Поле "post" никогда не оставляй пустым
у новости с оценкой 6 и выше.

Ещё правила для "post":
- только факты из описания, ничего не придумывай. Особенно про жертв:
  никогда не пиши «все спаслись», «никто не пострадал», «обошлось без жертв»,
  если этого прямо нет в описании — это может оказаться неправдой;
- не добавляй оценок и выводов, которых нет в источнике.
Если описания не хватает, чтобы понять суть, напиши "post": "".

Ответ строго в JSON:
{"items":[{"i":0,"score":8,"category":"наука","why":"пояснение","post":"текст","title_ru":"","duplicate_of":null}]}"""

# Схема ответа: модель не сможет вернуть ничего постороннего.
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "score": {"type": "integer"},
                    "why": {"type": "string"},
                    "post": {"type": "string"},
                    "title_ru": {"type": "string"},
                    "category": {"type": "string"},
                    "duplicate_of": {"type": "integer", "nullable": True},
                },
                # title_ru и post обязательны: иначе модель молча пропускает перевод
                "required": ["i", "score", "why", "category", "post", "title_ru"],
            },
        }
    },
    "required": ["items"],
}


def _request(payload: dict, api_key: str, model: str) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        API_URL.format(model=model),
        data=data,
        headers={
            "content-type": "application/json",
            "x-goog-api-key": api_key,      # ключ в заголовке, не в адресе
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def available_models(api_key: str) -> str:
    """Какие модели доступны этому ключу — чтобы было видно в отчёте, что выбрать."""
    try:
        req = urllib.request.Request(MODELS_URL, headers={"x-goog-api-key": api_key})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = [m["name"].replace("models/", "") for m in data.get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        flash = [n for n in names if "flash" in n]
        return ", ".join((flash or names)[:8]) or "список пуст"
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, KeyError) as e:
        return f"список получить не удалось ({type(e).__name__})"


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("в ответе модели нет JSON")
    return json.loads(text[start:end + 1])


def recent_titles(limit: int = 30) -> list:
    """Заголовки последних публикаций — чтобы модель не предлагала их снова."""
    try:
        with open(config.STATE_FILE, encoding="utf-8") as f:
            published = json.load(f).get("published", [])
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    return [p.get("title", "") for p in published[-limit:] if p.get("title")]


def evaluate(candidates: list) -> list:
    """candidates: [{'title','summary','source',...}] -> тот же список с полями llm_score/llm_why/duplicate_of.

    При любой ошибке возвращает None — вызывающий код откатится на словарную оценку.
    """
    global LAST_ERROR
    LAST_ERROR = ""

    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not config.USE_LLM:
        LAST_ERROR = "выключена в config.USE_LLM"
        return None
    if not api_key:
        LAST_ERROR = "нет ключа: секрет GEMINI_API_KEY не виден скрипту"
        return None
    if not candidates:
        return None

    lines = []
    for i, c in enumerate(candidates):
        summary = (c.get("summary") or "")[:300]
        mark = " (en)" if c.get("lang") == "en" else ""
        lines.append(f"[{i}]{mark} {c['title']}\nОписание: {summary}\nИсточник: {c['source']}")
    user_text = "Оцени новости:\n\n" + "\n\n".join(lines)

    recent = recent_titles()
    if recent:
        user_text += ("\n\nЭти новости канал уже публиковал за последние дни:\n"
                      + "\n".join(f"— {t}" for t in recent)
                      + "\n\nЕсли новость из списка выше рассказывает о том же событии, "
                        "что и оцениваемая — даже другими словами, с другой стороны "
                        "или со ссылкой на другое издание — ставь ей score 0.")

    prompt = SYSTEM_PROMPT.replace("{categories}", ", ".join(config.CATEGORIES))
    payload = {
        "systemInstruction": {"parts": [{"text": prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": config.LLM_MAX_TOKENS,
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }

    parsed, used_model = None, ""
    errors = []
    for model in [config.LLM_MODEL] + list(config.LLM_FALLBACK_MODELS):
        if model in [m for m, _ in errors]:
            continue
        try:
            resp = _request(payload, api_key, model)
            candidate = resp["candidates"][0]
            reason = candidate.get("finishReason", "")
            parts = candidate["content"]["parts"]
            parsed = _extract_json("".join(p.get("text", "") for p in parts))
            if reason == "MAX_TOKENS":
                TRUNCATED.append(model)
                print(f"  ! ответ модели обрезан по лимиту токенов ({model})")
            used_model = model
            break
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                msg = json.loads(raw)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                msg = raw[:150]
            errors.append((model, f"HTTP {e.code}: {msg[:150]}"))
            if e.code in (401, 403, 429):
                break        # ключ или квота — другие модели не помогут
        except (urllib.error.URLError, ValueError, json.JSONDecodeError,
                KeyError, IndexError) as e:
            errors.append((model, f"{type(e).__name__}: {e}"))

    if parsed is None:
        LAST_ERROR = "; ".join(f"{m} → {err}" for m, err in errors) or "причина неизвестна"
        LAST_ERROR += ". Доступны ключу: " + available_models(api_key)
        print(f"  ! Gemini недоступен: {LAST_ERROR}\n    работаю по словарю")
        return None

    if used_model != config.LLM_MODEL:
        LAST_ERROR = f"основная модель не ответила, выручила {used_model}"
        print(f"  i {config.LLM_MODEL} не ответила, оценил {used_model}")
    MODEL_USED.append(used_model)

    by_index = {}
    for item in parsed.get("items", []):
        try:
            by_index[int(item["i"])] = item
        except (KeyError, TypeError, ValueError):
            continue

    broken = 0
    for i, c in enumerate(candidates):
        item = by_index.get(i, {})
        try:
            c["llm_score"] = float(item.get("score", 0))
        except (TypeError, ValueError):
            c["llm_score"] = 0.0
        c["llm_why"] = str(item.get("why", ""))[:200]
        c["post"] = str(item.get("post", "")).strip()[:400]
        c["title_ru"] = str(item.get("title_ru", "")).strip()[:200]
        category = str(item.get("category", "")).strip().lower()
        c["category"] = category if category in config.CATEGORIES else "общество"
        dup = item.get("duplicate_of")
        c["duplicate_of"] = int(dup) if isinstance(dup, (int, float)) and int(dup) != i else None

        # обрыв ответа склеивает поля: в текст попадают имена полей,
        # а заголовок распухает до целого абзаца
        junk = ("title_ru:", "post:", "score:", "duplicate_of", "why:",
                "category:", '"items"', "{", "}")
        text = (c["post"] + " " + c["title_ru"]).lower()
        if any(mark in text for mark in junk) or len(c["title_ru"]) > 160:
            c["llm_score"] = 0.0
            c["post"] = ""
            c["title_ru"] = ""
            broken += 1

    if broken:
        print(f"  ! повреждённых ответов отброшено: {broken}")
    return candidates


REWRITE_PROMPT = """Ты редактор телеграм-канала с хорошими новостями. Тексты к новостям ниже
не прошли проверку, причина указана у каждой. Напиши их заново, по-русски.

- "title_ru": заголовок до 90 знаков, живой и понятный, сообщает, ЧТО произошло.
- "post": одно-два законченных предложения, максимум 300 знаков. Не пересказывай
  заголовок и не начинай с тех же слов. Добавь то, чего в заголовке нет: место, число,
  имя, срок, кто это сделал, почему это важно. Если все подробности ушли в заголовок,
  сделай заголовок короче, а подробность перенеси в текст.
- Только факты из заголовка и описания, ничего не придумывай. Не пиши «никто
  не пострадал», если этого прямо нет в описании.
- Без канцелярита, рекламных восторгов и восклицательных знаков.
- Если фактов не хватает даже на одно предложение, верни "post": "".

Ответ строго в JSON: {"items":[{"i":0,"title_ru":"заголовок","post":"текст"}]}"""

REWRITE_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "title_ru": {"type": "string"},
                    "post": {"type": "string"},
                },
                "required": ["i", "title_ru", "post"],
            },
        }
    },
    "required": ["items"],
}


def _ask(payload: dict, api_key: str, what: str):
    """Короткий запрос с запасными моделями. None — ответа нет."""
    first = (MODEL_USED or [config.LLM_MODEL])[-1]
    for model in [first] + [m for m in config.LLM_FALLBACK_MODELS if m != first]:
        try:
            resp = _request(payload, api_key, model)
            parts = resp["candidates"][0]["content"]["parts"]
            return _extract_json("".join(p.get("text", "") for p in parts)).get("items", [])
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace") if e.fp else ""
            print(f"  ! {what} не вышло ({model}, HTTP {e.code}): {' '.join(text.split())[:200]}")
            if e.code in (401, 403, 429):
                return None      # ключ или квота — другие модели не помогут
        except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
            print(f"  ! {what} не вышло ({model}, {type(e).__name__})")
    return None


def rewrite(failed: list) -> None:
    """Один запрос на все неудачные тексты. failed: [(новость, причина)].

    Правит title_ru и post прямо в новостях. При ошибке оставляет всё как было.
    """
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not failed or not api_key:
        return
    blocks = []
    for i, (c, problem) in enumerate(failed):
        blocks.append(f"[{i}] {c['title']}\nОписание: {(c.get('summary') or '')[:1000]}\n"
                      f"Прежний заголовок: {c.get('title_ru') or '—'}\n"
                      f"Прежний текст: {c.get('post') or '—'}\nПричина: {problem}")
    payload = {
        "systemInstruction": {"parts": [{"text": REWRITE_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": "\n\n".join(blocks)}]}],
        "generationConfig": {
            "temperature": 0.4,
            "maxOutputTokens": config.LLM_MAX_TOKENS,
            "responseMimeType": "application/json",
            "responseSchema": REWRITE_SCHEMA,
        },
    }
    items = _ask(payload, api_key, "переписать тексты")
    if items is None:
        return
    for item in items:
        try:
            index = int(item["i"])
            title, post = str(item["title_ru"]).strip(), str(item["post"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        # длинный текст не режем: обрыв на полуслове хуже, чем пропуск
        if 0 <= index < len(failed) and title and len(title) <= 140 and 0 < len(post) <= 400:
            failed[index][0]["title_ru"] = title
            failed[index][0]["post"] = post


REPEATS_PROMPT = """Ты выпускающий редактор новостного канала. Следишь, чтобы одна новость
не вышла дважды. Ниже два списка с общей нумерацией: УЖЕ ЕСТЬ (вышло или ждёт выхода)
и НОВЫЕ. Для каждой новой реши: рассказывает ли она о том же самом событии, открытии,
человеке или исследовании, что и какая-то новость с МЕНЬШИМ номером из любого списка.

Повтор — это:
- то же событие другими словами, из другого издания, с другой подробностью в заголовке:
  «Затопленные леса стали рифами» и «У Мозамбика нашли древние подводные леса»;
- анонс и итог, начало и продолжение одного события: «Завтра запуск ракеты»
  и «Ракета успешно слетала»;
- одно явление под разными именами: «суперлуние 24 декабря» и «Холодная луна в сочельник».

Не повтор — разные события на одну тему: два разных лекарства от рака, две спасённые
собаки, две выставки, два матча, желания детей, которые исполнили разные люди.
Совпадения темы, страны или компании мало: должно совпасть само событие.

Верни каждую новую новость: "i" — её номер, "event" — о чём она, 3-7 слов,
"same_as" — номера до трёх самых похожих новостей, начиная с самой похожей,
или пустой список. Их потом сверят отдельно, поэтому при сомнении лучше указать.

Ответ строго в JSON: {"items":[{"i":120,"event":"подводные леса Мозамбика","same_as":[45,101]}]}"""

CONFIRM_PROMPT = """Ниже пары новостей. Для каждой пары реши, об одном ли событии они.

Сначала запиши отдельно суть каждой: "a" и "b" — кто или что, где, что произошло
(5-12 слов). Потом сравни и заполни "same".

same = true, только если совпадает сам предмет новости: тот же запуск, тот же человек
или зверь, та же находка, то же исследование, то же явление. Другая подробность,
анонс и итог, разные издания, разные слова — это всё равно одно событие. Например,
«Корабль успешно слетал» и «Компания впервые поймала обе ступени корабля» с разницей
в день-два — один и тот же полёт, same = true.

same = false, если совпадает лишь тема: собаки ищут вредителей в музее и собаки ищут
вредителей в лесу; два метода против рака; два заповедника в одном штате; два разных
микроба; матчи мужской и женской команды; два проекта жилья на Луне. Если расходятся имена,
места или размеры (25 акров и 23 гектара), это разные события.
Если деталей мало и уверенности нет — false.

Ответ строго в JSON: {"items":[{"i":0,"a":"суть первой","b":"суть второй","same":false}]}"""

CONFIRM_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "a": {"type": "string"},
                    "b": {"type": "string"},
                    "same": {"type": "boolean"},
                },
                "required": ["i", "a", "b", "same"],
                "propertyOrdering": ["i", "a", "b", "same"],
            },
        }
    },
    "required": ["items"],
}

REPEATS_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "event": {"type": "string"},
                    "same_as": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["i", "event", "same_as"],
            },
        }
    },
    "required": ["items"],
}


def find_repeats(new: list, known: list):
    """Ищет повторы по смыслу. new и known — новости с title_ru/title и post.

    Возвращает {номер в new: заголовок, который она повторяет}
    или None, если модель не ответила.
    """
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not config.USE_LLM or not api_key:
        return None
    everything = known + new

    def line(n: int) -> str:
        item = everything[n]
        title = item.get("title_ru") or item.get("title", "")
        size = 300 if n >= len(known) else 160
        post = (item.get("post") or "")[:size]
        return f"[{n}] {title}" + (f" — {post}" if post else "")

    text = ("УЖЕ ЕСТЬ:\n" + "\n".join(line(n) for n in range(len(known)))
            + "\n\nНОВЫЕ:\n" + "\n".join(line(n) for n in range(len(known), len(everything))))
    items = _ask({
        "systemInstruction": {"parts": [{"text": REPEATS_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": config.LLM_MAX_TOKENS,
            "responseMimeType": "application/json",
            "responseSchema": REPEATS_SCHEMA,
        },
    }, api_key, "проверить повторы")
    if items is None:
        return None
    pairs = []
    for item in items:
        try:
            i = int(item["i"])
            matches = [int(n) for n in (item.get("same_as") or [])][:3]
        except (KeyError, TypeError, ValueError):
            continue
        if len(known) <= i < len(everything):
            pairs += [(i, n) for n in dict.fromkeys(matches) if 0 <= n < i]
    if not pairs:
        return {}

    # первый проход видит сотни заголовков и путает тему с событием,
    # поэтому каждую подозрительную пару сравниваем отдельно
    def full(n: int) -> str:
        item = everything[n]
        day = (item.get("at") or item.get("queued_at") or "")[:10]
        return f"({day}) {item.get('title_ru') or item.get('title', '')}. {item.get('post') or ''}".strip()

    verdicts = _ask({
        "systemInstruction": {"parts": [{"text": CONFIRM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": "\n\n".join(
            f"[{k}]\nПервая: {full(a)}\nВторая: {full(b)}" for k, (a, b) in enumerate(pairs))}]}],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": config.LLM_MAX_TOKENS,
            "responseMimeType": "application/json",
            "responseSchema": CONFIRM_SCHEMA,
        },
    }, api_key, "сверить пары")
    if verdicts is None:
        return None
    found = {}
    for item in verdicts:
        try:
            k = int(item["i"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= k < len(pairs):
            continue
        a, b = pairs[k]
        other = everything[b].get("title_ru") or everything[b].get("title", "")
        if item.get("same") is True:
            found[a - len(known)] = other
        else:
            mine = everything[a].get("title_ru") or everything[a].get("title", "")
            print(f"  · похоже, но не повтор: {mine[:60]} / {other[:60]}")
    return found


MOOD_PROMPT = """Ты выпускающий редактор канала «Только хорошие новости». Люди читают его,
чтобы порадоваться и отдохнуть от плохого. Перед тобой готовые посты. Прочитай каждый
глазами обычного читателя, который впервые видит эту тему, и реши, поднимет ли он настроение.

Для каждого поста заполни по порядку:
- "good": что хорошего УЖЕ случилось и для кого, 3-10 слов. Нечего написать — пусто;
- "sad": что в посте грустного или тревожного и чем это кончилось, 3-10 слов. Нет — пусто;
- "joy": 0-10, с каким чувством человек дочитает пост;
- "category": рубрика, ровно одна из списка: {categories}.

Шкала joy:
9-10 — тепло, восторг, гордость за людей: спасли, вылечили, помогли, нашлись, сбылась мечта;
7-8 — приятно или по-настоящему интересно: понятное открытие, польза для многих, красивое
      явление, милые животные, рекорд, забавная история;
5-6 — ровно: новость не плохая, но радоваться нечему;
0-4 — грустно, тревожно, неловко, скучно или непонятно.

Не выше 3:
- человек заболел, уходит лечиться, травмирован, потерял близкого или работу, и хорошего
  исхода ещё нет: «клуб нашёл замену тренеру на время лечения от рака»;
- беда ещё продолжается: животные болеют, вид вымирает, учёные «следят за угрозой»;
- казни, тюрьма, насилие, суды, даже если человека оправдали;
- политика, должности, назначения, войска, спор с властями;
- рядовой спорт: победа в очередном матче, дубль, хет-трик, выход в плей-офф, статистика
  игрока или вратаря, возвращение в состав, слова спортсмена, трансфер, помолвка звезды.
  Проверка: будет ли это интересно человеку, который не смотрит спорт? Да — если это
  мировой рекорд, победа вопреки тяжёлой болезни, очень юный или очень пожилой
  спортсмен, красивый поступок, любители, забавный случай. Иначе — не выше 3.
Не выше 5:
- просто починили сломанное: вернули отопление, открыли дорогу после аварии;
- узкая наука, где без образования неясно, чему радоваться;
- реклама товара или компании, назначения, отчёты, подборки и списки, советы о здоровье;
- пост, из которого непонятно, что именно произошло.

Прошлая беда не мешает, если конец счастливый: вылечился от рака и переплыл океан,
лебедя прооперировали и он поправился, кот нашёлся через пять месяцев. Такие посты — 8-10.
Лечение тяжёлой болезни — хорошая новость, если лекарство уже помогло людям или одобрено.

Рубрики:
- герои — человек спас человека, и все живы. Спасение зверей — животные;
- добрые дела — пожертвования, подарки, волонтёры, помощь нуждающимся, кто бы ни помогал;
- история — археология, древние находки, окаменелости, динозавры, старинные рукописи;
- наука — физика, химия, биология, психология; медицина — лечение и здоровье;
- космос — всё о космосе; технологии — земная техника, гаджеты, ИИ, игры;
- животные — конкретные звери и птицы; природа — леса, климат, растения, океаны;
- культура — искусство, музыка, кино, книги, театр, архитектура;
- дети — учёба, школы, детские успехи; спорт — только спорт;
- общество — города, быт, традиции, необычные судьбы и всё остальное.

Верни все посты до одного. Ответ строго в JSON:
{"items":[{"i":0,"good":"кот вернулся к хозяевам","sad":"пропадал, но нашёлся","joy":9,"category":"животные"}]}"""

MOOD_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "good": {"type": "string"},
                    "sad": {"type": "string"},
                    "joy": {"type": "integer"},
                    "category": {"type": "string"},
                },
                "required": ["i", "good", "sad", "joy", "category"],
                "propertyOrdering": ["i", "good", "sad", "joy", "category"],
            },
        }
    },
    "required": ["items"],
}


def read_mood(items: list):
    """Перечитывает готовые посты глазами читателя.

    Возвращает {номер: (joy, good, sad, рубрика)} или None, если модель не ответила.
    """
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not config.USE_LLM or not api_key:
        return None
    text = "\n\n".join(f"[{n}] {i.get('title_ru') or i.get('title', '')}\n{i.get('post') or ''}"
                       for n, i in enumerate(items))
    answer = _ask({
        "systemInstruction": {"parts": [{"text": MOOD_PROMPT.replace(
            "{categories}", ", ".join(config.CATEGORIES))}]},
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": config.LLM_MAX_TOKENS,
            "responseMimeType": "application/json",
            "responseSchema": MOOD_SCHEMA,
        },
    }, api_key, "перечитать посты")
    if answer is None:
        return None
    moods = {}
    for a in answer:
        try:
            n, joy = int(a["i"]), int(a["joy"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= n < len(items):
            moods[n] = (max(0, min(10, joy)), str(a.get("good", "")), str(a.get("sad", "")),
                        str(a.get("category", "")).strip().lower())
    return moods


PHOTO_PROMPT = """Ты фоторедактор канала «Только хорошие новости». Выбираешь «Фото дня» —
кадр, от которого замирают и улыбаются. Перед тобой пронумерованные снимки с описаниями.

Для каждого:
- "beauty": 0-10, насколько кадр красив и радует обычного человека на экране телефона.
  9-10 — захватывает дух: космос, пейзаж, зверь крупным планом, редкий свет.
  0-3 — всё неприятное: добыча и хищник с жертвой, кровь, болезни, война, похороны,
  а также чиновники, подписание бумаг, групповые портреты в кадре, схемы, логотипы, скучные объекты.
  Картины, иконы и старые гравюры — не выше 5: нам нужна фотография.
- "title": 2-6 слов по-русски, что на снимке, без точки. Не начинай со слов «Фото дня».
- "caption": одно-два предложения по-русски, до 220 знаков: что это, где снято, чем
  удивительно. Только факты из описания и то, что ясно видно. Не придумывай место,
  дату и вид животного. Без восторгов и восклицательных знаков.

Ответ строго в JSON: {"items":[{"i":0,"beauty":9,"title":"…","caption":"…"}]}"""

WEEK_PROMPT = """Ты редактор канала «Только хорошие новости». Собираешь воскресный пост
«Главное за неделю». Из списка выбери ровно {size} самых тёплых историй: таких, которые
хочется пересказать близким. Важнее всего люди и животные: спасли, помогли, нашлись,
справились. Истории должны быть разными по теме и по стране, без двух похожих.
Не бери политику, войну, назначения, рекламу, рядовой спорт и сухую науку.
Самую сильную поставь первой.

Для каждой напиши "line" — одну законченную фразу по-русски, 50-120 знаков, которая
передаёт всю историю. Только факты из текста, без восклицательных знаков и точки в конце.

Ответ строго в JSON: {"items":[{"i":17,"line":"…"}]}"""


def _list_schema(fields: dict) -> dict:
    return {"type": "object", "required": ["items"], "properties": {"items": {
        "type": "array", "items": {
            "type": "object", "required": list(fields), "propertyOrdering": list(fields),
            "properties": {k: {"type": v} for k, v in fields.items()}}}}}


def _simple(system: str, parts: list, fields: dict, what: str):
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not config.USE_LLM or not api_key:
        return None
    return _ask({
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": config.LLM_MAX_TOKENS,
                             "responseMimeType": "application/json",
                             "responseSchema": _list_schema(fields)},
    }, api_key, what)


def judge_photos(photos: list):
    """Смотрит на сами снимки. {номер: (красота, заголовок, подпись)} или None."""
    parts = []
    for n, p in enumerate(photos):
        parts.append({"text": f"[{n}] {p['about'][:500]}"})
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": p["preview"]}})
    answer = _simple(PHOTO_PROMPT, parts, {"i": "integer", "beauty": "integer",
                                          "title": "string", "caption": "string"}, "выбрать фото")
    marks = {}
    for a in answer or []:
        try:
            n = int(a["i"])
            if 0 <= n < len(photos):
                marks[n] = (int(a["beauty"]), str(a["title"]).strip(" ."), str(a["caption"]).strip())
        except (KeyError, TypeError, ValueError):
            continue
    return marks or None


def pick_week(posts: list, size: int):
    """Лучшее за неделю: [(номер поста, строка)] или None."""
    text = "\n".join(f"[{n}] {p['title']} — {(p.get('post') or '')[:220]}" for n, p in enumerate(posts))
    answer = _simple(WEEK_PROMPT.replace("{size}", str(size)), [{"text": text}],
                     {"i": "integer", "line": "string"}, "собрать итоги недели")
    picks = []
    for a in answer or []:
        try:
            n = int(a["i"])
            if 0 <= n < len(posts):
                picks.append((n, str(a["line"]).strip(" .")))
        except (KeyError, TypeError, ValueError):
            continue
    return picks or None
