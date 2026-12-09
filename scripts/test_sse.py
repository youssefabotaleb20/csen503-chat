"""Automated correctness tests for Protocol B."""

import json
import queue
import threading
import time
import urllib.request
import urllib.error
from uuid import uuid4


BASE_URL = "http://localhost:3000"
TIMEOUT = 5

RUN_ID = uuid4().hex[:8]

SENDER = f"sender-{RUN_ID}"
RECEIVER = f"receiver-{RUN_ID}"
OBSERVER = f"observer-{RUN_ID}"

_TOKENS: dict[str, str | None] = {}


def get_token(username: str) -> str | None:
    """Register or sign in `username` when accounts are active; None when USE_DB=0."""
    if username in _TOKENS:
        return _TOKENS[username]
    body = json.dumps({"name": username, "password": "test-password"}).encode("utf-8")
    for path in ("/api/register", "/api/login"):
        req = urllib.request.Request(
            BASE_URL + path,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                tok = json.loads(resp.read()).get("token")
                _TOKENS[username] = tok
                return tok
        except urllib.error.HTTPError as err:
            if err.code == 409:
                continue
            raise
    _TOKENS[username] = None
    return None


def post_message(data):
    """Send a JSON message and return the HTTP response."""

    request = urllib.request.Request(
        BASE_URL + "/api/messages",
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(
            request, timeout=TIMEOUT
        ) as response:
            return response.status, json.loads(response.read())

    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def make_message(body, to="all"):
    """Create a message with a unique ID."""
    token = get_token(SENDER)
    auth = {"token": token} if token else {"from": SENDER}
    return {
        "id": str(uuid4()),
        **auth,
        "to": to,
        "body": body,
    }


class SSEClient:
    """Small SSE client used for automated testing."""

    def __init__(self, username, last_seq=0):
        self.events = queue.Queue()
        self.stop = threading.Event()

        token = get_token(username)
        query = f"token={token}" if token else f"user={username}"
        url = BASE_URL + f"/api/stream?{query}"

        request = urllib.request.Request(
            url,
            headers={"Last-Event-ID": str(last_seq)},
        )

        self.response = urllib.request.urlopen(
            request, timeout=25
        )

        self.thread = threading.Thread(
            target=self.read_events,
            daemon=True,
        )

        self.thread.start()

    def read_events(self):
        """Read SSE events in a background thread."""

        event_type = "message"
        data = []

        try:
            while not self.stop.is_set():
                raw = self.response.readline()

                if not raw:
                    break

                line = raw.decode("utf-8").rstrip("\r\n")

                if line.startswith(":"):
                    self.events.put(("heartbeat", line))

                elif line.startswith("event:"):
                    event_type = line[6:].strip()

                elif line.startswith("data:"):
                    data.append(line[5:].strip())

                elif line == "":
                    if data:
                        self.events.put(
                            (
                                event_type,
                                json.loads("\n".join(data)),
                            )
                        )

                    event_type = "message"
                    data = []

        except Exception as error:
            if not self.stop.is_set():
                self.events.put(("error", str(error)))

    def wait_for(self, event_type, predicate=None, timeout=5):
        """Wait for a specific event."""

        deadline = time.monotonic() + timeout

        while True:
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                raise AssertionError(
                    f"Timed out waiting for {event_type}"
                )

            try:
                kind, data = self.events.get(
                    timeout=remaining
                )

            except queue.Empty:
                raise AssertionError(
                    f"Timed out waiting for {event_type}"
                )

            if kind == "error":
                raise RuntimeError(data)

            if kind == event_type:
                if predicate is None or predicate(data):
                    return data

    def expect_absent(self, message_id, timeout=2):
        """Verify that a message does not arrive."""

        deadline = time.monotonic() + timeout

        while True:
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                return

            try:
                kind, data = self.events.get(
                    timeout=remaining
                )

            except queue.Empty:
                return

            if kind == "error":
                raise RuntimeError(data)

            if kind == "message":
                assert data["id"] != message_id, (
                    "Unexpected message received"
                )

    def close(self):
        self.stop.set()
        self.response.close()


def run_tests():
    clients = []

    try:
        receiver = SSEClient(RECEIVER)
        clients.append(receiver)

        receiver.wait_for("ready")

        print("[PASS] SSE connection established")

        # Test 1: HTTP acknowledgement and SSE delivery.

        message = make_message("Automated delivery test")

        status, ack = post_message(message)

        assert status == 200
        assert ack["ack"] == message["id"]
        assert isinstance(ack["seq"], int)

        print("[PASS] HTTP acknowledgement")

        received = receiver.wait_for(
            "message",
            lambda m: m["id"] == message["id"],
        )

        assert received["body"] == message["body"]
        assert received["from"] == SENDER
        assert received["seq"] == ack["seq"]

        print("[PASS] SSE message delivery")

        # Test 2: Duplicate prevention.

        status, duplicate = post_message(message)

        assert status == 200
        assert duplicate["ack"] == message["id"]
        assert duplicate["seq"] is None

        receiver.expect_absent(message["id"])

        print("[PASS] Duplicate prevention")

        # Test 3: Catch-up and ordering.

        last_seq = received["seq"]

        receiver.close()
        clients.remove(receiver)

        missed = []

        for number in range(1, 4):
            message = make_message(
                f"Catch-up test {number}"
            )

            status, ack = post_message(message)

            assert status == 200

            missed.append(
                (message["id"], ack["seq"])
            )

        receiver = SSEClient(RECEIVER, last_seq)
        clients.append(receiver)

        recovered = []

        while True:
            kind, data = receiver.events.get(
                timeout=TIMEOUT
            )

            if kind == "ready":
                break

            if kind == "error":
                raise RuntimeError(data)

            if kind == "message":
                assert data["seq"] > last_seq

                if data["id"] in {
                    message_id
                    for message_id, _ in missed
                }:
                    recovered.append(
                        (data["id"], data["seq"])
                    )

        assert recovered == missed

        print("[PASS] Last-Event-ID catch-up")
        print("[PASS] Recovered message ordering")

        # Test 4: Private message filtering.

        observer = SSEClient(OBSERVER)
        clients.append(observer)

        observer.wait_for("ready")

        private = make_message(
            "Private message test",
            to=RECEIVER,
        )

        status, ack = post_message(private)

        assert status == 200

        receiver.wait_for(
            "message",
            lambda m: m["id"] == private["id"],
        )

        observer.expect_absent(private["id"])

        print("[PASS] Private message filtering")

        # Test 5: Invalid message fields.

        invalid = make_message("Invalid ID test")
        invalid["id"] = ""

        status, _ = post_message(invalid)

        assert status == 400

        print("[PASS] Invalid message validation")

        # Test 6: Message length validation.

        oversized = make_message("x" * 1001)

        status, _ = post_message(oversized)

        assert status == 400

        print("[PASS] Message length limit")

        # Test 7: Invalid JSON.

        request = urllib.request.Request(
            BASE_URL + "/api/messages",
            data=b"{invalid json",
            headers={
                "Content-Type": "application/json"
            },
            method="POST",
        )

        try:
            urllib.request.urlopen(
                request, timeout=TIMEOUT
            )

            raise AssertionError(
                "Invalid JSON was accepted"
            )

        except urllib.error.HTTPError as error:
            assert error.code == 400

        print("[PASS] Invalid JSON rejected")

        # Test 8: Heartbeat.

        print("Waiting for SSE heartbeat...")

        heartbeat = receiver.wait_for(
            "heartbeat",
            timeout=20,
        )

        assert heartbeat == ": ping"

        print("[PASS] SSE heartbeat")

        print()
        print("=" * 45)
        print("ALL PROTOCOL B TESTS PASSED")
        print("=" * 45)

    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    run_tests()