"""Detached owner of the existing pinned OCR worker/pipe, bound to one exact application."""
from __future__ import annotations

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    from runtime.program_changes.startup import activate_worker

    activate_worker()

import argparse
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import sys
import threading
import time
import uuid

from project_core.locking import AdvisoryFileLock
from .ocr_service_contracts import (ServiceIdentity, MAX_PIXELS, MAX_REPORT, OCRServiceError,
                                    PROTOCOL_FEATURES, wait_field)
from .ocr_service import service_directory, secrets_store, atomic_json
from .ocr_service_session import ModelSession


class ExistingEngine:
    def __init__(self, identity, command, execution=None):
        from .ocr_neural import DEFAULT_EXECUTION, NeuralOCRExecution, neural_ocr_runtime_identity
        # A descriptor written before execution became selectable has no field.
        self.execution = (DEFAULT_EXECUTION if execution is None else
                          NeuralOCRExecution.from_dict(execution))
        if neural_ocr_runtime_identity(backend=identity.backend, command=command,
                                       execution=self.execution) != identity.runtime:
            raise OCRServiceError('Selected OCR runtime changed before host admission')
        self.identity, self.command = identity, command

    def prepare(self, timeout, cancelled):
        from .ocr_neural import prepare_neural_ocr
        return prepare_neural_ocr(backend=self.identity.backend, command=self.command,
                                 preparation_timeout_sec=timeout, cancelled=cancelled,
                                 on_timeout=lambda details: True, execution=self.execution)

    def recognize(self, image, timeout, cancelled):
        from .ocr_neural import recognize_neural
        return recognize_neural(image, backend=self.identity.backend, command=self.command,
                                timeout_sec=timeout, cancelled=cancelled,
                                on_timeout=lambda details: True, execution=self.execution)

    def close(self):
        from .ocr_neural import close_neural_ocr_worker
        close_neural_ocr_worker()


