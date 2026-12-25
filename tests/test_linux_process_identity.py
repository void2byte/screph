"""Portable adversarial observer/ABI tests. Native Linux smoke is opt-in only."""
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

from screph_process import linux_process_identity as birth
from screph_process import linux_process_identity_native as native_module


MACHINE = "a" * 32
BOOT = "b" * 32
NAMESPACE = 4026532700
SELF_PID = 101
SELF_TID = 102
TARGET = 202


def identity(**changes):
    fields = dict(pid=TARGET, start_ticks=400, machine_id=MACHINE, boot_id=BOOT,
                  pid_namespace_inode=NAMESPACE)
    fields.update(changes)
    return birth.LinuxProcessBirth(**fields)


def stat_line(pid, ticks=400, state=b"S", comm=b"worker"):
    fields = [state] + [b"0"] * 18 + [str(ticks).encode()] + [b"0"] * 30
    return str(pid).encode() + b" (" + comm + b") " + b" ".join(fields) + b"\n"


def status_line(pid, tid=None, nspid=None):
    tid = pid if tid is None else tid
    nspid = str(tid) if nspid is None else nspid
    return f"Name:\tworker\nTgid:\t{pid}\nPid:\t{tid}\nNSpid:\t{nspid}\n".encode()


def fdinfo_line(pid, nspid=None):
    return f"pos:\t0\nflags:\t02000002\nmnt_id:\t4\nino:\t99\nPid:\t{pid}\nNSpid:\t{pid if nspid is None else nspid}\n".encode()


class Native:
    def __init__(self):
        self.fds = {}
        self.opened = []
        self.closed = []
        self.calls = []
        self.contexts = [(MACHINE, BOOT)]
        self.root_stat = (0x4000, 29, 1)
        self.root_magic = 0x9fa0
        self.self_link = str(SELF_PID)
        self.thread_link = f"{SELF_PID}/task/{SELF_TID}"
        self.statuses = {}
        self.stats = {}
        self.metadata = {}
        self.offsets = [b"monotonic 0 0\nboottime 0 0\n"]
        self.namespace = NAMESPACE
        self.target_namespace = NAMESPACE
        self.time_namespace = 4026532701
        self.children_namespace = self.time_namespace
        self.pidfd_errors = {}
        self.directory_errors = {}
        self.exited = {}
        self.close_error = False
        self.on_open = self.on_close = None

    @staticmethod
    def next(values):
        value = values.pop(0) if len(values) > 1 else values[0]
        if isinstance(value, BaseException):
            raise value
        return value

    def allocate(self, kind, value=None):
        fd = 1000 + len(self.opened)
        self.opened.append(fd)
        self.fds[fd] = (kind, value)
        if self.on_open:
            self.on_open(kind, value)
        return fd

    def read_context(self, deadline):
        self.calls.append("context")
        return self.next(self.contexts)

    def current_ids(self):
        return SELF_PID, SELF_TID

    def open_proc_root(self, deadline):
        self.calls.append("root")
        return self.allocate("root")

    def open_proc_directory(self, root, path, deadline):
        assert self.fds[root][0] == "root"
        self.calls.append(("directory", path))
        if path in self.directory_errors:
            raise self.directory_errors[path]
        return self.allocate("directory", path)

    def fd_stat(self, fd):
        kind, value = self.fds[fd]
        if kind == "root":
            return self.root_stat
        if kind == "directory":
            return 0x4000, 29, 100 + int(value.split("/")[-1])
        if kind == "namespace":
            return 0x8000, 5, value[1]
        raise AssertionError(kind)

    def fs_type(self, fd):
        kind = self.fds[fd][0]
        return 0x6e736673 if kind == "namespace" else self.root_magic

    def read_self_link(self, root):
        return self.self_link

    def read_thread_link(self, root):
        return self.thread_link

    def open_namespace(self, directory, name, deadline):
        path = self.fds[directory][1]
        if name == "pid":
            inode = self.target_namespace if path == str(TARGET) else self.namespace
            kind = 0x20000000
        else:
            inode = self.children_namespace if name == "time_for_children" else self.time_namespace
            kind = 0x80
        return self.allocate("namespace", (kind, inode))

    def namespace_type(self, fd):
        return self.fds[fd][1][0]

    def pidfd_open(self, pid):
        self.calls.append(("pidfd", pid))
        if pid in self.pidfd_errors:
            raise self.pidfd_errors[pid]
        return self.allocate("pidfd", pid)

    def pidfd_exited(self, fd):
        return self.exited.get(self.fds[fd][1], False)

    def read_proc_file(self, directory, name, limit, deadline):
        path = self.fds[directory][1]
        self.calls.append(("read", path, name))
        if name.startswith("fdinfo/"):
            pid = self.fds[int(name[7:])][1]
            return self.next(self.metadata[pid]) if pid in self.metadata else fdinfo_line(pid)
        if name == "status":
            if path in self.statuses:
                return self.next(self.statuses[path])
            return status_line(SELF_PID, SELF_TID) if "/task/" in path else status_line(int(path))
        if name == "timens_offsets":
            return self.next(self.offsets)
        if name == "stat":
            if path in self.stats:
                return self.next(self.stats[path])
            return stat_line(int(path), 123 if path == str(SELF_PID) else 400)
        raise AssertionError(name)

    def close(self, fd):
        assert fd in self.fds and fd not in self.closed
        self.closed.append(fd)
        del self.fds[fd]
        if self.on_close:
            self.on_close()
        if self.close_error:
            raise OSError("uncertain close")

    def assert_closed(self):
        assert not self.fds
        assert set(self.closed) == set(self.opened)
        assert len(self.closed) == len(self.opened)


