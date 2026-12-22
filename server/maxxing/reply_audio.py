"""Standard call replies through OpenRouter. Only queued sentences actually played incur a request."""
from __future__ import annotations

import threading
import time
import uuid

import httpx
from fastapi.responses import StreamingResponse

from . import voice

# Both models support multilingual MP3 output and these shared voice IDs.
MODELS = ("elevenlabs/eleven-flash-v2.5", "elevenlabs/eleven-multilingual-v2")
VOICES = ("george", "sarah", "adam", "alice", "bella")
_pending: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()
TTL = 600


def queue(text: str, model: str, speaker: str) -> dict:
    ticket = uuid.uuid4().hex
    payload = {"model": model, "voice": speaker, "input": text, "response_format": "mp3"}
    now = time.monotonic()
    with _lock:
        while _pending:
            oldest = next(iter(_pending))
            if len(_pending) < 512 and _pending[oldest][0] > now:
                break
            del _pending[oldest]
        _pending[ticket] = (now + TTL, payload)
    return {"say": text, "url": f"/api/voice/reply-audio/{ticket}"}


async def stream(ticket: str) -> StreamingResponse:
    import asyncio

    with _lock:
        item = _pending.pop(ticket, None)
    if not item or item[0] <= time.monotonic():
        raise voice.VoiceError(404, "expired", "This speech has expired")
    key = await asyncio.to_thread(voice.api_key, "openrouter")
    if not key or not key.isascii() or not key.isprintable():
        raise voice.VoiceError(409, "no_key", "Check the OpenRouter key in Settings")
    client = httpx.AsyncClient(timeout=45, transport=voice.http_transport)
    try:
        req = client.build_request("POST", "https://openrouter.ai/api/v1/audio/speech", json=item[1],
                                   headers={"Authorization": f"Bearer {key}"})
        upstream = await client.send(req, stream=True)
        upstream.raise_for_status()
        if upstream.headers.get("content-type", "").split(";")[0] not in ("audio/mpeg", "audio/mp3", "application/octet-stream"):
            raise voice.VoiceError(502, "speech_failed", "OpenRouter did not return MP3 audio")
    except httpx.HTTPError:
        await client.aclose()
        raise voice.VoiceError(502, "speech_failed", "OpenRouter speech failed. Check the key, credits and model.") from None
    except BaseException:
        await client.aclose()
        raise

    async def chunks():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(chunks(), media_type="audio/mpeg",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
