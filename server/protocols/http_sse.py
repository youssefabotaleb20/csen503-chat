"""Protocol B: HTTP POST and Server-Sent Events."""

import asyncio
import json
from time import time_ns

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from .. import hub, metrics
from ..hub import db


router = APIRouter()

HEARTBEAT_INTERVAL = 15
MAX_BODY_LENGTH = 1000
MAX_SEQUENCE = 2**53 - 1


def identify_user(token=None, username=None):
    """Identify the sender using the current storage system."""

    token_lookup = getattr(db, "user_from_token", None)

    if token_lookup is not None:
        user = token_lookup(token) if token else None

        if not user:
            raise HTTPException(401, "Invalid token")

        return user

    # Temporary username-based identification until accounts exist.
    if token is not None:
        raise HTTPException(401, "Token login is unavailable")

    if not isinstance(username, str) or not username.strip():
        raise HTTPException(400, "Username is required")

    return username.strip()[:20]


def validate_message(data):
    """Validate an incoming HTTP message."""

    if not isinstance(data, dict):
        raise HTTPException(400, "Expected a JSON object")

    message_id = data.get("id")
    destination = data.get("to")
    body = data.get("body")

    if not isinstance(message_id, str) or not message_id.strip():
        raise HTTPException(400, "Invalid message ID")

    if (
        not isinstance(destination, str)
        or not destination.strip()
        or destination == "group:"
    ):
        raise HTTPException(400, "Invalid destination")

    if not isinstance(body, str):
        raise HTTPException(400, "Message body must be text")

    if len(body) > MAX_BODY_LENGTH:
        raise HTTPException(400, "Message exceeds 1000 characters")

    try:
        for value in (message_id, destination, body):
            value.encode("utf-8")
    except UnicodeEncodeError:
        raise HTTPException(400, "Invalid Unicode text")


@router.post("/api/messages")
async def post_message(request: Request):
    """Receive a message through HTTP POST."""

    raw = await request.body()

    metrics.m["messages_in"] += 1
    metrics.m["sse_messages"] += 1
    metrics.m["bytes_in"] += len(raw)

    try:
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            raise HTTPException(400, "Invalid JSON")

        validate_message(data)

        token = data.get("token")

        if token is not None and not isinstance(token, str):
            raise HTTPException(400, "Invalid token format")

        user = identify_user(token, data.get("from"))

        msg = {
            "id": data["id"],
            "from": user,
            "to": data["to"],
            "ts": time_ns() // 1_000_000,
            "body": data["body"],
        }

        seq = await hub.deliver(msg)

        response = {"ack": msg["id"], "seq": seq}

        metrics.m["messages_out"] += 1
        metrics.m["bytes_out"] += len(
            json.dumps(response, separators=(",", ":")).encode()
        )

        return response

    except HTTPException:
        metrics.m["errors"] += 1
        raise


def encode_event(message):
    """Convert a stored message into SSE format."""

    return (
        f"id: {message['seq']}\n"
        f"data: {json.dumps(message)}\n\n"
    )


def count_event(event):
    """Record outgoing SSE application data."""

    metrics.m["messages_out"] += 1
    metrics.m["bytes_out"] += len(event.encode("utf-8"))

    return event


@router.get("/api/stream")
async def stream_messages(
    request: Request,
    token: str | None = None,
    user: str | None = None,
    last_seq: int = 0,
    store_id: str | None = None,
):
    """Keep an HTTP connection open for incoming messages."""

    username = identify_user(token, user)

    current_store = getattr(db, "STORE_ID", "sqlite")

    # EventSource sends this header when automatically reconnecting.
    cursor = request.headers.get("Last-Event-ID", str(last_seq))

    try:
        cursor = int(cursor)

        if not 0 <= cursor <= MAX_SEQUENCE:
            raise ValueError

    except ValueError:
        raise HTTPException(400, "Invalid Last-Event-ID")

    # The temporary message store starts again after a server restart.
    if store_id is not None and store_id != current_store:
        cursor = 0

    async def event_generator():
        sent_seq = cursor

        queue = asyncio.Queue(maxsize=1)

        async def push(message):
            # A notification tells the stream to read new stored messages.
            # One pending notification is enough.
            if queue.empty():
                queue.put_nowait(message)

        hub.register(username, push)

        metrics.m["active_connections"] += 1
        metrics.m["total_connections"] += 1

        try:
            # Tell the browser which storage generation it is using.
            metadata = json.dumps({"store_id": current_store})

            reset_id = "id:\n" if (
                store_id is not None and store_id != current_store
            ) else ""

            yield count_event(
                f"{reset_id}event: session\ndata: {metadata}\n\n"
            )

            # Replay messages missed while disconnected.
            for message in db.messages_after(sent_seq, username):
                sent_seq = message["seq"]
                yield count_event(encode_event(message))

            # Tell the browser that initial catch-up is complete.
            yield count_event("event: ready\ndata: {}\n\n")

            while True:
                try:
                    await asyncio.wait_for(
                        queue.get(),
                        timeout=HEARTBEAT_INTERVAL,
                    )

                except asyncio.TimeoutError:
                    heartbeat = ": ping\n\n"

                    metrics.m["bytes_out"] += len(
                        heartbeat.encode()
                    )

                    yield heartbeat

                # Read in storage order to avoid skipping messages
                # when multiple clients send simultaneously.
                for message in db.messages_after(sent_seq, username):
                    sent_seq = message["seq"]
                    yield count_event(encode_event(message))

        finally:
            hub.unregister(username, push)
            metrics.m["active_connections"] -= 1

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )