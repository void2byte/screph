"""Portable immutable evidence for one live, unnamed Windows Job owner.

Neither a serialized PID, FILETIME nor Job token permits reopening/signalling
anything. The token identifies an original Job held by a live owner; durable
Windows recovery remains unknown after that authority is lost.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re


MAX_WINDOWS_PID = (1 << 31) - 1
MAX_WINDOWS_BIRTH_TICKS = (1 << 63) - 1
MAX_WINDOWS_EXIT_CODE = (1 << 32) - 1
_NONCE = re.compile(r"[0-9a-f]{32}\Z")
WINDOWS_PROCESS_TREE_ERROR_CODES = frozenset({
    "windows_tree_platform_unsupported", "windows_tree_arch_unsupported", "windows_tree_native_unavailable",
    "windows_tree_command_invalid", "windows_tree_cwd_invalid", "windows_tree_env_invalid",
    "windows_tree_stderr_invalid", "windows_tree_nonce_invalid", "windows_tree_callback_invalid",
    "windows_tree_timeout_invalid", "windows_tree_timeout", "windows_tree_already_started",
    "windows_tree_activation_cancelled", "windows_tree_job_create_failed", "windows_tree_pipe_create_failed",
    "windows_tree_attribute_failed", "windows_tree_process_create_failed", "windows_tree_birth_unconfirmed",
    "windows_tree_job_unconfirmed", "windows_tree_callback_failed", "windows_tree_callback_unconfirmed",
    "windows_tree_resume_failed", "windows_tree_target_status_failed", "windows_tree_owner_busy",
    "windows_tree_job_terminate_failed", "windows_tree_cleanup_timeout", "windows_tree_job_not_empty",
    "windows_tree_pipe_close_failed", "windows_tree_thread_close_failed", "windows_tree_process_close_failed",
    "windows_tree_job_close_failed", "windows_tree_cleanup_unconfirmed", "windows_tree_native_failed",
})


class WindowsProcessTreeError(RuntimeError):
    def __init__(self, code, *, winerror=None):
        if type(code) is not str or code not in WINDOWS_PROCESS_TREE_ERROR_CODES:
            raise ValueError("invalid Windows process tree error code")
        if winerror is not None and (type(winerror) is not int or not 0 <= winerror <= 0xffffffff):
            raise ValueError("invalid Win32 error code")
        self.code = code
        self.winerror = winerror
        message = code if winerror is None else f"{code} (WinError {winerror}, 0x{winerror:08X})"
        super().__init__(message)


def _positive(value, maximum):
    return type(value) is int and 1 <= value <= maximum


def _nonce(value):
    return type(value) is str and _NONCE.fullmatch(value) is not None and value != "0" * 32


def _document(document, fields):
    if type(document) is not dict or set(document) != set(fields):
        raise ValueError("invalid Windows process tree document")


@dataclass(frozen=True)
class WindowsProcessBirth:
    """PID and raw FILETIME ticks read from the original process HANDLE."""

    pid: int
    creation_time_ticks: int

    def __post_init__(self):
        if (not _positive(self.pid, MAX_WINDOWS_PID)
                or not _positive(self.creation_time_ticks, MAX_WINDOWS_BIRTH_TICKS)):
            raise ValueError("invalid original Windows process birth")

    def to_document(self):
        return asdict(self)

    @classmethod
    def from_document(cls, document):
        _document(document, {"pid", "creation_time_ticks"})
        return cls(**document)


@dataclass(frozen=True)
class WindowsProcessTreeIdentity:
    birth: WindowsProcessBirth
    launch_nonce: str
    job_token: str

    def __post_init__(self):
        if type(self.birth) is not WindowsProcessBirth or not _nonce(self.launch_nonce) or not _nonce(self.job_token):
            raise ValueError("invalid Windows process tree identity")

    def to_document(self):
        return {"birth": self.birth.to_document(), "launch_nonce": self.launch_nonce, "job_token": self.job_token}

    @classmethod
    def from_document(cls, document):
        _document(document, {"birth", "launch_nonce", "job_token"})
        return cls(WindowsProcessBirth.from_document(document["birth"]), document["launch_nonce"], document["job_token"])


@dataclass(frozen=True)
class WindowsProcessTreeExitReceipt:
    identity: WindowsProcessTreeIdentity
    exit_code: int

    def __post_init__(self):
        if (type(self.identity) is not WindowsProcessTreeIdentity or type(self.exit_code) is not int
                or not 0 <= self.exit_code <= MAX_WINDOWS_EXIT_CODE):
            raise ValueError("invalid original Windows exit receipt")

    @property
    def returncode(self):
        return self.exit_code

    def to_document(self):
        return {"identity": self.identity.to_document(), "exit_code": self.exit_code}

    @classmethod
    def from_document(cls, document):
        _document(document, {"identity", "exit_code"})
        return cls(WindowsProcessTreeIdentity.from_document(document["identity"]), document["exit_code"])


@dataclass(frozen=True)
class WindowsProcessTreeTargetStatus:
    identity: WindowsProcessTreeIdentity | None = None
    exit_receipt: WindowsProcessTreeExitReceipt | None = None
    error_code: str | None = None

    def __post_init__(self):
        if self.identity is not None and type(self.identity) is not WindowsProcessTreeIdentity:
            raise ValueError("invalid target identity")
        if self.exit_receipt is not None and (type(self.exit_receipt) is not WindowsProcessTreeExitReceipt
                                             or self.exit_receipt.identity != self.identity):
            raise ValueError("target receipt does not match identity")
        if self.error_code is not None and (type(self.error_code) is not str
                                            or self.error_code not in WINDOWS_PROCESS_TREE_ERROR_CODES):
            raise ValueError("invalid target error code")

    def to_document(self):
        return {"identity": None if self.identity is None else self.identity.to_document(),
                "exit_receipt": None if self.exit_receipt is None else self.exit_receipt.to_document(),
                "error_code": self.error_code}

    @classmethod
    def from_document(cls, document):
        _document(document, {"identity", "exit_receipt", "error_code"})
        identity = None if document["identity"] is None else WindowsProcessTreeIdentity.from_document(document["identity"])
        receipt = None if document["exit_receipt"] is None else WindowsProcessTreeExitReceipt.from_document(document["exit_receipt"])
        return cls(identity, receipt, document["error_code"])
