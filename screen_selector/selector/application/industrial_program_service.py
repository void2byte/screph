"""Industrial package entry; execution and lifetime remain in Run and inspect."""
from __future__ import annotations

import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from PySide6.QtCore import QObject, QTimer, QCoreApplication, QEvent
from ui_common.application_shutdown import application_shutdown_barrier
from PySide6.QtWidgets import QFileDialog
from shiboken6 import isValid

from ide_interaction.codegen.industrial_package import (
    inspect_industrial_package, materialize_industrial_package, build_industrial_launch_spec,
)
from ide_interaction.codegen.runtime_launch import snapshot_runtime_dependency_settings, snapshot_python_final_code_environment
from .external_tool_service import (
    _RunInspectionRequest, _open_prepared_run_inspection,
    _show_runtime_open_error, _publish_runtime_status,
)

SETTING = "codegen.industrial_manifest"


class IndustrialPackageSession(Protocol):
    def request(self, payload: object) -> None: ...
    def drain_io(self) -> None: ...


@dataclass(frozen=True)
class IndustrialPackageHooks:
    """Package-owned adaptation; prepare/configure execute off the GUI thread.

    The service owns the snapshot and the existing Workbench owns its process.
    mount executes on the GUI thread; its session drains before snapshot removal.
    """
    identity: str
    prepare: Callable
    configure: Callable
    mount: Callable


class IndustrialProgramService:
    """Narrow GUI-thread owner port available to optional mode contributions."""
    def __init__(self, handler, *, guard=None):
        self._handler = handler
        self._guard = guard
        self.parent = handler.main_window_ref

    def require_active(self):
        if self._guard is not None:
            self._guard()
        require_industrial(self._handler)

    def publish_status(self, text):
        self.require_active()
        _publish_runtime_status(self.parent, text)

    def configuration_blocker(self):
        """A prepared package already captured its configuration, even before Start."""
        self.require_active()
        reason = transition_blocker(self.parent)
        if reason:
            return reason
        window = getattr(self.parent, "_run_inspection_window", None)
        if window is not None and isValid(window):
            state = window.controller.state
            if str(state.context.project_id or "").startswith("industrial-package:") and state.lifecycle.value != "closed":
                return QCoreApplication.translate("IndustrialProgram", "Закройте промышленную программу перед изменением целевой платформы.")
        return None

    def open(self, *, hooks=None, payload=None, choose=False, manifest_path=None):
        self.require_active()
        open_industrial_program(self._handler, hooks=hooks, payload=payload,
                                choose=choose, manifest_path=manifest_path)


def require_industrial(handler):
    from screen_selector.program_mode import ProgramMode
    if handler._current_program_mode() != ProgramMode.INDUSTRIAL:
        raise RuntimeError(QCoreApplication.translate("IndustrialProgram", "Промышленная программа доступна только в режиме Industrial."))


def transition_blocker(owner):
    preparation = getattr(owner, "_industrial_program_preparation", None)
    if preparation is not None:
        return QCoreApplication.translate("IndustrialProgram", "Проверяется промышленная программа; дождитесь завершения или закройте окно.")
    window = getattr(owner, "_run_inspection_window", None)
    if window is not None and isValid(window):
        state = window.controller.state
        config = state.context.configuration_for("screph.codegen.final_code")
        if str(state.context.project_id or "").startswith("industrial-package:") and state.lifecycle.value in ("opening", "attached"):
            return QCoreApplication.translate("IndustrialProgram", "Промышленная сессия активна. Остановите и закройте её в «Запуск и проверка» перед сменой режима.")
    return None


def _cleanup(root):
    for path in Path(root).rglob("*"):
        if path.is_file():
            path.chmod(0o600)
    shutil.rmtree(root)


