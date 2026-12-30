"""Bootstrap a private listener. The parent owns the process and its lifetime."""

import json
from ipaddress import IPv4Address
import os
import sys
from threading import Event, Thread

from runtime.transport import zenoh_link as link
from .protocol import MAX_HEADER, require


def serve_exchange(exchange, *, image_pool_bytes=None, active_lease=None):
    reader = sys.stdin.buffer
    line = reader.readline(MAX_HEADER)
    require(line.endswith(b"\n"), "invalid_invitation")
    offer = json.loads(line)
    require(set(offer) == {"version", "host", "ticket", "port", "identity", "trust"}
            and offer["version"] == link.VERSION, "invalid_invitation")
    host = offer["host"]
    client = link.LOOPBACK
    if host != link.LOOPBACK:
        # Only the two authenticated SSH endpoints can own this session. No port forwarding.
        endpoints = os.environ.get("SSH_CONNECTION", "").split()
        require(len(endpoints) == 4 and endpoints[2] == host, "unexpected_owner")
        client = endpoints[0]
        for addr in (client, host):
            ip = IPv4Address(addr)
            require(ip.is_private and not (ip.is_loopback or ip.is_unspecified or ip.is_multicast), "invalid_endpoint")
    peer = link.Responder(host, offer["port"], offer["ticket"], offer["identity"], offer["trust"],
                          client=client, limit=MAX_HEADER + 4,
                          image_pool_bytes=image_pool_bytes if host == link.LOOPBACK else None)
    stopped = Event()

    def lifetime():
        try:
            os.read(reader.fileno(), 1)
        finally:
            stopped.set()

    try:
        Thread(target=lifetime, daemon=True, name="transport-owner").start()
        print(link.VERSION, flush=True)
        peer.serve(exchange, stopped, active_lease=active_lease)
    finally:
        peer.close()


def serve(publisher):
    try:
        binding = publisher.binding
        pool = link.frame_pool_bytes(binding.width, binding.height) if binding.encoding == "raw" else None
        serve_exchange(publisher.exchange, image_pool_bytes=pool)
    finally:
        publisher.close()
