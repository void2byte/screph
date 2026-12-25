from __future__ import annotations

from ui_common import notifications

import logging
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QDialog

from ide_interaction.codegen.runtime_launch import (
    snapshot_python_final_code_environment,
    snapshot_runtime_dependency_settings,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _RunInspectionRequest:
    host_window: object
    script_arg: str | Path | None
    requested_mode: object
    settings_manager: object | None
    temporal_registry: object | None
    temporal_run_service: object | None
    temporal_project_binding: object | None
    project_id: str | None
    project_revision: str | None
    industrial_start_guard: object | None = None

class _FinalCodePreparation(QObject):
    """Run exact runtime-profile resolution without blocking the GUI thread."""

    _resolved = Signal(object, object)

    def __init__(
        self,
        *,
        settings_manager,
        environment_source=None,
        completed: Callable[[object | None, str | None], None],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._environment_source = environment_source
        self._completed = completed
        self._thread: threading.Thread | None = None
        self._resolved.connect(self._deliver)

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, script_path: str | Path) -> None:
        if self.is_running:
            raise RuntimeError("Final Code preparation is already running.")
        thread = threading.Thread(
            target=self._run,
            args=(script_path,),
            name="runtime-final-code-preflight",
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def _run(self, script_path: str | Path) -> None:
        try:
            from ide_interaction.codegen.runtime_launch import (
                FinalCodeLaunchSpecError,
                build_python_final_code_launch_spec,
            )
        except Exception as exc:
            logger.exception("Final Code preflight could not be loaded")
            result = (
                None,
                "Final Code preflight could not be loaded: "
                f"{type(exc).__name__}: {exc}",
            )
        else:
            try:
                launch_spec = build_python_final_code_launch_spec(
                    script_path,
                    settings_manager=self._settings_manager,
                    environment_source=self._environment_source,
                )
            except FinalCodeLaunchSpecError as exc:
                logger.warning(
                    "Final Code target is not ready for %s: %s",
                    script_path,
                    exc,
                )
                result = (None, str(exc))
            except Exception as exc:
                logger.exception(
                    "Unexpected Final Code preflight failure for %s",
                    script_path,
                )
                result = (
                    None,
                    "Final Code preflight failed: "
                    f"{type(exc).__name__}: {exc}",
                )
            else:
                result = (launch_spec, None)
        try:
            self._resolved.emit(*result)
        except RuntimeError:
            # The owning selector window was destroyed while the pure-Python
            # preflight was finishing.  No Qt object remains to update.
            return

    @Slot(object, object)
    def _deliver(self, launch_spec, blocking_reason) -> None:
        self._thread = None
        self._completed(launch_spec, blocking_reason)


def open_run_inspection(handler) -> None:
    """Open Run and inspect with the exact current GUI script context."""

    host_window = handler.main_window_ref
    script_arg = getattr(handler, "last_exported_script_path", None)
    mode_getter = getattr(handler, "_current_program_mode", None)
    if not callable(mode_getter):
        notifications.warning(
            host_window,
            QCoreApplication.translate("ExternalToolService", "Запуск и проверка"),
            QCoreApplication.translate(
                "ExternalToolService",
                "Не удалось определить активный режим проекта.",
            ),
        )
        return
    try:
        requested_mode = mode_getter()
        settings_manager = getattr(host_window, "settings_manager", None)
        runtime_settings_snapshot = snapshot_runtime_dependency_settings(
            settings_manager
        )
        runtime_environment_snapshot = snapshot_python_final_code_environment()
        temporal_registry = getattr(
            host_window,
            "temporal_provider_registry",
            None,
        )
        temporal_run_service = getattr(
            host_window,
            "temporal_run_service",
            None,
        )
        temporal_binding_provider = getattr(
            host_window,
            "temporal_project_context_provider",
            None,
        )
        temporal_project_binding = (
            temporal_binding_provider()
            if callable(temporal_binding_provider)
            else None
        )
        project_id, project_revision = _runtime_project_context(
            temporal_project_binding
        )
        request = _RunInspectionRequest(
            host_window=host_window,
            script_arg=script_arg,
            requested_mode=requested_mode,
            settings_manager=settings_manager,
            temporal_registry=temporal_registry,
            temporal_run_service=temporal_run_service,
            temporal_project_binding=temporal_project_binding,
            project_id=project_id,
            project_revision=project_revision,
        )
        if not script_arg:
            _open_prepared_run_inspection(
                request,
                final_code_launch_spec=None,
                final_code_blocking_reason=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "В текущем проекте нет зафиксированного сгенерированного "
                        "Python-кода.",
                    )
                ),
            )
            return
        if project_id is None:
            _open_prepared_run_inspection(
                request,
                final_code_launch_spec=None,
                final_code_blocking_reason=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Для запуска конечного кода недоступен точный контекст проекта.",
                    )
                ),
            )
            return

        active_preparation = getattr(
            host_window,
            "_run_inspection_preparation",
            None,
        )
        if active_preparation is not None:
            _publish_runtime_status(
                host_window,
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Уже проверяется среда выполнения выбранного конечного кода.",
                ),
            )
            return

        holder: list[_FinalCodePreparation] = []

        def completed(launch_spec, blocking_reason) -> None:
            preparation = holder[0]
            if (
                getattr(
                    host_window,
                    "_run_inspection_preparation",
                    None,
                )
                is not preparation
            ):
                preparation.deleteLater()
                return
            host_window._run_inspection_preparation = None
            try:
                _open_prepared_run_inspection(
                    request,
                    final_code_launch_spec=launch_spec,
                    final_code_blocking_reason=blocking_reason,
                )
            except Exception as exc:
                _show_runtime_open_error(host_window, exc)
            finally:
                preparation.deleteLater()

        preparation = _FinalCodePreparation(
            settings_manager=runtime_settings_snapshot,
            environment_source=runtime_environment_snapshot,
            completed=completed,
            parent=host_window,
        )
        holder.append(preparation)
        host_window._run_inspection_preparation = preparation
        _publish_runtime_status(
            host_window,
            QCoreApplication.translate(
                "SelectorMessages",
                "Проверяется конечный код и его среда Python…",
            ),
        )
        preparation.start(script_arg)
    except Exception as exc:
        _show_runtime_open_error(host_window, exc)


