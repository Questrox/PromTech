"""
ПромТех — помощник мастера смены. Единая точка входа.

Режимы:
    python main.py "задача..."    # CLI: одна задача, пакет в outbox/
    python main.py                # CLI: спросит задачу
    python main.py --auto "..."   # CLI: автоподтверждение (для приёмки)
    python main.py --serve        # веб-интерфейс на http://localhost:8000
    python main.py --serve --port 8080
"""

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

import mcp_client
from tool_use_native import run_agent
from outbox import save_package


def ask_user_console(name: str, args: dict) -> bool:
    print(f"\n  Агент запрашивает действие {name}:")
    for k, v in args.items():
        print(f"      {k}: {v}")
    reply = input("  Подтвердить? [да/нет] ").strip().lower()
    return reply in ("да", "д", "y", "yes")


def auto_confirm(name: str, args: dict) -> bool:
    print(f"  [подтверждение] {name}: авто-«да»")
    return True


def run_cli(task: str, confirm) -> None:
    try:
        answer, stats = run_agent(task, confirm=confirm)
        out_dir = save_package(task, answer, stats)
        print(f"\nПакет результата: {out_dir}")
        print("  request.json / request_refused.md")
        print("  shift_report.md")
        print("  trace.json")
    finally:
        mcp_client.close()


def run_server(host: str, port: int) -> None:
    """Поднимает FastAPI (web_api:app) через uvicorn."""
    try:
        import uvicorn
    except ImportError:
        print("Не установлен uvicorn: pip install fastapi uvicorn")
        sys.exit(1)
    print(f"Веб-интерфейс: http://{host}:{port}")
    uvicorn.run("web_api:app", host=host, port=port, reload=False)


def main():
    parser = argparse.ArgumentParser(description="Помощник мастера смены ПромТех")
    parser.add_argument("task", nargs="?", help="задача обычным языком (CLI)")
    parser.add_argument("--auto", action="store_true",
                        help="автоподтверждение записи (для приёмки)")
    parser.add_argument("--serve", action="store_true",
                        help="запустить веб-интерфейс")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if args.serve:
        run_server(args.host, args.port)
        return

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
    run_cli(task, confirm)


if __name__ == "__main__":
    main()