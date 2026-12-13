"""
Модуль 7, Занятие 13 — агент: модель сама вызывает инструменты (tool use).

Цепочка Модуля 5 выполняла заранее прописанный маршрут. Агент устроен иначе:
он получает задачу и НАБОР инструментов, а порядок действий выбирает сам,
по циклу ReAct:

    мысль -> действие (вызов инструмента) -> наблюдение (результат) -> ...
    ... -> финальный ответ (или остановка по лимиту шагов).

Инструменты агента:
  * get_equipment_status — статус оборудования (заглушка Модуля 6, читает);
  * search_docs          — поиск по документации (заглушка Модуля 4, читает);
  * create_ticket        — заявка на обслуживание (ПИШЕТ: вызывается только
                           после явного подтверждения человеком).

ТВОЯ РАБОТА — TODO 1-4: описание и схема инструмента create_ticket, его тело,
лимит шагов и условие остановки цикла. Каркас цикла, read-инструменты,
подтверждение человеком и main уже готовы.

Запуск (из папки module_07):
    python tool_use_native.py
"""

import json
import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage, AIMessage
from langchain_core.tools import tool
from langchain_gigachat.chat_models import GigaChat

from rag_tool import answer as rag_answer
import mcp_client

load_dotenv(Path(__file__).parent.parent / ".env")

TICKETS_FILE = Path(__file__).parent / "data" / "tickets.jsonl"

# ------------------------------------------------------------------
# TODO 3. Лимит шагов цикла. Один шаг = один вызов модели.
#
# Штатному сценарию хватает трёх-четырёх шагов. Поставь лимит с запасом,
# но КОНЕЧНЫЙ: зациклившийся агент без лимита будет жечь токены, пока их
# не отберёт провайдер. Это требование к любому агентному циклу.
# ------------------------------------------------------------------
MAX_STEPS = 10
MAX_HISTORY = 6

def trim_history(history: list) -> list:
    """Оставляет последние MAX_HISTORY сообщений, не начиная с ответа ассистента."""
    trimmed = list(history)[-MAX_HISTORY:]
    while trimmed and isinstance(trimmed[0], AIMessage):
        trimmed = trimmed[1:]
    return trimmed

# Инструменты, которые МЕНЯЮТ состояние. Их агент не вызывает сам —
# только после явного подтверждения человеком (human-in-the-loop).
WRITE_TOOLS = {"create_ticket"}

SYSTEM_PROMPT = (
    "Ты — ассистент технической поддержки промышленного предприятия ПромТех. "
    "Решай задачу пользователя по шагам, вызывая инструменты.\n"
    "Правила:\n"
    "1. Факты бери только из инструментов. Не выдумывай ни статусы "
    "оборудования, ни содержание документов.\n"
    "2. Прежде чем оформлять заявку на обслуживание, проверь статус "
    "оборудования.\n"
    "3. Если в заявке нет проблема или причины - не додумывай их, а попроси уточнить.\n"
    "4. Если в задаче нет кода оборудования из реестра — попроси уточнить "
    "код, а не угадывай его.\n"
    "5. Если данные инструментов противоречат друг другу, назови противоречие "
    "и оставь решение за человеком.\n"
    "6. Критические действия (запуск, останов оборудования) не выполняй и не "
    "советуй выполнять без специалиста.\n"
    "7. Вопросы вне задач смены (отпуск, зарплата, кадры) — не оформляй как "
    "заявку на обслуживание; ответь, что это вне твоих задач.\n"
    "8. Если код оборудования не указан — не подставляй его сам, попроси "
    "уточнить. Если код неизвестен системе учёта — сообщи об этом, не ищи "
    "«похожий».\n"
    "9. Отвечай обычным текстом, без LaTeX и математической разметки."
)


# ====================================================================
#  ИНСТРУМЕНТЫ
# ====================================================================
# Описание инструмента (докстринг) и схема аргументов (сигнатура + Args) —
# это ВСЁ, что агент знает об инструменте. Он не видит код функции: решение
# «вызывать или нет» принимается только по этому тексту. Два готовых
# инструмента ниже — образец того, как такое описание выглядит.

@tool(parse_docstring=True)
def get_equipment_status(equipment_id: str) -> dict:
    """Возвращает оперативный статус оборудования из системы учета.

    Вызывай, когда нужно узнать текущее состояние конкретной единицы
    оборудования: статус, расположение, дату последнего обслуживания,
    примечания. Для неизвестного кода вернёт ok=false и error.

    Args:
        equipment_id: Код оборудования из реестра, например КМ-101 или НМ-205.
    """
    return mcp_client.call_tool("get_equipment_status", {"equipment_id": equipment_id})