def probe(native, expected=birth.LinuxProcessBirthState.UNKNOWN, code=None, **kwargs):
    result = birth.probe_process_birth(identity(), native=native, **kwargs)
    native.assert_closed()
    assert result.state is expected
    if code is not None:
        assert result.code == code
    return result


def test_portable_codec_roundtrip_immutable_and_signed64_profile():
    original = identity(pid=birth.MAX_LINUX_PID, start_ticks=birth.MAX_LINUX_BIRTH_COUNTER,
                        pid_namespace_inode=birth.MAX_LINUX_BIRTH_COUNTER)
    assert birth.LinuxProcessBirth.from_document(json.loads(json.dumps(original.to_document()))) == original
    assert set(original.to_document()) == {"pid", "start_ticks", "machine_id", "boot_id", "pid_namespace_inode"}
    with pytest.raises(FrozenInstanceError):
        original.pid = 9


@pytest.mark.parametrize("field,value", [
    ("pid", True), ("pid", 0), ("pid", -1), ("pid", 2**31), ("pid", 1.0), ("pid", "1"),
    ("start_ticks", True), ("start_ticks", 0), ("start_ticks", 2**63),
    ("pid_namespace_inode", 0), ("pid_namespace_inode", False), ("pid_namespace_inode", 2**63),
    ("machine_id", "0"*32), ("machine_id", "A"*32), ("machine_id", "a"*31),
    ("boot_id", "b"*32+"\n"), ("boot_id", "0"*32), ("boot_id", None),
])
def test_codec_rejects_out_of_profile(field, value):
    with pytest.raises(birth.LinuxProcessBirthError, match="process_birth_identity_invalid"):
        identity(**{field: value})


@pytest.mark.parametrize("document", [None, [], {}, {"pid": 1}, {**identity().to_document(), "extra": 1}])
def test_strict_document_fields(document):
    with pytest.raises(birth.LinuxProcessBirthError):
        birth.LinuxProcessBirth.from_document(document)


