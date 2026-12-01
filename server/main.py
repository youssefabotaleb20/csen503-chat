"""
Entry point: one laptop runs this (python run.py); every phone opens
http://<laptop-ip>:3000

Layers (for the report and the oral defense):
  - Network/link: laptop and phones on the same Wi-Fi; we bind 0.0.0.0 so
    the server is reachable on the laptop's LAN IP (printed at startup).
  - Transport: TCP, via HTTP (the page) and WebSocket (/ws, a long-lived TCP connection).
  - Application: Protocol A in protocols/custom.py. Protocol B is still TODO.

All delivery goes through hub.py, so this file only translates between
WebSocket frames and the hub.
"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import hub, metrics
from .hub import db
from .protocols import custom as proto

@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(metrics.rate_loop())  # start the per-second rate counter
    yield
    task.cancel()


app = FastAPI(title="CSEN503 Chat", lifespan=lifespan)


async def send(ws: WebSocket, frame: dict) -> None:
    """Encode and send one frame, counting it. Raises if the socket is dead."""
    data = proto.encode(frame)
    await ws.send_text(data)
    metrics.m["messages_out"] += 1
    metrics.m["bytes_out"] += len(data.encode())


@app.get("/metrics")
def get_metrics():
    return {**metrics.snapshot(), "online_users": hub.online_users(), "devices": hub.device_count()}


class NewGroup(BaseModel):
    name: str            # e.g. "study"; messages to it use to = "group:study"
    members: list[str]   # usernames; the creator should include themselves


@app.post("/api/groups")
def create_group(g: NewGroup):
    """Feature 2 (group chat): create a group. hub.deliver then fans out
    every "group:<name>" message to these members only."""
    members = sorted({m.strip() for m in g.members if m.strip()})
    if len(members) < 2:
        raise HTTPException(400, "a group needs at least 2 members")
    try:
        db.create_group(g.name.strip(), members)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"name": g.name.strip(), "to": f"group:{g.name.strip()}", "members": members}


@app.get("/api/groups")
def list_groups(user: str):
    """Groups `user` belongs to, with their members (for the chat list in the UI)."""
    return [{"name": n, "to": f"group:{n}", "members": sorted(db.group_members(n))}
            for n in db.groups_of(user)]


@app.websocket("/ws")
async def chat(ws: WebSocket):
    await ws.accept()
    metrics.m["active_connections"] += 1
    metrics.m["total_connections"] += 1
    user = None

    async def push(msg: dict) -> None:
        """This device's send function, registered with the hub."""
        await send(ws, {**msg, "type": "msg"})

    print(f"[+] connection from {ws.client.host}")
    try:
        while True:
            raw = await ws.receive_text()
            metrics.m["messages_in"] += 1
            metrics.m["ws_messages"] += 1
            metrics.m["bytes_in"] += len(raw.encode())
            try:
                f = proto.decode(raw)
            except proto.ProtocolError as e:
                metrics.m["errors"] += 1
                await send(ws, {"type": "error", "body": str(e)})
                continue

            if f["type"] == "hello":
                if user:  # a second hello on the same socket: re-register cleanly
                    hub.unregister(user, push)
                user = str(f.get("from") or "").strip()[:20] or f"guest{metrics.m['total_connections']}"
                hub.register(user, push)
                # Catch-up: everything this user may see. TODO (Member B): use f["last_seq"].
                await send(ws, {"type": "history", "body": db.messages_after(0, user),
                                "groups": db.groups_of(user)})
                continue
            if user is None:
                await send(ws, {"type": "error", "body": "say hello first"})
                continue

            if f["type"] == "msg":
                msg = {"id": f["id"], "from": user, "to": f.get("to") or "all",
                       "ts": f.get("ts"), "body": f["body"]}
                seq = await hub.deliver(msg)
                # ACK even for a duplicate, so the sender stops resending.
                await send(ws, {"type": "ack", "id": f["id"], "seq": seq})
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
