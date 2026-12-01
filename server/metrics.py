"""
Live server statistics, served as JSON at GET /metrics and shown on
/dashboard.html (refreshes every second).

Rates (per second) are recomputed by a background task once a second,
so every viewer of the dashboard sees the same numbers.
"""
import asyncio
import time

started_at = time.time()
m = {"active_connections": 0, "total_connections": 0, "messages_in": 0,
     "messages_out": 0, "bytes_in": 0, "bytes_out": 0, "errors": 0,
     "duplicates_dropped": 0, "ws_messages": 0, "sse_messages": 0}
rates = {"msgs_per_sec_in": 0, "msgs_per_sec_out": 0, "bytes_per_sec_in": 0, "bytes_per_sec_out": 0}


async def rate_loop() -> None:
    """Every second: rate = counter now - counter one second ago."""
    keys = {"msgs_per_sec_in": "messages_in", "msgs_per_sec_out": "messages_out",
            "bytes_per_sec_in": "bytes_in", "bytes_per_sec_out": "bytes_out"}
    last = {k: m[v] for k, v in keys.items()}
    while True:
        await asyncio.sleep(1)
        for k, v in keys.items():
            rates[k] = m[v] - last[k]
            last[k] = m[v]


def snapshot() -> dict:
    return {**m, **rates, "uptime_sec": round(time.time() - started_at)}
