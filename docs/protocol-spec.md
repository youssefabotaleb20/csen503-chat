# Protocol A: custom JSON over WebSocket

Protocol A works with the temporary in-memory store and with a shared store
that exposes Member D's `user_from_token(token)` function. The temporary store
uses the starter's `hello.from` for local testing. Once the hub uses the
accounts store, a valid token is required and determines the sender.

One text message on `/ws` carries one JSON object. Every frame includes
`"v": 1` and a string `type`.

| Type | Direction | Fields |
|---|---|---|
| `hello` | Client → server | `token` is the session token. `last_seq` is a nonnegative safe integer cursor (default `0`). On reconnect the browser echoes the last `store_id`. In temporary-store mode send `from` instead of `token`. |
| `history` | Server → client | `body` is an array of visible stored messages, ordered by `seq`. `groups` lists the user's group names. `store_id` identifies the current storage generation. An empty `body` still completes the handshake. |
| `msg` | Client → server | `id` is a unique client-generated string. `to` is `all`, a username, or `group:<name>`. `body` is text, up to 1,000 characters. |
| `msg` | Server → client | Includes `id`, `to`, and `body`, plus the authenticated sender as `from`, the server timestamp in epoch milliseconds as `ts`, and a positive server-assigned integer `seq`. |
| `ack` | Server → client | `id` identifies the accepted message. `seq` is the assigned sequence number on first acceptance and `null` on a duplicate retry. |
| `error` | Server → client | `code` identifies the problem. `body` is a readable explanation. Include `id` when the error can be associated with a submitted message. |

Example frames:

```jsonl
{"v":1,"type":"hello","token":"example-token","last_seq":6,"store_id":"sqlite"}
{"v":1,"type":"history","store_id":"sqlite","groups":["study"],"body":[{"id":"m-7","from":"sara","to":"group:study","ts":1796140800000,"seq":7,"body":"Ready?"}]}
{"v":1,"type":"msg","id":"m-8","to":"group:study","body":"Yes ✓"}
{"v":1,"type":"msg","id":"m-8","from":"yassin","to":"group:study","ts":1796140800100,"seq":8,"body":"Yes ✓"}
{"v":1,"type":"ack","id":"m-8","seq":8}
{"v":1,"type":"ack","id":"m-8","seq":null}
{"v":1,"type":"error","code":"invalid_fields","id":"m-9","body":"body must be a string"}
```

## Connect and catch up

1. Send `hello` when the socket opens. Resolve the username from the token
   using the accounts API. Wait for `history` before sending queued messages.
2. Send the messages the authenticated user can see with `seq > last_seq`.
   Deliver history before live messages on that socket. On each delivery
   notification, read the store in sequence order so concurrent sends cannot
   advance the cursor past an earlier visible message.
3. Merge history and live delivery by message ID. Keep the cursor scoped to
   the account and to the local history it represents. Use `0` if local
   history is missing. When the storage generation changes, the server sends
   full history and the client replaces its old history cache. The pending
   send queue survives that reset. Sequence numbers are global, so gaps in
   one user's visible history are expected.

## Send, acknowledge, and retry

1. Generate an ID once per message and save the outgoing message in the
   account's local pending queue before trying to send it. Show it as pending.
2. Pass valid authenticated sends to the delivery hub. The hub stores the
   message before delivering it. A retry of a previously accepted ID gets
   another ACK and does not fan out again.
3. Clear the pending entry and update its delivery mark when its ACK arrives.
   An ACK confirms server acceptance. The recipient may still be offline.
4. While connected and caught up, retry unacknowledged messages every two
   seconds with their original IDs. Resume the pending queue after reconnect.
   For an explicit validation error tied to an ID, show the error and stop
   automatic retries of that entry.

## Error codes

| Code | When to use it |
|---|---|
| `invalid_frame` | A WebSocket binary message was sent. |
| `invalid_json` | The text cannot be parsed as JSON. |
| `unsupported_version` | The frame requests a version other than v1. |
| `unknown_type` | The type is outside the protocol. |
| `invalid_direction` | The client sent a server-only frame type. |
| `invalid_fields` | A required field is missing, wrongly typed, or outside its allowed range. |
| `body_too_long` | The text is longer than 1,000 characters. |
| `hello_required` | A message arrives before a successful handshake. |
| `invalid_token` | The token does not identify an active session or account login is unavailable. |
| `already_identified` | A second hello arrived on an identified socket. |

Protocol B can register its own send callback and pass messages to the same
`hub.deliver(message)` entry point. Use an epoch-millisecond server timestamp
for `ts` before handing a new message to the hub, so the two protocols use the
same convention. Phone-to-phone latency still requires actual devices on the
demo network.

For the starter browser, `show(message)` renders incoming messages and
`sendMessage(to, body)` queues a Protocol A send. A Protocol B UI toggle can
select its own send function while retaining the same message rendering.
