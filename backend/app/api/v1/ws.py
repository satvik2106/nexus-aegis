"""Live updates. The token is sent as the first message so it never appears in a URL or access log."""

import asyncio
import json
import time

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import get_principal
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import AppError
from app.core.ratelimit import get_redis
from app.core.security import decode_access_token
from app.services.collector import channel

router = APIRouter()
log = structlog.get_logger()
UNAUTHORIZED = 4401
FORBIDDEN = 4403


@router.websocket("/ws")
async def live(socket: WebSocket):
    origin = socket.headers.get("origin")
    if origin and origin != get_settings().web_origin:
        await socket.close(code=FORBIDDEN)
        return
    await socket.accept()
    try:
        message = await asyncio.wait_for(socket.receive_json(), timeout=5)
        token = str(message["token"])
        async with get_sessionmaker()() as session:
            principal = await get_principal(session, HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
        expires = decode_access_token(token)["exp"]
    except (TimeoutError, KeyError, TypeError, json.JSONDecodeError, AppError):
        await socket.close(code=UNAUTHORIZED)
        return
    except WebSocketDisconnect:
        return
    if "telemetry:read" not in principal.permissions:
        await socket.close(code=FORBIDDEN)
        return

    pubsub = get_redis().pubsub()
    await pubsub.subscribe(channel(principal.org_id))

    async def forward():
        await socket.send_json({"type": "ready"})
        # Ends with the token, so revoked users lose the stream within one token lifetime.
        while time.time() < expires:
            item = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if item:
                await socket.send_text(item["data"])
        await socket.close(code=UNAUTHORIZED)

    async def watch_disconnect():
        while True:
            await socket.receive_text()

    tasks = [asyncio.create_task(forward()), asyncio.create_task(watch_disconnect())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if error := task.exception():
                if not isinstance(error, WebSocketDisconnect):
                    log.warning("websocket_closed_with_error", error=str(error))
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pubsub.aclose()