def _open_prepared_run_inspection(
    request: _RunInspectionRequest,
    *,
    final_code_launch_spec,
    final_code_blocking_reason: str | None,
) -> None:
    from runtime.workbench.composition import (
        build_final_code_target_configuration,
        build_run_inspection_controller,
    )
    from runtime.workbench.ui import RunInspectionWindow

    host_window = request.host_window
    if request.industrial_start_guard is not None:
        request.industrial_start_guard()
    script_arg = request.script_arg
    requested_final_code_configuration = (
        build_final_code_target_configuration(
            initial_script_path=script_arg,
            launch_spec=final_code_launch_spec,
            blocking_reason=final_code_blocking_reason,
        )
    )
    existing = getattr(host_window, "_run_inspection_window", None)
    if existing is not None:
        existing_state = existing.controller.state
        requested_script = (
            str(Path(script_arg).expanduser().resolve(strict=False))
            if script_arg
            else ""
        )
        existing_config = existing_state.context.configuration_for(
            "screph.gui_automation.script"
        )
        existing_final_code_configuration = dict(
            existing_state.context.configuration_for(
                "screph.codegen.final_code"
            )
        )
        existing_final_code_configuration.pop("scenario_id", None)
        context_matches = (
            existing_state.lifecycle.value != "closed"
            and existing_state.context.program_mode
            == str(
                getattr(
                    request.requested_mode,
                    "value",
                    request.requested_mode,
                )
            )
            .strip()
            .lower()
            and existing_state.context.project_id == request.project_id
            and existing_state.context.project_revision == request.project_revision
            and str(existing_config.get("script_path") or "") == requested_script
            and existing_final_code_configuration
            == requested_final_code_configuration
        )
        if not context_matches:
            if existing_state.lifecycle.value == "attached":
                raise RuntimeError(
                    "Active Run and inspect session must be closed before "
                    "opening another script or mode."
                )
            if not existing.close():
                raise RuntimeError(
                    "Existing Run and inspect window refused to close."
                )
            existing = None
    if existing is None:
        from screen_selector.capture.application.source_resolver import (
            CaptureSourceResolver,
        )

        final_code_scenario_service = _project_final_code_scenario_service(
            host_window,
            enabled=final_code_launch_spec is not None and request.industrial_start_guard is None,
        )
        scenario_authoring_callback = (
            _final_code_scenario_authoring_callback(
                host_window=host_window,
                service=final_code_scenario_service,
                launch_spec=final_code_launch_spec,
                project_id=request.project_id,
                project_revision=request.project_revision,
                script_path=script_arg,
            )
            if final_code_scenario_service is not None
            else None
        )
        capture_widget = getattr(host_window, "screen_capture_widget", None)
        provider_factory = getattr(capture_widget, "source_provider", None)
        controller = build_run_inspection_controller(
            program_mode=request.requested_mode,
            initial_script_path=script_arg,
            project_id=request.project_id,
            project_revision=request.project_revision,
            settings_manager=request.settings_manager,
            capture_source_provider=(
                provider_factory() if callable(provider_factory) else None
            ),
            temporal_processor_registry=request.temporal_registry,
            temporal_run_service=request.temporal_run_service,
            temporal_project_binding=request.temporal_project_binding,
            final_code_launch_spec=final_code_launch_spec,
            final_code_blocking_reason=final_code_blocking_reason,
            final_code_scenario_service=final_code_scenario_service,
            final_code_start_guard=request.industrial_start_guard,
        )
        current_source_snapshot = getattr(
            capture_widget,
            "source_snapshot",
            None,
        )
        source_resolver = CaptureSourceResolver(
            current_source_snapshot=(
                current_source_snapshot
                if callable(current_source_snapshot)
                else None
            )
        )
        from .runtime_map import project_link
        canvas = getattr(host_window, "canvas_controller", None)
        saved_path = getattr(canvas, "current_project_file_path", None)
        existing = RunInspectionWindow(
            controller,
            parent=host_window,
            settings_manager=request.settings_manager,
            source_resolver=source_resolver,
            scenario_authoring_callback=scenario_authoring_callback,
            map_project=project_link(Path(saved_path), getattr(host_window, "selector_navigation_adapter", None))
            if saved_path else None,
        )
        existing.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        host_window._run_inspection_window = existing

        def clear_closed_window(*_args, window=existing):
            if getattr(host_window, "_run_inspection_window", None) is window:
                host_window._run_inspection_window = None

        existing.destroyed.connect(clear_closed_window)
    existing.show()
    existing.raise_()
    existing.activateWindow()
    _publish_runtime_status(host_window, QCoreApplication.translate(
        "SelectorMessages",
        "Окно «Запуск и проверка» готово.",
    ))


