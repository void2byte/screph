"""Portable target evidence for the Linux scope protocol, without native work.

These observations do not grant PID signalling authority. The live scope
owner owns cleanup; a persisted exit receipt alone never proves tree cleanup.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


MAX_TARGET_PID = (1 << 31) - 1
MAX_TARGET_TICKS = (1 << 63) - 1
MAX_TARGET_SIGNAL = 64


def _document(document, fields):
    if (type(document) is not dict or any(type(key) is not str for key in document)
            or set(document) != fields):
        raise ValueError("invalid Linux scope target document")
    return document


@dataclass(frozen=True)
class LinuxScopeTargetIdentity:
    """A guardian's target witness; never numeric PID signalling authority."""

    pid: int
    start_ticks: int
    launch_nonce: str

    def __post_init__(self):
        if type(self.pid) is not int or not 0 < self.pid <= MAX_TARGET_PID:
            raise ValueError("target PID is invalid")
        if type(self.start_ticks) is not int or not 0 < self.start_ticks <= MAX_TARGET_TICKS:
            raise ValueError("target start ticks are invalid")
        if (type(self.launch_nonce) is not str or len(self.launch_nonce) != 32
                or any(value not in "0123456789abcdef" for value in self.launch_nonce)
                or self.launch_nonce == "0" * 32):
            raise ValueError("target launch nonce is invalid")

    def to_document(self) -> dict:
        return asdict(self)

    @classmethod
    def from_document(cls, document):
        return cls(**_document(document, {"pid", "start_ticks", "launch_nonce"}))


@dataclass(frozen=True)
class LinuxScopeTargetExitReceipt:
    """Exact waitid exit evidence, independent of guardian cleanup."""

    identity: LinuxScopeTargetIdentity
    exit_code: int | None = None
    termination_signal: int | None = None
    # CLD_DUMPED indication, not evidence that a core file exists.
    core_dumped: bool = False

    def __post_init__(self):
        if type(self.identity) is not LinuxScopeTargetIdentity or type(self.core_dumped) is not bool:
            raise ValueError("target exit identity or indication is invalid")
        if self.termination_signal is None:
            if type(self.exit_code) is not int or not 0 <= self.exit_code <= 255 or self.core_dumped:
                raise ValueError("target exit code is invalid")
        elif (self.exit_code is not None or type(self.termination_signal) is not int
              or not 0 < self.termination_signal <= MAX_TARGET_SIGNAL):
            raise ValueError("target termination signal is invalid")

    @property
    def returncode(self) -> int:
        return self.exit_code if self.termination_signal is None else -self.termination_signal

    def to_document(self) -> dict:
        return asdict(self)

    @classmethod
    def from_document(cls, document):
        source = _document(document, {"identity", "exit_code", "termination_signal", "core_dumped"})
        return cls(
            identity=LinuxScopeTargetIdentity.from_document(source["identity"]),
            exit_code=source["exit_code"],
            termination_signal=source["termination_signal"],
            core_dumped=source["core_dumped"],
        )


@dataclass(frozen=True)
class LinuxScopeTargetStatus:
    """One immutable observation; an error prevents treating it as success."""

    identity: LinuxScopeTargetIdentity | None = None
    exit_receipt: LinuxScopeTargetExitReceipt | None = None
    error_code: str | None = None


__all__ = ["LinuxScopeTargetIdentity", "LinuxScopeTargetExitReceipt", "LinuxScopeTargetStatus"]
