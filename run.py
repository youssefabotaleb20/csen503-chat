"""Start the server and print the address to open on the phones."""
import socket

import uvicorn

PORT = 3000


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
    # Every 20 s the server pings each WebSocket; a phone that does not answer within
    # 20 s (screen locked, Wi-Fi lost) is closed, and main.py's finally-block cleans it up.
    # timeout_graceful_shutdown: on Ctrl+C, wait at most 2 s for open connections.
    # Without it the server never stops while a phone holds an SSE stream open
    # (Protocol B), because that HTTP response is designed never to end.
    uvicorn.run("server.main:app", host="0.0.0.0", port=PORT,
                ws_ping_interval=20, ws_ping_timeout=20,
                timeout_graceful_shutdown=2)