class _Preparation(QObject):
    def __init__(self, handler, manifest, *, hooks=None, payload=None):
        self.barrier = application_shutdown_barrier()
        super().__init__(self.barrier.parent())
        self.handler = handler; self.manifest = manifest
        self.hooks = hooks; self.payload = payload
        self.cancelled = threading.Event()
        self.settings = snapshot_runtime_dependency_settings(handler.main_window_ref.settings_manager)
        self.environment = snapshot_python_final_code_environment()
        self._thread = None
        self._result = (None, None)
        self._finished = False
        self._cleanup_error = None
        self.barrier.retain(self, request_stop=self.cancelled.set, is_stopped=self.is_stopped)
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self.poll)
        handler.main_window_ref.installEventFilter(self)
        handler.main_window_ref.destroyed.connect(lambda *_args, event=self.cancelled: event.set())

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Close:
            self.barrier.release(self)
        return False

    def start(self):
        self._thread = threading.Thread(target=self.run, name="industrial-package-preflight", daemon=True)
        try:
            self._thread.start()
        except Exception:
            self._finished = True
            self.barrier.forget(self)
            self.handler.main_window_ref._industrial_program_preparation = None
            self.deleteLater()
            raise
        self._timer.start()

    def is_stopped(self):
        return self._finished and not self._thread.is_alive() and self._cleanup_error is None

    def poll(self):
        # Never join in a Qt callback. Retain ownership through actual thread end,
        # late result disposal and snapshot cleanup, including owner destruction.
        if self._thread.is_alive():
            return
        result, error = self._result
        if self.cancelled.is_set() and result:
            self._result = (None, "cancelled")
            def discard():
                try:
                    _cleanup(result[2])
                except Exception as exc:
                    self._cleanup_error = exc
            self._thread = threading.Thread(target=discard, name="industrial-package-cleanup", daemon=True)
            self._thread.start()
            return
        if self._cleanup_error is not None:
            return  # Retain failed cleanup; do not claim shutdown proof.
        self._finished = True
        self._timer.stop()
        self.barrier.forget(self)
        if isValid(self.handler.main_window_ref):
            self.deliver(result, error)
        else:
            self.deleteLater()

    def run(self):
        root = None
        try:
            root = Path(tempfile.mkdtemp(prefix="screph-industrial-"))
            if self.hooks is not None:
                self.manifest = self.hooks.prepare(root)
            package = inspect_industrial_package(self.manifest)
            if self.hooks is not None and package.identity != self.hooks.identity:
                raise ValueError("Industrial package hook identity does not match the prepared manifest")
            # materialize requires a fresh directory; keep an owner-specific child.
            materialize_industrial_package(package, root/"package")
            spec = build_industrial_launch_spec(package, root/"package", settings_manager=self.settings, environment_source=self.environment)
            if self.hooks is not None:
                spec = self.hooks.configure(spec, root)
            result = (package, spec, root)
            error = None
        except Exception as exc:
            result = None; error = str(exc)
            if root is not None:
                try:_cleanup(root)
                except Exception as cleanup_error:self._cleanup_error = cleanup_error
        self._result = (result, error)

    def deliver(self, result, error):
        owner = self.handler.main_window_ref
        if self.cancelled.is_set() or getattr(owner, "_industrial_program_preparation", None) is not self:
            if getattr(owner, "_industrial_program_preparation", None) is self:
                owner._industrial_program_preparation = None
            if result:_cleanup(result[2])
            self.deleteLater();return
        owner.removeEventFilter(self)
        owner._industrial_program_preparation = None
        root = result[2] if result else None
        try:
            require_industrial(self.handler)
            if error:raise RuntimeError(error)
            package, spec, root = result
            def start_guard():
                require_industrial(self.handler)
                # Cheap GUI admission only. The controlled child validates the
                # source inventory and frozen snapshot before executing any app code.
            request = _RunInspectionRequest(
                host_window=owner, script_arg=None,
                requested_mode=self.handler._current_program_mode(),
                settings_manager=owner.settings_manager,
                temporal_registry=None, temporal_run_service=None, temporal_project_binding=None,
                project_id="industrial-package:"+package.identity,
                project_revision="sha256:"+package.digest,
                industrial_start_guard=start_guard,
            )
            _open_prepared_run_inspection(request, final_code_launch_spec=spec, final_code_blocking_reason=None)
            window = owner._run_inspection_window
            window.controller.select_target("screph.codegen.final_code")
            window.setWindowTitle(package.title+" — "+QCoreApplication.translate("IndustrialProgram", "Запуск и проверка"))
            if self.hooks is not None:
                session = self.hooks.mount(IndustrialProgramService(self.handler), window, root)
                window._industrial_package_session = session
                window._close_owner.add_cleanup(session.drain_io)
            window._close_owner.add_cleanup(lambda snapshot=root:_cleanup(snapshot))
            root = None
            if self.hooks is not None and self.payload is not None:
                session.request(self.payload)
            if self.hooks is None:
                owner.settings_manager.set_setting(SETTING, str(package.manifest_path))
            _publish_runtime_status(owner, QCoreApplication.translate("IndustrialProgram", "{title} — {path}; Start открывает приложение, не Apply/движение. Stop не является аварийным остановом станка.").format(title=package.title, path=package.manifest_path))
        except Exception as exc:
            _show_runtime_open_error(owner, exc)
        finally:
            if root is not None:_cleanup(root)
            self.deleteLater()


def open_industrial_program(handler, *, choose=False, manifest_path=None, hooks=None, payload=None):
    """Application API gates direct calls and stale menu actions, not just visibility."""
    owner = handler.main_window_ref
    try:
        require_industrial(handler)
        if getattr(owner, "_industrial_program_preparation", None) is not None:return
        existing = getattr(owner, "_run_inspection_window", None)
        if existing is not None and isValid(existing) and (transition_blocker(owner) or (not choose and str(existing.controller.state.context.project_id or "").startswith("industrial-package:") and existing.controller.state.lifecycle.value != "closed")):
            if hooks is not None and str(existing.controller.state.context.project_id or "") != "industrial-package:" + hooks.identity:
                raise RuntimeError(QCoreApplication.translate("IndustrialProgram", "Закройте открытую промышленную программу перед выбором другой."))
            if payload is not None:
                session = getattr(existing, "_industrial_package_session", None)
                if session is None:
                    raise RuntimeError(QCoreApplication.translate("IndustrialProgram", "Открытая программа не поддерживает запрос настройки."))
                session.request(payload)
            existing.showNormal();existing.raise_();existing.activateWindow();return
        selected = manifest_path or owner.settings_manager.get_setting(SETTING, "", expected_type=str)
        if hooks is None and (choose or not selected):
            selected, _ = QFileDialog.getOpenFileName(owner, QCoreApplication.translate("IndustrialProgram", "Промышленная программа — manifest"), str(selected or ""), "JSON (*.json)")
        if hooks is None and not selected:return
        preparation = _Preparation(handler, selected, hooks=hooks, payload=payload)
        owner._industrial_program_preparation = preparation
        _publish_runtime_status(owner, QCoreApplication.translate("IndustrialProgram", "Проверяется пакет промышленной программы…"))
        preparation.start()
    except Exception as exc:
        _show_runtime_open_error(owner, exc)
