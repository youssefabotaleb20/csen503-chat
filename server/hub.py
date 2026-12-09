"""
Delivery hub: the one place that knows who is online and sends messages out.

Plain words: the hub is the post office's sorting desk. Every protocol
(Protocol A over WebSocket, Protocol B over HTTP/SSE) hands it a message
with deliver(); the hub stores it, works out who should receive it, and
calls the "send function" each online device registered.

Why send functions instead of sockets? So the hub does not care which
protocol a device uses: a WebSocket client registers a function that
writes to its socket, an SSE client registers one that puts the message
in its stream queue. That is how a message sent over A reaches phones on B.
"""
import os
from collections import defaultdict
from typing import Awaitable, Callable

from . import metrics

# USE_DB=1 (default): SQLite database + accounts. USE_DB=0: in-memory list.
USE_DB = os.getenv("USE_DB", "1") != "0"
if USE_DB:
    from . import db
else:
    from . import store_memory as db

SendFn = Callable[[dict], Awaitable[None]]

# username -> set of send functions (one per open device/tab), so one user
# can be online on a phone and a laptop at the same time.
_online: dict[str, set[SendFn]] = defaultdict(set)


def register(user: str, send: SendFn) -> None:
    """Called by a protocol when a device of `user` connects."""
    _online[user].add(send)


def unregister(user: str, send: SendFn) -> None:
    """Called when that device disconnects. Other devices of the user stay online."""
    _online[user].discard(send)
    if not _online[user]:
        del _online[user]


def online_users() -> list[str]:
    return sorted(_online)


def device_count() -> int:
    return sum(len(s) for s in _online.values())


def receivers(msg: dict) -> set[str]:
    """Usernames that should get `msg` right now (the sender's other devices included)."""
    to = msg["to"]
    if to == "all":
        return set(_online)
    if to.startswith("group:"):
        return db.group_members(to[len("group:"):]) | {msg["from"]}
    return {to, msg["from"]}


async def deliver(msg: dict) -> int | None:
    """
    Store `msg`, then push it to every online device that should see it.
    Returns the new seq number, or None if this id was already delivered
    (a resend), in which case nothing is sent again: no duplicates.
    """
    seq = db.save_message(msg)
    if seq is None:
        metrics.m["duplicates_dropped"] += 1
        return None
    out = {**msg, "seq": seq}
    for user in receivers(msg):
        for send in list(_online.get(user, ())):
            # A dead device must never stop delivery to the others.
            try:
                await send(out)
            except Exception:
                metrics.m["errors"] += 1
    return seq