def test_result_finite_consistency_and_explicit_state():
    result = birth.LinuxProcessBirthResult(birth.LinuxProcessBirthState.ABSENT, "process_birth_absent")
    assert birth.LinuxProcessBirthResult.from_document(result.to_document()) == result
    with pytest.raises(TypeError):
        bool(result)
    with pytest.raises(ValueError):
        birth.LinuxProcessBirthResult(birth.LinuxProcessBirthState.MATCHED, "process_birth_absent")
    with pytest.raises(ValueError):
        birth.LinuxProcessBirthResult("absent", "process_birth_absent")
    with pytest.raises(ValueError):
        birth.LinuxProcessBirthError("process_birth_absent")


def test_import_and_constructor_are_inert_in_a_fresh_process():
    script = """
import os, ctypes, sys
def forbidden(*args, **kwargs): raise AssertionError('native work on import')
os.open = forbidden
ctypes.CDLL = forbidden
import screph_process.linux_process_identity as portable
import screph_process.linux_process_identity_native as native
native.LinuxProcessIdentityNative()
portable.LinuxProcessBirth(1, 1, 'a'*32, 'b'*32, 1)
assert 'fcntl' not in sys.modules
assert not any(name == 'runtime' or name.startswith('PySide6') for name in sys.modules)
"""
    completed = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                               capture_output=True, text=True, timeout=10)
    assert completed.returncode == 0, completed.stderr


def test_capture_current_process_exact_after_revalidation_and_close():
    native = Native()
    result = birth.capture_current_process_birth(native=native)
    native.assert_closed()
    assert result == identity(pid=SELF_PID, start_ticks=123)
    assert native.calls.count("context") == 3


def test_matching_active_and_same_tick_replacement_are_conservatively_matched():
    native = Native()
    probe(native, birth.LinuxProcessBirthState.MATCHED, "process_birth_matched")


def test_missing_pidfd_after_namespace_admission_is_absent():
    native = Native()
    native.pidfd_errors[TARGET] = OSError(errno.ESRCH, "gone")
    probe(native, birth.LinuxProcessBirthState.ABSENT, "process_birth_absent")
    assert not any(call[:2] == ("directory", str(TARGET)) for call in native.calls if isinstance(call, tuple))


def test_stable_replacement_tick_proves_original_absent():
    native = Native()
    native.stats[str(TARGET)] = [stat_line(TARGET, 401)]
    probe(native, birth.LinuxProcessBirthState.ABSENT, "process_birth_replaced")


def test_whole_group_pidfd_exit_with_positive_proc_association_is_absent():
    native = Native()
    native.exited[TARGET] = True
    native.stats[str(TARGET)] = [stat_line(TARGET, state=b"Z")]
    probe(native, birth.LinuxProcessBirthState.ABSENT, "process_birth_exited")


def test_zombie_leader_with_live_threads_is_matched():
    native = Native()
    native.stats[str(TARGET)] = [stat_line(TARGET, state=b"Z")]
    probe(native, birth.LinuxProcessBirthState.MATCHED)


@pytest.mark.parametrize("error", [errno.ENOENT, errno.EACCES, errno.EPERM, errno.EAGAIN, errno.EIO, errno.EINVAL])
def test_non_esrch_pidfd_errors_never_prove_absence(error):
    native = Native()
    native.pidfd_errors[TARGET] = OSError(error, "unconfirmed")
    probe(native)


@pytest.mark.parametrize("error", [errno.ENOENT, errno.EACCES, errno.EXDEV, errno.ELOOP, errno.EAGAIN])
def test_proc_lookup_failure_after_successful_pidfd_is_unknown(error):
    native = Native()
    native.directory_errors[str(TARGET)] = OSError(error, "proc unconfirmed")
    probe(native)


@pytest.mark.parametrize("contexts,code", [
    ([("c"*32, BOOT)], "process_birth_machine_changed"),
    ([(MACHINE, "c"*32)], "process_birth_boot_changed"),
    ([(MACHINE, BOOT), (MACHINE, "c"*32)], "process_birth_boot_changed"),
    ([(MACHINE, BOOT), (MACHINE, BOOT), ("c"*32, BOOT)], "process_birth_machine_changed"),
    ([("0"*32, BOOT)], "process_birth_context_unknown"),
])
def test_context_change_never_grants_missing_target_absence(contexts, code):
    native = Native()
    native.contexts = contexts
    native.pidfd_errors[TARGET] = OSError(errno.ESRCH, "gone")
    probe(native, code=code)