def _project_final_code_scenario_service(host_window, *, enabled: bool):
    """Bind scenarios and reports only to an explicit saved project store."""

    if not enabled:
        return None
    canvas = getattr(host_window, "canvas_controller", None)
    project_path = str(
        getattr(canvas, "current_project_file_path", "") or ""
    ).strip()
    if not project_path:
        return None
    from ide_interaction.codegen.final_code_scenarios import (
        FinalCodeScenarioProjectService,
    )
    from project_core import ArtifactStore
    from screen_selector.selector.persistence.project_cv_store import (
        get_artifact_storage,
    )

    _artifact_dir_name, artifact_dir_path = get_artifact_storage(project_path)
    return FinalCodeScenarioProjectService(ArtifactStore(artifact_dir_path))


def _final_code_scenario_authoring_callback(
    *,
    host_window,
    service,
    launch_spec,
    project_id: str | None,
    project_revision: str | None,
    script_path: str | Path | None,
):
    if launch_spec is None or project_id is None or project_revision is None:
        raise ValueError("Final Code scenario authoring requires exact binding")

    def author() -> str | None:
        from ide_interaction.codegen.gui.final_code_scenario_dialog import (
            FinalCodeScenarioDialog,
        )

        stem = Path(script_path).stem if script_path else "generated-code"
        digest = str(launch_spec.subject.digest).removeprefix("sha256:")[:12]
        dialog = FinalCodeScenarioDialog(
            default_scenario_id=f"final-code:{stem}:{digest}",
            parent=host_window,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        scenario_ref = service.author(
            scenario_id=dialog.scenario_id(),
            project_id=project_id,
            project_revision=project_revision,
            launch_spec=launch_spec,
            assertions=dialog.assertions(),
        )
        return str(scenario_ref.metadata["scenario_id"])

    return author


def _publish_runtime_status(host_window, message: str) -> None:
    updater = getattr(host_window, "update_status_bar", None)
    if callable(updater):
        updater(message)


def _show_runtime_open_error(host_window, exc: BaseException) -> None:
    logger.error("Failed to open the 'Run and verify' window: %s", exc, exc_info=True)
    notifications.critical(
        host_window,
        QCoreApplication.translate("ExternalToolService", "Запуск и проверка"),
        QCoreApplication.translate(
            "ExternalToolService",
            "Не удалось открыть окно «Запуск и проверка»:\n{error}",
        ).format(error=exc),
    )


def _runtime_project_context(binding) -> tuple[str | None, str | None]:
    if binding is None:
        return None, None
    project_ref = getattr(binding, "project_ref", None)
    generation = getattr(binding, "project_generation", None)
    if not isinstance(project_ref, str) or not project_ref.strip():
        raise RuntimeError("Runtime project binding has no exact project_ref.")
    if (
        isinstance(generation, bool)
        or not isinstance(generation, int)
        or generation < 0
    ):
        raise RuntimeError("Runtime project binding has an invalid generation.")
    return project_ref.strip(), str(generation)


def open_automation_manager(handler) -> None:
    """Open the legacy Manager for the replay features not cut over yet."""

    script_arg = handler.last_exported_script_path
    try:
        if not hasattr(handler.main_window_ref, "_automation_manager_window"):
            from automation_runtime.manager_gui.automation_manager.config import (
                apply_theme,
            )
            from automation_runtime.manager_gui.automation_manager.window import (
                AutomationManagerWindow,
            )

            settings_manager = getattr(handler.main_window_ref, "settings_manager", None)
            app = QApplication.instance()
            if app:
                apply_theme(app, settings_manager=settings_manager)
            handler.main_window_ref._automation_manager_window = (
                AutomationManagerWindow(
                    initial_script_path=script_arg,
                    settings_manager=settings_manager,
                )
            )
        else:
            window = handler.main_window_ref._automation_manager_window
            if script_arg:
                window.script_path_edit.setText(str(script_arg))

        window = handler.main_window_ref._automation_manager_window
        window.show()
        window.raise_()
        window.activateWindow()
    except Exception as exc:
        logger.error("Error launching Automation Manager: %s", exc, exc_info=True)
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate("ExternalToolService", "Automation Manager"),
            QCoreApplication.translate(
                "ExternalToolService",
                "Не удалось запустить Automation Manager:\n{error}",
            ).format(error=exc),
        )


