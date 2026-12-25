"""SDK/Qt-free bounded workspace content search; disk text, not editor buffers."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
import fnmatch
import io
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time

from .workspace_search_process import SearchProcessLaunchError, run_rg

DEFAULT_SEARCH_TIMEOUT_SECONDS = 60.0
MAX_PATTERN_CHARS = 4096
MAX_DEPTH = 64
MAX_BATCH_FILES = 32
MAX_BATCH_CHARS = 18000
MAX_PREVIEW_CHARS = 1000
MAX_TEXT_BYTES = 4 * 1024 * 1024
SKIP_DIR_NAMES = frozenset({".git", ".hg", ".svn", ".venv", "__pycache__", "node_modules"})


class SearchFailure(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass
class SearchReport:
    matches: list[dict] = field(default_factory=list)
    truncated: bool = False
    scan_complete: bool = False
    backend: str = ""
    fallback_reason: str = ""
    stop_reason: str = ""
    error_code: str = ""
    error: str = ""
    searched_files: int = 0
    skipped_files: int = 0
    process_cleanup: str = "not_started"
    process_cleanup_error: str = ""
    stderr: str = ""
    stderr_truncated: bool = False
    processes_started: int = 0

    def data(self):
        return {"matches": self.matches, "truncated": self.truncated,
                "scan_complete": self.scan_complete, "backend": self.backend,
                "fallback_reason": self.fallback_reason, "stop_reason": self.stop_reason,
                "cancelled": self.stop_reason == "cancelled", "timed_out": self.stop_reason == "timeout",
                "searched_files": self.searched_files, "skipped_files": self.skipped_files,
                "process_cleanup": self.process_cleanup, "process_cleanup_error": self.process_cleanup_error,
                "stderr": self.stderr, "stderr_truncated": self.stderr_truncated, "processes_started": self.processes_started}


class _Matches:
    def __init__(self, report, limit, output_limit):
        self.report, self.limit, self.output_limit = report, limit, output_limit
        self.used = 0
        self.done = threading.Event()

    def add(self, path, number, text, *, clipped=False):
        if self.done.is_set():
            return
        # Observe exactly one extra matching line, not the rest of the workspace.
        if len(self.report.matches) == self.limit:
            self.report.truncated = True
            self.report.stop_reason = "max_results"
            self.done.set()
            return
        excerpt = text.strip()
        if clipped or len(excerpt) > MAX_PREVIEW_CHARS:
            self.report.truncated = True
            excerpt = excerpt[:MAX_PREVIEW_CHARS]
        cost = len(path) + len(str(number)) + len(excerpt) + 4
        if self.used + cost > self.output_limit:
            self.report.truncated = True
            self.report.stop_reason = "output_limit"
            self.done.set()
            return
        self.report.matches.append({"path": path, "line": number, "text": excerpt})
        self.used += cost


class _RgLines:
    """Parse --null path + line:excerpt; keep only a bounded excerpt per line."""
    def __init__(self, collector, allowed):
        self.collector, self.allowed = collector, allowed
        self.stage, self.prefix, self.preview, self.clipped = "path", "", "", False
        self.path, self.number = "", 0

    def feed(self, chunk):
        while chunk and not self.collector.done.is_set():
            delimiter = {"path": "\0", "line": ":", "text": "\n"}[self.stage]
            before, found, rest = chunk.partition(delimiter)
            if self.stage == "text":
                remaining = MAX_PREVIEW_CHARS - len(self.preview)
                self.preview += before[:remaining]
                self.clipped |= len(before) > remaining
            else:
                self.prefix += before
                if len(self.prefix) > (32768 if self.stage == "path" else 20):
                    raise ValueError("ripgrep record prefix exceeds its bound")
            if not found:
                return
            chunk = rest
            if self.stage == "path":
                path = self.prefix.replace("\\", "/")
                if path.startswith("./"):
                    path = path[2:]
                if path not in self.allowed:
                    raise ValueError("ripgrep returned a path outside its explicit file batch")
                self.path, self.stage, self.prefix = path, "line", ""
            elif self.stage == "line":
                if not self.prefix.isdecimal() or int(self.prefix) < 1:
                    raise ValueError("ripgrep returned an invalid line number")
                self.number, self.stage, self.prefix = int(self.prefix), "text", ""
            else:
                self.collector.add(self.path, self.number, self.preview, clipped=self.clipped)
                self.stage, self.preview, self.clipped = "path", "", False

    def finish(self):
        if not self.collector.done.is_set() and (self.stage != "path" or self.prefix):
            raise SearchFailure("search_output_invalid", "ripgrep output ended with a partial record")


def _indirection(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _files(workspace, target, include, checkpoint, report, validate_path):
    """Streaming depth-first walk. No rglob/listdir accumulation or link descent."""
    def visit(path, depth, explicit=False):
        checkpoint()
        info = path.lstat()
        if _indirection(info):
            report.skipped_files += 1
            return
        validate_path(path)
        if stat.S_ISDIR(info.st_mode):
            if path != workspace and os.path.normcase(path.name) in SKIP_DIR_NAMES:
                return
            if depth >= MAX_DEPTH:
                raise SearchFailure("search_depth_limit", "Search directory depth exceeds its bound")
            with os.scandir(path) as entries:
                for entry in entries:
                    checkpoint()
                    # Prune BEFORE descending; do not examine any child of these dirs.
                    if os.path.normcase(entry.name) in SKIP_DIR_NAMES:
                        continue
                    yield from visit(Path(entry.path), depth + 1)
        elif stat.S_ISREG(info.st_mode):
            if path.name.startswith("."):
                return
            relative = path.relative_to(workspace).as_posix()
            if include and not fnmatch.fnmatch(relative, include):
                return
            if info.st_size > MAX_TEXT_BYTES:
                report.skipped_files += 1
                return
            yield path
        elif explicit:
            raise SearchFailure("search_invalid_path", "Search target is not a regular file or directory")
    yield from visit(target, 0, True)


def _read_text(path, checkpoint, validate_path):
    validate_path(path)
    before = path.lstat()
    if _indirection(before) or not stat.S_ISREG(before.st_mode):
        raise SearchFailure("search_path_changed", "Search file changed to an unsafe entry")
    if before.st_size > MAX_TEXT_BYTES:
        return None
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise SearchFailure("search_path_changed", "Search file changed before reading")
        raw = bytearray()
        while True:
            checkpoint()
            chunk = stream.read(min(65536, MAX_TEXT_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > MAX_TEXT_BYTES:
                raise SearchFailure("search_path_changed", "Search file grew beyond its byte bound")
        after = os.fstat(stream.fileno())
    validate_path(path)
    current = path.lstat()
    if _indirection(current) or any(
        (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns) !=
        (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        for item in (after, current)):
        raise SearchFailure("search_path_changed", "Search file changed while reading")
    if 0 in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None  # Same documented text-only eligibility as the file tool.


def _rg_command(executable, pattern, case_sensitive, paths):
    return [executable, "--no-config", "--no-follow", "--no-mmap", "--threads", "1",
            "--null", "--line-number", "--with-filename", "--color", "never", "--no-heading",
            "--encoding", "utf-8", "--max-filesize", str(MAX_TEXT_BYTES),
            "--case-sensitive" if case_sensitive else "--ignore-case", "-e", pattern,
            "--", *(("./" + path for path in paths) if paths else ("-",))]


def search_workspace(*, workspace, target, pattern, include, case_sensitive, limit,
                     output_limit, should_stop, validate_path) -> SearchReport:
    report = SearchReport()
    collector = _Matches(report, limit, output_limit)
    deadline = time.monotonic() + DEFAULT_SEARCH_TIMEOUT_SECONDS
    def checkpoint():
        if should_stop is not None and should_stop():
            report.stop_reason = "cancelled"
            raise SearchFailure("search_cancelled", "Workspace search cancelled")
        if time.monotonic() >= deadline:
            report.stop_reason = "timeout"
            raise SearchFailure("search_timeout", "Workspace search deadline exceeded")
    def cleanup(state, error):
        report.process_cleanup, report.process_cleanup_error = state, error
    try:
        checkpoint()
        if len(pattern) > MAX_PATTERN_CHARS or "\0" in pattern:
            raise SearchFailure("search_invalid_regex", "Search pattern is invalid or too long")
        executable = shutil.which("rg")
        report.backend = "rg" if executable else "python"
        report.fallback_reason = "" if executable else "rg_not_found"
        if executable and os.name == "nt" and Path(executable).suffix.lower() != ".exe":
            raise SearchFailure("search_launch_failed", "ripgrep must be an executable, not a shell script")
        with closing(_files(workspace, target, include, checkpoint, report, validate_path)) as files:
            if executable:
                def batch_search(batch):
                    checkpoint()
                    for path in batch:
                        validate_path(workspace / path)
                    parser = _RgLines(collector, set(batch))
                    try:
                        report.processes_started += 1
                        proc = run_rg(_rg_command(executable, pattern, case_sensitive, batch),
                            cwd=str(workspace), on_stdout=parser.feed, checkpoint=checkpoint,
                            limit_reached=collector.done.is_set, on_cleanup=cleanup)
                    except SearchProcessLaunchError as error:
                        raise SearchFailure("search_launch_failed", f"ripgrep launch failed: {error}") from error
                    except RuntimeError as error:
                        if isinstance(error, SearchFailure):
                            raise
                        raise SearchFailure("search_process_failed", str(error)) from error
                    report.stderr = proc.stderr
                    report.stderr_truncated = proc.stderr_truncated
                    if proc.read_error:
                        raise SearchFailure("search_output_invalid", proc.read_error)
                    if proc.cleanup_error:
                        raise SearchFailure("search_cleanup_failed", proc.cleanup_error)
                    if proc.stop_reason != "limit" and proc.exit_code not in (0, 1):
                        raise SearchFailure("search_rg_failed", f"ripgrep exit {proc.exit_code}: {proc.stderr}")
                    parser.finish()
                    report.searched_files += len(batch)
                batch, chars = [], 0
                for path in files:
                    # Same strict text eligibility in both engines. Bounded pre-read
                    # prevents binary diagnostics from becoming invented matches.
                    if _read_text(path, checkpoint, validate_path) is None:
                        report.skipped_files += 1
                        continue
                    relative = path.relative_to(workspace).as_posix()
                    if batch and (len(batch) >= MAX_BATCH_FILES or chars + len(relative) > MAX_BATCH_CHARS):
                        batch_search(batch)
                        batch, chars = [], 0
                        if collector.done.is_set():
                            break
                    if len(relative) > MAX_BATCH_CHARS:
                        raise SearchFailure("search_invalid_path", "Search path exceeds the command byte budget")
                    batch.append(relative)
                    chars += len(relative) + 4
                if not collector.done.is_set() and (batch or report.processes_started == 0):
                    batch_search(batch)
            else:
                try:
                    regex = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
                except re.error as error:
                    raise SearchFailure("search_invalid_regex", f"Invalid regex: {error}") from error
                for path in files:
                    content = _read_text(path, checkpoint, validate_path)
                    if content is None:
                        report.skipped_files += 1
                        continue
                    report.searched_files += 1
                    # splitlines semantics without a workspace-sized result list.
                    lines = re.finditer(r"[^\n\r\v\f\x1c-\x1e\x85\u2028\u2029]*(?:\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]|$)", content)
                    for number, match in enumerate(lines, 1):
                        if match.start() == len(content):
                            break
                        checkpoint()
                        line = match.group().rstrip("\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029")
                        if regex.search(line):
                            collector.add(path.relative_to(workspace).as_posix(), number, line)
                        if collector.done.is_set():
                            break
                    if collector.done.is_set():
                        break
        checkpoint()
        report.scan_complete = not collector.done.is_set()
    except SearchFailure as error:
        report.error_code, report.error = error.code, str(error)
    except OSError as error:
        report.error_code, report.error = "search_io_error", f"{type(error).__name__}: {error}"
    if report.process_cleanup_error:
        report.error_code = "search_cleanup_failed"
        report.error = (report.error + "; cleanup: " + report.process_cleanup_error).lstrip("; ")
        report.scan_complete = False
    return report
