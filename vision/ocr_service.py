"""Authenticated local client/discovery for the shared model owner bound to one application."""
from __future__ import annotations

import atexit
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time
import uuid

from project_core.locking import AdvisoryFileLock, LockUnavailableError
from .ocr_service_contracts import ServiceIdentity, OCRServiceError, OCRServiceCancelled, MAX_PIXELS, MAX_REPORT, budget

# One host-side wait per call. The client re-checks STOP between waits, so this
# also bounds how long STOP can go unnoticed beyond today's 0.1 s poll sleep.
CLIENT_WAIT_MS = 250
# An older host (no advertised long_poll) keeps the original sleep cadence.
LEGACY_POLL_SLEEP_S = .1
# A kept connection idle this long is reopened before the next call. The host
# drops an idle stream after LocalServer.idle_timeout (15 s); a client can stall
# between calls in its warning/STOP callbacks or under a debugger.
KEEPALIVE_IDLE_S = 5.0


def service_directory(identity):
    from utils.app_paths import get_runtime_file
    directory = get_runtime_file('runtime', 'game_ocr', identity.key)
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or getattr(directory, 'is_junction', lambda: False)():
        raise ValueError('OCR coordination directory cannot be a link')
    return directory.resolve()


def secrets_store():
    from utils.secure_storage import SecureStorage
    return SecureStorage(namespace='game_ocr', persistence='persistent_only')


def atomic_json(path, value):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(value, allow_nan=False, ensure_ascii=True), encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_publication(identity):
    path = service_directory(identity) / 'connection.json'
    if not path.exists():
        return None
    raw = path.read_bytes()
    if len(raw) > 32768:
        raise OCRServiceError('OCR publication exceeds its bound')
    value = json.loads(raw)
    if (value.get('identity') != identity.to_dict() or type(value.get('port')) is not int
            or not 0 < value['port'] < 65536 or type(value.get('epoch')) is not str
            or len(value['epoch']) != 32 or type(value.get('secret_ref')) is not str):
        raise OCRServiceError('Existing OCR owner has a different or invalid binding')
    return value


