"""
Entry point: one laptop runs this (python run.py); every phone opens
http://<laptop-ip>:3000

Layers (for the report and the oral defense):
  - Network/link: laptop and phones on the same Wi-Fi; we bind 0.0.0.0 so
    the server is reachable on the laptop's LAN IP (printed at startup).
  - Transport: TCP, via HTTP (the page) and WebSocket (/ws, a long-lived TCP connection).
  - Application: Protocol A in protocols/custom.py and Protocol B in protocols/http_sse.py.

All delivery goes through hub.py, so this file only translates between
WebSocket frames and the hub.
"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from time import time_ns

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import hub, metrics
from .hub import db
from .protocols import custom as proto
from .protocols import http_sse

@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(metrics.rate_loop())  # start the per-second rate counter
    yield
    task.cancel()


app = FastAPI(title="CSEN503 Chat", lifespan=lifespan)
app.include_router(http_sse.router)


async def send(ws: WebSocket, frame: dict) -> None:
    """Encode and send one frame, counting it. Raises if the socket is dead."""
    data = proto.encode(frame)
    await ws.send_text(data)
    metrics.m["messages_out"] += 1
    metrics.m["bytes_out"] += len(data.encode())


@app.get("/metrics")
def get_metrics():
    return {**metrics.snapshot(), "online_users": hub.online_users(), "devices": hub.device_count()}


class Credentials(BaseModel):
    name: str
    password: str


def _clean_username(raw: str) -> str:
    name = raw.strip()
    if not name or len(name) > 20 or ":" in name or name == "all":
        raise HTTPException(400, "Username must be 1-20 characters, not 'all', and contain no ':'.")
    return name


@app.post("/api/register")
def register_account(creds: Credentials):
    """Feature 1 (accounts): create a user with a salted PBKDF2 hash and sign them in."""
    name = _clean_username(creds.name)
    if not creds.password:
        raise HTTPException(400, "Password cannot be empty.")
    if not hasattr(db, "create_user"):
        return {"name": name, "token": None}
    try:
        created = db.create_user(name, creds.password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not created:
        raise HTTPException(409, "Username already exists.")
    return {"name": name, "token": db.login(name, creds.password)}


@app.post("/api/login")
def login_account(creds: Credentials):
    """Feature 1 (accounts): verify password and return a random 16-byte hex session token."""
    name = _clean_username(creds.name)
    if not hasattr(db, "login"):
        return {"name": name, "token": None}
    token = db.login(name, creds.password)
    if not token:
        raise HTTPException(401, "Invalid username or password.")
    return {"name": name, "token": token}


@app.get("/api/users")
def list_users():
    """Known and online users so the phone UI can render one chat entry per user."""
    registered = db.list_users() if hasattr(db, "list_users") else []
    online = hub.online_users()
    return {"users": sorted(set(registered) | set(online)), "online": online}


def caller(token: str | None, user: str | None = None) -> str:
    """Who is making this HTTP request.

    With accounts on (USE_DB=1) the session token decides, so nobody can act
    as someone else. With USE_DB=0 there are no accounts, so the plain
    username is trusted, as everywhere else in that test mode."""
    lookup = getattr(db, "user_from_token", None)
    if lookup is not None:
        name = lookup(token) if token else None
        if not name:
            raise HTTPException(401, "Sign in with a valid session.")
        return name
    if not user or not user.strip():
        raise HTTPException(400, "user is required")
    return user.strip()[:20]


class NewGroup(BaseModel):
    name: str                   # e.g. "study"; messages to it use to = "group:study"
    members: list[str]          # usernames; the creator is always added
    token: str | None = None    # creator's session token (USE_DB=1)
    creator: str | None = None  # creator's username (USE_DB=0 only)


@app.post("/api/groups")
def create_group(g: NewGroup):
    """Feature 2 (group chat): create a group. hub.deliver then fans out
    every "group:<name>" message to these members only.

    Only a signed-in user can create a group, and they are always a member.
    An existing group can only be changed by one of its current members, so
    nobody can take over a group and read its history."""
    me = caller(g.token, g.creator)
    name = g.name.strip()
    members = sorted({m.strip() for m in g.members if m.strip()} | {me})
    if len(members) < 2:
        raise HTTPException(400, "a group needs at least 2 members")
    current = db.group_members(name)
    if current and me not in current:
        raise HTTPException(403, "only a member can change this group")
    try:
        db.create_group(name, members)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"name": name, "to": f"group:{name}", "members": members}


@app.get("/api/groups")
def list_groups(token: str | None = None, user: str | None = None):
    """The caller's own groups, with their members (for the chat list in the UI)."""
    me = caller(token, user)
    return [{"name": n, "to": f"group:{n}", "members": sorted(db.group_members(n))}
            for n in db.groups_of(me)]


