from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import AsyncIterable, AsyncIterator, Optional

import aiohttp

logger = logging.getLogger(__name__)


class ElevenLabsRealtimeClient:
    """
    Handles realtime text-to-speech streaming via ElevenLabs WebSocket API.
    """

    def __init__(
        self,
        api_key: str,
        voice_id: str,
        model: str = "eleven_monolingual_v1",
        latency: str = "normal",
    ) -> None:
        self._api_key = api_key
        self._voice_id = voice_id
        self._model = model
        self._latency = latency
        self._session: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._audio_queue: "asyncio.Queue[bytes]" = asyncio.Queue()
        self._closed = False

    async def connect(self) -> None:
        if self._session is not None:
            return
        headers = {"xi-api-key": self._api_key}
        self._session = aiohttp.ClientSession(headers=headers)
        url = f"wss://api.elevenlabs.io/v1/text-to-speech/{self._voice_id}/stream-input"
        self._ws = await self._session.ws_connect(url)
        await self._ws.send_json(
            {
                "text": "",
                "voice_settings": {"stability": 0.4, "similarity_boost": 0.8},
                "model_id": self._model,
                "optimize_streaming_latency": self._latency,
                "start_session": True,
            }
        )
        asyncio.create_task(self._listen())

    async def _listen(self) -> None:
        assert self._ws is not None
        async for message in self._ws:
            if message.type == aiohttp.WSMsgType.TEXT:
                data = json.loads(message.data)
                audio_b64 = data.get("audio")
                if audio_b64:
                    self._audio_queue.put_nowait(base64.b64decode(audio_b64))
            elif message.type == aiohttp.WSMsgType.BINARY:
                self._audio_queue.put_nowait(message.data)
            elif message.type == aiohttp.WSMsgType.ERROR:
                logger.error("ElevenLabs websocket error: %s", message.data)
                break
        self._closed = True

    async def send_text(self, text: str, conversation_id: Optional[str] = None) -> None:
        if not text.strip():
            return
        if self._ws is None:
            raise RuntimeError("ElevenLabs websocket is not connected")
        payload = {"text": text}
        if conversation_id:
            payload["conversation_id"] = conversation_id
        await self._ws.send_json(payload)

    async def audio_stream(self) -> AsyncIterator[bytes]:
        while not self._closed or not self._audio_queue.empty():
            try:
                chunk = await asyncio.wait_for(self._audio_queue.get(), timeout=1.0)
                yield chunk
                self._audio_queue.task_done()
            except asyncio.TimeoutError:
                if self._closed:
                    break

    async def close(self) -> None:
        self._closed = True
        if self._ws is not None:
            await self._ws.close()
            self._ws = None
        if self._session is not None:
            await self._session.close()
            self._session = None

    def clear_buffer(self) -> None:
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
                self._audio_queue.task_done()
            except asyncio.QueueEmpty:
                break
