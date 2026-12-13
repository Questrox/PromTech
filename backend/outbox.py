"""Пакет результата: заявка/отказ, сменный лист, трасса."""
import json
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).parent


def _find_ticket(calls: list) -> dict | None:
    for call in calls:
        if call["name"] == "create_ticket":
            result = call.get("result") or {}
            if result.get("ok") and result.get("ticket"):
                return result["ticket"]
    return None


def _was_refused(calls: list) -> tuple[bool, str]:
    for call in calls:
        if call["name"] != "create_ticket":
            continue
        result = call.get("result") or {}
        if result.get("cancelled"):
            return True, "человек отклонил создание заявки"
        if result.get("ok") is False:
            return True, result.get("error", "сервер отказал в создании заявки")
    return False, ""


def save_package(task, answer, stats, session_id: str | None = None) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    if session_id:
        out_dir = BASE_DIR / "outbox" / f"session_{session_id}" / stamp
    else:
        out_dir = BASE_DIR / "outbox" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)

    ticket = _find_ticket(stats["calls"])
    refused, refuse_reason = _was_refused(stats["calls"])

    if ticket:
        (out_dir / "request.json").write_text(
            json.dumps(ticket, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        reason = refuse_reason or "заявка не требовалась по результатам проверки"
        (out_dir / "request_refused.md").write_text(
            f"# Заявка не создана\n\n**Причина:** {reason}\n\n"
            f"**Ответ агента:**\n\n{answer}\n", encoding="utf-8")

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
        f"# Сменный лист\n\n**Задача:** {task}\n\n"
        f"**Что проверили и откуда факты:**\n"
        + ("\n".join(facts) if facts else "- (инструменты не вызывались)")
        + f"\n\n**Что сделали:**\n\n{answer}\n\n"
        f"**Остановка:** {stats['stop']}, шагов {stats['steps']}, "
        f"токенов {stats['tokens']}, подтверждений {stats['confirmations']}\n"
    )
    (out_dir / "shift_report.md").write_text(shift, encoding="utf-8")

    trace = {
        "task": task, "answer": answer,
        "stats": {k: stats[k] for k in ("steps", "tools", "confirmations",
                                        "tokens", "stop")},
        "calls": stats["calls"],
        "saved_at": datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_dir