class LocalServer(ThreadingHTTPServer):
    daemon_threads = False
    # A client keeps one connection for the whole active request, including
    # its bounded waits, so the bound covers concurrent clients, not calls.
    request_queue_size = 16
    # Read timeout of a kept connection between calls. Clients reopen a stream
    # idle for KEEPALIVE_IDLE_S (5 s) before sending, well inside this bound.
    idle_timeout = 15

    def __init__(self, session, identity, token, epoch):
        self.session, self.identity, self.token, self.epoch = session, identity, token, epoch
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(('127.0.0.1', 0), Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(self.idle_timeout)
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.1 keeps one client connection across the calls of one request.
    # Every reply carries Content-Length; an error reply closes the connection.
    protocol_version = 'HTTP/1.1'
    # Buffered writes: the header and body leave in one send after the method.
    wbufsize = -1

    def setup(self):
        super().setup()
        # Small request/reply pairs must not wait for Nagle/delayed ACK.
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, *_):
        pass

    def do_POST(self):
        try:
            if (self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}'
                    or self.headers.get('Origin') is not None
                    or self.headers.get('Transfer-Encoding') is not None
                    or len(self.headers.get_all('Content-Length', [])) != 1
                    or not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + self.server.token)
                    or self.headers.get('X-Screph-OCR-Epoch') != self.server.epoch):
                # The unread body cannot stay in a reused stream.
                self.reply(403, {'error': 'OCR authentication/origin/epoch rejected'})
                return
            length = int(self.headers['Content-Length'])
            bound = MAX_PIXELS + 32772 if self.path == '/submit' else 32768
            if not 0 <= length <= bound:
                raise ValueError('OCR request size exceeds its bound')
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError('Incomplete OCR request body')
            if self.path == '/submit':
                result = self.submit(body)
            else:
                payload = json.loads(body)
                if type(payload) is not dict:
                    raise ValueError('OCR request object required')
                result = self.control(payload)
            self.reply(200, result)
        except Exception as error:
            try:
                self.reply(400, {'error': str(error) if isinstance(error, (ValueError, OCRServiceError)) else
                    f'OCR service request failed ({type(error).__name__})'})
            except OSError:
                pass

    def control(self, payload):
        session = self.server.session
        if self.path == '/status':
            return dict(session.status(), identity=self.server.identity.to_dict(), epoch=self.server.epoch,
                        timeout_policy='warn_continue_same_request')
        if self.path == '/attach':
            # Capabilities travel with the lease: no extra status round trip.
            return {'lease': session.attach(), 'features': list(PROTOCOL_FEATURES)}
        if self.path == '/detach':
            session.detach(payload['lease'])
            return {'status': 'detached', 'model_lifetime': 'exact_game'}
        if self.path == '/cancel':
            return session.cancel(payload['lease'], payload['request_id'])
        if self.path == '/poll':
            return session.poll(payload['lease'], payload['request_id'], consume=payload.get('consume') is True,
                                wait=wait_field(payload))
        raise ValueError('Unknown OCR control endpoint')

    def submit(self, body):
        if len(body) < 4:
            raise ValueError('Missing OCR packet header')
        length = struct.unpack('!I', body[:4])[0]
        if not 0 < length <= 32768 or len(body) < 4 + length:
            raise ValueError('Invalid OCR packet header')
        header = json.loads(body[4:4 + length])
        image = None
        pixels = body[4 + length:]
        if header['kind'] == 'recognize':
            shape = header['shape']
            if (type(shape) is not list or len(shape) not in (2, 3)
                    or any(type(n) is not int or n <= 0 for n in shape)):
                raise ValueError('Invalid OCR pixel shape')
            import math
            if math.prod(shape) != len(pixels) or not 0 < len(pixels) <= MAX_PIXELS:
                raise ValueError('OCR pixel length does not match its shape')
            if hashlib.sha256(pixels).hexdigest() != header['image_sha256']:
                raise ValueError('OCR pixel digest differs')
            import numpy as np
            image = np.frombuffer(pixels, dtype=np.uint8).reshape(shape)
        elif header['kind'] != 'prepare' or pixels:
            raise ValueError('Preparation cannot carry source pixels')
        return self.server.session.submit(header['lease'], header['request_id'], header['kind'], image,
                                          header['timeout'], wait=wait_field(header))

    def reply(self, status, result):
        raw = json.dumps(result, ensure_ascii=True, allow_nan=False).encode()
        if len(raw) > MAX_REPORT:
            raise ValueError('OCR report exceeds its bound')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        if status != 200:
            # A rejected or failed request may leave unread body bytes.
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.end_headers()
        self.wfile.write(raw)


