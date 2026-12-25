"""Admit one private Zenoh peer after signed HTTP bootstrap, then serve only assigned CV routes."""

from hmac import compare_digest
from ipaddress import IPv4Address
from queue import Queue
from time import time

from runtime.transport import zenoh_link as link
from runtime.program.recognition import proof, request_auth
from screph_client.contracts import (MAX_CLOCK_SKEW_S, MAX_PIXELS, MAX_REPLY, RecognitionConfigurationError,
                                     client_admitted, port as valid_port)
from screph_client.framing import Parts, pack, unpack
from vision.ocr_lan_server import MAX_CONNECTIONS, RouteRefusal


def recognition_listener(bind, bootstrap_port, ports=()):
    """Lease one owner-assigned port for the entire authenticated session on this address."""
    ports = tuple(valid_port(p) for p in ports)
    if len(ports) != len(set(ports)) or bootstrap_port in ports or len(ports) >= MAX_CONNECTIONS:
        raise RecognitionConfigurationError("Recognition sessions need distinct data ports and a free bootstrap slot")
    if not ports and not IPv4Address(bind).is_loopback:
        return None
    available = Queue(maxsize=len(ports))
    for port in ports:
        available.put_nowait(port)

    def open_peer(server, client, body, ready):
        link.check(server.server_address[:2] == (bind, bootstrap_port))
        # A full pool refuses admission. Never widen the configured network policy.
        port = available.get_nowait() if ports else link.free_port(bind)
        try:
            _serve_recognition_session(server, client, body, ready, port)
        finally:
            if ports:
                available.put_nowait(port)

    return open_peer


def _serve_recognition_session(server, client, body, ready, port):
    offer, payload = unpack(body)
    ticket = offer["ticket"]
    link.check(not payload and set(offer) == {"version", "ticket", "certificate"}
               and offer["version"] == link.VERSION and len(body) <= 8192)
    host = server.server_address[0]
    local = link.identity(host)
    peer = link.Responder(host, port, ticket, local, offer["certificate"], client=client, limit=MAX_PIXELS + 8192)
    serial = 0

    def exchange(packet):
        nonlocal serial
        header, data = unpack(packet)
        serial += 1
        identity = f"{ticket}.{serial}"
        path, stamp, meta = header["path"], header["stamp"], header["meta"]
        link.check(client_admitted(client, server.clients) and len(data) <= MAX_PIXELS
                   and header["request"] == identity and abs(time() - float(stamp)) <= MAX_CLOCK_SKEW_S
                   and compare_digest(header["auth"], request_auth(server.key, path, stamp, identity, meta, data)))
        body = Parts(pack(meta), data) if meta is not None else data
        link.check(len(body) <= MAX_PIXELS)
        status, result = 200, None
        try:
            if path == "/status" and not body:
                value = server.status()
            elif path in server.routes:
                value, result = server.routes[path](body, client)
                server.record(path, client, value)
            else:
                raise RouteRefusal(404, "unknown endpoint")
        except RouteRefusal as error:
            status = error.status
            value = dict(error=error.error, **error.fields)
            server.refused(path, client, status, error.error)
        reply = pack(dict(request=identity, status=status, value=value), result or b"")
        link.check(len(reply) <= MAX_REPLY)
        return reply

    try:
        response = dict(version=link.VERSION, ticket=ticket, certificate=local["certificate_base64"], port=port)
        ready(dict(response, proof=proof(server.key, ticket, response)))
        peer.serve(exchange, server.stopping)
    finally:
        peer.close()
