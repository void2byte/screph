"""Local usage tracking for LiteLLM-based speech transcription."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from voice_control.runtime_paths import get_voice_runtime_file


@dataclass(frozen=True)
class LiteLLMTranscriptionUsageEvent:
    timestamp: float
    provider_id: str
    model: str
    duration_seconds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float | None = None
    latency_ms: int = 0
    status: str = "ok"
    error_code: str = ""


@dataclass(frozen=True)
class LiteLLMTranscriptionUsageSummary:
    event_count: int = 0
    duration_seconds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    cost_event_count: int = 0
    latency_ms: int = 0
    error_count: int = 0
    last_timestamp: float | None = None
    last_provider_id: str = ""
    last_model: str = ""
    last_status: str = ""


class LiteLLMTranscriptionUsageStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path)
            if path is not None
            else get_voice_runtime_file("litellm_transcription_usage.jsonl")
        )

    def append(self, event: LiteLLMTranscriptionUsageEvent) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")

    def tail(
        self,
        limit: int = 100,
        *,
        provider_id: str = "",
        model: str = "",
    ) -> list[dict[str, Any]]:
        return self._load_events(limit=limit, provider_id=provider_id, model=model)

    def summarize(
        self,
        *,
        provider_id: str = "",
        model: str = "",
        limit: int = 1000,
    ) -> LiteLLMTranscriptionUsageSummary:
        events = self._load_events(limit=limit, provider_id=provider_id, model=model)
        duration_seconds = 0
        input_tokens = 0
        output_tokens = 0
        total_tokens = 0
        cost_usd = 0.0
        cost_event_count = 0
        latency_ms = 0
        error_count = 0
        last_timestamp: float | None = None
        last_provider_id = ""
        last_model = ""
        last_status = ""
        for event in events:
            duration_seconds += _as_int(event.get("duration_seconds"))
            input_tokens += _as_int(event.get("input_tokens"))
            output_tokens += _as_int(event.get("output_tokens"))
            total_tokens += _as_int(event.get("total_tokens"))
            if event.get("cost_usd") is not None:
                cost_usd += _as_float(event.get("cost_usd"))
                cost_event_count += 1
            latency_ms += _as_int(event.get("latency_ms"))
            status = str(event.get("status") or "")
            error_code = str(event.get("error_code") or "")
            if (status and status != "ok") or error_code:
                error_count += 1
            timestamp = _as_float_or_none(event.get("timestamp"))
            if timestamp is not None:
                last_timestamp = timestamp
            last_provider_id = str(event.get("provider_id") or last_provider_id)
            last_model = str(event.get("model") or last_model)
            last_status = status or last_status
        return LiteLLMTranscriptionUsageSummary(
            event_count=len(events),
            duration_seconds=duration_seconds,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost_usd=cost_usd,
            cost_event_count=cost_event_count,
            latency_ms=latency_ms,
            error_count=error_count,
            last_timestamp=last_timestamp,
            last_provider_id=last_provider_id,
            last_model=last_model,
            last_status=last_status,
        )

    def clear(self, *, provider_id: str = "", model: str = "") -> int:
        if not self.path.exists():
            return 0
        kept: list[str] = []
        removed = 0
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except Exception:
                kept.append(line)
                continue
            if not isinstance(item, dict):
                kept.append(line)
                continue
            if provider_id and str(item.get("provider_id") or "") != provider_id:
                kept.append(line)
                continue
            if model and str(item.get("model") or "") != model:
                kept.append(line)
                continue
            removed += 1
        if kept:
            self.path.write_text(
                "\n".join(kept) + "\n",
                encoding="utf-8",
            )
        else:
            self.path.unlink(missing_ok=True)
        return removed

    def _load_events(
        self,
        *,
        limit: int,
        provider_id: str,
        model: str,
    ) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        result: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except Exception:
                continue
            if not isinstance(item, dict):
                continue
            if provider_id and str(item.get("provider_id") or "") != provider_id:
                continue
            if model and str(item.get("model") or "") != model:
                continue
            result.append(item)
        return result[-limit:]


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0


def _as_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except Exception:
        return 0.0


def _as_float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except Exception:
        return None

