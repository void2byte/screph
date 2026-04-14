from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class ClickermannRuntimeSnapshot:
    started_at_ts: float = field(default_factory=time.time)
    current_step: str = ""
    state: str = "starting"
    last_warning: str = ""
    last_error: str = ""
    error_count: int = 0
    metrics: dict[str, str] = field(default_factory=dict)
    last_line: str = ""

    def to_payload(self) -> dict[str, object]:
        duration_s = max(0.0, time.time() - float(self.started_at_ts or 0.0))
        return {
            "state": self.state,
            "current_step": self.current_step,
            "last_warning": self.last_warning,
            "last_error": self.last_error,
            "error_count": self.error_count,
            "metrics": dict(self.metrics),
            "last_line": self.last_line,
            "duration_s": round(duration_s, 1),
        }


class ClickermannRuntimeParser:
    def __init__(self) -> None:
        self._snapshot = ClickermannRuntimeSnapshot()

    def reset(self) -> None:
        self._snapshot = ClickermannRuntimeSnapshot()

    def snapshot(self) -> dict[str, object]:
        return self._snapshot.to_payload()

    def consume_text(self, text: str) -> dict[str, object]:
        if not text:
            return self.snapshot()
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            self._snapshot.last_line = line
            self._consume_line(line)
        return self.snapshot()

    def mark_finished(self, exit_code: int | None) -> dict[str, object]:
        if exit_code is None:
            self._snapshot.state = "stopped"
        elif int(exit_code) == 0:
            self._snapshot.state = "finished"
        else:
            self._snapshot.state = "error"
            if self._snapshot.error_count <= 0:
                self._snapshot.error_count = 1
            if not self._snapshot.last_error:
                self._snapshot.last_error = f"Process exited with code {exit_code}"
        return self.snapshot()

    def _consume_line(self, line: str) -> None:
        upper = line.upper()
        if upper.startswith("STEP:"):
            self._snapshot.current_step = line.split(":", 1)[1].strip()
            if self._snapshot.state in {"starting", "idle"}:
                self._snapshot.state = "running"
            return
        if upper.startswith("STATE:"):
            value = line.split(":", 1)[1].strip()
            self._snapshot.state = value or self._snapshot.state
            return
        if upper.startswith("WARN:"):
            self._snapshot.last_warning = line.split(":", 1)[1].strip()
            return
        if upper.startswith("ERROR:"):
            self._snapshot.last_error = line.split(":", 1)[1].strip()
            self._snapshot.error_count += 1
            self._snapshot.state = "error"
            return
        if upper.startswith("METRIC:"):
            payload = line.split(":", 1)[1].strip()
            if "=" in payload:
                key, value = payload.split("=", 1)
                self._snapshot.metrics[key.strip()] = value.strip()
            else:
                self._snapshot.metrics[payload] = "1"
            return
        if upper.startswith("START "):
            self._snapshot.state = "running"
            return
        if "ERROR" in upper and not self._snapshot.last_error:
            self._snapshot.last_error = line
            self._snapshot.error_count += 1
            self._snapshot.state = "error"
