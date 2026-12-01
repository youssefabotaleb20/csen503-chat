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

Live server metrics: `http://localhost:3000/metrics`

## Folder structure

| Path | What it is | Owner |
|---|---|---|
| `run.py` | starts the server, prints the LAN address | Member A |
| `server/main.py` | FastAPI app: WebSocket endpoint, connection manager, fan-out | Member A |
| `server/metrics.py` | live statistics (connections, rates, bytes) | Member A |
| `server/protocols/custom.py` | Protocol A: our custom JSON protocol over WebSocket | Member B |
| `server/protocols/http_sse.py` | Protocol B: HTTP POST to send + Server-Sent Events to receive (to do) | Member C |
| `server/db.py` | accounts + message storage in SQLite (to do) | Member D |
| `client/` | phone web app (HTML/CSS/JS) | Member D (UI), B and C (protocol code) |
| `scripts/` | test and measurement scripts | everyone |
| `docs/` | protocol specs and measurement results | everyone |

## Design document (this README is printed as the 3-page PDF)

Fill each section with bullet points only, near the deadline.

### 1. Network and link layer
- TODO: Wi-Fi setup, how the phones find the server (laptop LAN IP, port 3000, bind 0.0.0.0).

### 2. Transport layer
- TODO: TCP via WebSocket; multiple simultaneous connections; graceful close; reconnect.

### 3. Application layer protocols
- Protocol A (custom): TODO, see `docs/protocol-spec.md`.
- Protocol B (HTTP + Server-Sent Events): TODO.
- How we avoid message loss and duplication: TODO.

### 4. Additional features
- Feature 1: TODO.
- Feature 2: TODO.

### 5. Performance evaluation
| Metric | Setup | Result |
|---|---|---|
| Latency | TODO | TODO |
| Protocol A vs B | TODO | TODO |
| Feature comparison | TODO | TODO |

### 6. Team
| Member | Responsibility |
|---|---|
| A (Youssef) | Server, transport, metrics, group chat |
| B | Protocol A and reliability |
| C | Protocol B (HTTP + SSE) |
| D | UI, accounts, database |