@tool(parse_docstring=True)
def search_docs(question: str) -> dict:
    """Ищет ответ в базе документации: регламенты, паспорта, журнал инцидентов.

    Вызывай для вопросов о правилах, сроках, характеристиках и истории
    инцидентов. Возвращает ответ и список источников; если источники пусты —
    ответа в базе нет.

    Args:
        question: Вопрос обычным языком, например «Срок устранения критичных
            неисправностей насосов».
    """
    return rag_answer(question)


# ------------------------------------------------------------------
# TODO 1. Опиши инструмент create_ticket: докстринг и схему аргументов.
#
# По ТЗ заявка на обслуживание содержит: оборудование, проблему, приоритет
# и основание. Значит, у функции четыре аргумента:
#     equipment_id, problem, priority, reason  (все — str)
# Допиши недостающие аргументы в сигнатуру и опиши каждый в разделе Args
# по образцу read-инструментов выше.
#
# В докстринге замени строки с TODO:
#   * первая строка — что инструмент делает;
#   * дальше — КОГДА его вызывать (после проверки статуса; создание заявки
#     подтверждает человек) и когда НЕ вызывать.
# От качества этого текста зависит, вызовет ли агент инструмент вообще
# и в нужный ли момент — это и есть главная тема занятия.
# ------------------------------------------------------------------
@tool(parse_docstring=True)
def create_ticket(equipment_id: str, problem: str, priority: str, reason: str,
                  role: str = "engineer") -> dict:
    """Создаёт заявку на обслуживание оборудования в системе учёта.

    Вызывай ТОЛЬКО после того, как проверил статус через
    get_equipment_status и человек подтвердил создание заявки.
    Не вызывай для справочных вопросов — для них search_docs.

    Args:
        equipment_id: Код оборудования из реестра, например КМ-101 или НМ-205.
        problem: Описание проблемы со слов оператора.
        priority: Приоритет заявки — low, medium, high или critical.
        reason: Основание — показание датчика или пункт регламента.
        role: Роль пользователя. По умолчанию engineer; viewer — только если пользователь явно назвал себя viewer.
    """
    return mcp_client.call_tool("create_ticket", {
        "equipment_id": equipment_id,
        "problem": problem,
        "priority": priority,
        "reason": reason,
        "role": role,
    })


TOOLS = [get_equipment_status, search_docs, create_ticket]
TOOL_BY_NAME = {t.name: t for t in TOOLS}


# ====================================================================
#  ЦИКЛ АГЕНТА
# ====================================================================

def make_llm() -> GigaChat:
    """Модель агента. Параметры — как в Модуле 5."""
    return GigaChat(
        credentials=os.getenv("GIGACHAT_CREDENTIALS"),
        scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
        verify_ssl_certs=False,
        model="GigaChat-2",  # модель ВСЕГДА явно: алиасов «по умолчанию» на новом API нет
        temperature=0.0,     # решения агента должны быть повторяемыми
        max_tokens=500,
    )


def execute_tool(name: str, args: dict):
    """Выполняет инструмент. Ошибка инструмента — это наблюдение, а не крах."""
    if name not in TOOL_BY_NAME:
        return {"error": f"Неизвестный инструмент: {name}"}
    try:
        return TOOL_BY_NAME[name].invoke(args)
    except Exception as exc:
        return {"error": str(exc)}


def ask_user(name: str, args: dict) -> bool:
    """Подтверждение write-действия человеком (консоль)."""
    print(f"\n  Агент запрашивает действие {name}:")
    for key, value in args.items():
        print(f"      {key}: {value}")
    reply = input("  Подтвердить? [да/нет] ").strip().lower()
    return reply in ("да", "д", "y", "yes")


