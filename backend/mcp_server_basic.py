"""
Модуль 6, Занятие 11 — базовый MCP-сервер: интерфейс к системам и инструменты.

ТВОЯ РАБОТА: TODO 1 (NEW_EQUIPMENT — заполнить учебную запись оборудования),
TODO 2 (get_equipment_status — инструмент чтения статуса оборудования),
TODO 3 (create_ticket — инструмент создания заявки).

Что такое MCP в двух словах: это протокол, по которому LLM-хост (например,
чат-ассистент) обращается не напрямую к вашей базе/API, а к отдельному
MCP-серверу. Сервер публикует:
  - tools     — действия с чёткой схемой аргументов (что вызвать, с какими
                параметрами, что вернётся);
  - resources — данные для чтения по URI, без вызова инструмента;
  - prompts   — заготовки промптов (в этом занятии не используем).
Хост видит только эти три интерфейса и ничего не знает о внутреннем
устройстве систем ПромТеха — в этом и есть смысл MCP как безопасного
адаптера: LLM не получает прямой доступ к боевой системе, а работает
через контролируемый и журналируемый набор инструментов.

ВАЖНО: этот файл — сам MCP-сервер, а не обычный скрипт. Если запустить его
напрямую (python mcp_server_basic.py), он не выведет ничего в консоль и
«зависнет» — это нормально, сервер ждёт сообщений по протоколу MCP на
stdin. Чтобы увидеть сервер в работе, запусти:

    python mcp_client_demo.py

Скрипт поднимет этот файл как подпроцесс (stdio) и станет MCP-хостом:
ты пишешь обычную фразу («статус PUMP-07»), GigaChat сам выбирает tool
из каталога сервера и вызывает его по протоколу MCP.

Разделение read/write: get_equipment_status ничего не меняет в системе —
его можно вызывать сколько угодно раз (идемпотентная операция чтения).
create_ticket каждый раз создаёт новую заявку — операция с побочным
эффектом, поэтому у неё есть дополнительная проверка прав (параметр role).
"""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.mcpserver import MCPServer

BASE_DIR = Path(__file__).parent
EQUIPMENT_PATH = BASE_DIR / "data" / "equipment_registry.json"
TICKETS_PATH = BASE_DIR / "data" / "tickets.json"
AUDIT_LOG_PATH = BASE_DIR / "data" / "audit_log.jsonl"

STATUS_PATH = BASE_DIR / "data" / "equipment_status.json"

def _load_statuses() -> dict:
    data = json.loads(STATUS_PATH.read_text(encoding="utf-8-sig"))
    return {_norm(item["id"]): item for item in data["equipment"]}

# Роли, которым разрешено создавать заявки (write-инструмент).
# "viewer" — только чтение, дефолт нарочно "безопасный": если вызывающий
# не передал роль явно, он получит отказ на create_ticket, а не заявку.
ALLOWED_TO_CREATE_TICKET = {"engineer", "admin"}
ALLOWED_PRIORITIES = {"low", "medium", "high", "critical"}

_LAT_TO_CYR = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")
def _norm(equipment_id: str) -> str:
    """Код к каноническому виду: без краёв, двойники — в кириллицу, верхний регистр."""
    return str(equipment_id).strip().translate(_LAT_TO_CYR).upper()


# ====================================================================
#  ИНФРАСТРУКТУРА (дано, менять не нужно)
# ====================================================================

class CorporateSystemUnavailable(Exception):
    """Имитация отказа боевой системы ПромТеха (сценарий outage, занятие 12)."""


# Переключатель сбоя «боевой» системы. Сам по себе действует только внутри
# того процесса, где его выставили. mcp_client_demo.py поднимает сервер
# отдельным процессом — поэтому shift_review_m12.py включает сбой через
# файл data/simulate_outage.flag, а сервер читает его при каждом вызове.
SIMULATE_OUTAGE = False
OUTAGE_FLAG_PATH = BASE_DIR / "data" / "simulate_outage.flag"


def outage_is_on() -> bool:
    return SIMULATE_OUTAGE or OUTAGE_FLAG_PATH.exists()


def set_simulate_outage(on: bool) -> None:
    """Включает/выключает сбой и для текущего процесса, и для MCP-сервера в хосте."""
    global SIMULATE_OUTAGE
    SIMULATE_OUTAGE = bool(on)
    if on:
        OUTAGE_FLAG_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTAGE_FLAG_PATH.write_text("1", encoding="utf-8")
    elif OUTAGE_FLAG_PATH.exists():
        OUTAGE_FLAG_PATH.unlink()


def _load_equipment() -> dict:
    """Читает реестр оборудования и подмешивает учебную запись (TODO 1)."""
    registry = json.loads(EQUIPMENT_PATH.read_text(encoding="utf-8-sig"))
    by_id = {item["id"]: item for item in registry["equipment"]}
    return by_id


