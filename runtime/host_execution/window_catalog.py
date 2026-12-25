"""Owner-enabled discovery of a paired user's visible application windows."""

from dataclasses import asdict, dataclass
import os
from pathlib import PureWindowsPath
from uuid import uuid4

from runtime.host_capture.protocol import token
from screph_capture.win32_targets import enumerate_top_level_windows, is_window_cloaked
from screph_process.windows_process_identity import process_context

from .protocol import Refused, digest, hex_string, require, window_instance
from .window_actions import FOCUS, RESOURCE_ACTIONS
from .window_identity import create_document, inspect_surface, read_document
from .window_resource import valid_executable
from .window_resource_node import _path, _reference


def policy_path(journal, *, node, pairing, slot):
    require(token(node) and token(slot) and (pairing is None or hex_string(pairing)), "window.invalid_catalog")
    key = digest(dict(node=node, pairing=pairing, slot=slot))
    path = journal / "window-catalog" / (key + ".json")
    require(path.resolve() == path, "window.invalid_storage")
    return path


def _rights(node, pairing, slot, backend, operations):
    require(token(node) and token(slot) and (pairing is None or hex_string(pairing)),
            "window.invalid_catalog")
    require(type(operations) in (tuple, list) and all(op in RESOURCE_ACTIONS for op in operations)
            and len(operations) == len(set(operations)), "window.invalid_catalog")
    needs_backend = any(op != FOCUS for op in operations)
    require(backend in ("hid", "serial", "faker_input") if needs_backend else backend is None,
            "window.invalid_backend")
    return dict(node=node, pairing=pairing, slot=slot, backend=backend, operations=list(operations))


def _policy(journal, node, pairing, slot):
    path = policy_path(journal, node=node, pairing=pairing, slot=slot)
    require(path.is_file() and path.resolve() == path, "window.catalog_disabled")
    policy = read_document(path)
    require(set(policy) == {"node", "pairing", "slot", "backend", "operations", "generation"}
            and hex_string(policy["generation"], 32), "window.invalid_catalog")
    _rights(**{k: v for k, v in policy.items() if k != "generation"})
    require((node, slot, pairing) == (policy["node"], policy["slot"], policy["pairing"]), "window.wrong_peer")
    return policy


def enable(journal, *, node, pairing, slot, backend, operations):
    """Install the local owner policy. Removing this file revokes every derived resource."""
    rights = _rights(node, pairing, slot, backend, operations)
    path = policy_path(journal, node=node, pairing=pairing, slot=slot)
    path.parent.mkdir(parents=True, exist_ok=True)
    policy = dict(rights, generation=uuid4().hex)
    try:
        create_document(path, policy)
    except Refused as error:
        if error.code != "window.approval_used":
            raise
        policy = _policy(journal, node, pairing, slot)
        require(all(policy[k] == v for k, v in rights.items()), "window.catalog_conflict")
    return digest(policy)


def update(journal, *, node, pairing, slot, backend, operations, expected):
    """Owner replaces one policy by its expected digest, retaining the old generation."""
    from .ledger import _acquire, _files
    from .protocol import DESKTOP_RESOURCE
    rights = _rights(node, pairing, slot, backend, operations)
    require(hex_string(expected), "window.invalid_catalog")
    path = policy_path(journal, node=node, pairing=pairing, slot=slot)
    lock = path.with_suffix('.update-lock')
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise Refused('window.catalog_update_busy') from None
    temp = path.with_name('.tmp-' + uuid4().hex)
    device_lock = None
    try:
        os.close(fd)
        device_lock = _acquire(_files(journal, DESKTOP_RESOURCE)[0])
        previous = _policy(journal, node, pairing, slot)
        require(digest(previous) == expected, 'window.catalog_conflict')
        archive = journal / 'window-catalog-history' / (expected + '.json')
        archive.parent.mkdir(parents=True, exist_ok=True)
        try:
            create_document(archive, previous)
        except Refused as error:
            if error.code != 'window.approval_used' or read_document(archive) != previous:
                raise
        policy = dict(rights, generation=uuid4().hex)
        with temp.open('x', encoding='utf-8', newline='\n') as stream:
            import json
            json.dump(policy, stream, allow_nan=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        require(digest(_policy(journal, node, pairing, slot)) == expected, 'window.catalog_conflict')
        os.replace(temp, path)
        return digest(policy)
    finally:
        if device_lock is not None:
            device_lock.rollback()
            device_lock.close()
        temp.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)


@dataclass(frozen=True)
class _TokenScope:
    logon: int
    integrity: int
    elevated: bool
    ui_access: bool
    privileges: frozenset
    enabled: frozenset

    def permits(self, target):
        return (self.logon == target.logon and target.integrity <= self.integrity
                and target.elevated <= self.elevated and target.ui_access <= self.ui_access
                and target.privileges <= self.privileges and target.enabled <= self.enabled)


