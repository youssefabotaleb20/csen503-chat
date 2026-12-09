"""Compare Protocol A (WebSocket) and Protocol B (HTTP/SSE)."""

import asyncio
import json
import math
import statistics
import time
import http.client

from urllib.parse import urlencode
from uuid import uuid4

import websockets

from test_sse import SSEClient, get_token


HOST = "127.0.0.1"
PORT = 3000

WS_URL = f"ws://{HOST}:{PORT}/ws"

MESSAGE_COUNT = 100
WARMUP_COUNT = 5
MESSAGE_BODY = "Performance benchmark message."

TIMEOUT = 10

RUN_ID = uuid4().hex[:8]


def json_bytes(data):
    return len(data.encode("utf-8"))


def ws_frame_overhead(size, masked):
    """Calculate WebSocket framing overhead."""

    overhead = 2

    if size >= 126 and size <= 65535:
        overhead += 2

    elif size > 65535:
        overhead += 8

    if masked:
        overhead += 4

    return overhead


def percentile(values, percent):
    ordered = sorted(values)

    index = math.ceil(
        len(ordered) * percent / 100
    ) - 1

    return ordered[max(0, index)]


def summarize(name, latencies, elapsed, sent,
              received, application_bytes,
              overhead_bytes):

    return {
        "protocol": name,
        "http_header_bytes": 0,
        "sent": sent,
        "received": received,
        "success_rate": received / sent * 100,
        "average_ms": statistics.mean(latencies),
        "median_ms": statistics.median(latencies),
        "p95_ms": percentile(latencies, 95),
        "min_ms": min(latencies),
        "max_ms": max(latencies),
        "elapsed_seconds": elapsed,
        "throughput": received / elapsed,
        "body_bytes": (
            sent * json_bytes(MESSAGE_BODY)
        ),
        "application_bytes": application_bytes,
        "overhead_bytes": overhead_bytes,
        "estimated_total_bytes": (
            application_bytes + overhead_bytes
        ),
    }


async def receive_ws(socket, kind, message_id=None):

    deadline = time.monotonic() + TIMEOUT

    while True:

        remaining = deadline - time.monotonic()

        if remaining <= 0:
            raise TimeoutError(
                f"Waiting for WebSocket {kind}"
            )

        raw = await asyncio.wait_for(
            socket.recv(),
            timeout=remaining,
        )

        frame = json.loads(raw)

        if frame.get("type") == kind:

            if (
                message_id is None
                or frame.get("id") == message_id
            ):
                return frame, raw


async def identify_ws(socket, username):
    token = get_token(username)
    auth = {"token": token} if token else {"from": username}
    hello = {
        "v": 1,
        "type": "hello",
        **auth,
        "last_seq": 0,
    }

    await socket.send(json.dumps(hello))

    await receive_ws(socket, "history")


async def benchmark_websocket():

    print("\nBenchmarking Protocol A: WebSocket")

    sender_name = f"ws-s-{RUN_ID}"
    receiver_name = f"ws-r-{RUN_ID}"

    latencies = []

    application_bytes = 0
    overhead_bytes = 0

    async with (
        websockets.connect(
            WS_URL,
            compression=None,
        ) as sender,

        websockets.connect(
            WS_URL,
            compression=None,
        ) as receiver,
    ):

        await identify_ws(sender, sender_name)
        await identify_ws(receiver, receiver_name)
        print(f"  Warming up with {WARMUP_COUNT} messages")
        for _ in range(WARMUP_COUNT):
            message_id = str(uuid4())
            frame = {
                "v": 1,
                "type": "msg",
                "id": message_id,
                "to": receiver_name,
                "body": MESSAGE_BODY,
            }
            await sender.send(json.dumps(frame))
            await receive_ws(
                receiver,
                "msg",
                message_id,
            )
            await receive_ws(
                sender,
                "ack",
                message_id,
            )
        benchmark_start = time.perf_counter()

        for number in range(1, MESSAGE_COUNT + 1):

            message_id = str(uuid4())

            frame = {
                "v": 1,
                "type": "msg",
                "id": message_id,
                "to": receiver_name,
                "body": MESSAGE_BODY,
            }

            raw = json.dumps(frame)

            started = time.perf_counter()

            await sender.send(raw)

            received, received_raw = await receive_ws(
                receiver,
                "msg",
                message_id,
            )

            ack, ack_raw = await receive_ws(
                sender,
                "ack",
                message_id,
            )
            latency = (
                time.perf_counter() - started
            ) * 1000

            latencies.append(latency)



            # The hub also delivers the message
            # back to the sending client.
            # That frame is consumed while waiting
            # for the acknowledgement.

            assert received["body"] == MESSAGE_BODY
            assert received["from"] == sender_name
            assert ack["id"] == message_id

            outgoing_size = json_bytes(raw)
            incoming_size = json_bytes(received_raw)
            ack_size = json_bytes(ack_raw)

            application_bytes += (
                outgoing_size
                + incoming_size
                + ack_size
            )

            overhead_bytes += (
                ws_frame_overhead(
                    outgoing_size,
                    masked=True,
                )
                + ws_frame_overhead(
                    incoming_size,
                    masked=False,
                )
                + ws_frame_overhead(
                    ack_size,
                    masked=False,
                )
            )

            if number % 20 == 0:
                print(
                    f"  {number}/{MESSAGE_COUNT} delivered"
                )

        elapsed = (
            time.perf_counter() - benchmark_start
        )

    return summarize(
        "WebSocket",
        latencies,
        elapsed,
        MESSAGE_COUNT,
        len(latencies),
        application_bytes,
        overhead_bytes,
    )