@app.post("/api/logout")
def logout_account(body: dict):
    """Feature 1 (accounts): delete the session so the token stops working."""
    if hasattr(db, "logout") and isinstance(body.get("token"), str):
        db.logout(body["token"])
    return {"ok": True}


@app.websocket("/ws")
async def chat(ws: WebSocket):
    await ws.accept()
    metrics.m["active_connections"] += 1
    metrics.m["total_connections"] += 1
    user = None
    sent_seq = 0
    stream_lock = asyncio.Lock()
    store_id = getattr(db, "STORE_ID", "sqlite")

    async def push(msg: dict) -> None:
        nonlocal sent_seq
        async with stream_lock:
            if msg["seq"] <= sent_seq:
                return
            # Hub calls can overlap. Read in storage order before advancing the
            # cursor so a later notification cannot skip an earlier message.
            for stored in db.messages_after(sent_seq, user):
                await send(ws, {**stored, "type": "msg"})
                sent_seq = stored["seq"]

    print(f"[+] connection from {ws.client.host}")
    try:
        while True:
            event = await ws.receive()
            if event["type"] == "websocket.disconnect":
                break
            raw = event.get("text")
            metrics.m["messages_in"] += 1
            metrics.m["ws_messages"] += 1
            metrics.m["bytes_in"] += len(raw.encode() if raw is not None else event["bytes"])
            try:
                frame = proto.decode(raw)
                if frame["type"] == "hello":
                    if user is not None:
                        raise proto.ProtocolError("already_identified", "Use one hello per connection.")

                    token_lookup = getattr(db, "user_from_token", None)
                    if token_lookup is None:
                        if "token" in frame:
                            raise proto.ProtocolError("invalid_token", "Token login is unavailable.")
                        name = frame.get("from", "").strip()[:20]
                        name = name or f"guest{metrics.m['total_connections']}"
                    else:
                        token = frame.get("token")
                        name = token_lookup(token) if token else None
                        if not name:
                            raise proto.ProtocolError("invalid_token", "Sign in with a valid session.")

                    last_seq = frame.get("last_seq", 0)
                    reset = frame.get("store_id", store_id) != store_id
                    async with stream_lock:
                        user = name
                        sent_seq = 0 if reset else last_seq
                        hub.register(user, push)
                        history = db.messages_after(sent_seq, user)
                        await send(ws, {"type": "history", "body": history,
                                        "groups": db.groups_of(user), "store_id": store_id})
                        if history:
                            sent_seq = history[-1]["seq"]
                    continue

                if user is None:
                    raise proto.ProtocolError("hello_required", "Send hello first.", frame["id"])
                msg = {"id": frame["id"], "from": user, "to": frame["to"],
                       "ts": time_ns() // 1_000_000, "body": frame["body"]}
                seq = await hub.deliver(msg)
                await send(ws, {"type": "ack", "id": frame["id"], "seq": seq})
            except proto.ProtocolError as exc:
                metrics.m["errors"] += 1
                await send(ws, exc.frame)
    except WebSocketDisconnect:
        pass
    except Exception as e:  # anything unexpected only closes THIS client
        metrics.m["errors"] += 1
        print(f"[!] {user or 'unnamed'}: {e!r}")
    finally:
        # Graceful close: remove only this device; everyone else keeps going.
        metrics.m["active_connections"] -= 1
        if user:
            hub.unregister(user, push)
        print(f"[-] {user or 'unnamed'} disconnected")


# Serve the phone web app. Mounted last so /ws, /metrics and /api win.
app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "client", html=True), name="client")
