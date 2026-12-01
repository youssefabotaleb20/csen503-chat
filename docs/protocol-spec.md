# Protocol A: custom JSON over WebSocket (draft v1)

One WebSocket message carries one JSON frame. Agree on this as a team before coding further.

| Field | Type | Meaning |
|---|---|---|
| `v` | number | protocol version, `1` |
| `type` | string | `hello`, `msg`, `ack`, `history`, `error` |
| `id` | string | unique id chosen by the sender (used for de-duplication) |
| `from` | string | sender username |
| `to` | string | receiver username, or `all` |
| `ts` | number | sender time in ms (used for latency) |
| `body` | string or array | message text, or list of messages for `history` |

## Exchanges
1. Client connects, sends `hello {from}`; server replies `history [...]`.
2. Client sends `msg`; server replies `ack {id}` and forwards `msg` to the receiver(s).

## To decide (Member B)
- Server sequence numbers so a reconnecting client asks only for what it missed.
- Resend rule if no `ack` arrives within N seconds; receiver drops repeated ids.
- Error codes.