class LoopbackHTTPConnection(http.client.HTTPConnection):
    """Blocking loopback connect, then the finite transport timeout.

    On Windows a connect with a timeout is a non-blocking connect plus select
    and costs one system timer tick (~15 ms) even on loopback; a plain connect
    takes ~0.2 ms. A refused loopback connect fails after the same ~2 s in both
    modes, so the timeout still bounds every send and receive that follows.
    """
    def connect(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.connect((self.host, self.port))
            sock.settimeout(self.timeout)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except BaseException:
            sock.close()
            raise
        self.sock = sock


def rpc(publication, route, payload, *, token=None, timeout=15.0, raw=None, connection=None):
    """One authenticated call; ``connection`` keeps the caller's HTTP/1.1 stream.

    Without a connection the call is one-shot and closes its socket. A kept
    connection is closed after any failure, so the next call starts a fresh
    stream instead of reading a desynchronized one. Nothing is retried here.
    """
    token = token if token is not None else secrets_store().get_secret(publication['secret_ref'])
    if not token:
        raise OCRServiceError('OCR owner authentication is unavailable')
    port = publication['port']
    data = raw if raw is not None else json.dumps(payload, allow_nan=False).encode('utf-8')
    one_shot = connection is None
    if one_shot:
        connection = LoopbackHTTPConnection('127.0.0.1', port, timeout=timeout)
    else:
        connection.timeout = timeout
        if connection.sock is not None:
            connection.sock.settimeout(timeout)
    headers = {'Host': f'127.0.0.1:{port}', 'Authorization': 'Bearer ' + token,
               'X-Screph-OCR-Epoch': publication['epoch'],
               'Content-Type': 'application/octet-stream' if raw is not None else 'application/json'}
    if one_shot:
        headers['Connection'] = 'close'
    try:
        connection.request('POST', route, body=data, headers=headers)
        response = connection.getresponse()
        body = response.read(MAX_REPORT + 1)
        if len(body) > MAX_REPORT:
            raise OCRServiceError('OCR service reply exceeds its bound')
        result = json.loads(body)
        if response.status != 200:
            raise OCRServiceError(result.get('error', 'OCR service request failed'), details=result.get('details'))
        return result
    except BaseException:
        connection.close()
        raise
    finally:
        if one_shot:
            connection.close()


def _confirm_previous_exit(directory, publication):
    from screph_process.windows_broker_launch import observe_exact_process
    from screph_process.windows_process_identity import process_context
    identity = publication.get('host_identity')
    if identity is not None:
        observation = observe_exact_process(identity)
    else:
        # A pre-broker receipt has no birth. Absence still proves the old PID
        # ended; a currently occupied PID cannot be guessed to be a reuse.
        current = process_context(publication['host_pid'])
        observation = dict(exited=current is None, evidence='legacy_pid_absent' if current is None else
                           'legacy_birth_unavailable', host_pid=publication['host_pid'])
    if not observation['exited']:
        raise OCRServiceError('Unreachable previous OCR host has not confirmed exact exit')
    atomic_json(directory / ('exit-observation-' + publication['epoch'] + '.json'), observation)


def _mismatched_publication(directory):
    """The raw publication that ``read_publication`` refused (another runtime), or a retired one
    whose launch is still pending; None when there is neither."""
    path = directory / 'connection.json'
    if path.exists():
        value = json.loads(path.read_bytes())
        if type(value) is not dict:
            raise OCRServiceError('Existing OCR owner has an invalid binding')
        return value
    pending = directory / 'pending-launch.json'
    if pending.exists():
        nonce = json.loads(pending.read_bytes()).get('launch_nonce')
        for retired in sorted(directory.glob('connection-retired-*.json')):
            value = json.loads(retired.read_bytes())
            if type(value) is dict and value.get('launch_nonce') == nonce:
                return value
    return None


def _publication_process_alive(publication):
    from screph_process.windows_broker_launch import observe_exact_process
    identity = publication.get('host_identity')
    if identity is None:
        raise OCRServiceError('Previous OCR host lacks broker lifetime qualification')
    return not observe_exact_process(identity)['exited']


def _archive_exited_successful_launch(directory, publication):
    """Reconcile only a fully admitted old broker generation under both locks.

    The original pending bytes are archived, not discarded. A pending/unknown
    dispatch without matching successful admission is never made retryable.
    """
    from screph_process.windows_broker_launch import observe_exact_process
    import re
    pending = directory / 'pending-launch.json'
    raw = pending.read_bytes()
    value = json.loads(raw)
    nonce, digest = value.get('launch_nonce'), value.get('descriptor_sha256')
    if (publication is None or not isinstance(nonce, str) or not re.fullmatch('[0-9a-f]{32}', nonce)
            or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
            or publication.get('launch_nonce') != nonce or publication.get('descriptor_sha256') != digest):
        raise OCRServiceError('Pending broker launch does not match a successfully admitted owner')
    descriptor_path = directory / ('launch-' + nonce + '.json')
    receipt_path = directory / ('broker-' + nonce + '.json')
    if (Path(value.get('descriptor', '')).resolve() != descriptor_path.resolve()
            or Path(value.get('broker_receipt', '')).resolve() != receipt_path.resolve()):
        raise OCRServiceError('Pending broker artifact paths differ')
    descriptor_raw = descriptor_path.read_bytes()
    descriptor, broker = json.loads(descriptor_raw), json.loads(receipt_path.read_bytes())
    lifecycle = json.loads((directory / 'lifecycle.json').read_bytes())
    if (hashlib.sha256(descriptor_raw).hexdigest() != digest
            or descriptor.get('launch_nonce') != nonce or descriptor.get('identity') != publication.get('identity')
            or Path(descriptor.get('broker_receipt', '')).resolve() != receipt_path.resolve()
            or broker.get('schema') != 'screph.windows-broker.v1' or broker.get('status') != 'created'
            or broker.get('wmi_returncode') != 0 or broker.get('launch_nonce') != nonce
            or broker.get('descriptor_sha256') != digest
            or broker.get('launcher') != publication.get('launcher_identity')
            or broker.get('launcher_pid') != (publication.get('launcher_identity') or {}).get('pid')
            or any(lifecycle.get(key) != publication.get(key) for key in
                   ('identity','epoch','host_identity','launcher_identity','launch_nonce','descriptor_sha256'))
            or lifecycle.get('status') not in {'listening','draining','cleanup_pending','closed'}):
        raise OCRServiceError('Pending broker success/admission evidence differs; no relaunch')
    host, launcher = publication.get('host_identity'), publication.get('launcher_identity')
    if not host or not launcher or not observe_exact_process(host)['exited'] or not observe_exact_process(launcher)['exited']:
        raise OCRServiceError('Previous broker host/launcher exact exit remains unconfirmed')
    archive = directory / ('completed-launch-' + nonce + '.json')
    if archive.exists() or pending.read_bytes() != raw:
        raise OCRServiceError('Pending launch archive is ambiguous or changed')
    pending.rename(archive)  # Same filesystem; preserve exact bytes and every old receipt.
    return archive


def ensure_service(identity, *, command, execution=None, startup_timeout_sec=60.0, transport_timeout_sec=15.0):
    """Compose outside any contained operation. Does not load models or capture.

    ``execution`` (threads/device) must be the one ``identity.runtime`` was
    computed with; the host re-derives the digest and rejects a difference.
    """
    from .ocr_neural import DEFAULT_EXECUTION
    execution = DEFAULT_EXECUTION if execution is None else execution
    budget(startup_timeout_sec, preparation=True)
    directory = service_directory(identity)
    with AdvisoryFileLock(directory / 'startup.lock', timeout_seconds=startup_timeout_sec):
        mismatched = None
        try:
            publication = read_publication(identity)
        except OCRServiceError:
            # Another runtime (threads/device changed by the operator): a live owner still
            # refuses the consumer; one whose process has exited is retired below, not forked.
            mismatched = _mismatched_publication(directory)
            publication = None
        if publication is None and mismatched is None:
            mismatched = _mismatched_publication(directory)
        if publication is not None:
            try:
                status = rpc(publication, '/status', {}, timeout=transport_timeout_sec)
                if status.get('identity') != identity.to_dict():
                    raise OCRServiceError('OCR owner identity mismatch')
                if status['status'] == 'closing':
                    raise OCRServiceError('Previous OCR owner is still draining')
                if not _publication_process_alive(publication):
                    raise OCRServiceError('OCR publication belongs to an exited native process')
                return publication
            except (OSError, http.client.HTTPException):
                pass
        # An unreachable owner still holding its native lock cannot be replaced.
        lock = AdvisoryFileLock(directory / 'owner.lock')
        try:
            lock.acquire()
        except LockUnavailableError:
            if mismatched is not None:
                raise OCRServiceError('Existing OCR owner has a different binding and is still running') from None
            raise OCRServiceError('OCR owner is unreachable but still owns its resources') from None
        try:
            previous = publication if publication is not None else mismatched
            if previous is not None:
                _confirm_previous_exit(directory, previous)
            pending = directory / 'pending-launch.json'
            if pending.exists():
                _archive_exited_successful_launch(directory, previous)
            current = directory / 'connection.json'
            if mismatched is not None and current.exists():
                current.rename(directory / ('connection-retired-' + str(mismatched.get('epoch')) + '.json'))
        finally:
            lock.release()
        from screph_process.windows_broker_launch import launch_brokered_process
        from screph_process.windows_process_identity import process_context
        from utils.windows_wmi_process import create_process_through_wmi
        nonce = uuid.uuid4().hex
        deadline = time.monotonic() + startup_timeout_sec
        descriptor = directory / ('launch-' + nonce + '.json')
        broker_receipt = directory / ('broker-' + nonce + '.json')
        atomic_json(descriptor, dict(identity=identity.to_dict(), command=list(command),
                                    execution=execution.to_dict(), launch_nonce=nonce,
                                    broker_receipt=str(broker_receipt), expires_at=time.time() + startup_timeout_sec))
        digest = hashlib.sha256(descriptor.read_bytes()).hexdigest()
        atomic_json(pending, dict(launch_nonce=nonce, descriptor=str(descriptor), descriptor_sha256=digest,
                                 broker_receipt=str(broker_receipt)))
        environment = os.environ.copy()
        source = Path(__file__).resolve().parents[1]
        environment['PYTHONPATH'] = str(source)
        # The broker does not borrow input/recorder capability from its caller.
        for key in tuple(environment):
            if key.startswith('SCREPH_INPUT_') or key.startswith('SCREPH_GAME_OCR_'):
                environment.pop(key)
        launch_brokered_process(
            [sys.executable, '-B', '-m', 'vision.ocr_service_host', '--descriptor', str(descriptor),
             '--descriptor-sha256', digest, '--launch-nonce', nonce],
            create_process=create_process_through_wmi, cwd=str(source), environment=environment, receipt_path=broker_receipt,
            launch_nonce=nonce, descriptor_sha256=digest, timeout_sec=max(.001, deadline - time.monotonic()),
            expected_context=process_context())
        while time.monotonic() < deadline:
            publication = read_publication(identity)
            if publication is not None:
                try:
                    status = rpc(publication, '/status', {},
                                 timeout=min(transport_timeout_sec, max(.001, deadline-time.monotonic())))
                    if (status.get('identity') == identity.to_dict() and status['status'] != 'closing'
                            and publication.get('launch_nonce') == nonce
                            and publication.get('descriptor_sha256') == digest
                            and _publication_process_alive(publication)):
                        return publication
                except (OSError, http.client.HTTPException):
                    pass
            time.sleep(.1)
        raise OCRServiceError('OCR host startup deadline; ownership may still be pending, do not blindly relaunch')


class GameOCRClient:
    """A pinned model connection with one lease per active request.

    Readers may stay idle indefinitely between calls. Only the active request
    holds a renewable host lease; closing this object never stops the model.
    One HTTP connection serves the calls of one active request and is closed
    with it, so an idle reader holds neither a lease nor a host connection.
    """
    # Class defaults keep partially constructed test doubles on the legacy path.
    _connection = None
    _connection_used = 0.0
    _connection_scope = False
    _long_poll = False

    def __init__(self, identity, *, cancelled=None, warning=None, continue_on_timeout=False,
                 transport_timeout_sec=15.0, admission_timeout_sec=30.0):
        self.transport_timeout = budget(transport_timeout_sec)
        self.admission_timeout = budget(admission_timeout_sec)
        if type(continue_on_timeout) is not bool or warning is not None and not callable(warning):
            raise TypeError('Explicit OCR continuation policy and callable warning required')
        if continue_on_timeout and (cancelled is None or warning is None):
            raise TypeError('Continuing OCR requires cancellation and warning delivery')
        self.continue_on_timeout, self.warning = continue_on_timeout, warning
        self.identity = identity
        self.publication = read_publication(identity)
        if self.publication is None:
            raise OCRServiceError('Game-bound OCR owner must be composed before the operation child')
        self.token = secrets_store().get_secret(self.publication['secret_ref'])
        if continue_on_timeout:
            status = self._call('/status', {})
            if status.get('timeout_policy') != 'warn_continue_same_request':
                raise OCRServiceError('Existing OCR host needs a coordinated code reload for warning-only deadlines')
        self.lease = None
        self._request_lock = threading.RLock()
        self.cancelled = cancelled
        self.closed = False
        atexit.register(self.close)

    def _call(self, route, payload, **kwargs):
        kwargs.setdefault('timeout', self.transport_timeout)
        if not self._connection_scope:
            return rpc(self.publication, route, payload, token=self.token, **kwargs)
        if self._connection is None:
            self._connection = LoopbackHTTPConnection(
                '127.0.0.1', self.publication['port'], timeout=kwargs['timeout'])
        elif time.monotonic() - self._connection_used > KEEPALIVE_IDLE_S:
            # Nothing has been sent on it yet: a fresh stream, not a retry.
            self._connection.close()
        try:
            return rpc(self.publication, route, payload, token=self.token,
                       connection=self._connection, **kwargs)
        finally:
            self._connection_used = time.monotonic()

    def _close_connection(self):
        connection, self._connection = self._connection, None
        self._connection_scope = False
        if connection is not None:
            connection.close()

    def prepare(self, *, preparation_timeout_sec):
        return self._request('prepare', None, budget(preparation_timeout_sec, preparation=True))

    def recognize(self, image, *, backend, command, timeout_sec=30, execution=None):
        from .ocr_neural import neural_ocr_runtime_identity
        # Threads and device are part of the owner's runtime: a consumer whose
        # settings changed cannot silently use a model loaded another way.
        if backend != self.identity.backend or neural_ocr_runtime_identity(
                backend=backend, command=command, execution=execution) != self.identity.runtime:
            raise OCRServiceError('Consumer OCR runtime differs from the game owner')
        return self._request('recognize', image, budget(timeout_sec))

    def _request(self, kind, image, timeout):
        # Existing hosts already support attach/detach. No service restart or
        # heartbeat thread is needed when a cached reader is idle for >90s.
        with self._request_lock:
            self._check_cancelled()
            self._connection_scope = True
            try:
                reply = self._call('/attach', {})
                lease = reply['lease']
                self.lease = lease
                # Only an advertised capability changes the cadence; an older
                # host without it keeps its original sleep-polled protocol.
                self._long_poll = 'long_poll' in (reply.get('features') or ())
                try:
                    return self._request_attached(kind, image, timeout, lease)
                finally:
                    original = sys.exception()
                    try:
                        self._release_lease(lease)
                    except Exception as error:
                        if original is None:
                            raise
                        original.add_note('OCR request lease detach failed: ' + str(error))
            finally:
                self._close_connection()

    def _release_lease(self, lease):
        if self.lease != lease:
            return
        self.lease = None
        self._call('/detach', dict(lease=lease))

    def _request_attached(self, kind, image, timeout, lease):
        if self.closed:
            raise OCRServiceCancelled('OCR client is detached')
        request_id = uuid.uuid4().hex
        header = dict(lease=lease, request_id=request_id, kind=kind, timeout=timeout)
        pixels = b''
        if image is not None:
            import numpy as np
            if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim not in (2, 3)
                    or not 0 < image.size <= MAX_PIXELS):
                raise ValueError('Bounded uint8 OCR image required')
            pixels = np.ascontiguousarray(image).tobytes()
            header.update(shape=list(image.shape), image_sha256=hashlib.sha256(pixels).hexdigest())
        long_poll = self._long_poll
        if long_poll:
            header['wait_ms'] = CLIENT_WAIT_MS  # A busy host holds admission briefly.
        encoded = json.dumps(header).encode()
        packet = struct.pack('!I', len(encoded)) + encoded + pixels
        # Finite queue/transport allowance is separate from the accepted engine budget.
        started = time.monotonic()
        admission_deadline = started + self.admission_timeout
        accepted = False
        try:
            while not accepted:
                self._check_cancelled()
                reply = self._call('/submit', None, raw=packet)
                accepted = reply.get('status') == 'accepted'
                if not accepted:
                    if reply.get('status') != 'busy':
                        raise OCRServiceError('OCR serialized request admission deadline')
                    if time.monotonic() >= admission_deadline:
                        if not self.continue_on_timeout:
                            raise OCRServiceError('OCR serialized request admission deadline')
                        self._warn('admission', request_id, self.admission_timeout, started)
                        admission_deadline = time.monotonic() + self.admission_timeout
                    if not long_poll:
                        time.sleep(LEGACY_POLL_SLEEP_S)
            # Drop the duplicate source after the authenticated bounded handoff.
            image = pixels = packet = None
            started = time.monotonic()
            deadline = started + timeout + (0 if self.continue_on_timeout else self.transport_timeout)
            poll = dict(lease=lease, request_id=request_id, consume=True)
            if long_poll:
                poll['wait_ms'] = CLIENT_WAIT_MS  # The host replies as soon as the outcome exists.
            while True:
                self._check_cancelled()
                reply = self._call('/poll', poll)
                self._check_cancelled()  # A result delivered after STOP is never accepted.
                if reply['status'] == 'complete':
                    return reply['report']
                if reply['status'] == 'error':
                    raise OCRServiceError(reply['error'], details=reply.get('details'))
                if reply['status'] != 'running':
                    raise OCRServiceError('OCR request delivery/result is unknown; no automatic retry')
                if time.monotonic() >= deadline:
                    if not self.continue_on_timeout:
                        raise OCRServiceError('OCR response deadline; request cancelled and model drain retained by owner')
                    self._warn('preparation' if kind == 'prepare' else 'inference', request_id, timeout, started)
                    deadline = time.monotonic() + timeout
                if not long_poll:
                    time.sleep(LEGACY_POLL_SLEEP_S)
        except BaseException:
            # Cancel is idempotent; never resubmit an uncertain image request.
            try:
                self._call('/cancel', dict(lease=lease, request_id=request_id))
            except Exception:
                pass  # Exact host retains the same native request; no duplicate is admitted.
            raise

    def _warn(self, phase, request_id, interval, started):
        self._check_cancelled()
        self.warning(dict(kind=phase, request_id=request_id, interval_s=interval,
                          elapsed_s=time.monotonic()-started, continuing=True,
                          model_restarted=False, input_repeated=False))

    def _check_cancelled(self):
        if self.closed or self.cancelled is not None and self.cancelled():
            raise OCRServiceCancelled('OCR client request cancelled; game model remains owned')

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            with self._request_lock:
                if self.lease is not None:
                    self._release_lease(self.lease)
        finally:
            atexit.unregister(self.close)
