"""Portable recovery/ABI fault tests; no systemd/cgroup mutation or process launch."""
from __future__ import annotations

import ctypes
from dataclasses import FrozenInstanceError
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from screph_process import linux_scope_recovery as recovery
from screph_process import linux_scope_recovery_native as native_module


MACHINE = "a" * 32
BOOT = "b" * 32
INVOCATION = "c" * 32
NONCE = "d" * 32
UNIT = "screph-worker-" + NONCE + ".scope"
GROUP = "/user.slice/user-1000.slice/user@1000.service/app.slice/" + UNIT
MOUNT = (1 << 48) + 7
ROOT = (0x4101, 0x4000, 1, MOUNT, 0, 29)
ORIGINAL_GROUP = (0x4101, 0x4000, 919, MOUNT, 0, 29)


def identity():
    return recovery.LinuxScopeRecoveryIdentity(1, MACHINE, BOOT, UNIT, INVOCATION, NONCE,
                                               MOUNT, GROUP, 919, 0, 29)


class Native:
    """Held fd metadata stays attached to its original object after path reuse."""

    def __init__(self):
        self.stats = {10: ROOT, 11: ORIGINAL_GROUP}
        self.root_path = ROOT
        self.group_path = ORIGINAL_GROUP
        self.opened = []
        self.closed = []
        self.calls = []
        self.root_effects = []
        self.group_effects = []
        self.contexts = [(MACHINE, BOOT)]
        self.units = [(INVOCATION, GROUP)]
        self.events = [b"populated 0\nfrozen 0\n"]
        self.close_error = False
        self.on_root = self.on_group = self.on_query = self.on_close = None

    @staticmethod
    def next_value(values):
        value = values.pop(0) if len(values) > 1 else values[0]
        if isinstance(value, BaseException):
            raise value
        return value

    def allocated(self, stat):
        descriptor = 100 + len(self.opened)
        self.opened.append(descriptor)
        self.stats[descriptor] = stat
        return descriptor

    def read_context(self):
        self.calls.append("context")
        return self.next_value(self.contexts)

    def stat_fd(self, descriptor):
        self.calls.append(("stat", descriptor))
        return self.stats[descriptor]

    def filesystem_magic(self, descriptor):
        self.calls.append(("fs", descriptor))
        return 0x63677270

    def open_root(self):
        self.calls.append("root")
        if self.root_effects:
            value = self.root_effects.pop(0)
            if isinstance(value, BaseException):
                raise value
        descriptor = self.allocated(self.root_path)
        if self.on_root:
            self.on_root()
        return descriptor

    def open_group(self, root_fd, relative_path):
        assert root_fd in self.stats and relative_path == GROUP[1:]
        self.calls.append(("group", root_fd))
        value = self.group_effects.pop(0) if self.group_effects else self.group_path
        if isinstance(value, BaseException):
            raise value
        descriptor = self.allocated(value)
        if self.on_group:
            self.on_group()
        return descriptor

    def query_unit(self, unit_name, *, deadline):
        assert unit_name == UNIT and type(deadline) is float
        self.calls.append("unit")
        if self.on_query:
            self.on_query()
        return self.next_value(self.units)

    def read_events(self, descriptor):
        assert descriptor in self.stats
        self.calls.append(("events", descriptor))
        return self.next_value(self.events)

    def close_fd(self, descriptor):
        assert descriptor not in self.closed and descriptor in self.opened
        self.closed.append(descriptor)
        if self.on_close:
            self.on_close()
        if self.close_error:
            raise OSError("ambiguous close error")


def capture(native, **changed):
    options = dict(unit_name=UNIT, invocation_id=INVOCATION, control_group=GROUP,
                   launch_nonce=NONCE, native=native, unit_query=native.query_unit)
    options.update(changed)
    return recovery.capture_recovery_identity(10, 11, **options)


def probe(native, **changed):
    return recovery.probe_recovery_identity(identity(), native=native, **changed)


def assert_closed(native):
    assert native.closed == list(reversed(native.opened))
    assert 10 not in native.closed and 11 not in native.closed