def benchmark_http_sse():

    print("\nBenchmarking Protocol B: HTTP/SSE")

    sender_name = f"ht-s-{RUN_ID}"
    receiver_name = f"ht-r-{RUN_ID}"
    sender_token = get_token(sender_name)
    sender_auth = {"token": sender_token} if sender_token else {"from": sender_name}

    latencies = []

    application_bytes = 0
    overhead_bytes = 0
    http_header_bytes = 0

    receiver = SSEClient(receiver_name)

    connection = http.client.HTTPConnection(
        HOST,
        PORT,
        timeout=TIMEOUT,
    )

    try:

        receiver.wait_for("ready")
        print(f"  Warming up with {WARMUP_COUNT} messages")
        for _ in range(WARMUP_COUNT):
            message_id = str(uuid4())
            payload = {
                "id": message_id,
                **sender_auth,
                "to": receiver_name,
                "body": MESSAGE_BODY,
            }
            raw = json.dumps(payload).encode("utf-8")
            connection.request(
                "POST",
                "/api/messages",
                body=raw,
                headers={
                    "Content-Type": "application/json",
                },
            )
            response = connection.getresponse()
            response_raw = response.read()
            assert response.status == 200
            assert json.loads(response_raw)["ack"] == message_id
            receiver.wait_for(
                "message",
                lambda m: m["id"] == message_id,
                timeout=TIMEOUT,
            )

        benchmark_start = time.perf_counter()

        for number in range(1, MESSAGE_COUNT + 1):

            message_id = str(uuid4())

            payload = {
                "id": message_id,
                **sender_auth,
                "to": receiver_name,
                "body": MESSAGE_BODY,
            }

            raw = json.dumps(payload).encode("utf-8")

            headers = {
                "Host": f"{HOST}:{PORT}",
                "Content-Type": "application/json",
                "Content-Length": str(len(raw)),
                "Accept-Encoding": "identity",
            }

            request_head = (
                "POST /api/messages HTTP/1.1\r\n"
                + "".join(
                    f"{key}: {value}\r\n"
                    for key, value in headers.items()
                )
                + "\r\n"
            )

            started = time.perf_counter()

            connection.request(
                "POST",
                "/api/messages",
                body=raw,
                headers=headers,
            )

            response = connection.getresponse()

            response_head = (
                f"HTTP/1.1 {response.status} "
                f"{response.reason}\r\n"
                + "".join(
                    f"{key}: {value}\r\n"
                    for key, value in response.getheaders()
                )
                + "\r\n"
            )

            response_raw = response.read()

            assert response.status == 200

            ack = json.loads(response_raw)

            received = receiver.wait_for(
                "message",
                lambda m: m["id"] == message_id,
                timeout=TIMEOUT,
            )

            latency = (
                time.perf_counter() - started
            ) * 1000

            latencies.append(latency)

            assert ack["ack"] == message_id
            assert received["body"] == MESSAGE_BODY
            assert received["seq"] == ack["seq"]

            event_json = json.dumps(received)

            event = (
                f"id: {received['seq']}\n"
                f"data: {event_json}\n\n"
            )

            event_size = json_bytes(event)

            application_bytes += (
                len(raw)
                + len(response_raw)
                + json_bytes(event_json)
            )

            # SSE framing plus HTTP chunk framing.
            chunk_overhead = (
                len(f"{event_size:x}") + 4
            )
            http_header_bytes += (
                json_bytes(request_head)
                + json_bytes(response_head)
            )
            overhead_bytes += (
                json_bytes(request_head)
                + json_bytes(response_head)
                + event_size
                - json_bytes(event_json)
                + chunk_overhead
            )

            if number % 20 == 0:
                print(
                    f"  {number}/{MESSAGE_COUNT} delivered"
                )

        elapsed = (
            time.perf_counter() - benchmark_start
        )

    finally:
        connection.close()
        receiver.close()

    results = summarize(
    "HTTP/SSE",
    latencies,
    elapsed,
    MESSAGE_COUNT,
    len(latencies),
    application_bytes,
    overhead_bytes,
)

    results["http_header_bytes"] = http_header_bytes

    return results


def print_results(ws, http):

    print("\n" + "=" * 70)
    print("PROTOCOL PERFORMANCE COMPARISON")
    print("=" * 70)

    rows = [
        ("Messages sent", "sent", 0),
        ("Messages received", "received", 0),
        ("Success rate (%)", "success_rate", 2),
        ("Average latency (ms)", "average_ms", 3),
        ("Median latency (ms)", "median_ms", 3),
        ("P95 latency (ms)", "p95_ms", 3),
        ("Minimum latency (ms)", "min_ms", 3),
        ("Maximum latency (ms)", "max_ms", 3),
        ("Elapsed time (s)", "elapsed_seconds", 3),
        ("Throughput (msg/s)", "throughput", 2),
        ("Message body bytes", "body_bytes", 0),
        ("Application bytes", "application_bytes", 0),
        ("Estimated overhead bytes", "overhead_bytes", 0),
        ("HTTP header bytes", "http_header_bytes", 0),
        ("Estimated total bytes", "estimated_total_bytes", 0),
    ]

    print(
        f"{'Metric':<30}"
        f"{'WebSocket':>18}"
        f"{'HTTP/SSE':>18}"
    )

    print("-" * 70)

    for label, key, decimals in rows:

        print(
            f"{label:<30}"
            f"{ws[key]:>18,.{decimals}f}"
            f"{http[key]:>18,.{decimals}f}"
        )

    print("=" * 70)


async def main():

    ws_results = await benchmark_websocket()

    http_results = await asyncio.to_thread(
        benchmark_http_sse
    )

    print_results(
        ws_results,
        http_results,
    )


if __name__ == "__main__":
    asyncio.run(main())