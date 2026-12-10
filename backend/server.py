from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import DEFAULT_MODEL, FRONTEND_DIR, HOST, PORT, WORKSPACE_DIR, get_api_key, save_api_key
from .groq_agent import JarvisSession, list_available_models
from .tools import get_system_status_sync

app = FastAPI(title="JARVIS Local Command Core", version="1.0.0")


def _origin_allowed(origin: str | None) -> bool:
    if not origin:
        return False
    try:
        parsed = urlsplit(origin)
        return parsed.scheme in {"http", "https"} and parsed.hostname == HOST.lower() and parsed.port == PORT
    except ValueError:
        return False


class ApiKeyPayload(BaseModel):
    api_key: str


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "online",
        "has_api_key": bool(get_api_key()),
        "default_model": DEFAULT_MODEL,
        "workspace": str(WORKSPACE_DIR),
    }


@app.get("/api/system")
async def system_status() -> dict[str, Any]:
    return await asyncio.to_thread(get_system_status_sync)


@app.get("/api/models")
async def models() -> dict[str, Any]:
    available = await asyncio.to_thread(list_available_models)
    return {"models": available, "default": DEFAULT_MODEL}


@app.post("/api/config/apikey")
async def set_apikey(payload: ApiKeyPayload, request: Request) -> JSONResponse:
    if not _origin_allowed(request.headers.get("origin")):
        return JSONResponse({"ok": False, "error": "Origen no permitido."}, status_code=403)
    key = payload.api_key.strip()
    if not key:
        return JSONResponse({"ok": False, "error": "La clave API no puede estar vacía."}, status_code=400)
    save_api_key(key)
    return JSONResponse({"ok": True, "has_api_key": True})


@app.websocket("/ws/jarvis")
async def jarvis_ws(websocket: WebSocket) -> None:
    if not _origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=1008, reason="Origen no permitido")
        return
    await websocket.accept()
    session = JarvisSession()
    send_lock = asyncio.Lock()
    process_lock = asyncio.Lock()

    async def emit(event: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(event)

    await emit(
        {
            "type": "ready",
            "has_api_key": bool(get_api_key()),
            "model": session.model_name,
            "workspace": str(WORKSPACE_DIR),
        }
    )

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "reset":
                session.reset()
                await emit({"type": "console_info", "message": "Memoria de conversación reiniciada."})
                await emit({"type": "state", "state": "idle", "detail": "En espera"})
                continue

            if msg_type == "set_model":
                model_name = str(data.get("model", "")).strip()
                session.set_model(model_name)
                await emit({"type": "console_info", "message": f"Modelo activo: {session.model_name}"})
                continue

            if msg_type == "message":
                user_text = str(data.get("text", "")).strip()
                if not user_text:
                    continue
                if data.get("model"):
                    session.set_model(str(data["model"]))

                async with process_lock:
                    reply = await session.handle_user_message(user_text, emit)
                    await emit(
                        {
                            "type": "assistant_reply",
                            "text": reply,
                            "model": session.model_name,
                        }
                    )
                    await emit({"type": "state", "state": "idle", "detail": "En espera"})

    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await emit({"type": "error", "message": f"Error interno del servidor: {exc}"})
        except Exception:
            pass


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(
        Path(FRONTEND_DIR) / "index.html",
        headers={"Cache-Control": "no-store"},
    )


app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