@pytest.mark.parametrize("change,code", [
    ("namespace", "process_birth_namespace_changed"),
    ("target_namespace", "process_birth_namespace_changed"),
    ("self_link", "process_birth_namespace_unknown"),
    ("thread_link", "process_birth_namespace_unknown"),
])
def test_namespace_mismatch_never_grants_absence(change, code):
    native = Native()
    setattr(native, change, 999 if "namespace" in change else "999")
    probe(native, code=code)


@pytest.mark.parametrize("path,data", [
    (str(SELF_PID), status_line(SELF_PID, nspid=f"{SELF_PID} 1")),
    (f"{SELF_PID}/task/{SELF_TID}", status_line(SELF_PID, SELF_TID, f"{SELF_TID} 2")),
    (str(TARGET), status_line(TARGET, nspid=f"{TARGET} 3")),
    (str(TARGET), status_line(TARGET+1)),
])
def test_proc_view_cannot_silently_admit_an_ancestor_or_wrong_process(path, data):
    native = Native()
    native.statuses[path] = [data]
    probe(native, code="process_birth_namespace_unknown")


@pytest.mark.parametrize("metadata", [
    [fdinfo_line(-1)], [fdinfo_line(0)], [fdinfo_line(TARGET, f"{TARGET} 1")],
    [fdinfo_line(TARGET+1)], [fdinfo_line(TARGET), fdinfo_line(-1)],
    [fdinfo_line(TARGET), fdinfo_line(TARGET), fdinfo_line(-1)],
])
def test_pidfd_reap_or_namespace_ambiguity_never_adopts_numeric_replacement(metadata):
    native = Native()
    native.metadata[TARGET] = metadata
    native.exited[TARGET] = True
    probe(native, code="process_birth_pidfd_unconfirmed")


@pytest.mark.parametrize("offsets", [
    b"monotonic 0 0\nboottime 1 0\n", b"monotonic 0 0\nboottime 0 1\n",
    b"monotonic 0 0\n", b"monotonic 0 0\nboottime 0 0\nboottime 0 0\n",
    b"monotonic 0 1000000000\nboottime 0 0\n", b"garbage\n",
])
def test_nonzero_or_unconfirmed_boottime_offsets_never_prove_absence(offsets):
    native = Native()
    native.offsets = [offsets]
    native.pidfd_errors[TARGET] = OSError(errno.ESRCH, "gone")
    probe(native, code="process_birth_time_namespace_unsupported")


def test_unshare_current_children_asymmetry_is_rejected_even_with_zero_child_offsets():
    native = Native()
    native.children_namespace += 1
    probe(native, code="process_birth_time_namespace_unsupported")


def test_monotonic_only_offset_does_not_change_proc_birth_ticks():
    native = Native()
    native.offsets = [b"monotonic -1 500000000\nboottime 0 0\n"]
    probe(native, birth.LinuxProcessBirthState.MATCHED)


def test_late_boottime_profile_change_discards_candidate_absence():
    native = Native()
    native.offsets = [b"monotonic 0 0\nboottime 0 0\n", b"monotonic 0 0\nboottime 1 0\n"]
    native.pidfd_errors[TARGET] = OSError(errno.ESRCH, "gone")
    probe(native, code="process_birth_time_namespace_unsupported")


def test_namespace_revalidation_discards_candidate_absence():
    native = Native()
    native.pidfd_errors[TARGET] = OSError(errno.ESRCH, "gone")
    original = native.read_context
    def changing(deadline):
        if native.calls.count("context") == 1:
            native.namespace += 1
        return original(deadline)
    native.read_context = changing
    probe(native, code="process_birth_namespace_changed")


