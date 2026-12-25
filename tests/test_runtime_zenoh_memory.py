"""A resident receiver gives back the shared memory of every peer it has served."""

import collections
import ctypes
import gc
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

from runtime.transport import zenoh_link as link
from screph_client.framing import Parts

POOL = 8 * 1024 * 1024
METADATA = 1_310_720  # one Zenoh metadata segment per sending process
FRAME = 2 * 1024 * 1024
SENDER = f"""
import json, os, sys
from runtime.transport import zenoh_link as link
from screph_client.framing import Parts
link.IMAGE_POOL_BYTES = {POOL}
job = json.loads(sys.stdin.readline())
peer = link.Requester(link.LOOPBACK, job["port"], job["ticket"], job["local"], job["trust"], image_sender=True)
for number in range(3):
    peer.exchange(Parts(b"head", bytes([number + 1]) * {FRAME}), 20, None, limit=1024)
if job["crash"]:
    os._exit(0)
peer.close()
"""


def _mapped():
    """Sizes of the shared regions without a file that this process has mapped now."""
    if sys.platform != "win32":
        rows = [line.split() for line in Path("/proc/self/maps").read_text().splitlines() if ".zenoh" in line]
        ends = [[int(edge, 16) for edge in row[0].split("-")] for row in rows]
        return [stop - start for start, stop in ends]
    from ctypes import wintypes

    class Region(ctypes.Structure):
        _fields_ = [("base", ctypes.c_void_p), ("allocation", ctypes.c_void_p), ("initial", wintypes.DWORD),
                    ("partition", wintypes.WORD), ("size", ctypes.c_size_t), ("state", wintypes.DWORD),
                    ("protection", wintypes.DWORD), ("type", wintypes.DWORD)]

    query = ctypes.WinDLL("kernel32").VirtualQuery
    query.argtypes, query.restype = [ctypes.c_void_p, ctypes.POINTER(Region), ctypes.c_size_t], ctypes.c_size_t
    sizes, region, address = collections.Counter(), Region(), 0
    while query(address, ctypes.byref(region), ctypes.sizeof(region)):
        if region.type == 0x40000 and region.state == 0x1000:  # MEM_MAPPED, MEM_COMMIT
            sizes[region.allocation] += region.size
        address = (region.base or 0) + region.size
    return list(sizes.values())


def _regions():
    gc.collect()
    sizes = _mapped()
    # The system rounds a segment up to whole pages, a pool also holds its allocator's header.
    return {name: sum(size <= seen < size + 256 * 1024 for seen in sizes)
            for name, size in (("pools", POOL), ("metadata", METADATA))}


def _settled(expected):
    until = monotonic() + 10
    while (seen := _regions()) != expected and monotonic() < until:
        sleep(.05)
    return seen


def _start(exchange, *, crash):
    ticket, port = uuid4().hex, link.free_port(link.LOOPBACK)
    owner, caller = link.identity(link.LOOPBACK), link.identity(link.LOOPBACK)
    peer = link.Responder(link.LOOPBACK, port, ticket, owner, caller["certificate_base64"],
                          client=link.LOOPBACK, limit=link.MAX_BYTES)

    def serve():
        try:
            peer.serve(exchange, Event(), idle=20)
        finally:
            peer.close()

    worker = Thread(target=serve, daemon=True)
    worker.start()
    process = subprocess.Popen([sys.executable, "-c", SENDER], stdin=subprocess.PIPE, text=True,
                               cwd=Path(__file__).resolve().parents[1])
    process.stdin.write(json.dumps(dict(port=port, ticket=ticket, local=caller, crash=crash,
                                        trust=owner["certificate_base64"])) + "\n")
    process.stdin.close()
    return peer, worker, process


def test_a_receiver_releases_the_shared_memory_of_finished_peers():
    before = _regions()
    kept, during = [], []

    def exchange(message):
        assert isinstance(message, Parts)
        if message.payload[0] == 3:  # the last frame of this peer
            during.append(_regions())
            if not kept:
                kept.append(message.payload)
        return b"ok"

    # Two peers close their session and one process ends without closing it.
    peers = [_start(exchange, crash=crash) for crash in (False, False, True)]
    for _, worker, process in peers:
        assert process.wait(60) == 0
        worker.join(30)
        assert not worker.is_alive()

    # Without this the test would also pass on a network link that shares no memory.
    assert max(seen["pools"] for seen in during) > before["pools"]
    # A frame outlives its session and keeps only its own peer's memory. The closed links still exist here.
    assert _settled({name: count + 1 for name, count in before.items()}) == \
        {name: count + 1 for name, count in before.items()}
    assert kept[0] == bytes([3]) * FRAME
    kept.clear()
    assert _settled(before) == before
    assert len(peers) == 3


def test_a_closed_requester_that_received_frames_holds_no_memory(monkeypatch):
    monkeypatch.setattr(link, "IMAGE_POOL_BYTES", POOL)
    # Both ends live here, so this process has one metadata segment of its own from now on.
    link._lib().shm.ShmProvider.default_backend(4096).alloc(16)
    before = _regions()
    ticket, port = uuid4().hex, link.free_port(link.LOOPBACK)
    owner, caller = link.identity(link.LOOPBACK), link.identity(link.LOOPBACK)
    source = link.Responder(link.LOOPBACK, port, ticket, owner, caller["certificate_base64"],
                            client=link.LOOPBACK, limit=1024, image_sender=True)
    stopped = Event()
    worker = Thread(target=source.serve, args=(lambda _: Parts(b"head", bytes(FRAME)), stopped), daemon=True)
    worker.start()
    program = link.Requester(link.LOOPBACK, port, ticket, caller, owner["certificate_base64"])
    try:
        for _ in range(3):
            received = program.exchange(b"next", 20, None, limit=link.MAX_BYTES)
        assert _regions()["pools"] == before["pools"] + 2  # the source's own pool and its view here
    finally:
        program.close()
        stopped.set()
        worker.join(10)
        source.close()
    assert _settled({**before, "pools": before["pools"] + 1})["pools"] == before["pools"] + 1
    assert received.payload == bytes(FRAME)
    del received
    assert _settled(before)["pools"] == before["pools"]
    assert program.closed
