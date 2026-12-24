"""Live feed for the web UI: status snapshots and log lines."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from fastapi import WebSocket, WebSocketDisconnect

from ..engine.site import Site
from ..storylines import MAIN

log = logging.getLogger(__name__)


class Broadcaster:
    def __init__(self) -> None:
        self._queues: set[asyncio.Queue] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def emit(self, msg: dict) -> None:
        for q in list(self._queues):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                # Slow consumer — drop the oldest to make room for the newest state.
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(msg)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._queues.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._queues.discard(q)

    @property
    def clients(self) -> int:
        return len(self._queues)


def first_messages(site: Site) -> list[dict]:
    """What a page is told when it connects: each storyline's last status, the first storyline's first, in the shape its
    later ones have (another storyline's says whose it is). One that has not looked at the building yet has none to tell."""
    messages: list[dict] = []
    for sid, eng in site.engines.items():
        if eng.last_status is not None:
            message = {"type": "status", "status": eng.last_status.model_dump()}
            messages.append(message if sid == MAIN else {**message, "storyline": sid})
    return messages


async def serve(ws: WebSocket, bc: Broadcaster, first: Callable[[], list[dict]]) -> None:
    """Send a page the `first` messages, then everything told until it goes. `first` is asked once the page is listening,
    so that nothing told in between is missed."""
    await ws.accept()
    q = bc.subscribe()
    try:
        for message in first():
            await ws.send_json(message)

        async def reader() -> None:
            while True:
                msg = await ws.receive_json()
                if msg.get("type") == "ping":
                    await ws.send_json({"type": "pong"})

        rtask = asyncio.create_task(reader())
        try:
            while True:
                msg = await q.get()
                await ws.send_json(msg)
        finally:
            rtask.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await rtask
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bc.unsubscribe(q)
