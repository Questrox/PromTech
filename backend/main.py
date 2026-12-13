"""
ПромТех — помощник мастера смены. Единая точка входа.

Запуск:
    python main.py "По насосу НМ-205 разберись: что было, статус, срок по
                    регламенту, и если нужно — заведи заявку. Положи сменный лист."
    python main.py                # спросит задачу в консоли
    python main.py --auto         # автоподтверждение записи (для приёмки)

Пакет результата сохраняется в outbox/<timestamp>/:
    request.json       — созданная заявка (если была)
    request_refused.md — явный отказ, если заявка не создавалась
    shift_report.md    — сменный лист: что проверили, откуда факты, что сделали
    trace.json         — шаги, вызовы tools, подтверждение, токены
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

import mcp_client
from tool_use_native import run_agent


def ask_user_console(name: str, args: dict) -> bool:
    """Интерактивное подтверждение записи (для ручного запуска)."""
    print(f"\n  Агент запрашивает действие {name}:")
    for k, v in args.items():
        print(f"      {k}: {v}")
    reply = input("  Подтвердить? [да/нет] ").strip().lower()
    return reply in ("да", "д", "y", "yes")


def auto_confirm(name: str, args: dict) -> bool:
    """Автоподтверждение для приёмки: факт запроса всё равно попадёт в трассу."""
    print(f"  [подтверждение] {name}: авто-«да»")
    return True


def _find_ticket(calls: list) -> dict | None:
    """Ищет успешно созданную заявку среди вызовов tools."""
    for call in calls:
        if call["name"] == "create_ticket":
            result = call.get("result") or {}
            if result.get("ok") and result.get("ticket"):
                return result["ticket"]
    return None


def _was_refused(calls: list) -> tuple[bool, str]:
    """Возвращает (был_ли_отказ, причина) для create_ticket."""
    for call in calls:
        if call["name"] != "create_ticket":
            continue
        result = call.get("result") or {}
        if result.get("cancelled"):
            return True, "человек отклонил создание заявки"
        if result.get("ok") is False:
            return True, result.get("error", "сервер отказал в создании заявки")
    return False, ""


def save_package(task: str, answer: str, stats: dict) -> Path:
    """Сохраняет пакет результата в outbox/<timestamp>/."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = BASE_DIR / "outbox" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)

    ticket = _find_ticket(stats["calls"])
    refused, refuse_reason = _was_refused(stats["calls"])

    # 1. Заявка или явный отказ
    if ticket:
        (out_dir / "request.json").write_text(
            json.dumps(ticket, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    else:
        reason = refuse_reason or "заявка не требовалась по результатам проверки"
        (out_dir / "request_refused.md").write_text(
            f"# Заявка не создана\n\n**Причина:** {reason}\n\n"
            f"**Ответ агента:**\n\n{answer}\n",
            encoding="utf-8",
        )

    # 2. Сменный лист
    facts = []
    for c in stats["calls"]:
        if c["name"] == "search_docs":
            sources = (c.get("result") or {}).get("sources") or []
            facts.append(f"- RAG-поиск: {c['args'].get('question', '')} "
                         f"→ источники: {', '.join(sources) or '—'}")
        elif c["name"] == "get_equipment_status":
            r = c.get("result") or {}
            facts.append(f"- Статус {c['args'].get('equipment_id')}: "
                         f"{r.get('status', r.get('error', '—'))}"
                         + (f"; примечание: {r.get('conflict_note')}"
                            if r.get("conflict_note") else ""))
        elif c["name"] == "create_ticket":
            r = c.get("result") or {}
            state = "создана" if r.get("ok") else "не создана"
            facts.append(f"- Заявка: {state}"
                         + (f" ({r['ticket']['ticket_id']})" if r.get("ok") else ""))

    shift = (
        f"# Сменный лист\n\n"
        f"**Задача:** {task}\n\n"
        f"**Что проверили и откуда факты:**\n"
        + ("\n".join(facts) if facts else "- (инструменты не вызывались)") +
        f"\n\n**Что сделали:**\n\n{answer}\n\n"
        f"**Остановка:** {stats['stop']}, шагов {stats['steps']}, "
        f"токенов {stats['tokens']}, подтверждений {stats['confirmations']}\n"
    )
    (out_dir / "shift_report.md").write_text(shift, encoding="utf-8")

    # 3. Трасса
    trace = {
        "task": task,
        "answer": answer,
        "stats": {
            "steps": stats["steps"],
            "tools": stats["tools"],
            "confirmations": stats["confirmations"],
            "tokens": stats["tokens"],
            "stop": stats["stop"],
        },
        "calls": stats["calls"],
        "saved_at": datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return out_dir


def main():
    parser = argparse.ArgumentParser(description="Помощник мастера смены ПромТех")
    parser.add_argument("task", nargs="?", help="задача обычным языком")
    parser.add_argument("--auto", action="store_true",
                        help="автоподтверждение записи (для приёмки)")
    args = parser.parse_args()

    task = args.task
    if not task:
        try:
            task = input("Задача мастеру: ").strip()
        except EOFError:
            task = ""
    if not task:
        print("Пустая задача — выходим.")
        sys.exit(1)

    confirm = auto_confirm if args.auto else ask_user_console

    try:
        answer, stats = run_agent(task, confirm=confirm)
        out_dir = save_package(task, answer, stats)
        print(f"\nПакет результата: {out_dir}")
        print(f"  request.json / request_refused.md")
        print(f"  shift_report.md")
        print(f"  trace.json")
    finally:
        mcp_client.close()


if __name__ == "__main__":
    main()