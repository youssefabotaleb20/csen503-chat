"""
SQLite storage for accounts, sessions, groups, and messages (Member D).

Implements the exact same contract as store_memory.py, plus user accounts:
  - save_message(msg) -> seq | None   (UNIQUE id prevents duplicate messages)
  - messages_after(seq, user)         (history & reconnect catch-up)
  - create_user(name, pw), login(name, pw) -> token, user_from_token(token)
  - create_group(name, members), group_members(name), groups_of(user)
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
from pathlib import Path

DB_PATH = Path(os.getenv("CHAT_DB", Path(__file__).parent.parent / "chat.db"))
PBKDF2_ROUNDS = 100_000

# One connection in WAL mode guarded by a lock so FastAPI threads stay safe.
_lock = threading.Lock()
_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_conn.execute("PRAGMA journal_mode=WAL")
_conn.execute("PRAGMA synchronous=NORMAL")

_conn.executescript(
    """
    CREATE TABLE IF NOT EXISTS users (
        name TEXT PRIMARY KEY,
        pw_hash BLOB NOT NULL,
        salt BLOB NOT NULL
    );

    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        name TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS messages (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT UNIQUE NOT NULL,
        frm TEXT NOT NULL,
        to_ TEXT NOT NULL,
        ts INTEGER NOT NULL,
        body TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS groups (
        name TEXT PRIMARY KEY
    );

    CREATE TABLE IF NOT EXISTS group_members (
        group_name TEXT NOT NULL,
        user TEXT NOT NULL,
        PRIMARY KEY (group_name, user)
    );

    CREATE INDEX IF NOT EXISTS idx_group_members_user
        ON group_members(user);

    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """
)


def _init_store_id() -> str:
    """Keep a persistent ID for this SQLite file so clients detect DB resets."""
    with _lock, _conn:
        row = _conn.execute(
            "SELECT value FROM meta WHERE key = 'store_id'"
        ).fetchone()
        if row:
            return row[0]
        sid = f"sqlite-{secrets.token_hex(6)}"
        _conn.execute(
            "INSERT INTO meta (key, value) VALUES ('store_id', ?)", (sid,)
        )
        return sid


STORE_ID = _init_store_id()


# ---------- 1) Messages & deduplication ----------

def save_message(msg: dict) -> int | None:
    """Store msg and return its new seq (1, 2, 3...), or None if id is a duplicate."""
    try:
        with _lock, _conn:
            cur = _conn.execute(
                "INSERT INTO messages (id, frm, to_, ts, body) VALUES (?, ?, ?, ?, ?)",
                (msg["id"], msg["from"], msg["to"], msg["ts"], msg["body"]),
            )
            return cur.lastrowid
    except sqlite3.IntegrityError:
        # id is TEXT UNIQUE: if the sender retries an already-stored message,
        # SQLite rejects the duplicate and we return None.
        return None


def messages_after(seq: int, user: str) -> list[dict]:
    """Return all messages with seq > `seq` that `user` is allowed to see."""
    with _lock:
        rows = _conn.execute(
            """
            SELECT seq, id, frm, to_, ts, body
            FROM messages
            WHERE seq > ?
              AND (
                to_ = 'all'
                OR frm = ?
                OR to_ = ?
                OR (
                  substr(to_, 1, 6) = 'group:'
                  AND substr(to_, 7) IN (
                      SELECT group_name FROM group_members WHERE user = ?
                  )
                )
              )
            ORDER BY seq ASC
            """,
            (seq, user, user, user),
        ).fetchall()
    return [
        {"seq": r[0], "id": r[1], "from": r[2], "to": r[3], "ts": r[4], "body": r[5]}
        for r in rows
    ]


# ---------- 2) Accounts & sessions ----------

def _hash_password(pw: str, salt: bytes) -> bytes:
    """Hash password with PBKDF2-HMAC-SHA256 (100,000 iterations) + 16-byte salt."""
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, PBKDF2_ROUNDS)


def create_user(name: str, pw: str) -> bool:
    """Register a user with a salted password hash. Returns False if name exists."""
    name = name.strip()
    if not name or len(name) > 20 or ":" in name or name == "all":
        raise ValueError("Username must be 1-20 characters, not 'all', and contain no ':'.")
    if not pw:
        raise ValueError("Password cannot be empty.")

    salt = os.urandom(16)
    pw_hash = _hash_password(pw, salt)
    try:
        with _lock, _conn:
            _conn.execute(
                "INSERT INTO users (name, pw_hash, salt) VALUES (?, ?, ?)",
                (name, pw_hash, salt),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def login(name: str, pw: str) -> str | None:
    """Verify password and create a random session token, or return None."""
    name = name.strip()
    with _lock:
        row = _conn.execute(
            "SELECT pw_hash, salt FROM users WHERE name = ?", (name,)
        ).fetchone()
    if not row:
        return None

    stored_hash, salt = row
    if not hmac.compare_digest(_hash_password(pw, salt), stored_hash):
        return None

    token = secrets.token_hex(16)
    with _lock, _conn:
        _conn.execute(
            "INSERT INTO sessions (token, name) VALUES (?, ?)", (token, name)
        )
    return token


def user_from_token(token: str | None) -> str | None:
    """Look up which username owns a session token (or None if invalid)."""
    if not token:
        return None
    with _lock:
        row = _conn.execute(
            "SELECT name FROM sessions WHERE token = ?", (token,)
        ).fetchone()
    return row[0] if row else None


def logout(token: str) -> None:
    """Delete a session token so it can no longer be used (log out)."""
    with _lock, _conn:
        _conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def list_users() -> list[str]:
    """All registered usernames, sorted alphabetically (for the UI chat list)."""
    with _lock:
        rows = _conn.execute("SELECT name FROM users ORDER BY name ASC").fetchall()
    return [r[0] for r in rows]


# ---------- 3) Groups ----------

def create_group(name: str, members: list[str]) -> None:
    """Create (or update) a group and its member list."""
    if not name or ":" in name:
        raise ValueError("group name must be non-empty and contain no ':'")
    unique_members = sorted({m.strip() for m in members if m.strip()})
    with _lock, _conn:
        _conn.execute("INSERT OR REPLACE INTO groups (name) VALUES (?)", (name,))
        _conn.execute("DELETE FROM group_members WHERE group_name = ?", (name,))
        _conn.executemany(
            "INSERT INTO group_members (group_name, user) VALUES (?, ?)",
            [(name, m) for m in unique_members],
        )


def group_members(name: str) -> set[str]:
    """Set of usernames belonging to `name` (empty set if unknown)."""
    with _lock:
        rows = _conn.execute(
            "SELECT user FROM group_members WHERE group_name = ?", (name,)
        ).fetchall()
    return {r[0] for r in rows}


def groups_of(user: str) -> list[str]:
    """Sorted list of group names that `user` belongs to."""
    with _lock:
        rows = _conn.execute(
            "SELECT group_name FROM group_members WHERE user = ? ORDER BY group_name ASC",
            (user,),
        ).fetchall()
    return [r[0] for r in rows]
