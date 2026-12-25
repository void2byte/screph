"""Exercise the installed wheel on loopback with isolated mTLS and no SHM.

Run with python -m tools.zenoh.check_tls. Small socket buffers deliberately
create backpressure. Run on an idle host, outside the ordinary unit tests.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from importlib.metadata import version
from random import Random
from statistics import median
from time import perf_counter
from unittest.mock import patch

import zenoh

from runtime.host_execution.testing import PeerLane, offer
from screph_client.framing import Parts


def measure(count: int, buffer: int) -> list[float]:
    open_session = zenoh.open

    def open_tls(config):
        # Change only transport conditions in this probe. Keep the actual
        # Runtime peer checks, mTLS, reply handling and default Zenoh timers.
        config.insert_json5("transport/shared_memory/enabled", "false")
        if buffer:
            for option in ("so_sndbuf", "so_rcvbuf"):
                config.insert_json5(f"transport/link/tls/{option}", str(buffer))
        return open_session(config)

    pixels = Random(42).randbytes(285_350)

    def reply(request):
        return Parts(request.rjust(430, b"0"), pixels)

    timings = []
    with ExitStack() as stack:
        with patch.object(zenoh, "open", open_tls):
            channel = PeerLane(offer(stack, reply))
        stack.callback(channel.close)
        for i in range(count):
            request = str(i).encode("ascii")
            start = perf_counter()
            result = channel.exchange(request, timeout=8, stop=None)
            timings.append(1000 * (perf_counter() - start))
            if result != reply(request):
                raise ValueError(f"Incorrect reply at index {i}")
    return timings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--buffer", type=int, default=4096, help="Bytes per socket buffer, 0 for OS defaults")
    args = parser.parse_args()
    if args.count < 1 or args.buffer < 0:
        parser.error("Expected a positive count and non-negative buffer size")
    times = measure(args.count, args.buffer)
    stalled = sum(t >= 2000 for t in times)
    print(f"eclipse-zenoh {version('eclipse-zenoh')}, buffer={args.buffer}, "
          f"n={len(times)}, median={median(times):.2f} ms, max={max(times):.2f} ms, >=2 s={stalled}")
    if stalled:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
