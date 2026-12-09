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
| `server/protocols/http_sse.py` | Protocol B: HTTP POST to send + Server-Sent Events to receive | Member C |
| `client/sse.js` | browser side of Protocol B | Member C |
| `scripts/test_sse.py`, `scripts/compare_protocols.py` | Protocol B tests and the A vs B benchmark | Member C |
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
- Protocol B sends with an HTTP `POST /api/messages` (JSON body `id`, `to`, `body`, plus `token` or `from`) and returns `{"ack": id, "seq": n}`. The ACK has `seq: null` for a duplicate.
- Protocol B receives over `GET /api/stream`, a Server-Sent Events response that stays open. Each message is one event, `id: <seq>` plus `data: <message JSON>`. The `session` event carries the `store_id`, and `ready` marks the end of catch-up.
- Catch-up on Protocol B: the browser's `EventSource` reconnects by itself and sends the last event id in the `Last-Event-ID` header, so the server replays only `messages_after(that seq)`. A changed `store_id` (server restarted with an empty store) resets the cursor to 0.
- The stream sends a `: ping` comment every 15 s so idle connections aren't dropped by phones or routers.
- Both protocols call the same `hub.deliver()`, so a message sent over A reaches phones on B and the other way round. A WS/HTTP selector in the phone header switches protocol live.
- Protocol A replays visible history after the last received server sequence. The browser queues offline sends and retries with the original message ID until the server ACKs. The hub stores an ID once and ACKs a repeated send without delivering it again.

### 4. Additional features
- Feature 1: TODO.
- Feature 2: TODO.

### 5. Performance evaluation
| Metric | Setup | Result |
|---|---|---|
| Latency | 100 Protocol A messages, laptop loopback | 0.83 ms mean, 0.83 ms median, 1.89 ms worst. Phone Wi-Fi runs pending. See `docs/results.md`. |
| Protocol A vs B | 100 private messages, one at a time, sender to receiver, laptop loopback (`scripts/compare_protocols.py`, 3 runs) | WebSocket 0.23–0.29 ms avg vs HTTP/SSE 0.88–1.12 ms avg. Bytes for 100 messages: 42.1 KB vs 64.1 KB, of which 25.8 KB is HTTP headers. See `docs/results.md`. |
| Feature comparison | TODO | TODO |

### 6. Team
| Member | Responsibility |
|---|---|
| A (Youssef) | Server, transport, metrics, group chat |
| B (Yassin Darwish) | Protocol A and reliability |
| C (alymaherib) | Protocol B (HTTP + SSE) |
| D (abdullahelsaftawy) | UI, accounts, database |
