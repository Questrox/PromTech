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
import time
import webbrowser
import threading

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


def run_server(host: str, port: int, open_browser: bool = True) -> None:
    """Поднимает FastAPI (web_api:app) через uvicorn."""
    try:
        import uvicorn
    except ImportError:
        print("Не установлен uvicorn: pip install fastapi uvicorn")
        sys.exit(1)
    url = f"http://{host}:{port}"
    print(f"Веб-интерфейс: {url}")

    if open_browser:
        def _open():
            time.sleep(1.5)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run("web_api:app", host=host, port=port, reload=False)

def ensure_index(embedded: bool = False) -> None:
    """Проверяет, что в Qdrant есть коллекция под алиасом promtech.
    Если нет — собирает индекс из corpus/.

    Не падает, если Qdrant недоступен: печатает ошибку и выходит,
    чтобы не запускать сервер, который всё равно не сможет отвечать на RAG-вопросы.
    """
    from corpusCode.qdrant_connect import make_client
    from corpusCode.ingestion import (
        ALIAS, DB_PATH, MANIFEST_PATH, MODEL_NAME, build_index,
    )
    from sentence_transformers import SentenceTransformer

    print("[startup] Проверяю векторную базу…")
    try:
        client = make_client(embedded, DB_PATH)
    except SystemExit:
        raise

    try:
        # 1. Есть ли алиас promtech?
        aliases = client.get_aliases().aliases
        has_alias = any(a.alias_name == ALIAS for a in aliases)

        # 2. Есть ли манифест (значит, индекс собирался)?
        has_manifest = MANIFEST_PATH.exists()

        need_build = not (has_alias and has_manifest)
        if need_build:
            print(f"[startup] Индекс не найден (alias={has_alias}, "
                  f"manifest={has_manifest}) — собираю…")
            model = SentenceTransformer(MODEL_NAME)
            build_index(client, model)
            print("[startup] Индекс собран.")
        else:
            # 3. Коллекция под алиасом не пустая?
            info = client.get_collection(ALIAS)
            points = info.points_count or 0
            if points == 0:
                print("[startup] Коллекция пустая — пересобираю…")
                model = SentenceTransformer(MODEL_NAME)
                build_index(client, model)
            else:
                print(f"[startup] Индекс на месте: алиас «{ALIAS}», "
                      f"точек {points}.")
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description="Помощник мастера смены ПромТех")
    parser.add_argument("task", nargs="?", help="задача обычным языком (CLI)")
    parser.add_argument("--auto", action="store_true",
                        help="автоподтверждение записи (для приёмки)")
    parser.add_argument("--serve", action="store_true",
                        help="запустить веб-интерфейс")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true", help="не открывать браузер автоматически")
    args = parser.parse_args()

    if args.serve or args.auto or args.task:
        ensure_index(embedded=False)

    if args.serve:
        run_server(args.host, args.port, open_browser=not args.no_browser)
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