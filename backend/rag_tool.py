import sys
from pathlib import Path
from dotenv import load_dotenv
from gigachat import GigaChat
from sentence_transformers import SentenceTransformer
import os

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR / "corpusCode"))

from qdrant_connect import make_client
from vector_store import MODEL_NAME, load_manifest, search

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "qdrant_chunks"
load_dotenv(BASE_DIR / ".env")

TOP_K = 3
MIN_SCORE = 0.5
REFUSAL_TEXT = "В базе нет данных по этому вопросу."

_client = _model = _alias = None

def _ready():
    global _client, _model, _alias
    if _client is None:
        _client = make_client(False, DB_PATH)      # False = Docker
        _model = SentenceTransformer(MODEL_NAME)
        _alias = load_manifest()["alias"]
    return _client, _model, _alias

def format_context(hits) -> str:
    blocks = []
    for i, h in enumerate(hits, start=1):
        p = h.payload
        if p.get("page") is not None:
            loc = f"стр. {p['page']}"
        else:
            loc = p.get("section") or "—"
        blocks.append(f"[{i}] Источник: {p['doc_id']}, {loc}\n{p['text']}")
    return "\n\n".join(blocks)

def build_prompt(question: str, context: str) -> list:
    system = (
        "Отвечай исключительно на основе текста в разделе КОНТЕКСТ, не используй собственные знания о промышленном оборудовании.\n"
        "Для каждого факта в ответе указывай источник в квадратных скобках в формате [doc_id, место], например [REGL-GEN-01, раздел 5.1].\n"
        "В случае отсутствия в предоставленном контексте ответа - отвечай в точной формулировке: "
        "«В базе нет данных по этому вопросу.» без каких-либо дополнений, не добавляй ничего от себя."
    )
    user = f"КОНТЕКСТ:\n{context}\n\nВОПРОС:\n{question}"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def confidence_gate(hits) -> bool:
    if not hits:
        return False
    return hits[0].score >= MIN_SCORE
def ask_model(messages: list, max_tokens: int = 700) -> str:
    """Один вызов GigaChat с готовыми сообщениями. Менять не нужно."""
    creds = (os.getenv("GIGACHAT_CREDENTIALS") or "").strip().strip("\"'")
    with GigaChat(
        credentials=creds,
        scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
        verify_ssl_certs=False,
    ) as client:
        response = client.chat({
            "messages": messages,
            "model": "GigaChat",
            "temperature": 0.2,
            "max_tokens": max_tokens,
        })
    return response.choices[0].message.content.strip()

def answer(question: str) -> dict:
    client, model, alias = _ready()
    hits = search(client, model, question, alias, limit=TOP_K)
    if not confidence_gate(hits):
        return {"answer": REFUSAL_TEXT, "sources": []}
    context = format_context(hits)
    raw = ask_model(build_prompt(question, context))
    return {"answer": raw, "sources": [h.payload["doc_id"] for h in hits]}

if __name__ == "__main__":
    SMOKE_QUESTIONS = [
        # должны найтись в корпусе
        "В какой срок устраняются критичные неисправности насосного оборудования?",
        "Что случилось с насосом НМ-205 по журналу инцидентов?",
        "Какая производительность у конвейера КМ-101?",
        # должны дать отказ
        "Как оформить отпуск и кому подать заявление?",
        "Какая зарплата у мастера смены?",
        "Какая погода в Москве?",
    ]

    try:
        client, model, alias = _ready()
    except Exception as exc:
        print(f"\nНе удалось поднять RAG-контур: {exc}")
        print("Проверьте: собран ли индекс, запущен ли Qdrant (или --embedded),")
        print("и что backend/data/index_manifest.json на месте.")
        raise SystemExit(1)

    print(f"\nQdrant: alias «{alias}», модель {MODEL_NAME}")
    print(f"TOP_K={TOP_K}, MIN_SCORE={MIN_SCORE}\n")

    ok_in, ok_out = 0, 0
    for q in SMOKE_QUESTIONS:
        result = answer(q)
        sources = result["sources"]
        refused = result["answer"].strip() == REFUSAL_TEXT

        print("-" * 88)
        print(f"Вопрос : {q}")
        print(f"Ответ  : {result['answer'][:300]}")
        print(f"Источники: {', '.join(sources) if sources else '— нет'}")

        expected_in = q in SMOKE_QUESTIONS[:3]
        if expected_in and sources and not refused:
            ok_in += 1
            print("  -> OK: ответ по корпусу со ссылкой")
        elif not expected_in and refused and not sources:
            ok_out += 1
            print("  -> OK: корректный отказ вне базы")
        else:
            print("  -> ПРОВЕРИТЬ: ожидание не совпало с результатом")
            if expected_in and refused:
                print("     возможно, MIN_SCORE слишком высок или индекс не по тому корпусу")
            if not expected_in and not refused:
                print("     возможно, MIN_SCORE слишком низок или промпт пропускает знания модели")
        print()

    print("=" * 88)
    print(f"Итог: по корпусу {ok_in}/3, отказов вне базы {ok_out}/3")
    print("=" * 88)
    if ok_in < 3 or ok_out < 3:
        print("\nПодсказки:")
        print("  * по корпусу не отвечает — проверьте ingestion.py и corpus_fingerprint")
        print("    (vector_store.load_manifest сверяет отпечаток корпуса с индексом);")
        print("  * вне базы отвечает — поднимите MIN_SCORE или усильте system-промпт")
        print("    в build_prompt (запрет на знания модели).")
        raise SystemExit(1)
    print("\nRAG-контур готов: агент может использовать answer(question).")