@pytest.mark.parametrize("line", [
    b"", b"garbage", stat_line(TARGET+1), stat_line(TARGET, 0), stat_line(TARGET, 2**63),
    stat_line(TARGET, state=b"?"), stat_line(TARGET).replace(b"400", b"00400"),
    stat_line(TARGET)+b"\x00", stat_line(TARGET)+b"garbage", b"9"*8193,
    str(TARGET).encode()+b" (worker) S "+b"0 "*18+b"400\n",
])
def test_malformed_or_out_of_profile_proc_stat_never_proves_absence(line):
    native = Native()
    native.stats[str(TARGET)] = [line]
    probe(native, code="process_birth_stat_invalid")


def test_comm_with_parentheses_and_newline_is_parsed_at_last_delimiter():
    native = Native()
    native.stats[str(TARGET)] = [stat_line(TARGET, comm=b"odd ) )\nname")]
    probe(native, birth.LinuxProcessBirthState.MATCHED)


def test_changed_ticks_between_reads_is_unknown_instead_of_replacement_absence():
    native = Native()
    native.stats[str(TARGET)] = [stat_line(TARGET, 401), stat_line(TARGET, 402)]
    probe(native, code="process_birth_observation_changed")


@pytest.mark.parametrize("root_stat,magic", [((0x4000, 29, 2), 0x9fa0), ((0x8000, 29, 1), 0x9fa0),
                                            ((0x4000, 29, 1), 0x1234)])
def test_full_procfs_root_attestation_required_before_missing_target(root_stat, magic):
    native = Native()
    native.root_stat, native.root_magic = root_stat, magic
    native.pidfd_errors[TARGET] = OSError(errno.ESRCH, "gone")
    probe(native, code="process_birth_procfs_unconfirmed")


@pytest.mark.parametrize("timeout", [True, 0, -1, 11, float("nan"), float("inf"), "2"])
def test_invalid_timeout_is_unknown_and_capture_raises(timeout):
    native = Native()
    probe(native, code="process_birth_timeout_invalid", timeout=timeout)
    with pytest.raises(birth.LinuxProcessBirthError, match="process_birth_timeout_invalid"):
        birth.capture_current_process_birth(native=native, timeout=timeout)
    assert not native.opened


@pytest.mark.parametrize("kind,value", [("root", None), ("directory", str(TARGET)), ("pidfd", TARGET),
                                        ("namespace", (0x20000000, NAMESPACE))])
def test_open_returning_after_deadline_is_owned_and_closed(monkeypatch, kind, value):
    now = [0.0]
    monkeypatch.setattr(birth.time, "monotonic", lambda: now[0])
    native = Native()
    native.on_open = lambda k, v: now.__setitem__(0, 20.0) if (k, v) == (kind, value) else None
    probe(native, code="process_birth_timeout")


def test_close_failure_overrides_absence_and_capture_success_without_retry():
    native = Native()
    native.pidfd_errors[TARGET] = OSError(errno.ESRCH, "gone")
    native.close_error = True
    probe(native, code="process_birth_fd_close_failed")
    native = Native()
    native.close_error = True
    with pytest.raises(birth.LinuxProcessBirthError, match="process_birth_fd_close_failed"):
        birth.capture_current_process_birth(native=native)
    native.assert_closed()


