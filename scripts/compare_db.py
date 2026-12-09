"""
Compare Database Off (USE_DB=0, in-memory list) vs Database On (USE_DB=1, SQLite)
for 1,000 stored messages (Member D performance metric).

Measures:
  1) Live delivery delay across 1,000 messages (mean, median, p95, worst in ms)
  2) History load time when a new device connects (last_seq=0) and loads all
     1,000 stored messages (mean, median, worst over 20 reconnects in ms)

Usage:
    python scripts/compare_db.py
"""
import asyncio
import json
import math
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

import websockets

MESSAGE_COUNT = 1000
HISTORY_TRIALS = 20
BODY_TEXT = "Benchmark message payload for 1,000-message storage comparison."


def percentile(values: list[float], p: int) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(len(ordered) * p / 100) - 1)
    return ordered[idx]


def wait_for_server(host: str, port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"Server on {host}:{port} did not start within {timeout}s")


def register_or_guest(base_url: str, name: str) -> dict:
    """Return hello auth fields ({'token': ...} when USE_DB=1, {'from': ...} when USE_DB=0)."""
    payload = json.dumps({"name": name, "password": "bench-password"}).encode()
    req = urllib.request.Request(
        f"{base_url}/api/register",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        token = json.loads(resp.read()).get("token")
    return {"token": token} if token else {"from": name}


async def benchmark_mode(use_db: bool, port: int) -> dict:
    host = "127.0.0.1"
    base_url = f"http://{host}:{port}"
    ws_url = f"ws://{host}:{port}/ws"
    repo_root = Path(__file__).parent.parent

    tmp_dir = tempfile.TemporaryDirectory()
    db_file = Path(tmp_dir.name) / "bench.db"

    env = {
        **os.environ,
        "USE_DB": "1" if use_db else "0",
        "CHAT_DB": str(db_file),
        "NO_PROXY": "localhost,127.0.0.1",
        "no_proxy": "localhost,127.0.0.1",
    }

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "server.main:app",
            "--host",
            host,
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=repo_root,
        env=env,
    )

    try:
        wait_for_server(host, port)
        sender_auth = register_or_guest(base_url, "sender")
        receiver_auth = register_or_guest(base_url, "receiver")
        reader_auth = register_or_guest(base_url, "newdevice")

        delivery_delays: list[float] = []

        async with (
            websockets.connect(ws_url, max_size=10_000_000) as sender,
            websockets.connect(ws_url, max_size=10_000_000) as receiver,
        ):
            await sender.send(json.dumps({"v": 1, "type": "hello", **sender_auth, "last_seq": 0}))
            assert json.loads(await sender.recv())["type"] == "history"

            await receiver.send(json.dumps({"v": 1, "type": "hello", **receiver_auth, "last_seq": 0}))
            assert json.loads(await receiver.recv())["type"] == "history"

            # 1) Measure live delivery delay while storing 1,000 messages
            for i in range(MESSAGE_COUNT):
                mid = f"msg-{i}-{uuid4().hex[:8]}"
                raw = json.dumps({"v": 1, "type": "msg", "id": mid, "to": "all", "body": BODY_TEXT})
                t0 = time.perf_counter()
                await sender.send(raw)

                while True:
                    frame = json.loads(await receiver.recv())
                    if frame.get("type") == "msg" and frame.get("id") == mid:
                        break
                delivery_delays.append((time.perf_counter() - t0) * 1000)

                while True:
                    ack = json.loads(await sender.recv())
                    if ack.get("type") == "ack" and ack.get("id") == mid:
                        break

        # 2) Measure history load time for all 1,000 stored messages on a new device
        history_times: list[float] = []
        for _ in range(HISTORY_TRIALS):
            async with websockets.connect(ws_url, max_size=10_000_000) as reader:
                hello = json.dumps({"v": 1, "type": "hello", **reader_auth, "last_seq": 0})
                t0 = time.perf_counter()
                await reader.send(hello)
                hist = json.loads(await reader.recv())
                elapsed_ms = (time.perf_counter() - t0) * 1000
                assert hist["type"] == "history"
                assert len(hist["body"]) == MESSAGE_COUNT, (
                    f"Expected {MESSAGE_COUNT} messages, got {len(hist['body'])}"
                )
                history_times.append(elapsed_ms)

        db_bytes = db_file.stat().st_size if use_db and db_file.exists() else 0
        return {
            "mode": "SQLite (USE_DB=1)" if use_db else "In-memory (USE_DB=0)",
            "stored": MESSAGE_COUNT,
            "delivery_mean": statistics.mean(delivery_delays),
            "delivery_median": statistics.median(delivery_delays),
            "delivery_p95": percentile(delivery_delays, 95),
            "delivery_worst": max(delivery_delays),
            "history_mean": statistics.mean(history_times),
            "history_median": statistics.median(history_times),
            "history_worst": max(history_times),
            "disk_kb": db_bytes / 1024,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        tmp_dir.cleanup()


async def main() -> None:
    os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    os.environ["no_proxy"] = "localhost,127.0.0.1"

    print(f"Benchmarking {MESSAGE_COUNT} messages with USE_DB=0 (in-memory list)...")
    mem = await benchmark_mode(use_db=False, port=3010)

    print(f"Benchmarking {MESSAGE_COUNT} messages with USE_DB=1 (SQLite WAL)...")
    sql = await benchmark_mode(use_db=True, port=3011)

    print("\n" + "=" * 72)
    print(f"DATABASE OFF vs ON ({MESSAGE_COUNT} STORED MESSAGES)")
    print("=" * 72)
    rows = [
        ("Stored messages verified", f"{mem['stored']}", f"{sql['stored']}"),
        ("Delivery delay mean (ms)", f"{mem['delivery_mean']:.2f}", f"{sql['delivery_mean']:.2f}"),
        ("Delivery delay median (ms)", f"{mem['delivery_median']:.2f}", f"{sql['delivery_median']:.2f}"),
        ("Delivery delay p95 (ms)", f"{mem['delivery_p95']:.2f}", f"{sql['delivery_p95']:.2f}"),
        ("Delivery delay worst (ms)", f"{mem['delivery_worst']:.2f}", f"{sql['delivery_worst']:.2f}"),
        ("1,000-msg history load mean (ms)", f"{mem['history_mean']:.2f}", f"{sql['history_mean']:.2f}"),
        ("1,000-msg history load median (ms)", f"{mem['history_median']:.2f}", f"{sql['history_median']:.2f}"),
        ("1,000-msg history load worst (ms)", f"{mem['history_worst']:.2f}", f"{sql['history_worst']:.2f}"),
        ("SQLite file size (KB)", "0 (RAM only)", f"{sql['disk_kb']:.1f} KB"),
        ("Survives server restart", "No", "Yes"),
    ]
    print(f"{'Metric':<36}{'USE_DB=0 (Memory)':>18}{'USE_DB=1 (SQLite)':>18}")
    print("-" * 72)
    for label, v0, v1 in rows:
        print(f"{label:<36}{v0:>18}{v1:>18}")
    print("=" * 72)


if __name__ == "__main__":
    asyncio.run(main())
