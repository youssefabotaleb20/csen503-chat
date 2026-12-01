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
