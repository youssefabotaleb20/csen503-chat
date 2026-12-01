"""
Entry point: one laptop runs this (python run.py); every phone opens
http://<laptop-ip>:3000

Layers (for the report and the oral defense):
  - Network/link: laptop and phones on the same Wi-Fi; we bind 0.0.0.0 so
    the server is reachable on the laptop's LAN IP (printed at startup).
  - Transport: TCP, via HTTP (the page) and WebSocket (/ws, a long-lived TCP connection).
  - Application: Protocol A in protocols/custom.py. Protocol B is still TODO.
"""
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from . import metrics
from .protocols import custom as proto

app = FastAPI(title="CSEN503 Chat")

clients: dict[str, WebSocket] = {}  # username -> socket. TODO: one user on several devices
history: list[dict] = []            # in-memory log for catch-up. TODO: move to a database


async def send(ws: WebSocket, frame: dict) -> None:
    data = proto.encode(frame)
    try:
        await ws.send_text(data)
    except Exception:  # socket already closed: the close handler cleans up
        metrics.m["errors"] += 1
        return
    metrics.m["messages_out"] += 1
    metrics.m["bytes_out"] += len(data.encode())


@app.get("/metrics")
def get_metrics():
    return metrics.snapshot()


@app.websocket("/ws")
async def chat(ws: WebSocket):
    await ws.accept()
    metrics.m["active_connections"] += 1
    metrics.m["total_connections"] += 1
    user = None
    print(f"[+] connection from {ws.client.host}")
    try:
        while True:
            raw = await ws.receive_text()
            metrics.m["messages_in"] += 1
            metrics.m["bytes_in"] += len(raw.encode())
            try:
                f = proto.decode(raw)
            except proto.ProtocolError as e:
                metrics.m["errors"] += 1
                await send(ws, {"type": "error", "body": str(e)})
                continue

            if f["type"] == "hello":
                user = str(f.get("from") or "").strip()[:20] or f"guest{metrics.m['total_connections']}"
                clients[user] = ws
                # Catch-up: send everything this user is allowed to see.
                mine = [h for h in history if h["to"] in ("all", user) or h["from"] == user]
                await send(ws, {"type": "history", "body": mine})
                continue
            if user is None:
                await send(ws, {"type": "error", "body": "say hello first"})
                continue

            if f["type"] == "msg":
                msg = {"type": "msg", "id": f["id"], "from": user, "to": f.get("to") or "all",
                       "ts": f.get("ts"), "body": f["body"]}
                history.append(msg)
                await send(ws, {"type": "ack", "id": f["id"]})
                # Fan out: public room to everyone, private message to the receiver only.
                for name, sock in list(clients.items()):
                    if name != user and msg["to"] in ("all", name):
                        await send(sock, msg)
    except WebSocketDisconnect:
        pass
    finally:
        # Graceful close: remove only this client; everyone else keeps going.
        metrics.m["active_connections"] -= 1
        if user and clients.get(user) is ws:
            del clients[user]
        print(f"[-] {user or 'unnamed'} disconnected")


# Serve the phone web app. Mounted last so /ws and /metrics win.
app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "client", html=True), name="client")
