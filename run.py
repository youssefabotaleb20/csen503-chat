"""Start the server and print the address to open on the phones."""
import socket

import uvicorn

PORT = 3000
WS_PING_INTERVAL = 4
WS_PING_TIMEOUT = 4


def lan_ip() -> str:
    # Opening a UDP socket sends nothing; it only asks the OS which local IP it would use.
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    print(f"Open on the phones (same Wi-Fi): http://{lan_ip()}:{PORT}")
    print(f"Dashboard: http://localhost:{PORT}/dashboard.html")
    # 0.0.0.0 = listen on every network interface, so phones on the Wi-Fi can reach us.
    # Close a silent WebSocket in about 8 seconds so the dashboard
    # can show the updated connection count on its next one-second refresh.
    # timeout_graceful_shutdown: on Ctrl+C, wait at most 2 s for open connections.
    # Without it the server never stops while a phone holds an SSE stream open
    # (Protocol B), because that HTTP response is designed never to end.
    uvicorn.run("server.main:app", host="0.0.0.0", port=PORT,
                ws_ping_interval=WS_PING_INTERVAL, ws_ping_timeout=WS_PING_TIMEOUT,
                timeout_graceful_shutdown=2)