def _token_scope(pid):
    import win32api
    import win32con
    import win32security as security

    process = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        token = security.OpenProcessToken(process, win32con.TOKEN_QUERY)
        try:
            def info(field):
                return security.GetTokenInformation(token, field)

            label = info(security.TokenIntegrityLevel)[0]
            privileges = info(security.TokenPrivileges)
            return _TokenScope(info(security.TokenStatistics)["AuthenticationId"],
                               label.GetSubAuthority(label.GetSubAuthorityCount() - 1),
                               bool(info(security.TokenElevation)), bool(info(security.TokenUIAccess)),
                               frozenset(luid for luid, _ in privileges),
                               frozenset(luid for luid, flags in privileges if flags & win32con.SE_PRIVILEGE_ENABLED))
        finally:
            token.Close()
    finally:
        process.Close()


def _within_scope(owner, pid):
    try:
        return owner.permits(_token_scope(pid))
    except Exception as error:
        if isinstance(error, PermissionError) or getattr(error, "winerror", None) == 5:
            return False
        raise


def _require_desktop(hwnd=None):
    """EnumWindows and the target must belong to the currently interactive desktop."""
    import win32api
    import win32con
    import win32process
    import win32service
    from runtime.host_capture._interactive import require_console

    require_console(os.getpid())
    active = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
    try:
        name = win32service.GetUserObjectInformation(active, win32con.UOI_NAME)
        threads = [win32api.GetCurrentThreadId()]
        pid = None
        if hwnd is not None:
            thread, pid = win32process.GetWindowThreadProcessId(hwnd)
            threads.append(thread)
        for thread in threads:
            desktop = win32service.GetThreadDesktop(thread)
            require(name and name == win32service.GetUserObjectInformation(desktop, win32con.UOI_NAME),
                    "window.inactive_desktop")
        return pid
    finally:
        active.CloseDesktop()


def validate(journal, row):
    """Recheck a derived resource whenever it is mounted or used."""
    policy = _policy(journal, row["node"], row["pairing"], row["slot"])
    require(row.get("catalog") == digest(policy) and all(row.get(k) == v for k, v in policy.items()),
            "window.resource_revoked")
    pid = _require_desktop(row["hwnd"])
    require(_within_scope(_token_scope(os.getpid()), pid), "window.privilege_denied")
    require(not is_window_cloaked(row["hwnd"]), "window.wrong_target")


def _publish(journal, row):
    resource = _reference(row)
    path = _path(journal, resource.identity)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        try:
            create_document(path, row)
        except Refused as error:
            if error.code != "window.approval_used":
                raise
    require(read_document(path) == row, "window.resource_revoked")
    return asdict(resource)


def _foreground():
    import win32gui

    return win32gui.GetForegroundWindow()


def discover(journal, fields, *, pairing):
    require(type(fields) is dict and set(fields) == {"node", "slot", "executable"}, "window.invalid_catalog")
    name = fields["executable"]
    require(valid_executable(name), "window.invalid_executable")
    policy = _policy(journal, fields["node"], pairing, fields["slot"])
    _require_desktop()
    user = process_context()
    require(user and user["running"], "window.wrong_user")
    owner = _token_scope(os.getpid())
    identity = digest(policy)
    matches = []
    for info in enumerate_top_level_windows(exclude_process_id=os.getpid()):
        if info.minimized:
            continue
        try:
            proc = process_context(info.process_id, include_image=True)
        except Exception as error:
            # A process of another user or of the system is not a candidate.
            if isinstance(error, PermissionError) or getattr(error, "winerror", None) == 5:
                continue
            raise
        if (not proc or not proc["running"] or proc["user_sid"] != user["user_sid"]
                or proc["session_id"] != user["session_id"]):
            continue
        if PureWindowsPath(proc["image"]).name.lower() != name.lower() or is_window_cloaked(info.hwnd):
            continue
        if not _within_scope(owner, info.process_id):
            continue
        surface = inspect_surface(info.hwnd, info.process_id, variable_title=True)
        require(surface.created_at == proc["created_at"] and surface.executable == proc["image"]
                and surface.user == user["user_sid"] and surface.session == user["session_id"]
                and surface.window_class == info.class_name, "window.target_changed")
        instance = window_instance(policy["node"], policy["slot"], surface.pid, surface.created_at)
        row = dict(policy, catalog=identity, instance_id=instance, width=surface.width, height=surface.height,
                   hwnd=surface.hwnd, resource_stamp=surface.resource_stamp)
        validate(journal, row)
        current = inspect_surface(surface.hwnd, surface.pid, variable_title=True)
        require(current.resource_stamp == surface.resource_stamp, "window.target_changed")
        matches.append((current, row))
    foreground = _foreground()
    result = [dict(title=s.title, pid=s.pid, native_id=s.hwnd, created_at=s.created_at, window_class=s.window_class,
                   foreground=s.hwnd == foreground, resource=_publish(journal, row)) for s, row in matches]
    _require_desktop()
    require(_policy(journal, fields["node"], pairing, fields["slot"]) == policy, "window.resource_revoked")
    return result
