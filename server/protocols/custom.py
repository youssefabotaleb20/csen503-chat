"""Protocol A's JSON framing and validation. See docs/protocol-spec.md."""

import json

VERSION = 1
TYPES = {"hello", "msg", "ack", "history", "error"}
MAX_BODY_LENGTH = 1000


class ProtocolError(Exception):
    def __init__(self, code: str, body: str, message_id: str | None = None):
        super().__init__(body)
        self.frame = {"type": "error", "code": code, "body": body}
        if message_id:
            self.frame["id"] = message_id


def encode(frame: dict) -> str:
    """Turn a frame dict into the text sent on the wire."""
    return json.dumps({**frame, "v": VERSION})


def decode(raw: str | None) -> dict:
    """Validate a client-to-server text frame."""
    if raw is None:
        raise ProtocolError("invalid_frame", "Send a WebSocket text message.")
    try:
        frame = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ProtocolError("invalid_json", "Send a valid JSON object.") from exc

    if not isinstance(frame, dict):
        raise ProtocolError("invalid_fields", "Frame must be a JSON object.")
    if type(frame.get("v")) is not int or frame["v"] != VERSION:
        raise ProtocolError("unsupported_version", "Protocol version must be 1.")

    kind = frame.get("type")
    if not isinstance(kind, str) or kind not in TYPES:
        raise ProtocolError("unknown_type", "Unknown frame type.")
    if kind == "hello":
        last_seq = frame.get("last_seq", 0)
        if type(last_seq) is not int or not 0 <= last_seq <= 2**53 - 1:
            raise ProtocolError("invalid_fields", "last_seq must be a nonnegative safe integer.")
        if any(key in frame and not isinstance(frame[key], str)
               for key in ("store_id", "token", "from")):
            raise ProtocolError("invalid_fields", "store_id, token and from must be strings.")
        return frame
    if kind != "msg":
        raise ProtocolError("invalid_direction", "Clients may only send hello and msg.")

    message_id = frame.get("id")
    if not isinstance(message_id, str) or not message_id.strip():
        raise ProtocolError("invalid_fields", "id must be a nonempty string.")
    destination = frame.get("to")
    if not isinstance(destination, str) or not destination.strip() or destination == "group:":
        raise ProtocolError("invalid_fields", "to must name a recipient.", message_id)
    body = frame.get("body")
    if not isinstance(body, str):
        raise ProtocolError("invalid_fields", "body must be a string.", message_id)
    if len(body) > MAX_BODY_LENGTH:
        raise ProtocolError("body_too_long", "body exceeds 1,000 characters.", message_id)
    try:
        for value in (message_id, destination, body):
            value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ProtocolError("invalid_fields", "Text must contain valid Unicode.", message_id) from exc
    return frame
