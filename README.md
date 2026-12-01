# CSEN503 Real-Time Chat

A laptop runs the server and each team member's phone is a client (mobile web page) on the same Wi-Fi.

## Run it

Needs Python 3.11 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py                      # prints http://<laptop-ip>:3000, open it on every phone
python scripts/fake_clients.py 10  # test: 10 fake clients, checks everyone receives every message
```

Live server dashboard: `http://localhost:3000/dashboard.html` (raw JSON at `/metrics`)
Scalability metric: `python scripts/fake_clients.py --scale --save`

## Folder structure

| Path | What it is | Owner |
|---|---|---|
| `run.py` | starts the server, prints the LAN address | Member A |
| `server/main.py` | FastAPI app: WebSocket endpoint, group API | Member A |
| `server/hub.py` | who is online, delivery to every receiver on any protocol | Member A |
| `server/store_memory.py` | temporary in-memory store (same functions as `db.py`) | Member A |
| `server/metrics.py` | live statistics (connections, rates, bytes) | Member A |
| `client/dashboard.html` | live server dashboard | Member A |
| `server/protocols/custom.py` | Protocol A: our custom JSON protocol over WebSocket | Member B |
| `server/protocols/http_sse.py` | Protocol B: HTTP POST to send + Server-Sent Events to receive (to do) | Member C |
| `server/db.py` | accounts + message storage in SQLite (to do) | Member D |
| `client/` | phone web app (HTML/CSS/JS) | Member D (UI), B and C (protocol code) |
| `scripts/` | test and measurement scripts | everyone |
| `docs/` | protocol specs and measurement results | everyone |

## Design document (this README is printed as the 3-page PDF)

Fill each section with bullet points only, near the deadline.

### 1. Network and link layer
- Laptop (server) and all phones join one Wi-Fi network (a phone hotspot if the venue Wi-Fi blocks device-to-device traffic).
- Link layer: Wi-Fi (802.11); each device gets a private IPv4 address from the access point's DHCP.
- The server binds to `0.0.0.0:3000` (all interfaces), and `run.py` prints the laptop's LAN IP for the phones to open.
- Phones need no install: they load the client page over HTTP from the same address.

### 2. Transport layer
- Everything runs over TCP: HTTP for the page and API, and one long-lived WebSocket (`/ws`) per open device.
- Many simultaneous clients: FastAPI/uvicorn handles each connection as its own async task.
- `server/hub.py` maps each username to a set of send functions, so one user can be online on several devices, and both protocols share one delivery path.
- Bi-directional: each client sends frames up the socket, and the hub pushes frames down every receiver's socket.
- Graceful close: on disconnect or any error, only that device is unregistered; every send is wrapped so one dead socket can't stop delivery to others.
- Dead phones (locked screen, lost Wi-Fi): the server pings each socket every 20 s and closes it after 20 s without a reply.
- Monitoring: `/metrics` (JSON) and `/dashboard.html` (refreshes every second) show active connections, online users, msgs/s, bytes/s, per-protocol counts, duplicates dropped and errors.

### 3. Application layer protocols
- Protocol A sends one versioned JSON frame per WebSocket text message. The five frame types are `hello`, `msg`, `history`, `ack`, and `error`. See `docs/protocol-spec.md` for examples.
- Protocol B (HTTP + Server-Sent Events): TODO.
- Protocol A replays visible history after the last received server sequence. The browser queues offline sends and retries with the original message ID until the server ACKs. The hub stores an ID once and ACKs a repeated send without delivering it again.

### 4. Additional features
- Feature 1: TODO.
- Feature 2: TODO.

### 5. Performance evaluation
| Metric | Setup | Result |
|---|---|---|
| Latency | 100 Protocol A messages, laptop loopback | 0.83 ms mean, 0.83 ms median, 1.89 ms worst. Phone Wi-Fi runs pending. See `docs/results.md`. |
| Protocol A vs B | TODO | TODO |
| Feature comparison | TODO | TODO |

### 6. Team
| Member | Responsibility |
|---|---|
| A (Youssef) | Server, transport, metrics, group chat |
| B (Yassin Darwish) | Protocol A and reliability |
| C | Protocol B (HTTP + SSE) |
| D | UI, accounts, database |
