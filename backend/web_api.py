import asyncio
import json
import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from tool_use_native import run_agent
from outbox import save_package

app = FastAPI()

_pending_confirm: dict[str, asyncio.Queue] = {}
_event_queues: dict[str, asyncio.Queue] = {}


class ChatRequest(BaseModel):
    task: str


class ConfirmRequest(BaseModel):
    session_id: str
    approved: bool


@app.post("/chat")
async def chat(req: ChatRequest):
    session_id = uuid.uuid4().hex[:12]
    queue: asyncio.Queue = asyncio.Queue()
    _event_queues[session_id] = queue

    confirm_queue: asyncio.Queue = asyncio.Queue()
    _pending_confirm[session_id] = confirm_queue

    loop = asyncio.get_running_loop()

    def confirm_from_web(name: str, args: dict) -> bool:
        # confirm_request уже отправлен через emit в run_agent
        return asyncio.run_coroutine_threadsafe(
            confirm_queue.get(), loop
        ).result(timeout=300)

    def on_event(kind: str, payload: dict):
        try:
            asyncio.run_coroutine_threadsafe(
                queue.put({"type": kind, **payload}), loop
            )
        except RuntimeError:
            pass  # loop закрыт — сессия уже завершена

    def run_in_thread():
        try:
            answer, stats = run_agent(
                req.task, confirm=confirm_from_web, verbose=False, on_event=on_event
            )
            out_dir = save_package(req.task, answer, stats)
            asyncio.run_coroutine_threadsafe(
                queue.put({"type": "done", "answer": answer, "stats": stats,
                           "outbox": str(out_dir)}), loop
            )
        except Exception as exc:
            asyncio.run_coroutine_threadsafe(
                queue.put({"type": "error", "error": str(exc)}), loop
            )
        finally:
            _pending_confirm.pop(session_id, None)
            _event_queues.pop(session_id, None)

    threading.Thread(target=run_in_thread, daemon=True).start()
    return {"session_id": session_id}


@app.get("/stream/{session_id}")
async def stream(session_id: str):
    queue = _event_queues.get(session_id)
    if queue is None:
        raise HTTPException(status_code=404, detail="session not found")

    async def event_generator():
        while True:
            event = await queue.get()
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if event["type"] in ("done", "error"):
                break

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/confirm")
async def confirm(req: ConfirmRequest):
    queue = _pending_confirm.get(req.session_id)
    if queue is None:
        return {"ok": False, "error": "session not found"}
    await queue.put(req.approved)
    return {"ok": True}


frontend_dir = Path(__file__).parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
else:
    print(f"ВНИМАНИЕ: {frontend_dir} не найдена — веб-интерфейс не смонтирован")