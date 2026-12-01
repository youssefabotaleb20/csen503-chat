"""
Protocol A: our custom application-layer protocol over WebSocket.

Every frame is one JSON object (one WebSocket message = one frame, so
WebSocket already does the framing for us). Fields:
    v     protocol version (always 1 for now)
    type  "hello" | "msg" | "ack" | "history" | "error"
    id    unique message id chosen by the SENDER (used to detect duplicates)
    from  sender username
    to    receiver username, or "all" for the public room
    ts    sender timestamp in ms (used to measure latency)
    body  the text (or a list of messages for "history")

TODO (Protocol A owner): write the full spec in docs/protocol-spec.md,
add server sequence numbers + ACK/resend so nothing is lost or duplicated.
"""
import json

VERSION = 1
TYPES = {"hello", "msg", "ack", "history", "error"}


class ProtocolError(Exception):
    """Raised when a frame breaks the protocol rules."""


def encode(frame: dict) -> str:
    """Turn a frame dict into the text sent on the wire."""
    return json.dumps({"v": VERSION, **frame})


def decode(raw: str) -> dict:
    """Parse and validate one incoming frame, or raise ProtocolError."""
    try:
        f = json.loads(raw)
    except json.JSONDecodeError:
        raise ProtocolError("not valid JSON")
    if not isinstance(f, dict) or f.get("v") != VERSION:
        raise ProtocolError("unsupported version")
    if f.get("type") not in TYPES:
        raise ProtocolError(f"unknown type {f.get('type')!r}")
    if f["type"] == "msg" and not (isinstance(f.get("id"), str) and isinstance(f.get("body"), str)):
        raise ProtocolError("msg needs string id and body")
    return f
