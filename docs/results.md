# Performance results

## Member B · Protocol A latency

The laptop ran the server and two WebSocket test clients over the loopback
interface. The sender sent 100 public messages, one every 50 ms. The receiver
subtracted the server's epoch-millisecond timestamp from the receive time on
the same clock. This measures server-to-receiver delay, including server
processing after the timestamp.

| Setup | Received | Mean (ms) | Median (ms) | Worst (ms) |
|---|---:|---:|---:|---:|
| Laptop loopback baseline | 100/100 | 0.83 | 0.83 | 1.89 |

To repeat the baseline, start the server with `python run.py` in one terminal,
then run this from the repo root in another terminal:

```bash
python - <<'PY'
import asyncio
import statistics
from uuid import uuid4
from scripts.fake_clients import measure

tag = uuid4().hex[:8]
delays = asyncio.run(measure(2, "all", [f"a-{tag}", f"b-{tag}"], count=100))
assert len(delays) == 100, f"Received {len(delays)} of 100"
print(f"Mean {statistics.mean(delays):.2f} ms")
print(f"Median {statistics.median(delays):.2f} ms")
print(f"Worst {max(delays):.2f} ms")
PY
```

The team still needs the phone-to-phone runs on the demo Wi-Fi, near and far
from the access point. This baseline gives a local reference for those runs.

## Member C · Protocol A (WebSocket) vs Protocol B (HTTP/SSE)

`scripts/compare_protocols.py` connects one sender and one receiver per
protocol on the laptop (loopback), sends 5 warm-up messages, then 100 private
messages one at a time. Latency is from the sender's send to the receiver
getting the message, on one clock. Run on 2026-12-09, three times.

| Metric | WebSocket (A) | HTTP/SSE (B) |
|---|---:|---:|
| Delivered | 100/100 | 100/100 |
| Average latency (ms), 3 runs | 0.29 / 0.25 / 0.23 | 1.12 / 0.97 / 0.88 |
| Median latency (ms), run 2 | 0.23 | 0.90 |
| 95th percentile (ms), run 2 | 0.35 | 1.48 |
| Worst (ms), run 2 | 0.73 | 3.09 |
| Throughput (msg/s), run 2 | 3,707 | 982 |
| Application bytes | 40,700 | 36,100 |
| HTTP header bytes | 0 | 25,800 |
| Estimated total bytes | 42,100 | 64,100 |

What the numbers show:
- B is about 4 times slower per message. Every send is a new HTTP request
  (request line, headers, response), while A reuses one open WebSocket and only
  sends a small frame.
- B uses about 50% more bytes in total. Its JSON payload is slightly smaller,
  but HTTP headers on each POST and response (258 bytes per message) outweigh
  that. WebSocket frame overhead is about 14 bytes per message.
- Both delivered every message with no duplicates, so both meet the
  reliability requirements; the difference is cost per message.

Repeat: `python run.py` in one terminal, then `cd scripts && python
compare_protocols.py`. Phone runs on the demo Wi-Fi are still to do.
