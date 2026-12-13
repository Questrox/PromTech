"""
Модуль 3, Занятие 6, практика 2 — поиск по индексу и оценка качества.

ТВОЯ РАБОТА: TODO 1 (свои запросы), TODO 2 (фильтр по типу документа),
TODO 3 (порог уверенности). И TODO 2 в ingestion.py — подбор CHUNK_SIZE
и OVERLAP по цифрам, которые напечатает этот скрипт.

Индекс построен в практике 1 (ingestion.py). Здесь мы по нему ищем и меряем,
насколько хорошо он ищет.

Мерить обязательно. «Вроде находит» — не результат: на одном запросе повезло,
на другом нет, а решение о том, класть ли ассистента в производственный контур,
принимают по цифрам. Поэтому в конце этого скрипта считаются две метрики
на одном и том же наборе контрольных вопросов:

  нужный документ в тройке — попал ли в выдачу тот документ, где ответ есть;
  нужный факт в тексте    — оказалась ли в найденных кусках сама цифра.

Вторая метрика существует потому, что первая обманывает. Документ может попасть
в тройку «по общему смыслу», а нужного абзаца в найденных кусках не будет —
и генератор в Модуле 4 честно ответит неправильно, имея на руках правильный
источник. Расхождение между двумя колонками показывает, чья это будет ошибка:
поиска или генерации.

Qdrant работает в Docker (веб-интерфейс http://localhost:6333/dashboard).
Резервный режим без Docker: python vector_store.py --embedded

Запуск (из папки module_03):
    python ingestion.py        # сначала собрать индекс
    python vector_store.py     # потом искать и мерить
"""

import argparse
import json
import sys
from pathlib import Path

from qdrant_client.models import FieldCondition, Filter, MatchValue
from sentence_transformers import SentenceTransformer

from corpus_loader import corpus_fingerprint, document_text, load_documents
from qdrant_connect import DASHBOARD_URL, make_client

BASE_DIR = Path(__file__).parent.parent
DB_PATH = BASE_DIR / "qdrant_chunks"
MANIFEST_PATH = BASE_DIR / "data" / "index_manifest.json"
MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"


TOP_K = 3


# ====================================================================
#  НАСТРОЙКИ СТУДЕНТА
# ====================================================================

# TODO 1: запросы, которые прогоняем по базе.
# Первые четыре не трогай — именно с ними твой вывод совпадёт с примерами
# в задании. На место ___ впиши два своих запроса: один настоящий рабочий
# вопрос и один каверзный, где легко промахнуться.
QUERIES = [
    "насос начал течь",
]

# TODO 3: порог уверенности. Если лучший score ниже этого числа — считаем,
# что в базе ответа нет, и честно об этом говорим.
# Сейчас 0.0 — порога нет вовсе, в выводе видно всё подряд, включая мусор.
# Подбери его по последнему блоку вывода: там напечатаны худший score
# вопроса из базы и лучший score вопроса, которого в базе нет.
MIN_SCORE = 0.5


# ====================================================================
#  ПОИСК
# ====================================================================

def load_manifest() -> dict:
    """Читает манифест индекса: чем и с какими параметрами он собран.

    Манифест — это ответ на вопрос «а что сейчас в базе». Без него легко
    полдня мерить старый индекс, собранный другими параметрами.
    """
    if not MANIFEST_PATH.exists():
        print("Индекса нет. Сначала собери его: python ingestion.py")
        sys.exit(1)
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def search(client, model, query: str, alias: str,
           doc_type: str = None, limit: int = TOP_K):
    """Ищет в базе куски, близкие к запросу.

    TODO 2: сейчас функция игнорирует doc_type и всегда ищет по всей базе.
    Инженеру нужен ответ из регламента, а не похожий по словам кусок
    из журнала инцидентов — поэтому поиск должен уметь ограничиваться типом.

    Что сделать (Filter, FieldCondition и MatchValue уже импортированы):
      1. Если doc_type — None, фильтра нет: query_filter остаётся None.
      2. Иначе собрать фильтр:
         Filter(must=[FieldCondition(key="type",
                                     match=MatchValue(value=doc_type))])
      3. Передать его в query_points параметром query_filter.

    Поле «type» проиндексировано в ingestion.py — фильтрация по нему
    не заставляет Qdrant перебирать всю коллекцию.
    """
    vector = model.encode(query).tolist()

    query_filter = None
    if doc_type is not None:
        query_filter = Filter(must=[
            FieldCondition(key="type", match=MatchValue(value=doc_type)),
        ])

    return client.query_points(
        collection_name=alias,
        query=vector,
        query_filter=query_filter,
        limit=limit,
    ).points


def where(payload: dict) -> str:
    """Ссылка на источник: страница спарсенного PDF или раздел документа."""
    if payload.get("page") is not None:
        return f"стр. {payload['page']}"
    return payload.get("section") or "—"


def show(hits, query: str):
    print(f"\n  Запрос: «{query}»")
    if not hits:
        print("    ничего не найдено")
        return
    for h in hits:
        p = h.payload
        print(f"    {h.score:5.3f}  [{p['type']:<21}] {p['doc_id']:<15} "
              f"{where(p)}")
    if hits[0].score < MIN_SCORE:
        print(f"    -> лучший score {hits[0].score:.3f} ниже порога {MIN_SCORE}: "
              f"считаем, что ответа в базе НЕТ")


def main():
    args = argparse.ArgumentParser(description="Поиск по индексу и оценка качества")
    args.add_argument("--embedded", action="store_true",
                      help="резервный режим без Docker (база в локальной папке)")
    args = args.parse_args()

    if any("___" in q for q in QUERIES):
        print("Сначала впиши свои запросы (TODO 1) — в QUERIES остались ___.")
        sys.exit(1)

    manifest = load_manifest()
    client = make_client(args.embedded, DB_PATH)
    print("Загружаю модель...")
    model = SentenceTransformer(MODEL_NAME)

    if manifest["model"] != MODEL_NAME:
        print(f"\nВНИМАНИЕ: индекс собран моделью {manifest['model']}, "
              f"а ищем моделью {MODEL_NAME}.")
        print("Векторы разных моделей несравнимы — пересобери индекс.\n")

    fingerprint = corpus_fingerprint()
    if manifest.get("corpus_fingerprint") != fingerprint:
        print()
        print("Индекс собран по ДРУГОМУ корпусу.")
        print(f"  в манифесте: {manifest.get('corpus_fingerprint')}")
        print(f"  в data/corpus сейчас: {fingerprint}")
        print("Искать по нему бессмысленно: ответы придут из документов,")
        print("которых в корпусе уже нет. Пересобери индекс: python ingestion.py")
        sys.exit(1)

    alias = manifest["alias"]
    print(f"Индекс: коллекция «{manifest['collection']}» (алиас «{alias}»), "
          f"собран {manifest['built_at']}")
    print(f"        CHUNK_SIZE={manifest['chunk_size']}, OVERLAP={manifest['overlap']}, "
          f"чанков {manifest['chunks']}")

    try:
        print("\n" + "=" * 92)
        print("ПОИСК ПО ВСЕЙ БАЗЕ")
        print("=" * 92)
        for q in QUERIES:
            show(search(client, model, q, alias), q)

        print("\n" + "=" * 92)
        print("ПОИСК С ФИЛЬТРОМ: только регламенты")
        print("=" * 92)
        for q in QUERIES:
            show(search(client, model, q, alias, doc_type="регламент"), q)

        if not args.embedded:
            print(f"\nПосмотреть эти же точки глазами: {DASHBOARD_URL}")
    finally:
        client.close()


if __name__ == "__main__":
    main()