def project_folder_blocker(window) -> str:
    """Why there is no project folder to show, or an empty string.

    Asked every time the File menu opens, so it does not touch the disk: the
    project may lie on a network drive that does not answer.
    """
    state = window.project_state.state
    if not state.path:
        return QCoreApplication.translate('ExternalToolService', "Текущий проект не выбран.")
    if state.file_missing:
        return QCoreApplication.translate('ProjectState', "Файл не найден")
    return ""


def open_current_project_folder(handler) -> None:
    """Opens the current project folder in the system file manager."""
    path = getattr(
        handler.main_window_ref.canvas_controller, "current_project_file_path", None
    )
    if not path or not os.path.exists(path):
        notifications.information(
            handler.main_window_ref,
            QCoreApplication.translate('ExternalToolService', "Текущий проект"),
            QCoreApplication.translate('ExternalToolService', "Текущий проект не выбран."),
        )
        return

    folder = os.path.dirname(path)
    try:
        if sys.platform.startswith("win"):
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])
    except Exception as e:
        logger.error("Error opening the project folder: %s", e, exc_info=True)
        notifications.warning(
            handler.main_window_ref,
            QCoreApplication.translate('ExternalToolService', "Текущий проект"),
            QCoreApplication.translate('ExternalToolService', "Не удалось открыть папку проекта:\n{error}").format(error=e),
        )
