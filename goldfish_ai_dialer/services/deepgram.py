from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import AsyncIterable, Awaitable, Callable, Optional

import aiohttp

logger = logging.getLogger(__name__)


class DeepgramRealtimeClient:
    """
    Streams raw PCM audio to Deepgram's realtime endpoint and yields transcripts.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "nova-2-general",
        sample_rate: int = 16000,
        interim_callback: Optional[Callable[[str], Awaitable[None]]] = None,
        final_callback: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._sample_rate = sample_rate
        self._interim_callback = interim_callback
        self._final_callback = final_callback
        self._session: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._closing = asyncio.Event()

    def set_callbacks(
        self,
        interim_callback: Optional[Callable[[str], Awaitable[None]]] = None,
        final_callback: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> None:
        self._interim_callback = interim_callback
        self._final_callback = final_callback

    async def connect(self) -> None:
        if self._session is not None:
            return

        self._session = aiohttp.ClientSession()
        params = {
            "encoding": "linear16",
            "channels": "1",
            "sample_rate": str(self._sample_rate),
            "model": self._model,
            "smart_format": "true",
        }
        headers = {"Authorization": f"Token {self._api_key}"}

        logger.debug("Connecting to Deepgram realtime API")
        self._ws = await self._session.ws_connect(
            "wss://api.deepgram.com/v1/listen",
            headers=headers,
            params=params,
            autoping=True,
        )
        logger.info("Connected to Deepgram realtime stream")

    async def close(self) -> None:
        self._closing.set()
        if self._ws is not None:
            await self._ws.close()
            self._ws = None
        if self._session is not None:
            await self._session.close()
            self._session = None
        logger.debug("Closed Deepgram client")

    async def stream_audio(self, pcm_frames: AsyncIterable[bytes]) -> None:
        if self._ws is None:
            raise RuntimeError("Deepgram websocket is not connected")

        async def _pump() -> None:
            async for chunk in pcm_frames:
                if self._closing.is_set():
                    break
                await self._ws.send_bytes(chunk)
            await self._ws.send_json({"type": "CloseStream"})

        async def _listen() -> None:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    payload = json.loads(msg.data)
                    transcript = payload.get("channel", {}).get("alternatives", [{}])[0].get(
                        "transcript"
                    )
                    if not transcript:
                        continue
                    is_final = payload.get("is_final", False)
                    if is_final and self._final_callback:
                        await self._final_callback(transcript)
                    elif not is_final and self._interim_callback:
                        await self._interim_callback(transcript)
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.error("Deepgram websocket error: %s", msg.data)
                    break

        await asyncio.gather(_pump(), _listen())
