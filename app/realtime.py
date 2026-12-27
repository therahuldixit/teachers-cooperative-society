"""Real-time Server-Sent Events (SSE) broadcaster & SQLite/PostgreSQL activity log."""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, datetime
from typing import Any

from app.db import get_conn

_SUBSCRIBERS: set[asyncio.Queue[dict[str, Any]]] = set()
_MAIN_LOOP: asyncio.AbstractEventLoop | None = None


def register_loop() -> None:
    """Capture the running asyncio event loop so sync handlers can also publish events."""
    global _MAIN_LOOP
    with contextlib.suppress(RuntimeError):
        _MAIN_LOOP = asyncio.get_running_loop()


def publish_event(
    event_type: str,
    title: str,
    detail: str = "",
    target_role: str = "all",
    target_user_id: int | None = None,
) -> dict[str, Any]:
    """Persist an activity record and push a live SSE event to active subscribers."""
    now_iso = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO activity_log (event_type, title, detail, target_role, target_user_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_type, title, detail, target_role, target_user_id, now_iso),
        )
        event_id = cur.lastrowid

    payload = {
        "id": event_id,
        "event_type": event_type,
        "title": title,
        "detail": detail,
        "target_role": target_role,
        "target_user_id": target_user_id,
        "created_at": now_iso,
    }

    for q in list(_SUBSCRIBERS):
        loop = _MAIN_LOOP
        if loop and loop.is_running():
            loop.call_soon_threadsafe(_safe_put, q, payload)
        else:
            _safe_put(q, payload)
    return payload


def _safe_put(q: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
    with contextlib.suppress(asyncio.QueueFull, asyncio.QueueEmpty, RuntimeError):
        if q.full():
            q.get_nowait()
        q.put_nowait(payload)


def subscribe() -> asyncio.Queue[dict[str, Any]]:
    register_loop()
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
    _SUBSCRIBERS.add(q)
    return q


def unsubscribe(q: asyncio.Queue[dict[str, Any]]) -> None:
    _SUBSCRIBERS.discard(q)


def format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