def test_portable_strict_codec_is_inert_in_a_fresh_windows_capable_process():
    script = """
import json, sys
from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity, probe_recovery_identity
data = json.loads(sys.argv[1])
value = LinuxScopeRecoveryIdentity.from_document(data)
assert value.to_document() == data
assert 'screph_process.linux_scope_recovery_native' not in sys.modules
assert 'screph_process.linux_scope_bus' not in sys.modules
assert not any(name.startswith(('runtime', 'PySide6', 'training_experiments')) for name in sys.modules)
if sys.platform != 'linux':
    outcome = probe_recovery_identity(value)
    assert outcome.cleanup_complete is False and outcome.code == 'recovery_platform_unsupported'
    assert 'screph_process.linux_scope_recovery_native' not in sys.modules
"""
    completed = subprocess.run([sys.executable, "-c", script, json.dumps(identity().to_document())],
                               cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=5)
    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize("field,value", [
    ("version", True), ("version", 2), ("machine_id", "0" * 32), ("boot_id", "B" * 32),
    ("boot_id", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"), ("invocation_id", b"c" * 16),
    ("launch_nonce", "0" * 32), ("root_mount_id_unique", True), ("root_mount_id_unique", 0),
    ("root_mount_id_unique", 1 << 64), ("group_inode", 1), ("group_inode", 919.0),
    ("root_device_minor", -1), ("root_device_major", 1 << 32),
    ("unit_name", "foo.service"), ("control_group", "relative/" + UNIT),
    ("control_group", "/user.slice/../" + UNIT), ("control_group", "/user.slice//" + UNIT),
    ("control_group", "/user.slice/" + UNIT + "/"), ("control_group", "/x\x00/" + UNIT),
    ("control_group", "/x\\y/" + UNIT), ("control_group", "/wrong.scope"),
])
def test_identity_rejects_unknown_versions_types_uuid_and_paths(field, value):
    document = identity().to_document()
    document[field] = value
    with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_identity_invalid"):
        recovery.LinuxScopeRecoveryIdentity.from_document(document)


@pytest.mark.parametrize("mutation", [lambda value: value.update(extra=1), lambda value: value.pop("boot_id")])
def test_identity_decoder_rejects_missing_or_unknown_fields(mutation):
    document = identity().to_document()
    mutation(document)
    with pytest.raises(recovery.LinuxScopeRecoveryError):
        recovery.LinuxScopeRecoveryIdentity.from_document(document)


def test_identity_and_result_are_immutable_and_unknown_is_never_implicitly_truthy():
    value = identity()
    with pytest.raises(FrozenInstanceError):
        value.group_inode = 2
    result = recovery.LinuxScopeRecoveryResult(False, "recovery_mount_changed")
    assert recovery.LinuxScopeRecoveryResult.from_document(result.to_document()) == result
    with pytest.raises(TypeError):
        bool(result)
    for complete, code in [(True, "recovery_mount_changed"), (False, "recovery_removed"), (1, "recovery_empty")]:
        with pytest.raises(ValueError):
            recovery.LinuxScopeRecoveryResult(complete, code)


def test_capture_attests_original_fds_and_checked_path_without_substitution():
    native = Native()
    native.events = [b"populated 1\nfrozen 0\n"]  # The activation-blocked guardian may already populate the group.
    value = capture(native)
    assert value == identity() and native.calls.count("unit") == 3
    assert ("events", 11) in native.calls  # Read from the original held owner fd.
    assert native.stats[10] == ROOT and native.stats[11] == ORIGINAL_GROUP
    assert_closed(native)


@pytest.mark.parametrize("which", ["root", "group"])
def test_capture_rejects_constrained_path_replacement_even_when_original_fd_survives(which):
    native = Native()
    if which == "root":
        native.root_path = (*ROOT[:3], MOUNT + 1, *ROOT[4:])
    else:
        native.group_path = (*ORIGINAL_GROUP[:2], 920, *ORIGINAL_GROUP[3:])
    with pytest.raises(recovery.LinuxScopeRecoveryError):
        capture(native)
    assert_closed(native)


def test_capture_rejects_group_path_reuse_after_the_unit_callback():
    native = Native()
    native.on_query = lambda: setattr(native, "group_path", (*ORIGINAL_GROUP[:2], 920, *ORIGINAL_GROUP[3:]))
    with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_group_changed"):
        capture(native)
    assert_closed(native)


@pytest.mark.parametrize("phase", ["root", "group", "query", "close"])
@pytest.mark.parametrize("operation", ["capture", "probe"])
def test_late_external_operation_never_grants_success_and_every_new_fd_is_closed(monkeypatch, phase, operation):
    clock = [100.0]
    monkeypatch.setattr(recovery.time, "monotonic", lambda: clock[0])
    native = Native()
    setattr(native, "on_" + phase, lambda: clock.__setitem__(0, clock[0] + 3.0))
    if operation == "capture":
        with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_timeout"):
            capture(native)
    else:
        outcome = probe(native)
        assert outcome.cleanup_complete is False and outcome.code == "recovery_timeout"
    assert_closed(native)


@pytest.mark.parametrize("operation", ["capture", "probe"])
def test_every_close_is_attempted_and_close_failure_withholds_identity_or_proof(operation):
    native = Native()
    native.close_error = True
    if operation == "capture":
        with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_fd_close_failed"):
            capture(native)
    else:
        result = probe(native)
        assert result.cleanup_complete is False and result.code == "recovery_fd_close_failed"
    assert_closed(native)


def test_only_directory_enoent_under_exact_root_proves_removal_without_a_unit():
    native = Native()
    native.group_effects = [FileNotFoundError(errno.ENOENT, "original directory removed")]
    result = probe(native, unit_query=lambda *args, **kw: pytest.fail("removed group cannot require unit presence"))
    assert result.cleanup_complete is True and result.code == "recovery_removed"
    assert_closed(native)


@pytest.mark.parametrize("error", [errno.EPERM, errno.EACCES, errno.EXDEV, errno.ELOOP, errno.ENOTDIR, errno.EIO])
def test_other_group_lookup_failures_are_unknown(error):
    native = Native()
    native.group_effects = [OSError(error, "lookup unavailable")]
    result = probe(native)
    assert result.cleanup_complete is False and result.code == "recovery_lookup_failed"
    assert_closed(native)


def test_root_enoent_is_not_original_group_removal():
    native = Native()
    native.root_effects = [FileNotFoundError(errno.ENOENT, "root unavailable")]
    result = probe(native)
    assert result.cleanup_complete is False and result.code == "recovery_lookup_failed"
    assert_closed(native)


def test_eagain_retry_is_finite_and_only_a_later_directory_enoent_proves_removal():
    native = Native()
    native.group_effects = [OSError(errno.EAGAIN, "rename raced"), FileNotFoundError(errno.ENOENT, "removed")]
    assert probe(native).cleanup_complete is True
    assert len([call for call in native.calls if type(call) is tuple and call[0] == "group"]) == 2
    exhausted = Native()
    exhausted.group_effects = [OSError(errno.EAGAIN, "race")] * 4
    result = probe(exhausted)
    assert result.cleanup_complete is False and result.code == "recovery_lookup_retry_exhausted"
    assert len(exhausted.group_effects) == 1
    assert_closed(native)
    assert_closed(exhausted)


@pytest.mark.parametrize("changed,code", [
    (("e" * 32, BOOT), "recovery_host_changed"), ((MACHINE, "e" * 32), "recovery_boot_changed"),
    ((MACHINE, "0" * 32), "recovery_context_unknown"),
])
def test_host_or_boot_mismatch_never_infers_cleanup_from_reboot(changed, code):
    native = Native()
    native.contexts = [changed]
    native.group_effects = [FileNotFoundError(errno.ENOENT, "would be removed")]
    result = probe(native)
    assert result.cleanup_complete is False and result.code == code
    assert not native.opened


def test_context_change_after_directory_enoent_withholds_removal_proof():
    native = Native()
    native.contexts = [(MACHINE, BOOT), (MACHINE, "e" * 32)]
    native.group_effects = [FileNotFoundError(errno.ENOENT, "removed")]
    result = probe(native)
    assert result.cleanup_complete is False and result.code == "recovery_boot_changed"
    assert_closed(native)


@pytest.mark.parametrize("stat,code", [
    ((0x1101, *ROOT[1:]), "recovery_statx_incomplete"),  # Reused ordinary mount ID cannot substitute.
    ((0x4100, *ROOT[1:]), "recovery_statx_incomplete"),
    ((ROOT[0], 0x8000, *ROOT[2:]), "recovery_root_unconfirmed"),
    ((*ROOT[:2], 777, *ROOT[3:]), "recovery_root_unconfirmed"),
    ((*ROOT[:3], MOUNT + 1, *ROOT[4:]), "recovery_mount_changed"),
    ((*ROOT[:4], 1, 29), "recovery_device_changed"),
])
def test_root_mask_type_inode_unique_mount_and_consistency_are_required(stat, code):
    native = Native()
    native.root_path = stat
    result = probe(native)
    assert result.cleanup_complete is False and result.code == code
    assert_closed(native)


def test_foreign_filesystem_cannot_supply_removal_proof():
    native = Native()
    native.filesystem_magic = lambda fd: 0x1234
    native.group_effects = [FileNotFoundError(errno.ENOENT, "removed")]
    result = probe(native)
    assert result.cleanup_complete is False and result.code == "recovery_filesystem_unconfirmed"
    assert not any(type(call) is tuple and call[0] == "group" for call in native.calls)
    assert_closed(native)


def test_existing_group_requires_empty_events_and_repeated_matching_identity():
    native = Native()
    result = probe(native)
    assert result.cleanup_complete is True and result.code == "recovery_empty"
    assert native.calls.count("unit") == 3
    assert len([call for call in native.calls if type(call) is tuple and call[0] == "events"]) == 2
    assert_closed(native)
    populated = Native()
    populated.events = [b"populated 1\nfrozen 0\n"]
    result = probe(populated)
    assert result.cleanup_complete is False and result.code == "recovery_populated"
    assert_closed(populated)


@pytest.mark.parametrize("event", [b"", b"frozen 0\n", b"populated 0", b"populated 0\npopulated 0\n",
                                  b"populated 2\n", b"populated false\n", b"populated  0\n",
                                  b"populated 0\nunknown 0\n", b"x" * 4097,
                                  FileNotFoundError(errno.ENOENT, "events unavailable"), PermissionError()])
def test_missing_or_malformed_events_are_never_directory_removal(event):
    native = Native()
    native.events = [event]
    result = probe(native)
    assert result.cleanup_complete is False
    assert result.code in {"recovery_events_invalid", "recovery_events_unconfirmed"}
    assert_closed(native)


@pytest.mark.parametrize("unit", [("e" * 32, GROUP), (INVOCATION, "/other/" + UNIT),
                                 (None, GROUP), [INVOCATION, GROUP], FileNotFoundError()])
def test_missing_changed_or_untyped_unit_is_unknown_even_for_empty_group(unit):
    native = Native()
    native.units = [unit]
    result = probe(native)
    assert result.cleanup_complete is False and result.code in {"recovery_unit_unconfirmed", "recovery_unit_changed"}
    assert_closed(native)


def test_last_unit_change_or_repopulation_prevents_empty_proof():
    native = Native()
    native.units = [(INVOCATION, GROUP), (INVOCATION, GROUP), ("e" * 32, GROUP)]
    result = probe(native)
    assert result.cleanup_complete is False and result.code == "recovery_unit_changed"
    repopulated = Native()
    repopulated.events = [b"populated 0\n", b"populated 1\n"]
    result = probe(repopulated)
    assert result.cleanup_complete is False and result.code == "recovery_populated"
    assert_closed(native)
    assert_closed(repopulated)


def test_path_inode_aba_is_unknown_but_actual_directory_removal_remains_proof():
    native = Native()
    reused = (*ORIGINAL_GROUP[:2], 920, *ORIGINAL_GROUP[3:])
    native.group_effects = [ORIGINAL_GROUP, reused]
    result = probe(native)
    assert result.cleanup_complete is False and result.code == "recovery_group_changed"
    assert native.stats[native.opened[1]] == ORIGINAL_GROUP
    removed = Native()
    removed.group_effects = [ORIGINAL_GROUP, FileNotFoundError(errno.ENOENT, "removed during probe")]
    result = probe(removed)
    assert result.cleanup_complete is True and result.code == "recovery_removed"
    assert_closed(native)
    assert_closed(removed)


def test_native_adapter_construction_is_inert_and_linux_abi_layouts_are_exact(monkeypatch):
    monkeypatch.setattr(native_module.ctypes, "CDLL", lambda *args, **kw: pytest.fail("constructed library"))
    native = native_module.LinuxScopeRecoveryNative()
    assert native._lib is None and native._syscalls is None
    assert ctypes.sizeof(native_module._Statx) == 256
    assert native_module._Statx.mode.offset == 28
    assert native_module._Statx.ino.offset == 32
    assert native_module._Statx.dev_major.offset == 136
    assert native_module._Statx.mnt_id.offset == 144
    assert ctypes.sizeof(native_module._OpenHow) == 24
    assert ctypes.sizeof(native_module._Statfs) == 120
    assert native_module._Statfs.type.offset == 0 and native_module._Statfs.fsid.offset == 56


@pytest.mark.parametrize("architecture,expected", [("x86_64", (332, 437)), ("aarch64", (291, 437))])
def test_only_the_exact_linux_lp64_syscall_profile_is_admitted(architecture, expected):
    assert native_module._profile_syscalls(architecture, "6.8.0-custom", 8, 8, "little") == expected
    for value in [(architecture, "6.7.9", 8, 8, "little"), (architecture, "unknown", 8, 8, "little"),
                  (architecture, "6.8", 4, 4, "little"), (architecture, "6.8", 8, 8, "big"),
                  ("riscv64", "6.8", 8, 8, "little")]:
        with pytest.raises(recovery.LinuxScopeRecoveryError):
            native_module._profile_syscalls(*value)


def test_statx_abi_requests_unique_mount_identity_and_decodes_uint64_without_truncation():
    native = native_module.LinuxScopeRecoveryNative()

    def syscall(number, fd, path, flags, mask, output):
        assert number.value == 332 and fd.value == 10 and path.value == b""
        assert flags.value == 0x1900 and mask.value == 0x4101
        value = ctypes.cast(output, ctypes.POINTER(native_module._Statx)).contents
        value.mask, value.mode, value.ino, value.mnt_id = 0x4101, 0x4000, 1, MOUNT
        value.dev_major, value.dev_minor = 0, 29
        return 0

    native._lib = SimpleNamespace(syscall=syscall)
    native._syscalls = (332, 437)
    assert native.stat_fd(10) == ROOT


@pytest.mark.parametrize("failure", [errno.ENOSYS, errno.EINVAL])
def test_missing_statx_api_never_falls_back_to_ordinary_mount_id(failure):
    native = native_module.LinuxScopeRecoveryNative()

    def syscall(*args):
        ctypes.set_errno(failure)
        return -1

    native._lib, native._syscalls = SimpleNamespace(syscall=syscall), (332, 437)
    with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_statx_unavailable"):
        native.stat_fd(10)


def linux_flags(monkeypatch):
    for name, value in {"O_RDONLY": 0, "O_DIRECTORY": 0x10000, "O_CLOEXEC": 0x80000,
                        "O_NOFOLLOW": 0x20000, "O_NONBLOCK": 0x800}.items():
        monkeypatch.setattr(native_module.os, name, value, raising=False)


def test_root_lookup_rejects_intermediate_symlinks_but_allows_its_mount_crossing(monkeypatch):
    linux_flags(monkeypatch)
    native = native_module.LinuxScopeRecoveryNative()
    native._lib = object()
    closed, calls = [], []
    monkeypatch.setattr(native_module.os, "open", lambda path, flags: 50 if path == "/" else pytest.fail(path))
    monkeypatch.setattr(native_module.os, "close", closed.append)

    def openat(directory, path, flags, resolve):
        calls.append((directory, path, flags, resolve))
        return 51

    monkeypatch.setattr(native, "_openat2", openat)
    assert native.open_root() == 51
    assert calls == [(50, "sys/fs/cgroup", 0x90000, 0x04)]
    assert closed == [50]
    assert native.open_group(51, GROUP[1:]) == 51
    assert calls[-1][3] == 0x0d  # BENEATH | NO_SYMLINKS | NO_XDEV.


def test_openat2_abi_is_read_only_zero_mode_with_exact_resolve_and_size():
    native = native_module.LinuxScopeRecoveryNative()

    def syscall(number, directory, path, how_pointer, size):
        assert number.value == 437 and directory.value == 10 and path.value == b"child"
        how = ctypes.cast(how_pointer, ctypes.POINTER(native_module._OpenHow)).contents
        assert (how.flags, how.mode, how.resolve, size.value) == (0x90000, 0, 0x0d, 24)
        return 60

    native._lib, native._syscalls = SimpleNamespace(syscall=syscall), (332, 437)
    assert native._openat2(10, "child", 0x90000, 0x0d) == 60


def test_native_events_close_its_exact_fd_after_read_failure_and_never_close_borrowed_group(monkeypatch):
    native = native_module.LinuxScopeRecoveryNative()
    closed = []
    monkeypatch.setattr(native, "_open_events", lambda fd: 20)
    monkeypatch.setattr(native, "stat_fd", lambda fd: ORIGINAL_GROUP if fd == 11 else (0x4101, 0x8000, 33, MOUNT, 0, 29))
    monkeypatch.setattr(native, "filesystem_magic", lambda fd: 0x63677270)
    monkeypatch.setattr(native_module.os, "read", lambda *args: (_ for _ in ()).throw(OSError("read failed")))
    monkeypatch.setattr(native_module.os, "close", closed.append)
    with pytest.raises(OSError):
        native.read_events(11)
    assert closed == [20]


def test_native_read_budget_cannot_spin_on_an_infinite_event_stream(monkeypatch):
    reads = []

    def read(fd, limit):
        reads.append(limit)
        return b"x"

    monkeypatch.setattr(native_module.os, "read", read)
    with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_events_invalid"):
        native_module.LinuxScopeRecoveryNative._read_all(1, 4096)
    assert len(reads) == 8


@pytest.mark.parametrize("mode", [0x1000, 0x2000, 0x4000, 0x6000])
def test_special_context_file_is_nonblocking_rejected_closed_and_never_read(monkeypatch, mode):
    linux_flags(monkeypatch)
    opened, closed = [], []

    def open_file(path, flags):
        opened.append((path, flags))
        return 20

    monkeypatch.setattr(native_module.os, "open", open_file)
    monkeypatch.setattr(native_module.os, "fstat", lambda fd: SimpleNamespace(st_mode=mode))
    monkeypatch.setattr(native_module.os, "close", closed.append)
    monkeypatch.setattr(native_module.os, "read", lambda *args: pytest.fail("read special host context"))
    with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_context_unknown"):
        native_module.LinuxScopeRecoveryNative()._context_file("/etc/machine-id", 33)
    assert opened == [("/etc/machine-id", 0xa0800)] and closed == [20]


@pytest.mark.parametrize("condition", ["matching", "invocation_changed", "close_failed"])
def test_default_dbus_query_revalidates_pair_and_closes_before_return(monkeypatch, condition):
    from screph_process import linux_scope_bus
    calls = []

    class Bus:
        def unit_path(self, unit, *, deadline):
            calls.append("path")
            return "/unit"

        def property(self, path, interface, name, *, deadline):
            calls.append(name)
            if name == "ControlGroup":
                return GROUP
            if condition == "invocation_changed" and calls.count("InvocationID") == 2:
                return bytes.fromhex("e" * 32)
            return bytes.fromhex(INVOCATION)

        def close(self):
            calls.append("close")
            if condition == "close_failed":
                raise OSError("close failed")

    monkeypatch.setattr(linux_scope_bus, "SystemdUserScopeBus", Bus)
    if condition == "matching":
        assert native_module.LinuxScopeRecoveryNative.query_unit(UNIT, deadline=999.0) == (INVOCATION, GROUP)
    else:
        with pytest.raises(recovery.LinuxScopeRecoveryError, match="recovery_unit_unconfirmed"):
            native_module.LinuxScopeRecoveryNative.query_unit(UNIT, deadline=999.0)
    assert calls == ["path", "InvocationID", "ControlGroup", "InvocationID", "close"]


@pytest.mark.skipif(sys.platform != "linux" or os.environ.get("SCREPH_RUN_LINUX_SCOPE_RECOVERY_SMOKE") != "1",
                    reason="opt-in read-only Linux >=6.8 root/statx/openat2 smoke")
def test_native_linux_read_only_root_smoke():
    native = native_module.LinuxScopeRecoveryNative()
    context = native.read_context()
    assert all(recovery._uuid_hex(value) for value in context)
    root = native.open_root()
    try:
        first = native.stat_fd(root)
        assert native.filesystem_magic(root) == 0x63677270
        assert first[0] & 0x4101 == 0x4101 and first[1] & 0xf000 == 0x4000
        assert first[2] == 1 and first[3] > 0
        assert native.stat_fd(root) == first
    finally:
        native.close_fd(root)