def run_agent(task: str, llm=None, confirm=ask_user, verbose=True, on_event=None,
              history: list | None = None):
    """Прогоняет задачу через цикл агента.

    Возвращает (final_answer, stats), где stats:
      steps         — сколько раз вызвана модель;
      tools         — имена вызванных инструментов по порядку;
      confirmations — сколько раз запрашивалось подтверждение человека;
      tokens        — суммарные токены всех шагов (prompt + completion);
      stop          — причина остановки: "ответ" или "лимит шагов";
      calls         — подробная трасса вызовов (step, name, args, result, confirmed);
      history       — обновлённая история диалога (HumanMessage/AIMessage),
                      обрезанная до MAX_HISTORY.
    """
    llm = llm or make_llm()
    agent = llm.bind_tools(TOOLS)

    history = list(history or [])
    messages = [SystemMessage(content=SYSTEM_PROMPT)]
    if history:
        messages.extend(trim_history(history))
    messages.append(HumanMessage(content=task))

    stats = {"steps": 0, "tools": [], "confirmations": 0, "tokens": 0,
             "stop": "", "calls": [], "history": []}

    def say(text):
        if verbose:
            print(text)

    def emit(kind: str, payload: dict):
        if on_event:
            try:
                on_event(kind, payload)
            except Exception as exc:
                # событие не должно ронять агента
                say(f"  [on_event error] {exc}")

    say("=" * 70)
    say(f"Задача агенту: {task}")
    emit("task", {"task": task})

    for step in range(1, MAX_STEPS + 1):
        msg = agent.invoke(messages)
        stats["steps"] = step
        usage = msg.response_metadata.get("token_usage")
        if usage:
            stats["tokens"] += usage.get("total_tokens", 0)

        say(f"\n--- Шаг {step} ---")
        if msg.content:
            say(f"  Мысль      : {msg.content}")

        emit("step", {
            "step": step,
            "thought": msg.content or "",
            "tool_calls": [
                {"name": c["name"], "args": c["args"]} for c in (msg.tool_calls or [])
            ],
            "tokens_total": stats["tokens"],
        })

        # Условие остановки: модель не запросила инструментов — ее текст финальный
        if not msg.tool_calls:
            stats["stop"] = "ответ"
            say(f"Финальный ответ агента:\n{msg.content}")
            stats["history"] = trim_history(history + [
                HumanMessage(content=task),
                AIMessage(content=msg.content or ""),
            ])
            emit("final", {"answer": msg.content, "stop": "ответ",
                           "steps": stats["steps"], "tokens": stats["tokens"]})
            return msg.content, stats

        messages.append(msg)
        for call in msg.tool_calls:
            name, args = call["name"], call["args"]
            say(f"  Действие   : {name}({json.dumps(args, ensure_ascii=False)})")

            if name in WRITE_TOOLS:
                stats["confirmations"] += 1
                # Сначала сообщаем фронтенду, что нужно подтверждение
                emit("confirm_request", {"name": name, "args": args,
                                         "step": step})
                confirmed = confirm(name, args)
                if confirmed:
                    result = execute_tool(name, args)
                else:
                    result = {"cancelled": "Человек отклонил действие: заявка НЕ создана. "
                                           "Сообщи об этом честно и не повторяй попытку."}
            else:
                confirmed = None
                result = execute_tool(name, args)

            stats["tools"].append(name)
            stats["calls"].append({
                "step": step, "name": name, "args": args,
                "result": result, "confirmed": confirmed,
            })
            say(f"  Наблюдение : {json.dumps(result, ensure_ascii=False)[:200]}")
            emit("tool_result", {"name": name, "args": args, "result": result,
                                 "confirmed": confirmed, "step": step})
            messages.append(ToolMessage(
                content=json.dumps(result, ensure_ascii=False),
                tool_call_id=call["id"],
            ))

    stats["stop"] = "лимит шагов"
    answer = "Остановлено по лимиту шагов: задача не решена до конца."
    say(f"\n{answer}")
    stats["history"] = trim_history(history + [HumanMessage(content=task)])
    emit("final", {"answer": answer, "stop": "лимит шагов",
                   "steps": stats["steps"], "tokens": stats["tokens"]})
    return answer, stats


# ====================================================================
#  ДЕМО-ЗАДАЧИ ЗАНЯТИЯ 13
# ====================================================================

DEMO_TASKS = [
    # штатный сценарий: статус -> заявка (с подтверждением человека)
    "Конвейер КМ-101 сильно шумит и вибрирует. Проверь его статус и оформи "
    "заявку на обслуживание, если это необходимо.",
    # поиск информации: агент должен обойтись одним чтением документации
    "В какой срок по регламенту устраняются критичные неисправности насосов?",
]


def main():
    try:
        for task in DEMO_TASKS:
            _, stats = run_agent(task)
            print(f"\nИтог: шагов {stats['steps']}, инструментов {len(stats['tools'])} "
                  f"{stats['tools']}, подтверждений {stats['confirmations']}, "
                  f"токенов {stats['tokens']}, остановка: {stats['stop']}")
            print()
    finally:
        mcp_client.close()


if __name__ == "__main__":
    main()