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
    print(f"Metrics: http://localhost:{PORT}/metrics")
    uvicorn.run("server.main:app", host="0.0.0.0", port=PORT)
