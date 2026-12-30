"""Admit one private Zenoh peer after signed HTTP bootstrap, then serve only assigned CV routes."""

from hmac import compare_digest
from ipaddress import IPv4Address
from queue import Queue
from time import time

from runtime.transport import zenoh_link as link
from runtime.program.recognition import proof, request_auth
from screph_client.contracts import (FRAME_MODES, MAX_CLOCK_SKEW_S, MAX_PIXELS, MAX_REPLY, RECOGNITION_SCHEMA,
                                     RecognitionConfigurationError, client_admitted, port as valid_port)
from screph_client.framing import Parts, native_payload_valid, pack, unpack
from vision.ocr_lan_server import MAX_CONNECTIONS, RouteRefusal


def recognition_listener(bind, bootstrap_port, ports=(), *, own_pixels=False):
    """Serve one assigned CV session per port. A slow local worker may own its input pixels."""
    if type(own_pixels) is not bool or (own_pixels and not IPv4Address(bind).is_loopback):
        raise RecognitionConfigurationError("Owned CV payloads need a loopback listener")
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
            _serve_recognition_session(server, client, body, ready, port, own_pixels=own_pixels)
        finally:
            if ports:
                available.put_nowait(port)

    return open_peer


def _own_pixels(body):
    """Keep local inference and frame references independent of the sender's SHM lease."""
    if not isinstance(body, Parts) or not isinstance(body.payload, memoryview):
        return body
    data = body.payload
    valid = native_payload_valid(data.obj)
    if valid is None:
        return body
    if not valid:
        raise RouteRefusal(422, "frame_expired")
    snapshot = bytes(data)
    if native_payload_valid(data.obj) is not True:
        raise RouteRefusal(422, "frame_expired")
    return Parts(body.attachment, snapshot)


def _serve_recognition_session(server, client, body, ready, port, *, own_pixels):
    offer, payload = unpack(body)
    link.check(not payload and len(body) <= 8192
               and set(offer) == {"version", "schema", "frame_mode", "ticket", "certificate"}
               and offer["version"] == link.VERSION and offer["schema"] == RECOGNITION_SCHEMA
               and offer["frame_mode"] in FRAME_MODES)
    ticket, mode = offer["ticket"], offer["frame_mode"]
    fields = {"path", "request", "stamp", "meta"}
    if mode == "verified":
        fields.add("auth")
    host = server.server_address[0]
    local = link.identity(host)
    peer = link.Responder(host, port, ticket, local, offer["certificate"], client=client, limit=MAX_PIXELS + 8192)
    serial = 0

    def exchange(packet):
        nonlocal serial
        header, data = unpack(packet)
        serial += 1
        identity = f"{ticket}.{serial}"
        # Responder verifies the original mTLS peer before and after each exchange.
        # The authenticated bootstrap, never a request flag, fixes the channel policy.
        link.check(set(header) == fields and header["request"] == identity
                   and client_admitted(client, server.clients) and len(data) <= MAX_PIXELS
                   and abs(time() - float(header["stamp"])) <= MAX_CLOCK_SKEW_S)
        path, meta = header["path"], header["meta"]
        link.check(type(path) is str and (meta is None or type(meta) is dict))
        body = Parts(pack(meta), data) if meta is not None else data
        link.check(len(body) <= MAX_PIXELS)
        if mode == "verified":
            expected = request_auth(server.key, path, header["stamp"], identity, body)
            link.check(compare_digest(header["auth"], expected))
        if path == "/evaluate":
            # References have no detached payload. A project source has no client frame mode.
            frame = meta if meta is not None else unpack(body)[0]
            if "source_frame_ref" not in frame:
                link.check(frame.get("frame_mode") == mode)
        status, result = 200, None
        try:
            if path == "/status" and not body:
                value = server.status()
            elif path in server.routes:
                # The listener owns the policy. Only admitted and authenticated requests
                # can allocate a snapshot, before waiting for a worker or retaining a frame.
                if own_pixels:
                    body = _own_pixels(body)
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
        response = dict(version=link.VERSION, schema=RECOGNITION_SCHEMA, frame_mode=mode,
                        ticket=ticket, certificate=local["certificate_base64"], port=port)
        ready(dict(response, proof=proof(server.key, ticket, response)))
        peer.serve(exchange, server.stopping)
    finally:
        peer.close()
