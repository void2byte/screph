"""Bounded, incremental diagnostics owned by the Test Lab parent process."""
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
from uuid import uuid4


MAX_RECORD_BYTES = 16 * 1024
MAX_STREAM_BYTES = 1024 * 1024
BACKUPS = 2
MAX_READ_BYTES = 256 * 1024


class ByteRotatingFileHandler(RotatingFileHandler):
    """Count encoded bytes, including Windows newlines, before rollover."""
    def shouldRollover(self, record):
        if self.stream is None:
            self.stream = self._open()
        self.stream.seek(0, 2)
        size = len((self.format(record) + self.terminator).replace("\n", "\r\n").encode("utf-8"))
        return self.stream.tell() > 0 and self.stream.tell() + size > self.maxBytes


def retained_paths(path):
    return [Path(str(path) + f".{index}") for index in range(BACKUPS, 0, -1)] + [path]


def temporary_session_root(project_root):
    root = Path(project_root).resolve() / ".tmp" / "application-test-lab" / uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    return root


def diagnostic_root(session_root, project_root):
    root = Path(session_root).resolve()
    project = Path(project_root).resolve()
    if not root.is_relative_to(project) or root.is_relative_to(project / ".tmp"):
        return root
    return temporary_session_root(project)


def bounded_json(document):
    encoded = json.dumps(document, ensure_ascii=False, default=str)
    if len(encoded.encode("utf-8")) <= MAX_RECORD_BYTES:
        return encoded
    # Keep identity/result fields available even when an array or traceback is
    # too large. Never write an incomplete JSON line or imply complete evidence.
    reduced = {key: value for key, value in document.items()
               if key in {"sequence", "time", "event", "scenario", "scenario_id", "step", "status",
                          "wall_s", "active_s", "duration_s", "duration_ms", "matches", "passed"}}
    reduced.update(truncated=True, original_bytes=len(encoded.encode("utf-8")),
                   detail_preview=encoded[:1500])
    result = json.dumps(reduced, ensure_ascii=False, default=str)
    if len(result.encode("utf-8")) > MAX_RECORD_BYTES:
        reduced = {"truncated": True, "original_bytes": len(encoded.encode("utf-8")),
                   **{key: value[:128] if isinstance(value, str) else value
                      for key, value in reduced.items() if key in {"sequence", "time", "event", "scenario", "status"}
                      and isinstance(value, (str, int, float, bool, type(None)))},
                   "detail_preview": encoded[:1500]}
        result = json.dumps(reduced, ensure_ascii=False)
    return result


class VerificationLog:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "verification.jsonl"
        self.sequence = 0
        for path in retained_paths(self.path):
            if path.is_file():
                with path.open(encoding="utf-8") as stream:
                    for line in stream:
                        self.sequence = max(self.sequence, json.loads(line)["sequence"])
        self._buffers = {"stdout": "", "stderr": ""}
        self._handler = ByteRotatingFileHandler(self.path, maxBytes=MAX_STREAM_BYTES,
                                            backupCount=BACKUPS, encoding="utf-8")
        self._handler.setFormatter(logging.Formatter("%(message)s"))

    def append(self, event, **fields):
        self.sequence += 1
        document = dict(fields, event=event, sequence=self.sequence,
                        time=datetime.now(timezone.utc).isoformat())
        self._handler.emit(logging.LogRecord("test_lab.verification", logging.INFO, "", 0,
                                             bounded_json(document), (), None))

    def ingest(self, channel, chunk, *, scenario=""):
        buffered = self._buffers.get(channel, "") + chunk
        lines = buffered.split("\n")
        self._buffers[channel] = lines.pop()
        if len(self._buffers[channel].encode("utf-8")) > 64 * 1024:
            self.append("output_line_truncated", scenario=scenario, channel=channel)
            self._buffers[channel] = ""
        for line in lines:
            line = line.rstrip("\r")
            prefix = next((prefix for prefix in ("[demo-timing] ", "[demo-check] ")
                           if line.startswith(prefix)), None)
            if prefix:
                try:
                    document = json.loads(line[len(prefix):])
                    event = document.pop("event")
                    if not isinstance(document, dict) or not isinstance(event, str):
                        raise ValueError("Invalid diagnostic event")
                    document.setdefault("scenario", scenario)
                    document.pop("sequence", None)
                    source_time = document.pop("time", None)
                    if source_time is not None:
                        document["source_time"] = source_time
                    self.append(event, **document)
                except (ValueError, TypeError, KeyError, AttributeError):
                    self.append("invalid_verification_event", scenario=scenario, channel=channel)
            elif re.search(r" - (ERROR|CRITICAL) - ", line):
                self.append("application_error", scenario=scenario, channel=channel, message=line)

    def read(self, after_sequence=0, *, limit=100):
        if type(after_sequence) is not int or after_sequence < 0:
            raise ValueError("Verification cursor must be a nonnegative integer")
        if after_sequence > self.sequence:
            raise ValueError("Verification cursor is ahead of this session")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Verification page limit must be 1..100")
        events, first, used, more = [], None, 0, False
        for path in retained_paths(self.path):
            if not path.is_file():
                continue
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    first = row["sequence"] if first is None else first
                    if row["sequence"] <= after_sequence:
                        continue
                    size = len(line.encode("utf-8"))
                    if len(events) == limit or used + size > MAX_READ_BYTES:
                        more = True
                        break
                    events.append(row)
                    used += size
            if more:
                break
        return dict(path=str(self.path), events=events,
                    next_sequence=events[-1]["sequence"] if events else after_sequence,
                    first_available_sequence=first, latest_sequence=self.sequence,
                    gap=first is not None and after_sequence < first - 1, has_more=more)

    def finish_output(self):
        for channel, fragment in tuple(self._buffers.items()):
            if fragment:
                self.ingest(channel, "\n")

    def close(self):
        self._handler.close()
