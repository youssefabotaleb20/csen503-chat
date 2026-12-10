"""
Fake phones for testing and for the scalability metric.

1) Correctness test: N clients each send one message; every client must
   receive every other client's message.
       python scripts/fake_clients.py 10

2) Scalability metric (Member A): for each number of clients, one sender
   sends 20 messages to "all"; every receiver records
   delay = receive time - message ts. Then the same for group chat with
   groups of 3 and 10 members. Prints a Markdown table; --save appends it
   to docs/results.md.
       python scripts/fake_clients.py --scale            (5, 10, 25, 50 clients)
       python scripts/fake_clients.py --scale --save

All fake clients run on the same machine as the clock, so "ts" and the
receive time come from one clock and the delay is exact.
"""
import asyncio
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import websockets

HOST = "localhost:3000"
URL = f"ws://{HOST}/ws"


def now_ms() -> float:
    return time.time() * 1000


def get_token(name: str) -> str | None:
    """Register or log in `name` when accounts are active; returns None if USE_DB=0."""
    body = json.dumps({"name": name, "password": "bot-password"}).encode()
    headers = {"Content-Type": "application/json"}
    for path in ("/api/register", "/api/login"):
        req = urllib.request.Request(f"http://{HOST}{path}", body, headers)
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read()).get("token")
        except urllib.error.HTTPError as err:
            if err.code == 409:
                continue
            raise
    return None


def hello_frame(name: str, token: str | None) -> str:
    auth = {"token": token} if token else {"from": name}
    return json.dumps({"v": 1, "type": "hello", **auth})


# ---------- 1) correctness test ----------

async def client(i: int, token: str | None, ready: asyncio.Barrier, received: list[int]) -> None:
    async with websockets.connect(URL) as ws:
        await ws.send(hello_frame(f"bot{i}", token))
        reply = json.loads(await ws.recv())  # server's "history" reply means we are registered
        assert reply.get("type") == "history", f"Handshake failed: {reply}"
        await ready.wait()  # wait until all bots are connected
        await ws.send(json.dumps({"v": 1, "type": "msg", "id": f"bot{i}-{time.time()}",
                                  "to": "all", "ts": int(now_ms()), "body": f"hi from bot{i}"}))
        try:
            while True:
                f = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
                if f["type"] == "msg" and f["from"] != f"bot{i}":  # skip the echo of our own message
                    received[i] += 1
        except asyncio.TimeoutError:
            pass


async def correctness(n: int) -> int:
    tokens = [get_token(f"bot{i}") for i in range(n)]
    received = [0] * n
    ready = asyncio.Barrier(n)
    await asyncio.gather(*(client(i, tokens[i], ready, received) for i in range(n)))
    print("messages received per client:", received, f"(expected {n - 1} each)")
    return 0 if all(r == n - 1 for r in received) else 1


# ---------- 2) scalability metric ----------

async def measure(n: int, to: str, names: list[str], count: int = 20) -> list[float]:
    """names[0] sends `count` messages to `to`; returns every receiver's delay in ms."""
    tokens = {name: get_token(name) for name in names}
    delays: list[float] = []
    ready = asyncio.Barrier(n)
    done = asyncio.Event()

    async def run(name: str) -> None:
        async with websockets.connect(URL, max_queue=None) as ws:
            await ws.send(hello_frame(name, tokens[name]))
            reply = json.loads(await ws.recv())
            assert reply.get("type") == "history", f"Handshake failed: {reply}"
            await ready.wait()
            if name == names[0]:
                for k in range(count):
                    await ws.send(json.dumps({"v": 1, "type": "msg", "id": f"{name}-{k}-{time.time()}",
                                              "to": to, "ts": now_ms(), "body": f"m{k}"}))
                    await asyncio.sleep(0.05)
                await asyncio.sleep(1)  # let the last messages arrive
                done.set()
                return
            while not done.is_set():
                try:
                    f = json.loads(await asyncio.wait_for(ws.recv(), timeout=0.2))
                except asyncio.TimeoutError:
                    continue
                if f["type"] == "msg" and f["from"] == names[0]:
                    delays.append(now_ms() - f["ts"])

    await asyncio.gather(*(run(x) for x in names))
    return delays


def create_group(name: str, members: list[str]) -> None:
    """Create a group as members[0] (token when accounts are on, plain name when USE_DB=0)."""
    token = get_token(members[0])
    body = {"name": name, "members": members, **({"token": token} if token else {"creator": members[0]})}
    req = urllib.request.Request(f"http://{HOST}/api/groups",
                                 json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    urllib.request.urlopen(req).read()


def row(label: str, expected: int, delays: list[float]) -> str:
    if not delays:
        return f"| {label} | {expected} | 0 | - | - | - |"
    return (f"| {label} | {expected} | {len(delays)} | {statistics.mean(delays):.1f} | "
            f"{statistics.median(delays):.1f} | {max(delays):.1f} |")


async def scale(save: bool) -> None:
    tag = int(time.time())
    lines = ["| Test | Expected deliveries | Received | Avg delay (ms) | Median (ms) | Worst (ms) |",
             "|---|---|---|---|---|---|"]
    for n in (5, 10, 25, 50):
        names = [f"s{tag}-{n}-{i}" for i in range(n)]
        d = await measure(n, "all", names)
        lines.append(row(f"{n} clients, public room", 20 * (n - 1), d))
        print(lines[-1])
    for size in (3, 10):
        names = [f"g{tag}-{size}-{i}" for i in range(size)]
        group = f"scale{tag}x{size}"
        create_group(group, names)
        d = await measure(size, f"group:{group}", names)
        lines.append(row(f"group of {size}", 20 * (size - 1), d))
        print(lines[-1])
    if save:
        out = Path(__file__).parent.parent / "docs" / "results.md"
        with out.open("a") as fh:
            fh.write(f"\n## Scalability ({time.strftime('%Y-%m-%d %H:%M')})\n\n" + "\n".join(lines) + "\n")
        print(f"saved to {out}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--scale" in args:
        asyncio.run(scale("--save" in args))
    else:
        sys.exit(asyncio.run(correctness(int(args[0]) if args else 4)))
