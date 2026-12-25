"""Small local counters for voice sessions; no audio, text or credentials."""

from __future__ import annotations

import json
import math
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from voice_control.runtime_paths import get_voice_runtime_file
from voice_control.session.contracts import SessionTerminal


_STORE_LOCK = threading.RLock()


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    sessions: int = 0
    audio_seconds: float = 0.0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    last_at: float | None = None

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value < 0
            for value in (self.sessions, self.completed, self.failed, self.cancelled)
        ):
            raise ValueError("Invalid voice session counters")
        if not isinstance(self.audio_seconds, (int, float)) or not math.isfinite(self.audio_seconds) or self.audio_seconds < 0:
            raise ValueError("Invalid recorded audio duration")
        if self.last_at is not None and (
            not isinstance(self.last_at, (int, float)) or not math.isfinite(self.last_at)
        ):
            raise ValueError("Invalid voice usage timestamp")


class ProviderUsageStore:
    """Persist only aggregate usage observed by this Screph installation."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else get_voice_runtime_file(
            "voice_provider_usage.json"
        )
        # The settings panel and more than one runtime can own separate store
        # instances in the same process.
        self._lock = _STORE_LOCK

    def read_all(self) -> dict[str, ProviderUsage]:
        with self._lock:
            if not self.path.exists():
                return {}
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("version") != 1:
                raise ValueError("Unsupported voice provider usage format")
            providers = payload.get("providers")
            if not isinstance(providers, dict):
                raise ValueError("Invalid voice provider usage data")
            return {
                str(provider_id): ProviderUsage(**values)
                for provider_id, values in providers.items()
                if isinstance(values, dict)
            }

    def record(self, terminal: SessionTerminal) -> None:
        from voice_control.session.contracts import VoiceTerminalStatus

        provider_id = terminal.metadata.provider_id
        with self._lock:
            usages = self.read_all()
            previous = usages.get(provider_id, ProviderUsage())
            status = terminal.status
            usages[provider_id] = ProviderUsage(
                sessions=previous.sessions + 1,
                audio_seconds=previous.audio_seconds + terminal.audio_seconds,
                completed=previous.completed + int(status in {
                    VoiceTerminalStatus.COMPLETED,
                    VoiceTerminalStatus.COMPLETED_EMPTY,
                }),
                failed=previous.failed + int(status is VoiceTerminalStatus.FAILED),
                cancelled=previous.cancelled + int(status is VoiceTerminalStatus.CANCELLED),
                last_at=time.time(),
            )
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(
                f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
            )
            try:
                temporary.write_text(json.dumps({
                    "version": 1,
                    "providers": {key: asdict(value) for key, value in usages.items()},
                }, ensure_ascii=False), encoding="utf-8")
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
