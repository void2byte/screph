"""Explicit durable launch through local WMI, independent of the caller's tree.

This is not ordinary child-process containment. The consumer must already own
the durable lifetime, single-instance lock and confirmed cleanup. A timeout or
COM failure is an unknown launch, never permission for a second launch.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

from .windows_process_identity import process_context


class BrokerLaunchError(RuntimeError):
    pass


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=True, allow_nan=False), encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def observe_exact_process(identity):
    current = process_context(identity['pid'])
    if current is None:
        return dict(exited=True, evidence='pid_absent', expected=identity)
    if current['created_at'] != identity['created_at']:
        return dict(exited=True, evidence='pid_reused', expected=identity, current=current)
    return dict(exited=not current['running'], evidence='exact_native_process', expected=identity, current=current)


def launch_brokered_process(command, *, create_process, cwd, environment, receipt_path, launch_nonce,
                            descriptor_sha256, timeout_sec=60.0, expected_context=None):
    """One bounded, journalled WMI dispatch; return only confirmed launcher birth.

    ``create_process(command, cwd, environment)`` performs the WMI call and returns
    its code and PID; see ``utils.windows_wmi_process``.

    The durable consumer writes a pending marker before calling this function.
    On timeout the daemon COM thread may still complete the same dispatch and
    update its receipt. Neither this API nor its consumer may retry an unknown.
    """
    if (not isinstance(command, (list, tuple)) or not command or
            any(type(x) is not str or '\0' in x for x in command) or
            not Path(command[0]).is_absolute() or not Path(cwd).is_absolute() or
            len(subprocess.list2cmdline(command)) >= 32767):
        raise ValueError('Absolute executable/cwd and bounded argument list required')
    if not re.fullmatch('[0-9a-f]{32}', launch_nonce) or not re.fullmatch('[0-9a-f]{64}', descriptor_sha256):
        raise ValueError('Exact launch nonce and descriptor digest required')
    if not math.isfinite(timeout_sec) or not 0 < timeout_sec <= 600:
        raise ValueError('Broker launch timeout must be finite and in (0, 600]')
    if any(type(k) is not str or not k or '=' in k or '\0' in k or
           type(v) is not str or '\0' in v for k, v in environment.items()):
        raise ValueError('Invalid explicit environment')
    context = process_context() if expected_context is None else dict(expected_context)
    receipt_path = Path(receipt_path)
    if receipt_path.exists():
        raise BrokerLaunchError('This broker dispatch already has a receipt; reconcile it before any retry')
    receipt = dict(schema='screph.windows-broker.v1', launch_nonce=launch_nonce,
                   descriptor_sha256=descriptor_sha256, caller=context, status='dispatch_pending',
                   created_at_utc_ns=time.time_ns(), broker='local_wmi_win32_process', hidden=True)
    atomic_json(receipt_path, receipt)
    complete = threading.Event()
    errors = []

    def dispatch():
        try:
            code, pid = create_process(list(command), str(cwd), dict(environment))
            receipt.update(wmi_returncode=code, launcher_pid=pid)
            if code:
                receipt.update(status='rejected', no_process_created=True)
                raise BrokerLaunchError(f'Windows broker rejected process creation ({code})')
            launcher = process_context(pid)
            if launcher is None or not launcher['running']:
                raise BrokerLaunchError('Broker launcher identity was not confirmed')
            receipt['launcher'] = launcher
            if any(launcher[key] != context[key] for key in ('user_sid', 'session_id')):
                raise BrokerLaunchError('Broker launcher user/session differs from caller')
            receipt.update(status='created')
        except BaseException as error:
            if receipt['status'] != 'rejected':
                receipt.update(status='unknown')
            receipt.update(error_type=type(error).__name__, error=str(error))
            errors.append(error)
        finally:
            try:
                atomic_json(receipt_path, receipt)
            except BaseException as error:
                errors.append(error)
            complete.set()

    threading.Thread(target=dispatch, name='durable-wmi-dispatch', daemon=True).start()
    if not complete.wait(timeout_sec):
        raise BrokerLaunchError('Windows broker launch is pending after deadline; do not repeat the dispatch')
    if errors:
        raise BrokerLaunchError('Windows broker launch did not confirm; inspect its receipt') from errors[0]
    return receipt


def verify_broker_claim(receipt_path, *, launch_nonce, descriptor_sha256, timeout_sec):
    """A brokered child proves its exact origin and same-user/session before work."""
    deadline = time.monotonic() + max(0, timeout_sec)
    while True:
        path = Path(receipt_path)
        receipt = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if receipt.get('status') == 'created':
            break
        if receipt.get('status') in ('unknown', 'rejected') or time.monotonic() >= deadline:
            raise BrokerLaunchError('Broker launch has no confirmed receipt; child admission rejected')
        time.sleep(.05)
    if receipt.get('launch_nonce') != launch_nonce or receipt.get('descriptor_sha256') != descriptor_sha256:
        raise BrokerLaunchError('Broker launch nonce/descriptor mismatch')
    current = process_context()
    caller, launcher = receipt['caller'], receipt['launcher']
    if any(current[key] != caller[key] for key in ('user_sid', 'session_id')):
        raise BrokerLaunchError('Brokered child has a different user/session')
    # CPython venv redirectors are a real, short launcher->native child edge.
    # Do not substitute numeric parent identity for the recorded launcher birth.
    if current['pid'] == launcher['pid']:
        if current['created_at'] != launcher['created_at']:
            raise BrokerLaunchError('Broker launcher PID was reused')
    elif os.getppid() != launcher['pid'] or observe_exact_process(launcher)['exited']:
        raise BrokerLaunchError('Brokered child is not the exact launcher or its native child')
    return dict(launch_nonce=launch_nonce, descriptor_sha256=descriptor_sha256,
                caller=caller, launcher=launcher, host=current)


def read_verified_descriptor(path, expected_sha256):
    raw = Path(path).read_bytes()
    if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise BrokerLaunchError('Durable descriptor digest/size rejected')
    return json.loads(raw)
