"""Validation helpers for pip hash-locked runtime dependency files."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


PINNED_REQUIREMENT_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]*(?:\[[A-Za-z0-9_.-]+(?:,[A-Za-z0-9_.-]+)*\])?"
    r"==[^\s;]+(?:\s*;.+)?$"
)
HASH_RE = re.compile(r"--hash\s*=\s*sha256:[a-fA-F0-9]{64}\b")


@dataclass(frozen=True)
class HashLockIssue:
    line_number: int
    code: str
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "line_number": self.line_number,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True)
class HashLockPin:
    name: str
    version: str
    line_number: int


PIN_CAPTURE_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9_.-]*"
    r"(?:\[[A-Za-z0-9_.-]+(?:,[A-Za-z0-9_.-]+)*\])?)"
    r"==([^\s;]+)(?:\s*;.+)?$"
)


def iter_logical_requirement_lines(text: str) -> Iterable[tuple[int, str]]:
    pending: list[str] = []
    start_line = 0
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            if pending:
                pending.append(stripped)
            continue
        if not pending:
            start_line = line_number
        if stripped.endswith("\\"):
            pending.append(stripped[:-1].rstrip())
            continue
        pending.append(stripped)
        logical = " ".join(part for part in pending if part).strip()
        if logical:
            yield start_line, logical
        pending = []
        start_line = 0
    if pending:
        logical = " ".join(part for part in pending if part).strip()
        if logical:
            yield start_line, logical


def validate_hash_lock_text(text: str) -> tuple[HashLockIssue, ...]:
    issues: list[HashLockIssue] = []
    seen_requirement = False
    for line_number, logical_line in iter_logical_requirement_lines(text):
        seen_requirement = True
        requirement_part = logical_line.split("--hash", 1)[0].strip()
        if logical_line.startswith("-") or logical_line.startswith("--"):
            issues.append(
                HashLockIssue(
                    line_number,
                    "unsupported_option",
                    f"Unsupported option line in hash lock: {logical_line}",
                )
            )
            continue
        if "@" in requirement_part:
            issues.append(
                HashLockIssue(
                    line_number,
                    "direct_reference",
                    f"Direct references are not allowed in hash locks: {logical_line}",
                )
            )
            continue
        if not PINNED_REQUIREMENT_RE.match(requirement_part):
            issues.append(
                HashLockIssue(
                    line_number,
                    "unpinned_requirement",
                    f"Requirement must be exactly pinned with ==: {logical_line}",
                )
            )
            continue
        if not HASH_RE.search(logical_line):
            issues.append(
                HashLockIssue(
                    line_number,
                    "missing_hash",
                    f"Requirement is missing a sha256 hash: {logical_line}",
                )
            )
    if not seen_requirement:
        issues.append(
            HashLockIssue(
                0,
                "empty_lock",
                "Hash lock contains no package requirements.",
            )
        )
    return tuple(issues)


def validate_hash_lock_file(path: Path) -> tuple[HashLockIssue, ...]:
    return validate_hash_lock_text(path.read_text(encoding="utf-8"))


def hash_lock_pins_from_text(text: str) -> tuple[HashLockPin, ...]:
    pins: list[HashLockPin] = []
    for line_number, logical_line in iter_logical_requirement_lines(text):
        requirement_part = logical_line.split("--hash", 1)[0].strip()
        match = PIN_CAPTURE_RE.match(requirement_part)
        if match is None:
            continue
        pins.append(
            HashLockPin(
                name=match.group(1).lower().replace("_", "-"),
                version=match.group(2),
                line_number=line_number,
            )
        )
    return tuple(pins)


def hash_lock_pins_from_file(path: Path) -> tuple[HashLockPin, ...]:
    return hash_lock_pins_from_text(path.read_text(encoding="utf-8"))
