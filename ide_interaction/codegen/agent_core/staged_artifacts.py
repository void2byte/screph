"""Bounded, request-scoped workspace staging for OpenHands context artifacts."""

from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path


class StagedArtifactLimitError(ValueError):
    """Raised when an artifact exceeds the explicit Codegen staging budget."""


@dataclass(frozen=True)
class StagedArtifactLimits:
    max_attachments: int = 16
    max_attachment_bytes: int = 25 * 1024 * 1024
    max_attachments_total_bytes: int = 100 * 1024 * 1024
    max_diagnostic_files: int = 32
    max_diagnostic_file_bytes: int = 10 * 1024 * 1024
    max_diagnostics_total_bytes: int = 50 * 1024 * 1024
    max_unsaved_buffers: int = 16
    max_unsaved_buffer_bytes: int = 2 * 1024 * 1024
    max_unsaved_buffers_total_bytes: int = 16 * 1024 * 1024
    max_retained_turns: int = 12
    max_age_seconds: int = 7 * 24 * 60 * 60


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_UNSAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_TEXT_SUFFIXES = {
    "",
    ".bat",
    ".cfg",
    ".conf",
    ".css",
    ".csv",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".jsx",
    ".log",
    ".md",
    ".ps1",
    ".py",
    ".sh",
    ".sql",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
_SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s]+"),
    re.compile(
        r"(?i)((?:api[_-]?key|access[_-]?token|secret|password)\s*[:=]\s*)"
        r"[^\s,;]+"
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
)


def _safe_component(value: str, *, fallback: str) -> str:
    normalized = str(value or "").strip()
    if _SAFE_ID_RE.fullmatch(normalized):
        return normalized
    cleaned = _UNSAFE_NAME_RE.sub("_", normalized).strip("._-")[:96]
    return cleaned or fallback


