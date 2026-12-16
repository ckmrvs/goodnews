# -*- coding: utf-8 -*-
"""Офлайн-проверка всей цепочки: отбор, очередь, чередование категорий.
Без сети и без Telegram. Запуск: python test_offline.py
"""
import json
import os
from datetime import datetime, timezone

import config
import llm
import main as app
import queue_store


def fake_model(candidates):
    """Макет модели: оценка по категории источника, категория — оттуда же."""
    scores = {"наука": 9, "общество": 8, "природа": 8, "спорт": 7, "технологии": 9, "культура": 7}
    seen_topics = {}
    for i, c in enumerate(candidates):
        c["llm_score"] = float(scores.get(c.get("category"), 6))
        c["final_score"] = c["llm_score"]
        c["llm_why"] = c["why"] = "хорошая новость"
        c["post"] = "Короткий человеческий пересказ сути новости."
        c["title_ru"] = "Перевод заголовка" if c.get("lang") == "en" else ""
        # имитируем ловлю дубля про панду
        key = "панд" if "панд" in c["title"].lower() else str(i)
        c["duplicate_of"] = seen_topics.get(key)
        seen_topics.setdefault(key, i)
    return candidates


llm.evaluate = fake_model

NOW = datetime.now(timezone.utc).isoformat()
config.QUEUE_FILE = "/tmp/test_queue.json"

FIXTURE = [
    ("ТАСС Наука", "наука", "Разработана генная терапия от детской кардиомиопатии", "Терапия помогла детям с тяжёлым заболеванием сердца."),
    ("Такие дела", "общество", "Волонтеры собрали 2 млн рублей и помогли приюту для животных", "Деньги пойдут на лечение."),
    ("Mongabay", "природа", "Hong Kong turns shrimp ponds into smart wetlands to curb flooding", "Wetlands restored to protect the city."),
    ("Спортс.ру", "спорт", "Школьники из Перми выиграли международную олимпиаду по физике", "Команда привезла четыре золотые медали."),
    ("Hi-Tech Mail", "технологии", "Создан протез руки, который передает ощущение прикосновения", "Испытания прошли успешно."),
    ("Smithsonian", "культура", "Lost painting found behind a wall in an old theatre", "Restored and put on display."),
    ("Лента.ру", "общество", "В Харькове убили майора ВСУ", "Подробности выясняются."),
    ("ТАСС", "общество", "ЦБ может сохранить ключевую ставку", "Прогноз аналитиков."),
    ("Naked Science", "наука", "Китайские ученые впервые зафиксировали выживание панды-альбиноса", "Детеныш дожил до двух лет."),
    ("ТАСС", "общество", "В Китае впервые выжил детеныш панды-альбиноса", "Программа сохранения вида."),
]

items = [{"id": f"t{i}", "title": t, "summary": s, "link": f"https://example.com/{i}",
          "source": src, "lang": "ru", "category": cat, "published": NOW}
         for i, (src, cat, t, s) in enumerate(FIXTURE)]

state = {"seen_ids": [], "fingerprints": [], "published": [], "published_roots": [], "last_category": ""}
fresh = app.select(items, state)
print(f"\nОтобрано свежих: {len(fresh)}")

if os.path.exists(config.QUEUE_FILE):
    os.remove(config.QUEUE_FILE)
queue = []
added = queue_store.add(queue, fresh)
print(f"В очередь добавлено: {added}")
print("По категориям:", queue_store.by_category(queue))

print("\n=== Шесть запусков подряд: как чередуются категории ===\n")
last = ""
for run in range(1, 7):
    item, queue, how = queue_store.take(queue, last)
    if not item:
        print(f"{run}. очередь пуста")
        break
    last = item["category"]
    print(f"{run}. [{item['category']}] {item['title'][:55]}")
    print(f"   {how}, в запасе осталось {len(queue)}")
