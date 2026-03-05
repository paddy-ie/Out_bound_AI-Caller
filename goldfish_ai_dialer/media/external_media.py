from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import AsyncIterator, Optional

logger = logging.getLogger(__name__)

RTP_HEADER_BYTES = 12


@dataclass
class ExternalMediaConfig:
    host: str
    port: int


class ExternalMediaStream:
    """
    Minimal RTP (SLIN16) bridge for Asterisk externalMedia channels.
    """

    def __init__(self, config: ExternalMediaConfig) -> None:
        self._config = config
        self._queue: "asyncio.Queue[bytes]" = asyncio.Queue()
        self._transport: Optional[asyncio.DatagramTransport] = None
        self._remote_addr: Optional[tuple[str, int]] = None
        self._started = asyncio.Event()

    async def start(self) -> None:
        loop = asyncio.get_running_loop()

        def _factory() -> asyncio.DatagramProtocol:
            stream = self

            class RTPProtocol(asyncio.DatagramProtocol):
                def connection_made(self, transport: asyncio.BaseTransport) -> None:
                    stream._transport = transport  # type: ignore[assignment]
                    logger.debug("External media transport created")

                def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
                    stream._remote_addr = addr
                    if len(data) <= RTP_HEADER_BYTES:
                        return
                    # Strip basic RTP header.
                    stream._queue.put_nowait(data[RTP_HEADER_BYTES:])

                def error_received(self, exc: Exception) -> None:
                    logger.error("External media transport error: %s", exc)

                def connection_lost(self, exc: Optional[Exception]) -> None:
                    logger.debug("External media transport closed: %s", exc)
                    stream._transport = None

            return RTPProtocol()

        logger.info(
            "Starting external media UDP server on %s:%s",
            self._config.host,
            self._config.port,
        )
        await loop.create_datagram_endpoint(
            protocol_factory=_factory,
            local_addr=(self._config.host, self._config.port),
        )
        self._started.set()

    async def audio_source(self) -> AsyncIterator[bytes]:
        await self._started.wait()
        while True:
            chunk = await self._queue.get()
            yield chunk
            self._queue.task_done()

    async def play_audio(self, pcm_chunks: AsyncIterator[bytes]) -> None:
        await self._started.wait()
        while self._transport is None:
            await asyncio.sleep(0.01)

        while True:
            try:
                chunk = await asyncio.wait_for(pcm_chunks.__anext__(), timeout=1.0)
            except StopAsyncIteration:
                break
            except asyncio.TimeoutError:
                continue

            if self._transport and self._remote_addr:
                payload = self._to_rtp(chunk)
                self._transport.sendto(payload, self._remote_addr)

    def _to_rtp(self, payload: bytes) -> bytes:
        # Very small RTP header with static values (payload type 11 = L16/44100).
        # For 16k audio we still re-use PT 11 to keep configuration simple.
        sequence_number = 0
        timestamp = 0
        ssrc = 0x1234ABCD
        header = bytes(
            [
                0x80,  # Version 2
                0x0B,  # Payload type 11 (L16) + marker=0
            ]
        )
        header += sequence_number.to_bytes(2, "big")
        header += timestamp.to_bytes(4, "big")
        header += ssrc.to_bytes(4, "big")
        return header + payload