def redact_diagnostic_text(value: str) -> str:
    text = str(value or "")
    for index, pattern in enumerate(_SECRET_PATTERNS):
        if index < 2:
            text = pattern.sub(r"\1[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text


class StagedArtifactManager:
    def __init__(
        self,
        *,
        workspace_root: Path,
        turn_id: str,
        limits: StagedArtifactLimits | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.limits = limits or StagedArtifactLimits()
        safe_turn_id = str(turn_id or "").strip()
        if not _SAFE_ID_RE.fullmatch(safe_turn_id):
            raise ValueError("turn_id must be a bounded filesystem-safe identifier")
        self.staging_root = (
            self.workspace_root / ".screph_openhands" / "staged"
        ).resolve()
        self.turn_root = (self.staging_root / safe_turn_id).resolve()
        self._assert_managed_path(self.turn_root)
        self.staging_root.mkdir(parents=True, exist_ok=True)
        self.turn_root.mkdir(parents=True, exist_ok=True)
        self._attachment_total = 0
        self._unsaved_buffer_count = 0
        self._unsaved_buffer_total = 0
        self.cleanup_stale_turns()

    def _assert_managed_path(self, path: Path) -> None:
        path.resolve().relative_to(self.staging_root)

    def workspace_relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.workspace_root).as_posix()

    def stage_attachment(self, source: Path, *, index: int, reviewed_bytes: bytes | None = None) -> Path:
        if index < 1 or index > self.limits.max_attachments:
            raise StagedArtifactLimitError(
                f"attachment count exceeds {self.limits.max_attachments}"
            )
        source = Path(source).resolve(strict=True)
        size = len(reviewed_bytes) if reviewed_bytes is not None else int(source.stat().st_size)
        if size > self.limits.max_attachment_bytes:
            raise StagedArtifactLimitError(
                f"attachment '{source.name}' exceeds "
                f"{self.limits.max_attachment_bytes} bytes"
            )
        if self._attachment_total + size > self.limits.max_attachments_total_bytes:
            raise StagedArtifactLimitError(
                "attachment total exceeds "
                f"{self.limits.max_attachments_total_bytes} bytes"
            )
        self._attachment_total += size
        target_dir = self.turn_root / "attachments"
        target_dir.mkdir(parents=True, exist_ok=True)
        safe_name = _safe_component(source.name, fallback=f"attachment_{index}")
        target = target_dir / f"{index:02d}_{safe_name}"
        if reviewed_bytes is not None:
            target.write_bytes(reviewed_bytes)
        else:
            shutil.copy2(source, target)
        return target

    def stage_unsaved_buffer(
        self,
        *,
        file_path: str | None,
        text: str,
        artifact_key: str = "",
    ) -> Path:
        raw = str(text or "").encode("utf-8")
        if self._unsaved_buffer_count >= self.limits.max_unsaved_buffers:
            raise StagedArtifactLimitError(
                f"unsaved buffer count exceeds {self.limits.max_unsaved_buffers}"
            )
        if len(raw) > self.limits.max_unsaved_buffer_bytes:
            raise StagedArtifactLimitError(
                "unsaved buffer exceeds "
                f"{self.limits.max_unsaved_buffer_bytes} bytes"
            )
        if (
            self._unsaved_buffer_total + len(raw)
            > self.limits.max_unsaved_buffers_total_bytes
        ):
            raise StagedArtifactLimitError(
                "unsaved buffers total exceeds "
                f"{self.limits.max_unsaved_buffers_total_bytes} bytes"
            )
        self._unsaved_buffer_count += 1
        self._unsaved_buffer_total += len(raw)
        target_dir = self.turn_root / "unsaved"
        target_dir.mkdir(parents=True, exist_ok=True)
        source_name = Path(str(file_path or "unsaved_buffer.txt")).name
        safe_name = _safe_component(source_name, fallback="unsaved_buffer.txt")
        safe_key = _safe_component(artifact_key, fallback="") if artifact_key else ""
        target = target_dir / (f"{safe_key}_{safe_name}" if safe_key else safe_name)
        target.write_bytes(raw)
        return target

    def stage_diagnostics_bundle(
        self,
        *,
        bundle_dir: Path,
        files: tuple[str, ...],
        bundle_name: str,
    ) -> tuple[Path, tuple[Path, ...]]:
        if len(files) > self.limits.max_diagnostic_files:
            raise StagedArtifactLimitError(
                f"diagnostic file count exceeds {self.limits.max_diagnostic_files}"
            )
        source_root = Path(bundle_dir).resolve(strict=True)
        target_root = self.turn_root / "diagnostics" / _safe_component(
            bundle_name,
            fallback="bundle",
        )
        target_root.mkdir(parents=True, exist_ok=True)
        staged: list[Path] = []
        total = 0
        for raw_relative in files:
            relative = Path(str(raw_relative or ""))
            if not str(relative) or relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"invalid diagnostic relative path: {raw_relative!r}")
            source = (source_root / relative).resolve(strict=True)
            source.relative_to(source_root)
            if not source.is_file():
                raise ValueError(f"diagnostic artifact is not a file: {relative}")
            size = int(source.stat().st_size)
            if size > self.limits.max_diagnostic_file_bytes:
                raise StagedArtifactLimitError(
                    f"diagnostic '{relative}' exceeds "
                    f"{self.limits.max_diagnostic_file_bytes} bytes"
                )
            total += size
            if total > self.limits.max_diagnostics_total_bytes:
                raise StagedArtifactLimitError(
                    "diagnostic total exceeds "
                    f"{self.limits.max_diagnostics_total_bytes} bytes"
                )
            destination = target_root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.suffix.lower() in _TEXT_SUFFIXES:
                content = source.read_text(encoding="utf-8", errors="replace")
                destination.write_text(
                    redact_diagnostic_text(content),
                    encoding="utf-8",
                    newline="\n",
                )
            else:
                shutil.copy2(source, destination)
            staged.append(destination)
        return target_root, tuple(staged)

    def cleanup_stale_turns(self, *, now: float | None = None) -> None:
        current_time = float(time.time() if now is None else now)
        candidates = [
            path
            for path in self.staging_root.iterdir()
            if path.is_dir() and path.resolve() != self.turn_root
        ]
        candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        for index, candidate in enumerate(candidates):
            age = current_time - float(candidate.stat().st_mtime)
            if (
                age <= self.limits.max_age_seconds
                and index < self.limits.max_retained_turns - 1
            ):
                continue
            resolved = candidate.resolve()
            self._assert_managed_path(resolved)
            shutil.rmtree(resolved)


__all__ = [
    "StagedArtifactLimitError",
    "StagedArtifactLimits",
    "StagedArtifactManager",
    "redact_diagnostic_text",
]
