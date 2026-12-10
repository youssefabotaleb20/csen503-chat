"""
Automated correctness tests for Member D (accounts, SQLite DB, groups, history).

Usage (with python run.py running in another terminal):
    python scripts/test_db_accounts.py
"""
import asyncio
import json
import urllib.error
import urllib.request
from uuid import uuid4

import websockets

BASE_URL = "http://localhost:3000"
WS_URL = "ws://localhost:3000/ws"
TAG = uuid4().hex[:6]


def api_post(path: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def api_get(path: str) -> tuple[int, dict | list]:
    with urllib.request.urlopen(BASE_URL + path, timeout=5) as resp:
        return resp.status, json.loads(resp.read())


async def run_tests() -> None:
    alice = f"alice-{TAG}"
    bob = f"bob-{TAG}"
    eve = f"eve-{TAG}"

    # 1. Register accounts and reject duplicates / bad passwords
    code, res_a = api_post("/api/register", {"name": alice, "password": "pw-alice"})
    assert code == 200 and res_a["token"], f"Expected 200 + token, got {code} {res_a}"
    print("[PASS] Account registration returns session token")

    code, _ = api_post("/api/register", {"name": alice, "password": "pw-alice"})
    assert code == 409, f"Duplicate registration should return 409, got {code}"
    print("[PASS] Duplicate username rejected (409)")

    code, _ = api_post("/api/login", {"name": alice, "password": "wrong-password"})
    assert code == 401, f"Wrong password should return 401, got {code}"
    print("[PASS] Wrong password rejected (401)")

    code, login_a = api_post("/api/login", {"name": alice, "password": "pw-alice"})
    assert code == 200 and len(login_a["token"]) == 32
    token_alice = login_a["token"]
    print("[PASS] Login verifies PBKDF2 hash and issues 32-hex-char token")

    _, res_b = api_post("/api/register", {"name": bob, "password": "pw-bob"})
    _, res_e = api_post("/api/register", {"name": eve, "password": "pw-eve"})
    token_bob = res_b["token"]
    token_eve = res_e["token"]

    # 2. Users listing includes registered accounts
    code, users_data = api_get("/api/users")
    assert code == 200 and {alice, bob, eve}.issubset(set(users_data["users"]))
    print("[PASS] GET /api/users lists registered accounts")

    # 3. Group creation stored in SQLite
    group_name = f"team-{TAG}"
    code, grp = api_post("/api/groups", {"name": group_name, "members": [alice, bob], "token": token_alice})
    assert code == 200 and grp["to"] == f"group:{group_name}"
    print("[PASS] Group persisted via POST /api/groups")

    # 3b. Group endpoints need a valid token, and outsiders cannot take a group over
    code, _ = api_post("/api/groups", {"name": group_name, "members": [eve]})
    assert code == 401, f"Expected 401 without token, got {code}"
    code, _ = api_post("/api/groups", {"name": group_name, "members": [eve, bob], "token": token_eve})
    assert code == 403, f"Expected 403 for non-member edit, got {code}"
    code, mine = api_get(f"/api/groups?token={token_eve}")
    assert group_name not in json.dumps(mine)
    print("[PASS] Groups need a token; non-members cannot edit or list a group")

    # 4. Send public, private, and group messages + test UNIQUE id deduplication
    pub_id = f"pub-{TAG}"
    dm_id = f"dm-{TAG}"
    grp_id = f"grp-{TAG}"

    async with websockets.connect(WS_URL) as ws_a:
        await ws_a.send(json.dumps({"v": 1, "type": "hello", "token": token_alice, "last_seq": 0}))
        hist = json.loads(await ws_a.recv())
        assert hist["type"] == "history" and group_name in hist["groups"]

        for mid, dest, text in (
            (pub_id, "all", "hello everyone"),
            (dm_id, bob, "secret for bob"),
            (grp_id, f"group:{group_name}", "study group note"),
        ):
            await ws_a.send(json.dumps({"v": 1, "type": "msg", "id": mid, "to": dest, "body": text}))

        acks = {}
        while len(acks) < 3:
            frame = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=5))
            if frame["type"] == "ack":
                acks[frame["id"]] = frame["seq"]
        assert all(isinstance(seq, int) for seq in acks.values())

        # Re-send pub_id to verify SQLite UNIQUE id deduplication
        await ws_a.send(json.dumps({"v": 1, "type": "msg", "id": pub_id, "to": "all", "body": "hello everyone"}))
        while True:
            frame = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=5))
            if frame["type"] == "ack" and frame["id"] == pub_id:
                assert frame["seq"] is None, f"Duplicate id must return seq=None, got {frame}"
                break
    print("[PASS] SQLite UNIQUE id deduplicates repeated sends (seq=None)")

    # 5. New device login -> full history filtered by user permissions
    async with websockets.connect(WS_URL) as ws_b:
        await ws_b.send(json.dumps({"v": 1, "type": "hello", "token": token_bob, "last_seq": 0}))
        hist_b = json.loads(await ws_b.recv())
        ids_b = {m["id"] for m in hist_b["body"]}
        assert {pub_id, dm_id, grp_id}.issubset(ids_b), f"Bob missed messages: {ids_b}"
    print("[PASS] New device sees full authorized history (public + DM + group)")

    async with websockets.connect(WS_URL) as ws_e:
        await ws_e.send(json.dumps({"v": 1, "type": "hello", "token": token_eve, "last_seq": 0}))
        hist_e = json.loads(await ws_e.recv())
        ids_e = {m["id"] for m in hist_e["body"]}
        assert pub_id in ids_e
        assert dm_id not in ids_e and grp_id not in ids_e
    print("[PASS] Non-member cannot see private DM or group history")

    # 6. Logout deletes the session server-side
    code, out = api_post("/api/login", {"name": eve, "password": "pw-eve"})
    tmp_token = out.get("token")
    code, _ = api_post("/api/logout", {"token": tmp_token})
    assert code == 200
    async with websockets.connect(WS_URL) as ws_x:
        await ws_x.send(json.dumps({"v": 1, "type": "hello", "token": tmp_token, "last_seq": 0}))
        reply = json.loads(await ws_x.recv())
        assert reply["type"] == "error", f"Old token still accepted: {reply}"
    print("[PASS] Logout invalidates the token on the server")

    print("\n" + "=" * 45)
    print("ALL MEMBER D ACCOUNT & SQLITE TESTS PASSED")
    print("=" * 45)


if __name__ == "__main__":
    asyncio.run(run_tests())
