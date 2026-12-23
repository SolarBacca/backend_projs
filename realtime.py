
import asyncio
import json

_subscribers: list[asyncio.Queue] = []
_loop: asyncio.AbstractEventLoop | None = None


def set_event_loop(loop: asyncio.AbstractEventLoop) -> None:
  
    global _loop
    _loop = loop


def _publish(event_type: str, payload: dict) -> None:
    message = {"type": event_type, **payload}
    for q in list(_subscribers):
        q.put_nowait(message)


def broadcast(event_type: str, payload: dict) -> None:
   
    if _loop is None:
        return
    _loop.call_soon_threadsafe(_publish, event_type, payload)


async def stream_generator():
    
    q: asyncio.Queue = asyncio.Queue()
    _subscribers.append(q)
    try:
        yield ": connected\n\n"
        while True:
            message = await q.get()
            yield f"data: {json.dumps(message, ensure_ascii=False)}\n\n"
    finally:
        if q in _subscribers:
            _subscribers.remove(q)