def run(descriptor, *, broker_claim):
    identity = ServiceIdentity.from_dict(descriptor['identity'])
    directory = service_directory(identity)
    epoch = uuid.uuid4().hex
    secret_ref = identity.key + '_' + epoch
    store = secrets_store()
    lifetime = session = server = thread = None
    lock = AdvisoryFileLock(directory / 'owner.lock')
    lock.acquire()
    receipt = dict(identity=identity.to_dict(), epoch=epoch, host_pid=os.getpid(),
                   host_identity=broker_claim['host'], launcher_identity=broker_claim['launcher'],
                   launch_nonce=broker_claim['launch_nonce'], descriptor_sha256=broker_claim['descriptor_sha256'],
                   status='starting', cleanup_complete=False)
    try:
        # Stale metadata is not an owner. Remove it only under the lifetime lock.
        previous = directory / 'connection.json'
        if previous.exists():
            old = json.loads(previous.read_text(encoding='utf-8'))
            # Preserve a hard-killed owner's historical cleanup=false evidence.
            atomic_json(directory / ('connection-' + old['epoch'] + '.json'), old)
            old_lifecycle = directory / 'lifecycle.json'
            if old_lifecycle.exists():
                atomic_json(directory / ('lifecycle-' + old['epoch'] + '.json'),
                            json.loads(old_lifecycle.read_text(encoding='utf-8')))
            if isinstance(old.get('secret_ref'), str):
                store.delete_secret(old['secret_ref'])
            previous.unlink()
        from screph_process.windows_window_lifetime import WindowsWindowLifetime
        from screph_process.windows_process_identity import process_context
        game_context = process_context(identity.game.pid)
        if (game_context is None or game_context['created_at'] != identity.game.created_at
                or any(game_context[key] != broker_claim['host'][key] for key in ('session_id', 'user_sid'))):
            raise OCRServiceError('Game and brokered OCR owner differ in exact process/user/session')
        lifetime = WindowsWindowLifetime(identity.game)
        engine = ExistingEngine(identity, descriptor['command'], descriptor.get('execution'))
        session = ModelSession(engine, lifetime)
        token = secrets.token_urlsafe(32)
        if not store.set_secret(secret_ref, token):
            raise OCRServiceError('Persistent OCR authentication store unavailable')
        server = LocalServer(session, identity, token, epoch)
        thread = threading.Thread(target=server.serve_forever, name='game-ocr-http', daemon=False)
        thread.start()
        publication = dict(identity=identity.to_dict(), epoch=epoch, port=server.server_port,
                           secret_ref=secret_ref, host_pid=os.getpid(), host_identity=broker_claim['host'],
                           launcher_identity=broker_claim['launcher'], launch_nonce=broker_claim['launch_nonce'],
                           descriptor_sha256=broker_claim['descriptor_sha256'])
        atomic_json(directory / 'connection.json', publication)
        receipt.update(status='listening', port=server.server_port)
        atomic_json(directory / 'lifecycle.json', receipt)
        while lifetime.alive() and not session.closing:
            session.status()  # Expire detached/crashed clients; keep only the model.
            time.sleep(.2)
        receipt.update(status='draining', reason=lifetime.reason)
    except BaseException as error:
        receipt.update(status='failed', error_type=type(error).__name__, error=str(error))
    finally:
        # Retain the lifetime lock, endpoint and owner until the model Job and
        # native subscription both confirm cleanup. No detach on timeout.
        if session is not None:
            while not session.close_step():
                receipt.update(status='cleanup_pending', cleanup_error=session.cleanup_error)
                atomic_json(directory / 'lifecycle.json', receipt)
                time.sleep(.2)
        elif lifetime is not None:
            while True:
                try:
                    lifetime.close(); break
                except Exception:
                    time.sleep(.2)
        if server is not None:
            server.shutdown(); server.server_close()
        if thread is not None:
            thread.join()
        receipt.update(status='closed', cleanup_complete=True)
        atomic_json(directory / 'lifecycle.json', receipt)
        path = directory / 'connection.json'
        if path.exists():
            current = json.loads(path.read_text(encoding='utf-8'))
            if current.get('epoch') == epoch:
                path.unlink()
        store.delete_secret(secret_ref)
        lock.release()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--descriptor', type=Path, required=True)
    parser.add_argument('--descriptor-sha256', required=True)
    parser.add_argument('--launch-nonce', required=True)
    args = parser.parse_args()
    from screph_process.windows_broker_launch import read_verified_descriptor, verify_broker_claim
    descriptor = read_verified_descriptor(args.descriptor, args.descriptor_sha256)
    identity = ServiceIdentity.from_dict(descriptor['identity'])
    directory = service_directory(identity)
    if (args.descriptor.resolve().parent != directory or descriptor['launch_nonce'] != args.launch_nonce
            or Path(descriptor['broker_receipt']).resolve() != directory / ('broker-' + args.launch_nonce + '.json')):
        raise ValueError('OCR broker descriptor location/nonce mismatch')
    # WMI does not inherit the caller's stdio. Own the host logs explicitly.
    sys.stdin = open(os.devnull, 'r', encoding='utf-8')
    sys.stdout = (directory / 'host.stdout.log').open('a', encoding='utf-8', buffering=1)
    sys.stderr = (directory / 'host.stderr.log').open('a', encoding='utf-8', buffering=1)
    remaining = descriptor['expires_at'] - time.time()
    if not 0 < remaining <= 600:
        raise ValueError('OCR broker descriptor expired before admission')
    claim = verify_broker_claim(descriptor['broker_receipt'], launch_nonce=args.launch_nonce,
                               descriptor_sha256=args.descriptor_sha256, timeout_sec=remaining)
    run(descriptor, broker_claim=claim)


if __name__ == '__main__':
    main()
