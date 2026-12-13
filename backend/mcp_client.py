"""Синхронная обёртка над MCP-сервером (stdio) для sync-агента."""
import asyncio
import json
import sys
import threading
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

BASE_DIR = Path(__file__).parent
SERVER_SCRIPT = BASE_DIR / "mcp_server_basic.py"

_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None
_session: ClientSession | None = None
_stop_event: asyncio.Event | None = None
_serve_task: asyncio.Task | None = None
_ready = threading.Event()


async def _serve():
    global _session, _stop_event, _serve_task
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER_SCRIPT)])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            _session = session
            _stop_event = asyncio.Event()
            _ready.set()
            await _stop_event.wait()


def _ensure_started():
    global _loop, _thread, _serve_task
    if _thread is not None:
        return
    _loop = asyncio.new_event_loop()

    def runner():
        asyncio.set_event_loop(_loop)
        global _serve_task
        _serve_task = _loop.create_task(_serve())
        try:
            _loop.run_until_complete(_serve_task)
        except asyncio.CancelledError:
            pass

    _thread = threading.Thread(target=runner, daemon=True)
    _thread.start()
    if not _ready.wait(timeout=15):
        raise RuntimeError("MCP-сервер не поднялся за 15 секунд")
    if _session is None:
        raise RuntimeError("MCP-сессия не инициализировалась")


def call_tool(name: str, args: dict) -> dict:
    _ensure_started()
    fut = asyncio.run_coroutine_threadsafe(_session.call_tool(name, args), _loop)
    result = fut.result(timeout=60)
    return json.loads(result.content[0].text)


def list_tools() -> list:
    _ensure_started()
    fut = asyncio.run_coroutine_threadsafe(_session.list_tools(), _loop)
    return fut.result(timeout=30).tools


def close():
    """Корректно закрывает сессию: взводит stop_event, ждёт завершения _serve."""
    global _loop, _thread, _session, _stop_event, _serve_task
    if _loop is None:
        return
    if _stop_event is not None:
        _loop.call_soon_threadsafe(_stop_event.set)
    if _thread is not None:
        _thread.join(timeout=10)
    _loop = _thread = _session = _stop_event = _serve_task = None