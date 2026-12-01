"""
Live server statistics, served as JSON at GET /metrics.
TODO (server owner): a small dashboard page, per-client stats,
and per-protocol counters for the protocol comparison.
"""
import time

started_at = time.time()
m = {"active_connections": 0, "total_connections": 0, "messages_in": 0,
     "messages_out": 0, "bytes_in": 0, "bytes_out": 0, "errors": 0,
     "duplicates_dropped": 0, "ws_messages": 0, "sse_messages": 0}
_last = {"t": time.time(), "in": 0, "out": 0, "rate_in": 0.0, "rate_out": 0.0}


def snapshot() -> dict:
    """Current counters plus messages/second since the previous call (if >= 1 s ago)."""
    now = time.time()
    dt = now - _last["t"]
    if dt >= 1:
        _last["rate_in"] = round((m["messages_in"] - _last["in"]) / dt, 2)
        _last["rate_out"] = round((m["messages_out"] - _last["out"]) / dt, 2)
        _last.update(t=now, **{"in": m["messages_in"], "out": m["messages_out"]})
    return {**m, "msgs_per_sec_in": _last["rate_in"], "msgs_per_sec_out": _last["rate_out"],
            "uptime_sec": round(now - started_at)}