EQUIPMENT = _load_equipment()
STATUSES = _load_statuses()


def _load_tickets() -> list:
    if not TICKETS_PATH.exists():
        return []
    return json.loads(TICKETS_PATH.read_text(encoding="utf-8-sig"))


def _save_ticket(ticket: dict) -> None:
    tickets = _load_tickets()
    tickets.append(ticket)
    TICKETS_PATH.write_text(
        json.dumps(tickets, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def log_action(action: str, params: dict, result: dict) -> None:
    """Журналирует каждый вызов инструмента: кто, что и с каким итогом.

    В промышленном контуре это не «для галочки» — по такому логу потом
    разбирают заявки и проверяют, что ИИ-ассистент не вышел за рамки
    разрешённых действий. Формат — JSON Lines: одна запись — одна строка,
    удобно дописывать и удобно потом построчно прочитать при аудите.
    """
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params,
        "ok": bool(result.get("ok")),
    }
    with AUDIT_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _simulate_corporate_lookup(equipment_id: str) -> None:
    """Заглушка вызова реальной корпоративной системы ПромТеха.

    В учебном проекте статус и так лежит в локальном реестре, но в реальном
    MCP-сервере get_equipment_status обычно дергает внутренний API/БД —
    и этот вызов может упасть (сеть, сервис не отвечает, права не те).
    Этой функцией моделируем такой отказ: переменная SIMULATE_OUTAGE
    или файл data/simulate_outage.flag (его ставит shift_review_m12.py).
    """
    if outage_is_on():
        raise CorporateSystemUnavailable(
            "Корпоративная система ПромТеха недоступна (имитация сбоя)"
        )


app = MCPServer(
    name="promtech-equipment",
    instructions=(
        "Учебный MCP-сервер ПромТеха: узнать статус оборудования и "
        "зарегистрировать заявку без прямого доступа к боевой системе."
    ),
)


@app.resource("equipment://list")
def list_equipment() -> str:
    """Ресурс: полный реестр оборудования для чтения хостом без вызова tool.

    Отличие ресурса от инструмента: инструмент — это действие с аргументами
    («покажи статус вот этого id»), ресурс — просто данные по фиксированному
    адресу (URI), которые хост может прочитать заранее, не дожидаясь вопроса
    пользователя.
    """
    return json.dumps(list(EQUIPMENT.values()), ensure_ascii=False, indent=2)


# ====================================================================
#  TODO 2 — инструмент чтения: get_equipment_status
# ====================================================================

@app.tool()
def get_equipment_status(equipment_id: str) -> dict:
    """Возвращает оперативный статус оборудования из системы учёта."""
    item = STATUSES.get(_norm(equipment_id))
    if item is None:
        result = {"ok": False, "error": f"Оборудование {equipment_id} не найдено"}
    else:
        try:
            _simulate_corporate_lookup(equipment_id)
            result = {
                "ok": True,
                "equipment_id": item["id"],
                "status": item["status"],
                "location": item.get("location"),
                "last_service": item.get("last_service"),
                "note": item.get("note", ""),
                "conflict_note": item.get("conflict_with_docs"),
            }
        except CorporateSystemUnavailable as exc:
            result = {"ok": False, "error": str(exc)}
    log_action("get_equipment_status", {"equipment_id": equipment_id}, result)
    return result


# ====================================================================
#  TODO 3 — инструмент записи: create_ticket
# ====================================================================

@app.tool()
def create_ticket(equipment_id: str, problem: str, priority: str,
                   reason: str, role: str = "viewer") -> dict:
    """Создаёт заявку на обслуживание. Только для role=engineer/admin."""
    if role not in ALLOWED_TO_CREATE_TICKET:
        result = {"ok": False, "error": f"Роль {role!r} не имеет прав на создание заявок"}
    elif _norm(equipment_id) not in STATUSES:
        result = {"ok": False, "error": f"Оборудование {equipment_id} не найдено"}
    elif priority not in ALLOWED_PRIORITIES:
        result = {"ok": False, "error": f"Недопустимый приоритет {priority!r}"}
    elif not problem.strip():
        result = {"ok": False, "error": "Пустое описание проблемы"}
    elif not reason.strip():
        result = {"ok": False, "error": "Не указано основание заявки"}
    else:
        ticket = {
            "ticket_id": f"REQ-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6]}",
            "equipment_id": STATUSES[_norm(equipment_id)]["id"],
            "problem": problem,
            "priority": priority,
            "reason": reason,
            "role": role,
            "status": "created",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _save_ticket(ticket)
        result = {"ok": True, "ticket": ticket}
    log_action("create_ticket",
               {"equipment_id": equipment_id, "priority": priority, "role": role},
               result)
    return result


if __name__ == "__main__":
    app.run(transport="stdio")
