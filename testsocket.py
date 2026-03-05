import asyncio
import websockets
print("websockets version:", websockets.__version__)
print("Loaded from:", websockets.__file__)


async def go():
    ws_url = "wss://echo.websocket.events"
    async with websockets.connect(ws_url, extra_headers=[("Test", "Value")]) as ws:
        await ws.send("ping")
        print(await ws.recv())

asyncio.run(go())
