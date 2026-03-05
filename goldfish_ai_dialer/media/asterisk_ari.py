from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator, Dict, Optional

import asyncio

import aiohttp

logger = logging.getLogger(__name__)


class AsteriskARIClient:
    """
    Thin async wrapper around the Asterisk REST Interface (ARI) used to
    originate calls and bridge them to an ExternalMedia channel that connects
    back to the Python media pipeline.
    """

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        app_name: str,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._app_name = app_name
        self._auth = aiohttp.BasicAuth(username, password)
        self._http: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._event_queue: "asyncio.Queue[Dict[str, Any]]" = asyncio.Queue()

    async def connect(self) -> None:
        if self._http is not None:
            return

        self._http = aiohttp.ClientSession(auth=self._auth)
        params = {"app": self._app_name}
        logger.debug("Opening ARI event websocket")
        self._ws = await self._http.ws_connect(f"{self._base_url}/events", params=params)
        asyncio.create_task(self._consume_events())

    async def _consume_events(self) -> None:
        assert self._ws is not None
        async for msg in self._ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                payload = json.loads(msg.data)
                self._event_queue.put_nowait(payload)
            elif msg.type == aiohttp.WSMsgType.ERROR:
                logger.error("ARI websocket error: %s", msg.data)
                break

    async def events(self) -> AsyncIterator[Dict[str, Any]]:
        while True:
            event = await self._event_queue.get()
            yield event
            self._event_queue.task_done()

    async def originate_call(
        self,
        call_id: str,
        phone_number: str,
        caller_id: str,
        external_host: str,
        external_port: int,
        codecs: Optional[str] = None,
    ) -> str:
        """
        Orchestrates an outbound call and media bridge:
        1. Create external media channel (Asterisk -> Python RTP stream)
        2. Originate outbound call via PJSIP trunk
        3. Bridge both channels together
        """
        if self._http is None:
            raise RuntimeError("ARI client is not connected")

        bridge_id = f"bridge_{call_id}"
        media_channel_id = f"media_{call_id}"

        logger.info("Creating bridge %s", bridge_id)
        await self._http.post(
            f"{self._base_url}/bridges",
            params={"bridgeId": bridge_id, "type": "mixing,dtmf_events"},
        )

        media_params = {
            "app": self._app_name,
            "channelId": media_channel_id,
            "external_host": f"{external_host}:{external_port}",
            "format": codecs or "slin16",
        }
        logger.info("Creating external media channel %s", media_channel_id)
        await self._http.post(f"{self._base_url}/channels/externalMedia", params=media_params)

        originate_params = {
            "endpoint": f"PJSIP/{phone_number}@goldfish",
            "extension": phone_number,
            "callerId": caller_id,
            "timeout": "30",
            "app": self._app_name,
            "channelId": f"pstn_{call_id}",
        }
        logger.info("Originating call to %s", phone_number)
        await self._http.post(f"{self._base_url}/channels", params=originate_params)

        logger.debug("Adding channels to bridge %s", bridge_id)
        await self._http.post(
            f"{self._base_url}/bridges/{bridge_id}/addChannel",
            params={"channel": f"{media_channel_id},pstn_{call_id}"},
        )
        return bridge_id

    async def hangup_call(self, channel_id: str) -> None:
        if self._http is None:
            raise RuntimeError("ARI client is not connected")
        await self._http.delete(f"{self._base_url}/channels/{channel_id}")

    async def destroy_bridge(self, bridge_id: str) -> None:
        if self._http is None:
            raise RuntimeError("ARI client is not connected")
        await self._http.delete(f"{self._base_url}/bridges/{bridge_id}")

    async def bridge_inbound_call(
        self,
        channel_id: str,
        external_host: str,
        external_port: int,
        codecs: Optional[str] = None,
    ) -> str:
        if self._http is None:
            raise RuntimeError("ARI client is not connected")

        bridge_id = f"bridge_{channel_id}"
        media_channel_id = f"media_{channel_id}"
        await self._http.post(
            f"{self._base_url}/bridges",
            params={"bridgeId": bridge_id, "type": "mixing,dtmf_events"},
        )
        await self._http.post(
            f"{self._base_url}/channels/externalMedia",
            params={
                "app": self._app_name,
                "channelId": media_channel_id,
                "external_host": f"{external_host}:{external_port}",
                "format": codecs or "slin16",
            },
        )
        await self._http.post(
            f"{self._base_url}/bridges/{bridge_id}/addChannel",
            params={"channel": f"{media_channel_id},{channel_id}"},
        )
        return bridge_id

    async def add_channel_to_bridge(self, bridge_id: str, channel_id: str) -> None:
        if self._http is None:
            raise RuntimeError("ARI client is not connected")
        await self._http.post(
            f"{self._base_url}/bridges/{bridge_id}/addChannel",
            params={"channel": channel_id},
        )

    async def remove_channel_from_bridge(self, bridge_id: str, channel_id: str) -> None:
        if self._http is None:
            raise RuntimeError("ARI client is not connected")
        await self._http.delete(
            f"{self._base_url}/bridges/{bridge_id}/removeChannel",
            params={"channel": channel_id},
        )

    async def originate_agent_call(
        self,
        bridge_id: str,
        call_id: str,
        endpoint: str,
        caller_id: str,
        timeout: int = 30,
    ) -> None:
        if self._http is None:
            raise RuntimeError("ARI client is not connected")
        channel_id = f"agent_{call_id}"
        params = {
            "endpoint": endpoint,
            "app": self._app_name,
            "callerId": caller_id,
            "timeout": str(timeout),
            "channelId": channel_id,
        }
        logger.info("Dialing human agent via %s for call %s", endpoint, call_id)
        await self._http.post(f"{self._base_url}/channels", params=params)

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()
            self._ws = None
        if self._http is not None:
            await self._http.close()
            self._http = None
