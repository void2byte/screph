from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Optional

from settings_modules.settings_manager import SettingsManager

from .script_prep import prepare_clickermann_script_for_launch

logger = logging.getLogger(__name__)

CLICKERMANN_ENV_VARS = (
    "SCREPH_CLICKERMANN_EXECUTABLE",
    "CLICKERMANN_EXECUTABLE",
)


def _iter_clickermann_candidates() -> list[Path]:
    candidates: list[Path] = []
    for env_name in CLICKERMANN_ENV_VARS:
        raw = os.getenv(env_name)
        if raw:
            candidates.append(Path(raw))

    for base in (
        Path.home() / "Downloads",
        Path.home() / "Загрузки",
        Path("D:/Downloads"),
        Path("D:/Загрузки"),
    ):
        candidates.append(base / "Clickermann.exe")
        candidates.append(base / "Clickermann" / "Clickermann.exe")
        candidates.append(base / "Clickermann v4.13 x64" / "Clickermann.exe")
        try:
            candidates.extend(sorted(base.glob("Clickermann*/Clickermann.exe")))
        except Exception:
            continue
    return candidates


def resolve_clickermann_executable(
    explicit_path: Optional[str] = None,
    settings_manager: Optional[SettingsManager] = None,
) -> Optional[Path]:
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))

    sm = settings_manager or SettingsManager.instance()
    try:
        configured = sm.get_setting(
            "clickermann.executable_path", "", expected_type=str
        )
    except Exception:
        configured = ""
    if configured:
        candidates.append(Path(configured))

    candidates.extend(_iter_clickermann_candidates())

    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except Exception:
            resolved = candidate
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if resolved.exists() and resolved.is_file():
                return resolved
        except Exception:
            continue
    return None


def get_default_clickermann_script(workspace: Optional[Path]) -> Optional[Path]:
    if workspace is None:
        return None
    candidate = Path(workspace)
    if candidate.is_file():
        return candidate if candidate.suffix.lower() == ".cms" else None
    if not candidate.exists() or not candidate.is_dir():
        return None
    main_script = candidate / "main.cms"
    if main_script.exists():
        return main_script
    try:
        cms_files = sorted(candidate.glob("*.cms"))
    except Exception:
        cms_files = []
    return cms_files[0] if cms_files else None


def parse_clickermann_log_path(script_path: Path) -> Optional[Path]:
    try:
        raw = script_path.read_text(encoding="utf-8")
    except Exception:
        return None

    match = re.search(r"(?im)^\s*#logfile\s+\"([^\"]+)\"", raw)
    if not match:
        return None
    return script_path.parent / match.group(1)


class ClickermannSession:
    def __init__(
        self,
        *,
        settings_manager: Optional[SettingsManager] = None,
        executable_path: Optional[str] = None,
    ) -> None:
        self._settings_manager = settings_manager or SettingsManager.instance()
        self._explicit_executable_path = executable_path
        self._process: Optional[subprocess.Popen] = None
        self._script_path: Optional[Path] = None
        self._workspace_path: Optional[Path] = None
        self._log_path: Optional[Path] = None
        self._last_error = ""
        self._last_exit_code: Optional[int] = None
        self._started_at_ts: float = 0.0

    def current_script_path(self) -> Optional[Path]:
        return self._script_path

    def current_workspace_path(self) -> Optional[Path]:
        return self._workspace_path

    def log_path(self) -> Optional[Path]:
        return self._log_path

    def pid(self) -> Optional[int]:
        process = self._process
        if process is None:
            return None
        try:
            return int(process.pid)
        except Exception:
            return None

    def last_error(self) -> str:
        return self._last_error

    def last_exit_code(self) -> Optional[int]:
        self.poll()
        return self._last_exit_code

    def started_at_ts(self) -> float:
        return float(self._started_at_ts or 0.0)

    def duration_seconds(self) -> float:
        started = float(self._started_at_ts or 0.0)
        if started <= 0:
            return 0.0
        return max(0.0, time.time() - started)

    def is_running(self) -> bool:
        process = self._process
        if process is None:
            return False
        try:
            return process.poll() is None
        except Exception:
            return False

    def poll(self) -> Optional[int]:
        process = self._process
        if process is None:
            return self._last_exit_code
        try:
            exit_code = process.poll()
        except Exception as exc:
            self._last_error = str(exc)
            logger.debug("Clickermann poll failed: %s", exc)
            return None
        if exit_code is not None:
            self._last_exit_code = int(exit_code)
        return exit_code

    def start(self, workspace_or_script: Path) -> subprocess.Popen:
        target_input = Path(workspace_or_script)
        if self.is_running():
            raise RuntimeError("Clickermann is already running")

        executable = resolve_clickermann_executable(
            explicit_path=self._explicit_executable_path,
            settings_manager=self._settings_manager,
        )
        if executable is None:
            raise FileNotFoundError("Clickermann.exe not found")

        target = get_default_clickermann_script(target_input)
        args = [str(executable)]
        cwd = None
        if target is not None:
            prepare_clickermann_script_for_launch(target)
            args.append(str(target))
            cwd = str(target.parent)
            self._script_path = target
            self._workspace_path = target.parent
            self._log_path = parse_clickermann_log_path(target)
        elif target_input.exists():
            cwd = str(target_input)
            self._script_path = None
            self._workspace_path = target_input
            self._log_path = None
        else:
            raise FileNotFoundError(str(target_input))

        self._last_error = ""
        self._last_exit_code = None
        self._started_at_ts = time.time()
        logger.info("Launching Clickermann: %s", args)
        process = subprocess.Popen(args, cwd=cwd)
        self._process = process
        return process

    def stop(self, *, timeout_seconds: float = 2.0) -> bool:
        process = self._process
        if process is None:
            return False

        stopped = False
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=timeout_seconds)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=timeout_seconds)
                stopped = True
            else:
                stopped = True
        except Exception as exc:
            self._last_error = str(exc)
            logger.exception("Failed to stop Clickermann process")
            raise
        finally:
            try:
                self._last_exit_code = process.poll()
            except Exception:
                pass
            self._process = None
        return stopped

    def restart(self) -> subprocess.Popen:
        target = self._script_path or self._workspace_path
        if target is None:
            raise RuntimeError("No previous Clickermann target to restart")
        self.stop()
        return self.start(target)

    def last_log_tail(self, max_chars: int = 4000) -> str:
        log_path = self._log_path
        if log_path is None or not log_path.exists():
            return ""
        try:
            raw = log_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raw = log_path.read_text(encoding="cp1251", errors="replace")
        except Exception:
            return ""
        if len(raw) <= max_chars:
            return raw
        return raw[-max_chars:]
