"""
Temporary in-memory message store.

It has exactly the same function names as Member D's server/db.py (SQLite).
When db.py is merged, change ONE line in hub.py:
    from . import store_memory as db   ->   from . import db
Nothing else has to change, because both files follow the same contract.

Everything here is lost when the server restarts. That is fine for now,
and later it gives us the "database off" side of D's comparison metric.
"""
import itertools
from uuid import uuid4

STORE_ID = str(uuid4())

_messages: list[dict] = []           # every stored message, in seq order
_ids: set[str] = set()               # sender ids already stored -> duplicate check
_seq = itertools.count(1)            # 1, 2, 3, ... (the server's sequence number)
_groups: dict[str, set[str]] = {}    # group name -> member usernames


def save_message(msg: dict) -> int | None:
    """Store msg and return its new seq number, or None if its id was already stored."""
    if msg["id"] in _ids:
        return None
    _ids.add(msg["id"])
    seq = next(_seq)
    _messages.append({**msg, "seq": seq})
    return seq


def can_see(msg: dict, user: str) -> bool:
    """True if `user` is allowed to see `msg` (public, sent by/to them, or their group)."""
    to = msg["to"]
    if to == "all" or msg["from"] == user or to == user:
        return True
    if to.startswith("group:"):
        return user in _groups.get(to[len("group:"):], set())
    return False


def messages_after(seq: int, user: str) -> list[dict]:
    """All messages with seq > `seq` that `user` may see (used for catch-up)."""
    return [m for m in _messages if m["seq"] > seq and can_see(m, user)]


def create_group(name: str, members: list[str]) -> None:
    """Create (or replace) a group. Raises ValueError for a bad name."""
    if not name or ":" in name:
        raise ValueError("group name must be non-empty and contain no ':'")
    _groups[name] = set(members)


def group_members(name: str) -> set[str]:
    """Usernames in the group (empty set if it does not exist)."""
    return set(_groups.get(name, set()))


def groups_of(user: str) -> list[str]:
    """Names of the groups this user belongs to."""
    return sorted(g for g, members in _groups.items() if user in members)