def test_post_cleanup_deadline_checked_before_success(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(birth.time, "monotonic", lambda: now[0])
    native = Native()
    native.on_close = lambda: now.__setitem__(0, 20.0)
    probe(native, code="process_birth_timeout")


def test_unsupported_platform_stays_unknown_without_importing_native(monkeypatch):
    monkeypatch.setattr(birth.sys, "platform", "win32")
    result = birth.probe_process_birth(identity())
    assert result.state is birth.LinuxProcessBirthState.UNKNOWN
    assert result.code == "process_birth_platform_unsupported"


def test_supported_native_abi_layout_is_fixed_even_on_windows():
    assert ctypes.sizeof(native_module._OpenHow) == 24
    assert ctypes.alignment(native_module._OpenHow) == 8
    assert ctypes.sizeof(native_module._StatFs) == 120
    assert native_module._StatFs.fsid.offset == 56
    assert native_module._StatFs.spare.offset == 88
    assert native_module._NS_GET_NSTYPE == 0xb703


def linux_flags(monkeypatch):
    for name, value in {"O_NONBLOCK": 0x800, "O_DIRECTORY": 0x10000, "O_NOFOLLOW": 0x20000,
                        "O_CLOEXEC": 0x80000, "O_PATH": 0x200000}.items():
        monkeypatch.setattr(native_module.os, name, value, raising=False)


@pytest.mark.parametrize("failure", ["parent_close", "late_parent_close", "late_root_open", "late_parent_open"])
def test_native_root_transfer_closes_every_allocated_fd_on_failure(monkeypatch, failure):
    linux_flags(monkeypatch)
    now = [0.0]
    monkeypatch.setattr(native_module.time, "monotonic", lambda: now[0])
    native = native_module.LinuxProcessIdentityNative()
    monkeypatch.setattr(native, "_ensure", lambda: None)
    opened, closed = [], []
    def allocate(path):
        fd = 10 + len(opened)
        opened.append(fd)
        if (failure == "late_parent_open" and path == "/") or (failure == "late_root_open" and path == "proc"):
            now[0] = 20.0
        return fd
    monkeypatch.setattr(native_module.os, "open", lambda path, flags: allocate(path))
    monkeypatch.setattr(native, "_openat2", lambda parent, path, flags, resolve: allocate(path))
    def close(fd):
        closed.append(fd)
        if fd == 10 and failure == "parent_close":
            raise OSError("uncertain close")
        if fd == 10 and failure == "late_parent_close":
            now[0] = 20.0
    monkeypatch.setattr(native_module.os, "close", close)
    with pytest.raises(birth.LinuxProcessBirthError):
        native.open_proc_root(2.0)
    assert sorted(closed) == opened
    assert len(closed) == len(set(closed))


def test_native_constrained_lookup_flags_and_openat2_typed_abi(monkeypatch):
    linux_flags(monkeypatch)
    native = native_module.LinuxProcessIdentityNative()
    calls = []
    def syscall(number, directory, path, how, size):
        request = ctypes.cast(how, ctypes.POINTER(native_module._OpenHow)).contents
        calls.append((number.value, directory.value, path.value, request.flags, request.mode, request.resolve, size.value))
        return 42
    native._libc = SimpleNamespace(syscall=syscall)
    monkeypatch.setattr(native_module.time, "monotonic", lambda: 0.0)
    assert native.open_proc_directory(7, "202", 2.0) == 42
    assert calls == [(437, 7, b"202", os.O_RDONLY|os.O_NONBLOCK|os.O_DIRECTORY|os.O_CLOEXEC, 0, 0x0d, 24)]
    ctypes.set_errno(errno.ENOSYS)
    native._libc = SimpleNamespace(syscall=lambda *args: -1)
    with pytest.raises(birth.LinuxProcessBirthError, match="process_birth_openat2_unavailable"):
        native._openat2(7, "202", 0, 0)


def test_native_context_special_file_is_closed_before_any_read(monkeypatch):
    linux_flags(monkeypatch)
    native = native_module.LinuxProcessIdentityNative()
    monkeypatch.setattr(native, "_ensure", lambda: None)
    monkeypatch.setattr(native_module.time, "monotonic", lambda: 0.0)
    flags_seen, closed = [], []
    monkeypatch.setattr(native_module.os, "open", lambda path, flags: flags_seen.append(flags) or 10)
    monkeypatch.setattr(native_module.os, "fstat", lambda fd: SimpleNamespace(st_mode=0x1000))
    monkeypatch.setattr(native_module.os, "read", lambda *args: pytest.fail("must not read FIFO"))
    monkeypatch.setattr(native_module.os, "close", closed.append)
    with pytest.raises(birth.LinuxProcessBirthError):
        native.read_context(2.0)
    assert flags_seen[0] & os.O_NONBLOCK
    assert closed == [10]


def test_native_proc_response_flood_is_bounded_and_file_closed(monkeypatch):
    linux_flags(monkeypatch)
    native = native_module.LinuxProcessIdentityNative()
    monkeypatch.setattr(native_module.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(native, "_openat2", lambda *args: 10)
    monkeypatch.setattr(native, "fs_type", lambda fd: 0x9fa0)
    monkeypatch.setattr(native_module.os, "fstat", lambda fd: SimpleNamespace(st_mode=0x8000))
    reads, closed = [], []
    monkeypatch.setattr(native_module.os, "read", lambda fd, size: reads.append(size) or b"a"*size)
    monkeypatch.setattr(native_module.os, "close", closed.append)
    with pytest.raises(birth.LinuxProcessBirthError, match="process_birth_stat_invalid"):
        native.read_proc_file(7, "stat", 4096, 2.0)
    assert reads == [4096, 1]
    assert closed == [10]


@pytest.mark.parametrize("failure", [None, "leaf_overmount", "link_mismatch", "parent_close", "late_namespace_open"])
def test_native_namespace_leaf_attestation_and_transfer_cleanup(monkeypatch, failure):
    linux_flags(monkeypatch)
    now = [0.0]
    monkeypatch.setattr(native_module.time, "monotonic", lambda: now[0])
    native = native_module.LinuxProcessIdentityNative()
    opened, closed, lookups = [], [], []
    def allocate():
        fd = 10 + len(opened)
        opened.append(fd)
        return fd
    monkeypatch.setattr(native, "open_proc_directory", lambda *args: allocate())
    def openat2(directory, path, flags, resolve):
        lookups.append((path, flags, resolve))
        return allocate()
    monkeypatch.setattr(native, "_openat2", openat2)
    def open_namespace(path, flags, *, dir_fd):
        assert path == "pid" and dir_fd == 10
        result = allocate()
        if failure == "late_namespace_open":
            now[0] = 20.0
        return result
    monkeypatch.setattr(native_module.os, "open", open_namespace)
    monkeypatch.setattr(native_module.os, "fstat", lambda fd: SimpleNamespace(
        st_mode=0x8000 if fd == 12 or failure == "leaf_overmount" else 0xa000, st_ino=NAMESPACE))
    monkeypatch.setattr(native, "fs_type", lambda fd: 0x6e736673 if fd == 12 else 0x9fa0)
    monkeypatch.setattr(native_module.os, "readlink", lambda path, *, dir_fd:
                        f"pid:[{NAMESPACE + (failure == 'link_mismatch')}]" if path == "" and dir_fd == 11 else "bad")
    def close(fd):
        closed.append(fd)
        if fd == 10 and failure == "parent_close":
            raise OSError("uncertain close")
    monkeypatch.setattr(native_module.os, "close", close)
    if failure is None:
        result = native.open_namespace(7, "pid", 2.0)
        assert result == 12 and set(closed) == {10, 11}
        native.close(result)
    else:
        with pytest.raises(birth.LinuxProcessBirthError):
            native.open_namespace(7, "pid", 2.0)
    assert sorted(closed) == opened
    assert len(closed) == len(set(closed))
    assert lookups[0] == ("pid", os.O_PATH|os.O_CLOEXEC|os.O_NOFOLLOW, 0x0d)


@pytest.mark.skipif(sys.platform != "linux" or os.environ.get("SCREPH_LINUX_PROCESS_BIRTH_SMOKE") != "1",
                    reason="owned read-only native Linux qualification is opt-in")
def test_opt_in_native_current_birth_matches_without_signalling():
    captured = birth.capture_current_process_birth()
    assert captured.pid == os.getpid()
    result = birth.probe_process_birth(captured)
    assert result.state is birth.LinuxProcessBirthState.MATCHED
