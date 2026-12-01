"""
Opens N fake clients that each send one message, then checks every client
received every other client's message. Use it to test without 4 phones,
and later for the scalability metric.

Usage:  python scripts/fake_clients.py 10
"""
import asyncio
import json
import sys
import time

import websockets

URL = "ws://localhost:3000/ws"


async def client(i: int, n: int, ready: asyncio.Barrier, received: list[int]) -> None:
    async with websockets.connect(URL) as ws:
        await ws.send(json.dumps({"v": 1, "type": "hello", "from": f"bot{i}"}))
        await ws.recv()     # the server's "history" reply means we are registered
        await ready.wait()  # wait until all bots are connected
        await ws.send(json.dumps({"v": 1, "type": "msg", "id": f"bot{i}-{time.time()}",
                                  "to": "all", "ts": int(time.time() * 1000), "body": f"hi from bot{i}"}))
        try:
            while True:
                f = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
                if f["type"] == "msg" and f["from"] != f"bot{i}":  # skip the echo of our own message
                    received[i] += 1
        except asyncio.TimeoutError:
            pass


async def main(n: int) -> int:
    received = [0] * n
    ready = asyncio.Barrier(n)
    await asyncio.gather(*(client(i, n, ready, received) for i in range(n)))
    print("messages received per client:", received, f"(expected {n - 1} each)")
    return 0 if all(r == n - 1 for r in received) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 4)))
