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
- Спорт засчитывается, только если новость интересна и тем, кто спортом не увлекается:
  рекорд, возвращение после тяжёлой травмы, история преодоления, победа любителей
  или детской команды, благотворительный матч, красивый поступок спортсмена.
  Рядовые матчи, счёт тура, трансферы, цитаты тренеров и игроков, турнирные таблицы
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
- космос — телескопы, планеты, звёзды, полёты, спутники. Не наука;
- животные — конкретные звери и птицы: спасения, редкие виды, истории с питомцами;
- природа — экология, климат, леса, океаны, заповедники, растения. Без животных
  в главной роли;
- наука — всё остальное исследовательское: физика, химия, археология, история,
  палеонтология, психология;
- технологии — техника, изобретения, ИИ, транспорт, гаджеты, инженерия;
- дети — школьники, студенты, учителя, образование, детские проекты и олимпиады;
- общество — люди и города: помощь, благотворительность, поступки, быт.
  Сюда же всё, что не подошло другим;
- культура — искусство, музеи, кино, музыка, книги, архитектура, находки в искусстве;
- спорт — по строгому правилу выше.

Если новость подходит двум категориям, выбирай ту, что ближе к сути:
«вырастили зуб в лаборатории» — медицина, «нашли древний зуб» — наука,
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
    items = None
    first = (MODEL_USED or [config.LLM_MODEL])[-1]
    models = [first] + [m for m in config.LLM_FALLBACK_MODELS if m != first]
    for model in models:
        try:
            resp = _request(payload, api_key, model)
            parts = resp["candidates"][0]["content"]["parts"]
            items = _extract_json("".join(p.get("text", "") for p in parts)).get("items", [])
            break
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace") if e.fp else ""
            print(f"  ! переписать тексты не вышло ({model}, HTTP {e.code}): "
                  f"{' '.join(text.split())[:200]}")
            if e.code in (401, 403, 429):
                return       # ключ или квота — другие модели не помогут
        except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
            print(f"  ! переписать тексты не вышло ({model}, {type(e).__name__})")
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
