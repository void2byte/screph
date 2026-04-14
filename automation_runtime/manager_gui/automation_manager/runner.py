from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Optional, Dict, Any

import cv2
import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

from .config import get_project_root

ROOT_DIR = get_project_root()
logger = logging.getLogger("automation_manager.runner")


class ScriptRunner(QObject):
    log_message = Signal(str)
    screen_updated = Signal(np.ndarray, str)
    template_updated = Signal(np.ndarray, str)
    text_search_updated = Signal(str, str)  # text, description
    match_detected = Signal(float, int, int, int, int)
    progress_changed = Signal(int, int, str)
    action_event = Signal(str)
    state_changed = Signal(str)
    finished = Signal(bool)

    def __init__(self, script_path: Path, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._script_path = Path(script_path)
        self._process: Optional[subprocess.Popen[str]] = None
        self._is_running = False
        self._paused = False
        self._speed_factor = 1.0
        self._lock = threading.Lock()
        self._control_lock = threading.RLock()
        self._control_path: Optional[Path] = None
    
    def set_paused(self, paused: bool):
        """Устанавливает состояние паузы."""
        self._paused = paused
        self._write_control_state()
    
    def set_speed(self, speed: float):
        """Устанавливает скорость воспроизведения."""
        self._speed_factor = speed
        self._write_control_state()

    @Slot(dict)
    def start(self, params: Dict[str, Any]):
        with self._lock:
            if self._is_running:
                logger.warning("start() вызван, но runner уже запущен")
                return
            self._is_running = True

        self.state_changed.emit("starting")
        self.log_message.emit("Runner стартует")
        logger.info("Runner.start: script=%s params=%s", self._script_path, params)
        thread = threading.Thread(
            target=self._run_process,
            args=(params,),
            daemon=True,
        )
        thread.start()

    @Slot()
    def stop(self):
        with self._lock:
            if not self._is_running:
                logger.info("Runner.stop: игнор, уже остановлен")
                return
            self._is_running = False

        self.state_changed.emit("stopping")
        logger.info("Runner.stop: terminate requested")
        if self._process is None:
            logger.warning("Runner.stop: process is None (еще не запущен?)")
        elif self._process.poll() is None:
            try:
                self._process.terminate()
                self._process.wait(timeout=5)
            except Exception:
                try:
                    self._process.kill()
                except Exception:
                    pass

        self.finished.emit(False)
        self.state_changed.emit("stopped")

    @staticmethod
    def _resolve_python_command() -> list[str]:
        if not getattr(sys, "frozen", False):
            current_exe = getattr(sys, "executable", None)
            if (
                isinstance(current_exe, str)
                and current_exe
                and Path(current_exe).exists()
                and Path(current_exe).name.lower().startswith("python")
            ):
                return [current_exe]

        override = os.environ.get("AM_PYTHON_EXECUTABLE", "").strip()
        if override:
            override_path = Path(override)
            if override_path.exists():
                return [str(override_path)]

        base_exe = getattr(sys, "_base_executable", None)
        if base_exe and isinstance(base_exe, str) and Path(base_exe).exists():
            return [base_exe]

        if shutil.which("python"):
            return ["python"]

        if shutil.which("py"):
            return ["py", "-3"]

        return [sys.executable]

    def _run_process(self, params: Dict[str, Any]):
        try:
            logger.info("Runner._run_process: begin")
            self.log_message.emit("Runner: подготовка запуска процесса")
            if not self._script_path.exists():
                self.log_message.emit(f"Файл не найден: {self._script_path}")
                logger.error("Script not found: %s", self._script_path)
                self.finished.emit(False)
                self.state_changed.emit("error")
                self._set_not_running()
                return

            python_cmd = self._resolve_python_command()
            cmd = [*python_cmd, "-u", str(self._script_path)]
            logger.info("Resolved cmd: %s", cmd)
            self.log_message.emit(f"Runner: интерпретатор: {python_cmd[0]}")
            env = os.environ.copy()
            for key, value in params.items():
                env_key = f"AM_{key.upper()}"
                env[env_key] = str(value)
            logger.info("Env params set: %s", {k: env.get(f'AM_{k.upper()}') for k in params.keys()})
            self.log_message.emit("Runner: создание control-файла")
            self._init_control_file()
            logger.info("Control file initialized: %s", self._control_path)
            self.log_message.emit(f"Runner: control-файл: {self._control_path}")
            if self._control_path:
                env["AM_CONTROL_FILE"] = str(self._control_path)
            env["AM_PAUSED"] = "1" if self._paused else "0"
            env["AM_SPEED_FACTOR"] = str(self._speed_factor)
            root_str = str(ROOT_DIR)
            pythonpath = env.get("PYTHONPATH")
            if pythonpath:
                env["PYTHONPATH"] = root_str + os.pathsep + pythonpath
            else:
                env["PYTHONPATH"] = root_str
            env.setdefault("PYTHONIOENCODING", "utf-8")
            env.setdefault("PYTHONUNBUFFERED", "1")
            env.setdefault("PYTHONUTF8", "1")
            logger.info("PYTHONPATH=%s", env.get("PYTHONPATH"))

            self.log_message.emit(
                "Запуск: "
                + " ".join(cmd)
                + f" (cwd={self._script_path.parent})"
            )
            logger.info("Popen cwd=%s", self._script_path.parent)

            self._process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=str(self._script_path.parent),
                env=env,
                creationflags=(
                    subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                ),
                encoding="utf-8",
                errors="replace",
            )
            logger.info("Popen started pid=%s", self._process.pid if self._process else None)
            if self._process:
                self.log_message.emit(f"Runner: процесс запущен (pid={self._process.pid})")

            self.state_changed.emit("running")

            while self._is_running and self._process.poll() is None:
                if self._process.stdout is None:
                    logger.error("Process stdout is None")
                    break
                line = self._process.stdout.readline()
                if not line:
                    continue
                self._handle_line(line.strip())

            if not self._is_running and self._process and self._process.poll() is None:
                try:
                    self._process.terminate()
                    self._process.wait(timeout=5)
                except Exception:
                    pass
                self.log_message.emit("Сценарий остановлен пользователем")
                self.finished.emit(False)
                self.state_changed.emit("stopped")
                self._set_not_running()
                return

            remaining_output = ""
            if self._process and self._process.stdout:
                remaining_output = self._process.stdout.read() or ""
            if remaining_output:
                for raw_line in remaining_output.splitlines():
                    self._handle_line(raw_line.strip())

            exit_code = self._process.returncode if self._process else -1
            logger.info("Process exited code=%s", exit_code)
            if exit_code == 0:
                self.log_message.emit("Сценарий завершён успешно")
                self.finished.emit(True)
                self.state_changed.emit("finished")
            else:
                self.log_message.emit(f"Сценарий завершён с кодом {exit_code}")
                self.finished.emit(False)
                self.state_changed.emit("error")

        except Exception as e:
            self.log_message.emit(f"Ошибка запуска сценария: {e}")
            logger.exception("Runner exception")
            self.finished.emit(False)
            self.state_changed.emit("error")
        finally:
            self._set_not_running()
            logger.info("Runner._run_process: end")

    def _handle_line(self, line: str):
        if not line:
            return
        logger.debug("stdout: %s", line)
        if line.startswith("EVT "):
            payload = line[4:].strip()
            try:
                data = json.loads(payload)
            except Exception:
                logger.warning("Bad EVT json: %s", payload)
                self.log_message.emit(line)
                return
            event_type = data.get("type")
            if event_type == "screen":
                path = data.get("path")
                description = data.get("description", "Экран")
                image = self._load_image(path)
                if image is not None:
                    self.screen_updated.emit(image, description)
            elif event_type == "template":
                path = data.get("path")
                description = data.get("description", "Шаблон")
                image = self._load_image(path)
                if image is not None:
                    self.template_updated.emit(image, description)
            elif event_type == "match":
                confidence = float(data.get("confidence", 0.0))
                x = int(data.get("x", 0))
                y = int(data.get("y", 0))
                w = int(data.get("w", 0))
                h = int(data.get("h", 0))
                self.match_detected.emit(confidence, x, y, w, h)
            elif event_type == "progress":
                current = int(data.get("current", 0))
                total = int(data.get("total", 0))
                label = str(data.get("label", ""))
                self.progress_changed.emit(current, total, label)
            elif event_type == "step":
                message = str(data.get("message", ""))
                if message:
                    self.action_event.emit(message)
            elif event_type == "text_search":
                text = str(data.get("text", ""))
                description = str(data.get("description", "Поиск текста"))
                self.text_search_updated.emit(text, description)
            else:
                self.log_message.emit(line)
        else:
            self.log_message.emit(line)

    def _load_image(self, path: str | None) -> Optional[np.ndarray]:
        if not path:
            return None
        full_path = Path(path)
        if not full_path.is_absolute():
            full_path = self._script_path.parent / full_path
        if not full_path.exists():
            self.log_message.emit(f"Изображение не найдено: {full_path}")
            logger.warning("Image not found: %s", full_path)
            return None
        try:
            data = np.fromfile(str(full_path), dtype=np.uint8)
            if data.size == 0:
                self.log_message.emit(f"Пустой файл изображения: {full_path}")
                logger.error("Empty image file: %s", full_path)
                return None
            image = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if image is None or getattr(image, "size", 0) == 0:
                self.log_message.emit(f"Не удалось декодировать изображение: {full_path}")
                logger.error("Failed to decode image: %s", full_path)
                return None
            return image
        except Exception as e:
            self.log_message.emit(f"Ошибка чтения изображения {full_path}: {e}")
            logger.exception("Failed to load image: %s", full_path)
            return None

    def _set_not_running(self):
        with self._lock:
            self._is_running = False
        self._cleanup_control_file()
        logger.info("Runner set not running")

    def _init_control_file(self):
        with self._control_lock:
            self._control_path = (
                self._script_path.parent / f".am_control_{uuid.uuid4().hex}.json"
            )
            self._write_control_state()

    def _write_control_state(self):
        with self._control_lock:
            if not self._control_path:
                return
            data = {
                "paused": bool(self._paused),
                "speed_factor": float(self._speed_factor),
            }
            tmp_path = Path(str(self._control_path) + ".tmp")
            try:
                tmp_path.write_text(
                    json.dumps(data, ensure_ascii=False),
                    encoding="utf-8",
                )
                tmp_path.replace(self._control_path)
            except Exception:
                pass

    def _cleanup_control_file(self):
        with self._control_lock:
            if not self._control_path:
                return
            try:
                if self._control_path.exists():
                    self._control_path.unlink()
            except Exception:
                pass
            self._control_path = None
