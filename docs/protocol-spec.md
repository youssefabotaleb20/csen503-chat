# Protocol A: custom JSON over WebSocket

Proposed v1 contract for team review. The starter still identifies users by
`hello.from` and sends their full history. Token authentication, incremental
replay, client retries, and structured error codes are part of this proposal.

One text message on `/ws` carries one JSON object. Every frame includes
`"v": 1` and a string `type`.

| Type | Direction | Fields |
|---|---|---|
| `hello` | Client → server | `token` is the session token. `last_seq` is a nonnegative integer cursor, or `0` for full history. |
| `history` | Server → client | `body` is an array of visible stored messages, ordered by `seq`. `groups` lists the user's group names. An empty `body` still completes the handshake. |
| `msg` | Client → server | `id` is a unique client-generated string. `to` is `all`, a username, or `group:<name>`. `body` is text, up to 1,000 characters. |
| `msg` | Server → client | Includes `id`, `to`, and `body`, plus the authenticated sender as `from`, the server timestamp in epoch milliseconds as `ts`, and a positive server-assigned integer `seq`. |
| `ack` | Server → client | `id` identifies the accepted message. `seq` is the assigned sequence number on first acceptance and `null` on a duplicate retry. |
| `error` | Server → client | `code` identifies the problem. `body` is a readable explanation. Include `id` when the error can be associated with a submitted message. |

Example frames:

```jsonl
{"v":1,"type":"hello","token":"example-token","last_seq":6}
{"v":1,"type":"history","groups":["study"],"body":[{"id":"m-7","from":"sara","to":"group:study","ts":1796140800000,"seq":7,"body":"Ready?"}]}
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
   Deliver history before live messages on that socket. Buffer live delivery
   during catch-up so a message saved during the handshake is still seen.
3. Merge history and live delivery by message ID. Keep the cursor scoped to
   the account and to the local history it represents. Use `0` if local
   history is missing. Sequence numbers are global, so gaps in one user's
   visible history are expected.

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
| `invalid_json` | The text cannot be parsed as JSON. |
| `unsupported_version` | The frame requests a version other than v1. |
| `unknown_type` | The type is outside the protocol. |
| `invalid_fields` | A required field is missing, wrongly typed, or outside its allowed range. |
| `body_too_long` | The text is longer than 1,000 characters. |
| `hello_required` | A message arrives before a successful handshake. |
| `invalid_token` | The token does not identify an active session. |

Coordinate token lookup and history visibility with Member D. Coordinate the
history-to-live handoff and the shared server timestamp with Members A and C.
