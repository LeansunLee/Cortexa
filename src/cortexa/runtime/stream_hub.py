"""Per-conversation SSE fan-out shared by chat, goal and answer streams.

A producer task publishes every SSE frame into a StreamHub; any number of HTTP
consumers subscribe — replaying buffered frames first, then following live. A
page refresh only drops the consumer; generation keeps running and a reopened
conversation re-attaches via GET /conversations/{id}/messages/stream/attach.
Finished hubs stay briefly (REPLAY_GRACE_SECONDS) so a refresh landing right
after completion still renders the final reply, then are purged on next use.
"""

from __future__ import annotations

import asyncio
import time
import uuid

from contextlib import aclosing


class StreamHub:
    REPLAY_GRACE_SECONDS = 120

    def __init__(self):
        self.events: list[str] = []
        self.subscribers: set[asyncio.Queue] = set()
        self.task: asyncio.Task | None = None
        self.finished_at: float | None = None
        # Reserved between registration and producer-task creation so two
        # concurrent sends cannot both pass the "already generating" check.
        self.reserved: bool = False

    def live(self) -> bool:
        return self.reserved or (self.task is not None and not self.task.done())

    def publish(self, frame: str) -> None:
        self.events.append(frame)
        for queue in self.subscribers:
            queue.put_nowait(frame)

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        for frame in self.events:
            queue.put_nowait(frame)
        if not self.live():
            queue.put_nowait(None)
        else:
            self.subscribers.add(queue)
        return queue

    def finish(self) -> None:
        if self.finished_at is None:
            self.finished_at = time.monotonic()
        for queue in self.subscribers:
            queue.put_nowait(None)
        self.subscribers.clear()


LIVE_STREAMS: dict[uuid.UUID, StreamHub] = {}


def purge_finished_streams() -> None:
    now = time.monotonic()
    for conv_id, hub in list(LIVE_STREAMS.items()):
        if hub.finished_at is not None and now - hub.finished_at > StreamHub.REPLAY_GRACE_SECONDS:
            LIVE_STREAMS.pop(conv_id, None)


def get_or_create_hub(conv_id: uuid.UUID) -> StreamHub:
    purge_finished_streams()
    hub = LIVE_STREAMS.get(conv_id)
    if hub is None or hub.finished_at is not None:
        hub = StreamHub()
        LIVE_STREAMS[conv_id] = hub
    return hub


async def run_stream_producer(hub: StreamHub, frames) -> None:
    """Drive an SSE generator in a detached task; consumer disconnects never
    cancel it. Cancelling the task surfaces inside the generator at its current
    await point, where its own CancelledError handling persists partial work."""
    try:
        async with aclosing(frames) as source:
            async for frame in source:
                hub.publish(frame)
    finally:
        hub.finish()


async def stream_consumer(hub: StreamHub):
    queue = hub.subscribe()
    try:
        while True:
            frame = await queue.get()
            if frame is None:
                break
            yield frame
    finally:
        hub.subscribers.discard(queue)
