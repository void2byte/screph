from __future__ import annotations

from ui_common import notifications

import logging
from copy import deepcopy
from dataclasses import replace
from functools import wraps
import os
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)
from settings_modules.applicators.files import FileSettingsApplicator

from utils.agent_instructions import (
    AGENT_INSTRUCTIONS_OUTPUT_NAME,
    resolve_agent_instructions_path,
)
from utils.project_localization import project_text, validate_project_language

from screen_selector.selector.application import code_tool_service
from screen_selector.selector.application import project_diagnostics_service
from screen_selector.selector.application.project_name_prompt import ask_project_name
from screen_selector.selector.application.save_profile_service import (
    SAVE_SCOPE_ASK,
    SAVE_SCOPE_CURRENT,
    SAVE_SCOPE_SUBPROJECT,
    get_default_save_profile,
    get_save_strategy_for_profile,
    get_save_target_descriptor,
    normalize_save_profile,
    project_target_for_program_mode,
    save_profile_to_dict,
    SAVE_TARGET_PYAUTOGUI,
    SAVE_TARGET_SCREPH_AUTOMATE,
    SAVE_TARGET_ROS2,
)
from screen_selector.selector.persistence.save_strategies import (
    InputEmulationSaveStrategy,
    PyAutoGuiSaveStrategy,
    SaveContext,
    SaveStrategy,
)
from screen_selector.selector.persistence.result_project_adapter import (
    SOURCE_PROJECT_DIR_NAME,
    declared_result_source_files,
    migrate_existing_project,
    paths_for_result_project,
    prepare_source_project,
    rebuild_result_project,
    update_source_save_profile,
)

from screen_selector.selector.persistence.project_location import (
    code_workspace_for_directory,
    free_project_name,
    is_autosave_project,
    project_file_is_occupied,
    project_name_refusal,
    resolve_project_location,
)

if TYPE_CHECKING:
    from screen_selector.selector.actions import MainWindowActionHandler

logger = logging.getLogger(__name__)


def has_project_content(
    handler: "MainWindowActionHandler", *, unread_timeline: bool = True
) -> bool:
    """Check saveable owner data, not whether a user has drawn a region yet.

    ``unread_timeline`` is the answer for a timeline that cannot be read now:
    it is being recorded or was not restored.
    """
    window = handler.main_window_ref
    canvas = window.canvas_controller
    if window.selection_manager.get_all_elements_flat() or getattr(canvas, "features_map", {}):
        return True
    calibration = getattr(canvas, "camera_calibration_project_service", None)
    library = getattr(calibration, "library", None)
    if library is not None and (library.profiles or library.bindings or library.advanced_artifacts):
        return True
    image = getattr(getattr(canvas, "canvas_view", None), "base_pixmap", None)
    if image is not None and not image.isNull():
        return True
    manager = getattr(canvas, "data_manager", None)
    for name in ("get_current_named_graph_artifact_library_state",
                 "get_current_cv_variant_library_state"):
        getter = getattr(manager, name, None)
        if callable(getter):
            state = getter()
            if state.get("payload") or state.get("error"):
                # An invalid asset is still project content. The canonical
                # writer must report its integrity failure, not 'empty project'.
                return True
    getter = getattr(manager, "_get_project_timeline_state", None)
    if callable(getter):
        try:
            state = getter()
            return state is not None and state.frame_count > 0
        except (RuntimeError, TypeError, ValueError):
            # The save flow reports the owning timeline validation diagnostic.
            return unread_timeline
    return False


def has_unsaved_work(handler: "MainWindowActionHandler") -> bool:
    """Whether opening another project now would lose the current work.

    A restored autosave is shown as a clean document, yet its content may exist
    only there, and the recovery copy is overwritten by the next project.
    """
    if handler.main_window_ref.has_unsaved_project_changes():
        return True
    return _named_project_file(handler) is None and has_project_content(handler)


def _named_project_file(handler: "MainWindowActionHandler") -> Optional[str]:
    """Stored file of the open project; None if it was never saved by name."""
    entry = getattr(
        handler.main_window_ref.canvas_controller, "current_project_file_path", None
    )
    if not entry or not Path(entry).is_file() or is_recovery_document(handler, entry):
        return None
    return entry


def get_current_project_base_dir(handler: "MainWindowActionHandler") -> Optional[str]:
    entry = _named_project_file(handler)
    return os.fspath(resolve_project_location(entry).workspace_root) if entry else None


def current_project_destination(
    handler: "MainWindowActionHandler",
) -> Optional[tuple[str, str, str]]:
    """In-place save target of the named current project, or None.

    The same location as Save with the "current project" scope; a project
    without a file or a restored recovery autosave has no in-place target.
    """
    entry = _named_project_file(handler)
    if entry is None:
        return None
    controller = handler.main_window_ref.canvas_controller
    location = resolve_project_location(entry)
    name = getattr(controller, "current_project_name", "") or location.canonical_path.stem
    return (
        os.fspath(location.workspace_root),
        name,
        os.fspath(location.workspace_root / location.canonical_path.name),
    )


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def recovery_file(handler: "MainWindowActionHandler") -> str:
    """The recovery copy this window writes itself; empty when it keeps none."""
    data_manager = handler.main_window_ref.canvas_controller.data_manager
    try:
        return data_manager.get_auto_save_filepath()
    except RuntimeError:
        return ""


def is_recovery_document(
    handler: "MainWindowActionHandler",
    path: str | os.PathLike[str] | None,
) -> bool:
    """Return whether *path* is the recovery copy this window writes itself.

    A restored autosave is a recovery source, not a named project. The canvas
    keeps its path so linked artifacts can still be read, therefore save flows
    must distinguish it before reusing ``current_project_file_path``.
    """
    raw_path = str(path or "").strip()
    return bool(raw_path) and is_autosave_project(raw_path, recovery_file(handler))


def _is_descendant_path(path: str, parent: str) -> bool:
    try:
        path_key = _path_key(path)
        parent_key = _path_key(parent)
        return (
            path_key != parent_key
            and os.path.commonpath([path_key, parent_key]) == parent_key
        )
    except Exception:
        logger.exception(
            "Failed to compare the project and workspace paths: path=%s parent=%s",
            path,
            parent,
        )
        return False


def resolve_code_tool_workspace_dir(
    handler: "MainWindowActionHandler",
    project_dir: str,
) -> str:
    current_base = get_current_project_base_dir(handler)
    if current_base and _is_descendant_path(project_dir, current_base):
        logger.info(
            "The subproject will be opened in the editor at the project root level: "
            "project_dir=%s workspace_dir=%s",
            project_dir,
            current_base,
        )
        return current_base
    return os.fspath(code_workspace_for_directory(project_dir))


def _tells_the_new_project_file(save):
    """Whoever keeps something by the project's path learns the new one once, after the save.

    The path also changes when a stage after the publication of the project fails.
    """

    @wraps(save)
    def run(handler, **options):
        window = handler.main_window_ref
        canvas = getattr(window, "canvas_controller", None)
        former = str(getattr(canvas, "current_project_file_path", "") or "")
        try:
            return save(handler, **options)
        finally:
            current = str(getattr(canvas, "current_project_file_path", "") or "")
            changed = getattr(window, "project_path_changed", None)
            if changed is not None and current != former:
                changed.emit(former, current, not former or _files_of_one_project(former, current))

    return run


def _files_of_one_project(left: str, right: str) -> bool:
    """A saved project has its source and the entry of its result."""
    return any(Path(source) == Path(entry).parent / SOURCE_PROJECT_DIR_NAME / Path(entry).name
               for source, entry in ((left, right), (right, left)))


@_tells_the_new_project_file
def save_with_current_profile(
    handler: "MainWindowActionHandler",
    *,
    default_project_dir: str,
    default_project_name: str = "",
    destination: tuple[str, str, str] | None = None,
    strategy_override: SaveStrategy | None = None,
    agent_mode: bool = False,
    suppress_handoff: bool = False,
    explicit_handoff: bool = False,
    auto_start_code_agent_override: bool | None = None,
) -> bool:
    handler._last_code_tool_dispatch_result = None
    handler._last_result_build_receipt = None
    if suppress_handoff and explicit_handoff:
        raise ValueError("Save-only and explicit Code handoff are mutually exclusive")
    project_state = handler.main_window_ref.project_state
    project_written = False

    # Agent saves have a host-selected destination and must never open a modal
    # error, environment installer, or coding tool as a side effect.
    def notify_save_error(parent, title, message):
        if not project_written:
            project_state.save_failed(message)
        if not agent_mode:
            notifications.critical(parent, title, message, help_topic="project_save")

    if agent_mode:
        handler._agent_save_canonical_committed = False
        handler._agent_save_failure_diagnostics = None

    if agent_mode:
        if not has_project_content(handler):
            logger.error("Agent project save has no project content")
            return False
    elif not handler._validate_elements():
        return False

    profile_getter = getattr(handler, "get_save_profile", None)
    profile = (
        normalize_save_profile(profile_getter())
        if callable(profile_getter)
        else get_default_save_profile()
    )
    program_mode_getter = getattr(handler, "_current_program_mode", None)
    if not callable(program_mode_getter):
        logger.error("Project save handler has no ProgramMode provider")
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Не удалось определить активный режим для сохранения проекта.",
            ),
        )
        return False
    try:
        program_mode = program_mode_getter()
    except (RuntimeError, ValueError) as exc:
        logger.error("Project save ProgramMode context unavailable: %s", exc)
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService", "Не удалось определить согласованный режим проекта: {}"
            ).format(exc),
        )
        return False
    if strategy_override is not None:
        key = str(getattr(program_mode, "value", program_mode))
        profile = replace(
            profile,
            project_target_by_mode={
                **profile.project_target_by_mode,
                key: _project_target_for_strategy(strategy_override),
            },
        )
    try:
        from mode_plugins.project_target import capture_target_for_save
        profile = capture_target_for_save(handler, profile, program_mode)
        platform_target_snapshot = deepcopy(getattr(
            getattr(getattr(handler.main_window_ref, "canvas_controller", None), "data_manager", None),
            "current_platform_target", {},
        ))
        project_target = project_target_for_program_mode(profile, program_mode)
        if strategy_override is not None and _project_target_for_strategy(strategy_override) != project_target:
            raise ValueError("platform_target_conflicts_with_requested_strategy")
        get_save_target_descriptor(project_target, program_mode=program_mode)
        _require_ros_code_mode(handler, project_target)
        language_code = _selected_ui_language(handler)
        guide_asset_path = _agent_guide_path_for_save(
            program_mode=program_mode,
            project_target=project_target,
            language_code=language_code,
        )
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        logger.error("Project consumer/guide preflight failed: %s", exc)
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Сохранение заблокировано: выберите совместимую среду проекта "
                "или верните прежний режим. Проверьте руководство и язык: {}",
            ).format(exc),
        )
        return False

    target_location = destination or _resolve_save_location_for_profile(
        handler,
        profile,
        default_project_dir=default_project_dir,
        default_project_name=default_project_name,
    )
    if target_location is None:
        return False

    project_dir, project_name, project_json_path = target_location
    code_tool_workspace_dir = resolve_code_tool_workspace_dir(handler, project_dir)
    try:
        os.makedirs(project_dir, exist_ok=True)
        logger.info("Project folder created/confirmed: %s", project_dir)
    except Exception as e:
        logger.error("Failed to create the project folder: %s", e)
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService", "Не удалось создать папку проекта: {}"
            ).format(e),
        )
        return False

    data_manager = getattr(
        handler.main_window_ref.canvas_controller, "data_manager", None
    )
    if not data_manager:
        logger.error("DataManager not found.")
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService", "Внутренняя ошибка: DataManager не найден."
            ),
        )
        return False

    storage_name = Path(project_json_path).stem
    result_paths = paths_for_result_project(project_dir, storage_name)
    project_state.save_started()
    try:
        loaded_path = str(getattr(
            handler.main_window_ref.canvas_controller, "current_project_file_path", ""
        ) or "")
        if loaded_path and Path(loaded_path).resolve() == result_paths.result_project_path.resolve():
            # The live DataManager still reads artifacts relative to this source.
            # Save copies them into the canonical package before result publication
            # replaces the flat entry. Moving them here breaks Save and autosave,
            # and destroys the previous usable location even when Save fails.
            prepare_source_project(result_paths, language_code=language_code)
        else:
            migrate_existing_project(result_paths, language_code=language_code)
    except Exception as exc:
        logger.error("Failed to prepare the canonical source project: %s", exc)
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Не удалось подготовить папку исходного проекта: {}",
            ).format(exc),
        )
        return False
    source_project_json_path = os.fspath(result_paths.source_project_path)
    source_project_dir = os.fspath(result_paths.source_root)

    canonical_profile = save_profile_to_dict(profile)
    canonical_profile["target_id"] = project_target
    data_manager.set_current_save_profile_payload(canonical_profile)
    try:
        if getattr(data_manager, "current_platform_target", {}) != platform_target_snapshot:
            raise ValueError("platform_target_changed_during_save_preparation")
        # ROS owns this authored sidecar. Carry its validated value across Save
        # As before the Canvas owner replaces the old project location.
        from ros_integration.project_input import read_project_binding, copy_project_binding
        previous_path = getattr(handler.main_window_ref.canvas_controller, "current_project_file_path", "")
        previous_ros_source = None
        if previous_path and Path(previous_path).is_file():
            previous_canonical = resolve_project_location(previous_path).canonical_path
            if previous_canonical != Path(source_project_json_path):
                if read_project_binding(previous_canonical) is not None:
                    previous_ros_source = previous_canonical
        if not data_manager.save_annotations(
            filepath=source_project_json_path,
            project_name=project_name,
        ):
            diagnostics = data_manager.get_current_save_diagnostics()
            if agent_mode:
                handler._agent_save_failure_diagnostics = deepcopy(diagnostics)
            detail = str(diagnostics.get("error") or "").strip()
            if agent_mode:
                logger.error("Agent project save failed: %s", detail or "Could not save project data")
            message = (
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "Не удалось сохранить данные проекта: {}"
                ).format(detail)
                if detail else QCoreApplication.translate(
                    "ProjectSaveFlowService", "Не удалось сохранить данные проекта."
                )
            )
            notify_save_error(
                handler.main_window_ref,
                QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
                message,
            )
            return False
        if previous_ros_source is not None:
            copy_project_binding(previous_ros_source, source_project_json_path)
        from ros_integration.project_draft import consume_program_draft
        consume_program_draft(handler.main_window_ref.canvas_controller, source_project_json_path)
    except Exception as e:
        logger.error("Error while saving the project: %s", e, exc_info=True)
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService", "Не удалось сохранить данные проекта: {}"
            ).format(e),
        )
        return False

    # Canonical publication is already complete, even if a later optional
    # stage fails or the user cancels its preparation.
    controller = handler.main_window_ref.canvas_controller
    controller.current_project_file_path = source_project_json_path
    controller.current_project_name = project_name
    project_written = True
    project_state.save_finished()
    handler.main_window_ref.refresh_project_identity()
    handler.main_window_ref.mark_clean()
    if agent_mode:
        handler._agent_save_canonical_committed = True

    if not _validate_saved_automation_project(
        handler,
        profile,
        source_project_json_path,
        program_mode=program_mode,
        agent_mode=agent_mode,
    ):
        return False

    strategy = strategy_override or get_save_strategy_for_profile(
        profile, program_mode=program_mode
    )
    context = SaveContext(
        project_dir=source_project_dir,
        project_name=storage_name,
        json_path=source_project_json_path,
        elements=handler.main_window_ref.selection_manager.get_all_elements_flat(),
        data_manager=data_manager,
        agent_guide_path=guide_asset_path,
        language_code=language_code,
    )
    try:
        _build_cv_documents_after_save(handler, source_project_json_path)
    except Exception as exc:
        logger.exception("CV project material could not be produced")
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка CV-документации"),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Исходный проект сохранён, но материалы CV не подготовлены: {}",
            ).format(exc),
        )
        return False
    try:
        if explicit_handoff and project_target == SAVE_TARGET_ROS2:
            from ros_integration.code_target import prepare_ros_handoff_source
            prepared = prepare_ros_handoff_source(context, handler)
        else:
            prepared = strategy.prepare_project(context, handler)
    except Exception as exc:
        logger.exception("Output preparation failed")
        handler._result_document_error = str(exc)
        prepared = False
    if not prepared:
        if agent_mode:
            logger.error("Could not prepare project output files: %s", getattr(handler, "_result_document_error", ""))
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Не удалось подготовить выходные файлы проекта: {}",
            ).format(getattr(handler, "_result_document_error", "")),
        )
        return False

    try:
        if project_target != SAVE_TARGET_ROS2:
            from ros_integration.save_strategy import clear_saved_ros_output

            clear_saved_ros_output(source_project_json_path)
        _build_agent_documents_after_save(
            source_project_json_path,
            profile.result_project.agent_documents,
        )
        _rebuild_result_after_save(handler, result_paths, language_code)
    except Exception as exc:
        logger.error(
            "Failed to rebuild the resulting project: %s",
            exc,
            exc_info=True,
        )
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Исходный проект сохранён, но пересборка результата не удалась: {}",
            ).format(exc),
        )
        return False
    python_environment_result = None
    if not agent_mode:
        python_environment_result = _prepare_python_environment_after_save(
            handler,
            project_dir=project_dir,
            workspace_root=code_tool_workspace_dir,
            project_name=project_name,
            project_target=project_target,
            profile=profile.result_project.python_environment,
            language_code=language_code,
        )

    if not _cv_delivery_matches_live_project(handler, source_project_json_path):
        handler.main_window_ref.mark_dirty()
        return False
    if getattr(data_manager, "current_platform_target", {}) != platform_target_snapshot:
        if agent_mode:
            logger.error("The target platform changed while preparing the saved project")
        handler.main_window_ref.mark_dirty()
        notify_save_error(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Целевая платформа изменена"),
            QCoreApplication.translate("ProjectSaveFlowService", "Проект сохранён, но платформа была изменена во время подготовки. Сохраните новую версию перед передачей в Code."),
        )
        return False
    guide_path = os.path.join(project_dir, AGENT_INSTRUCTIONS_OUTPUT_NAME)
    receipt = getattr(handler, "_last_result_build_receipt", None)
    handoff_requested = not agent_mode and not suppress_handoff and (explicit_handoff or profile.open_code_tool_after_save)
    conflicts = bool(receipt and receipt.conflicts)
    code_context_json_path = _resolve_code_context_json_path(
        data_manager,
        source_project_json_path,
    )
    dispatch_result = None
    if handoff_requested and conflicts:
        dispatch_result = code_tool_service.CodeToolDispatchResult(
            status="blocked", code="result_conflicts",
            message=QCoreApplication.translate("ProjectSaveFlowService", "Контекст не передан в Code: разрешите конфликты файлов результата."),
        )
        code_tool_service._publish_dispatch_result(handler, dispatch_result)
    elif handoff_requested:
        from mode_plugins.project_target import target_handoff_objective
        dispatch_result = code_tool_service.send_code_context(
            handler,
            project_dir,
            code_context_json_path,
            guide_path,
            workspace_dir=code_tool_workspace_dir,
            explicit_request=explicit_handoff,
            auto_generate=(profile.auto_start_code_agent if auto_start_code_agent_override is None
                           else auto_start_code_agent_override),
            objective=target_handoff_objective(platform_target_snapshot) or ("Изучи сохранённый проект, описания и типы его объектов. Выбери подходящий целевой стек по задаче пользователя и подготовь рабочую реализацию с проверками."
                       if project_target == "internal" else None),
        )

    controller = handler.main_window_ref.canvas_controller
    receipt = getattr(handler, "_last_result_build_receipt", None)
    descriptor_conflict = receipt and any(
        change.path == result_paths.result_project_path.name
        for change in receipt.conflicts
    )
    controller.current_project_file_path = (
        source_project_json_path if descriptor_conflict else project_json_path
    )
    controller.current_project_name = project_name
    handler.main_window_ref.refresh_project_identity()
    if hasattr(handler, "refresh_save_profile_ui"):
        handler.refresh_save_profile_ui()
    # Canonical publication marked the saved state clean above. Post-save
    # dialogs/workers may process new edits; do not erase their dirty state.
    _update_project_diagnostics_after_save(
        handler,
        data_manager,
        strategy.get_success_message(context),
        dispatch_result=dispatch_result,
        python_environment_result=python_environment_result,
        language_code=language_code,
    )
    if not agent_mode:
        project_saved = getattr(handler.main_window_ref, "project_saved", None)
        if project_saved is not None:
            project_saved.emit(str(source_project_json_path))
    return True


def rebuild_existing_result_project(
    handler: "MainWindowActionHandler",
    profile,
) -> bool:
    """Apply result settings to the saved source without re-exporting live state."""

    normalized = normalize_save_profile(profile)
    controller = handler.main_window_ref.canvas_controller
    entry = Path(str(getattr(controller, "current_project_file_path", "") or ""))
    project_name = str(getattr(controller, "current_project_name", "") or "").strip()
    if not entry.is_file() or not project_name:
        return False
    location = resolve_project_location(entry)
    paths = paths_for_result_project(
        location.workspace_root, location.canonical_path.stem
    )
    try:
        program_mode = handler._current_program_mode()
        from mode_plugins.project_target import capture_target_for_save
        normalized = capture_target_for_save(handler, normalized, program_mode)
        language_code = _selected_ui_language(handler)
        project_target = project_target_for_program_mode(
            normalized,
            program_mode,
        )
        get_save_target_descriptor(project_target, program_mode=program_mode)
        _require_ros_code_mode(handler, project_target)
        guide_asset_path = _agent_guide_path_for_save(
            program_mode=program_mode,
            project_target=project_target,
            language_code=language_code,
        )
        handler._copy_guide(
            os.fspath(paths.source_root),
            guide_asset_path,
            AGENT_INSTRUCTIONS_OUTPUT_NAME,
        )
        canonical_profile = save_profile_to_dict(normalized)
        canonical_profile["target_id"] = project_target
        update_source_save_profile(paths, canonical_profile, platform_target=controller.data_manager.current_platform_target)
        from screen_selector.selector.persistence.cv_code_delivery import update_project_cv_delivery_profile

        update_project_cv_delivery_profile(
            paths.source_project_path,
            controller.data_manager.get_current_cv_delivery_profile(),
        )
        _build_cv_documents_after_save(handler, os.fspath(paths.source_project_path))
        if project_target == SAVE_TARGET_ROS2:
            strategy = get_save_strategy_for_profile(normalized, program_mode=program_mode)
            context = SaveContext(
                project_dir=os.fspath(paths.source_root), project_name=paths.source_project_path.stem,
                json_path=os.fspath(paths.source_project_path), elements=[],
                agent_guide_path=guide_asset_path, language_code=language_code,
            )
            if not strategy.prepare_project(context, handler):
                raise ValueError(getattr(handler, "_result_document_error", "ROS package preparation failed"))
        else:
            from ros_integration.save_strategy import clear_saved_ros_output

            clear_saved_ros_output(paths.source_project_path)
        from .project_script_service import refresh_saved_script_cv_delivery

        refresh_saved_script_cv_delivery(paths.source_project_path)
        _build_agent_documents_after_save(
            os.fspath(paths.source_project_path),
            normalized.result_project.agent_documents,
        )
        _rebuild_result_after_save(handler, paths, language_code)
        python_environment_result = _prepare_python_environment_after_save(
            handler,
            project_dir=os.fspath(paths.result_root),
            workspace_root=resolve_code_tool_workspace_dir(
                handler,
                os.fspath(paths.result_root),
            ),
            project_name=project_name,
            project_target=project_target,
            profile=normalized.result_project.python_environment,
            language_code=language_code,
        )
        if not _cv_delivery_matches_live_project(handler, os.fspath(paths.source_project_path)):
            raise ValueError(handler._result_document_error)
    except Exception as exc:
        logger.exception("Existing result project rebuild failed")
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectSaveFlowService", "Ошибка"),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Не удалось пересобрать результирующий проект: {}",
            ).format(exc),
        )
        return False
    _update_project_diagnostics_after_save(
        handler,
        getattr(controller, "data_manager", None),
        project_text(language_code, "status_result_updated"),
        python_environment_result=python_environment_result,
        language_code=language_code,
    )
    return True


def _validate_saved_automation_project(
    handler: "MainWindowActionHandler",
    profile,
    project_json_path: str,
    *,
    program_mode: str,
    agent_mode: bool = False,
) -> bool:
    project_target = project_target_for_program_mode(
        profile,
        program_mode,
    )
    if project_target not in {
        SAVE_TARGET_SCREPH_AUTOMATE,
        SAVE_TARGET_PYAUTOGUI,
    }:
        return True
    try:
        from automation_runtime.manager_gui.gui_automation.projects import (
            validate_project,
        )

        ok, errors = validate_project(project_json_path, require_gui_targets=True)
    except Exception as exc:
        logger.error(
            "Failed to check the coordinates of the automation project: %s",
            exc,
            exc_info=True,
        )
        if not agent_mode:
            notifications.critical(
                handler.main_window_ref,
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "Ошибка координат автоматизации"
                ),
                QCoreApplication.translate(
                    "ProjectSaveFlowService",
                    "Сохраненный проект нельзя подготовить к запуску:\n{}",
                ).format(exc),
            )
        return False
    if ok:
        return True
    details = "\n".join(str(item) for item in errors if item)
    logger.error(
        "Automation project coordinate validation failed for %s:\n%s",
        project_json_path,
        details or "Unknown coordinate error",
    )
    if not agent_mode:
        details = details or QCoreApplication.translate(
            "ProjectSaveFlowService", "Неизвестная ошибка координат"
        )
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate(
                "ProjectSaveFlowService", "Ошибка координат автоматизации"
            ),
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Проект сохранен, но его координаты нельзя безопасно использовать "
                "для автоматизации.\n\n{}",
            ).format(details),
        )
    return False


def get_project_name_from_user(
    handler: "MainWindowActionHandler", default_name: str = "", *, typed_name: str = ""
) -> Optional[str]:
    controller = handler.main_window_ref.canvas_controller
    current_name = getattr(controller, "current_project_name", "") or default_name
    if is_recovery_document(
        handler, getattr(controller, "current_project_file_path", None)
    ):
        # The recovery document has a service name, not a project name.
        current_name = default_name
    return ask_project_name(
        handler.main_window_ref,
        QCoreApplication.translate("ProjectSaveFlowService", "Название проекта"),
        QCoreApplication.translate(
            "ProjectSaveFlowService", "Введите название проекта:"
        ),
        typed_name or current_name,
    )


def get_project_save_options(
    handler: "MainWindowActionHandler",
    default_name: str = "",
    *,
    typed_name: str = "",
    as_subproject: bool = False,
) -> Optional[tuple[str, bool]]:
    current_name = (
        getattr(handler.main_window_ref.canvas_controller, "current_project_name", "")
        or default_name
    )
    base_dir = get_current_project_base_dir(handler)
    if not base_dir:
        project_name = get_project_name_from_user(
            handler, default_name, typed_name=typed_name
        )
        if not project_name:
            return None
        return project_name, False

    dialog = QDialog(handler.main_window_ref)
    dialog.setWindowTitle(
        QCoreApplication.translate("ProjectSaveFlowService", "Сохранение проекта")
    )
    layout = QVBoxLayout(dialog)

    name_label = QLabel(
        QCoreApplication.translate("ProjectSaveFlowService", "Название проекта")
    )
    name_edit = QLineEdit()
    name_edit.setText(typed_name or current_name)
    refusal_label = QLabel(dialog)
    refusal_label.setObjectName("projectNameRefusal")
    refusal_label.setWordWrap(True)
    refusal_label.hide()
    layout.addWidget(name_label)
    layout.addWidget(name_edit)
    layout.addWidget(refusal_label)

    parent_label = QLabel(
        QCoreApplication.translate("ProjectSaveFlowService", "Текущий проект: ")
        + os.path.basename(base_dir)
    )
    layout.addWidget(parent_label)

    sub_checkbox = QCheckBox(
        QCoreApplication.translate(
            "ProjectSaveFlowService", "Сохранить как подпроект текущего проекта"
        )
    )
    sub_checkbox.setChecked(as_subproject)
    layout.addWidget(sub_checkbox)

    def accept_name() -> None:
        refusal = project_name_refusal(name_edit.text().strip())
        refusal_label.setText(refusal)
        refusal_label.setVisible(bool(refusal))
        if refusal:
            name_edit.setFocus()
        else:
            dialog.accept()

    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(accept_name)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    if dialog.exec() != QDialog.Accepted:
        return None
    return name_edit.text().strip(), sub_checkbox.isChecked()


def _offered_project_name(
    handler: "MainWindowActionHandler", base_dir: str, preferred: str
) -> str:
    """The open project's own name, or a free one for a project never saved."""
    controller = handler.main_window_ref.canvas_controller
    current_path = getattr(controller, "current_project_file_path", None)
    if is_recovery_document(handler, current_path):
        name = free_project_name(base_dir)
        logger.info(
            "Recovery autosave is not reused as a named save destination: %s; "
            "default_name=%s",
            current_path,
            name,
        )
        return name
    return getattr(controller, "current_project_name", "") or free_project_name(
        base_dir, preferred
    )


def _choose_save_location(
    handler: "MainWindowActionHandler",
    scope: str,
    *,
    base_dir: str,
    offered_name: str,
) -> Optional[tuple[str, str, str]]:
    """Ask for a name until it is free or replacing its project is confirmed."""
    own = current_project_destination(handler)
    typed_name, as_subproject = "", scope == SAVE_SCOPE_SUBPROJECT
    while True:
        if scope == SAVE_SCOPE_ASK:
            options = get_project_save_options(
                handler, offered_name, typed_name=typed_name, as_subproject=as_subproject
            )
            if options is None:
                return None
            typed_name, as_subproject = options
        else:
            typed_name = get_project_name_from_user(
                handler, offered_name, typed_name=typed_name
            )
            if not typed_name:
                return None
        parent = get_current_project_base_dir(handler) if as_subproject else None
        project_dir = os.path.join(parent or base_dir, typed_name)
        target = os.path.join(project_dir, f"{typed_name}.json")
        if (
            (own is not None and _path_key(own[2]) == _path_key(target))
            or not project_file_is_occupied(target)
        ):
            return project_dir, typed_name, target
        replace_project = _ask_to_replace_project(handler, typed_name, project_dir)
        if replace_project is None:
            return None
        if replace_project:
            logger.warning("Replacing another project was confirmed: %s", target)
            return project_dir, typed_name, target


def _ask_to_replace_project(
    handler: "MainWindowActionHandler", name: str, project_dir: str
) -> Optional[bool]:
    """True to replace the saved project, False to choose another name, else None."""
    box = QMessageBox(handler.main_window_ref)
    box.setObjectName("projectNameOccupied")
    box.setOption(QMessageBox.Option.DontUseNativeDialog, True)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(
        QCoreApplication.translate("ProjectSaveFlowService", "Имя проекта занято")
    )
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(
        QCoreApplication.translate(
            "ProjectSaveFlowService", "Имя «{name}» уже занято другим проектом."
        ).format(name=name)
    )
    box.setInformativeText(
        QCoreApplication.translate(
            "ProjectSaveFlowService",
            "{path}\n\nЕсли заменить его, прежние изображение и разметка будут потеряны.",
        ).format(path=project_dir)
    )
    replace_button = box.addButton(
        QCoreApplication.translate("ProjectSaveFlowService", "Заменить"),
        QMessageBox.ButtonRole.DestructiveRole,
    )
    rename_button = box.addButton(
        QCoreApplication.translate("ProjectSaveFlowService", "Выбрать другое имя"),
        QMessageBox.ButtonRole.AcceptRole,
    )
    cancel_button = box.addButton(
        QCoreApplication.translate("ProjectSaveFlowService", "Отмена"),
        QMessageBox.ButtonRole.RejectRole,
    )
    box.setDefaultButton(rename_button)
    box.setEscapeButton(cancel_button)
    try:
        box.exec()
        clicked = box.clickedButton()
        if clicked == replace_button:
            return True
        return False if clicked == rename_button else None
    finally:
        box.deleteLater()


def save_with_strategy(
    handler: "MainWindowActionHandler",
    strategy: SaveStrategy,
    *,
    default_project_name: str = "",
    default_project_dir: str,
) -> bool:
    default_project_dir = FileSettingsApplicator(
        getattr(handler.main_window_ref, "settings_manager", None)
    ).initial_save_directory(default_project_dir)
    destination = _choose_save_location(
        handler,
        SAVE_SCOPE_ASK,
        base_dir=default_project_dir,
        offered_name=_offered_project_name(
            handler, default_project_dir, default_project_name
        ),
    )
    if destination is None:
        return False
    return save_with_current_profile(
        handler,
        default_project_dir=default_project_dir,
        default_project_name=default_project_name,
        strategy_override=strategy,
        destination=destination,
    )


def _update_project_diagnostics_after_save(
    handler: "MainWindowActionHandler",
    data_manager,
    success_message: str,
    *,
    dispatch_result=None,
    python_environment_result=None,
    language_code: str,
) -> None:
    language = validate_project_language(language_code)
    save_diagnostics = (
        data_manager.get_current_save_diagnostics()
        if data_manager and hasattr(data_manager, "get_current_save_diagnostics")
        else {}
    )
    diagnostics_summary = project_diagnostics_service.build_save_diagnostics_summary(
        save_diagnostics
    )
    project_diagnostics_service.update_info_panel_diagnostics(
        handler.main_window_ref,
        project_diagnostics_service.build_save_diagnostics_text(save_diagnostics),
        summary=diagnostics_summary,
    )
    status_message = project_diagnostics_service.build_status_message(
        success_message,
        diagnostics_summary,
    )
    # Persistence strategies report only saved project files. Show the actual
    # handoff outcome separately, including unavailable/disabled targets and
    # cancellation; a preference or request artifact is not launch evidence.
    if dispatch_result is not None:
        dispatch_status = str(getattr(dispatch_result, "status", "") or "")
        dispatch_message = str(getattr(dispatch_result, "message", "") or "").strip()
        dispatch_code = str(getattr(dispatch_result, "code", "") or "").strip()
        if (
            dispatch_status in {
                "failed", "starting", "queued", "preparing", "prepared",
                "cancelled", "attention", "blocked", "skipped",
            }
            and dispatch_code not in {"autostart_disabled", "mode_disabled"}
            and dispatch_message
        ):
            suffix = (
                " "
                + project_text(language, "status_code_tool").format(
                    message=dispatch_message
                )
                + (
                    f" [{dispatch_code}]"
                    if dispatch_code and dispatch_status == "failed"
                    else ""
                )
            )
            status_message = f"{status_message}{suffix}"
    if python_environment_result is not None:
        environment_status = str(getattr(python_environment_result, "status", "") or "")
        environment_message = str(
            getattr(python_environment_result, "message", "") or ""
        ).strip()
        if environment_status == "ready":
            environment_manager = str(
                getattr(python_environment_result, "manager", "") or ""
            ).strip()
            status_message = (
                status_message
                + " "
                + project_text(
                    language,
                    "status_python_ready",
                ).format(
                    manager=(f" ({environment_manager})" if environment_manager else "")
                )
            )
        elif environment_status in {"failed", "preserved", "prepared", "cancelled", "external"}:
            status_message = (
                status_message
                + " "
                + project_text(
                    language,
                    "status_python_state",
                ).format(message=environment_message or environment_status)
            )
    receipt = getattr(handler, "_last_result_build_receipt", None)
    if receipt and receipt.conflicts:
        names = ", ".join(change.path for change in receipt.conflicts)
        status_message += " " + QCoreApplication.translate(
            "ProjectSaveFlowService", "Сохранены ручные изменения файлов: {}"
        ).format(names)
    error = getattr(handler, "_result_document_error", "")
    if error:
        status_message += " " + QCoreApplication.translate(
            "ProjectSaveFlowService", "Не удалось обновить документы результата: {}"
        ).format(error)
    handler.main_window_ref.update_status_bar(status_message)


def _rebuild_result_after_save(handler, paths, language_code):
    from .project_job_runner import run_project_job

    receipt = run_project_job(
        lambda: rebuild_result_project(
            paths,
            source_files=declared_result_source_files(paths),
            language_code=language_code,
        ),
        label=QCoreApplication.translate(
            "ProjectSaveFlowService", "Подготовка документов проекта…"
        ),
    )
    handler._last_result_paths = paths
    handler._last_result_build_receipt = receipt
    handler._result_document_error = ""
    cv_conflicts = [
        item.path for item in receipt.conflicts
        if item.path.startswith("cv_methods/") or item.path in {"cv_delivery.json", "CV_METHODS.md"}
    ]
    from ros_integration.save_strategy import declared_saved_ros_files

    ros_refs = {item.target_ref for item in declared_saved_ros_files(paths.source_project_path)}
    cv_conflicts.extend(item.path for item in receipt.conflicts if item.path in ros_refs)
    if cv_conflicts:
        handler._result_document_error = QCoreApplication.translate(
            "ProjectSaveFlowService",
            "Ручные изменения выходных файлов сохранены. Перед передачей проекта разрешите конфликты: {}",
        ).format(", ".join(cv_conflicts))
        raise ValueError(handler._result_document_error)
    return receipt


def _prepare_python_environment_after_save(
    handler: "MainWindowActionHandler",
    *,
    project_dir: str,
    workspace_root: str,
    project_name: str,
    project_target: str,
    profile,
    language_code: str,
):
    """Prepare the optional project environment after producer files exist."""

    from screen_selector.selector.persistence.project_python_environment_adapter import (
        ProjectPythonEnvironmentPreparation,
        prepare_project_python_environment,
    )

    if project_target == SAVE_TARGET_ROS2:
        try:
            result = prepare_project_python_environment(
                project_dir=project_dir, workspace_root=workspace_root,
                project_name=project_name, project_target=project_target,
                profile=profile, language_code=language_code,
            )
        except Exception as exc:
            logger.exception("Could not deactivate the previous project environment for ROS")
            return ProjectPythonEnvironmentPreparation(status="failed", message=str(exc))
        return replace(result, message=QCoreApplication.translate(
            "ProjectSaveFlowService", "ROS 2 использует внешнюю среду; экспорт не устанавливает ROS."
        ))
    enabled = bool(getattr(profile, "enabled", False))
    if enabled:
        handler.main_window_ref.update_status_bar(
            QCoreApplication.translate(
                "ProjectSaveFlowService", "Подготовка Python-среды проекта…"
            )
        )
    from ide_interaction.codegen.runtime_launch import (
        snapshot_runtime_dependency_settings,
    )

    settings_manager = snapshot_runtime_dependency_settings(
        getattr(handler.main_window_ref, "settings_manager", None)
    )

    from .project_job_runner import run_project_job

    def prepare(**overrides):
        return run_project_job(
            lambda: prepare_project_python_environment(
                project_dir=project_dir,
                workspace_root=workspace_root,
                project_name=project_name,
                project_target=project_target,
                profile=profile,
                settings_manager=settings_manager,
                language_code=language_code,
                **overrides,
            ),
            label=QCoreApplication.translate(
                "ProjectSaveFlowService", "Подготовка Python-среды проекта…"
            ),
        )

    try:
        result = prepare()
        if result.status == "action_required":
            result = _resolve_python_environment_action(
                handler,
                result=result,
                prepare=prepare,
                preparation_type=ProjectPythonEnvironmentPreparation,
                project_dir=project_dir,
                workspace_root=workspace_root,
            )
    except Exception as exc:
        logger.exception(
            "Project Python environment adapter failed after canonical save"
        )
        result = ProjectPythonEnvironmentPreparation(
            status="failed",
            message=project_text(language_code, "env_setup_failed").format(error=exc),
            project_root=Path(project_dir),
            workspace_root=Path(workspace_root),
        )
    paths = getattr(handler, "_last_result_paths", None)
    if (
        paths is not None
        and paths.result_root == Path(project_dir).resolve()
        and paths.source_project_path.is_file()
    ):
        try:
            _rebuild_result_after_save(handler, paths, language_code)
        except Exception as exc:
            logger.exception(
                "Could not refresh result documents after environment preparation"
            )
            handler._result_document_error = str(exc)
    if result.status == "failed":
        # Canonical files are already committed. Keep the failure explicit in
        # the project contract and UI instead of claiming that saving failed.
        logger.error("%s", result.message)
    elif result.status != "disabled":
        logger.info("%s", result.message)
    return result


def _resolve_python_environment_action(
    handler: "MainWindowActionHandler",
    *,
    result,
    prepare,
    preparation_type,
    project_dir: str,
    workspace_root: str,
):
    """Resolve adapter action requests at the GUI boundary."""

    parent = handler.main_window_ref
    for _attempt in range(4):
        if result.status != "action_required":
            return result
        components = tuple(getattr(result, "missing_components", ()) or ())
        component_lines = []
        for component in components:
            title = str(component.get("title") or component.get("id") or QCoreApplication.translate(
                "SelectorMessages",
                "Компонент",
            ))
            version = str(component.get("requested_version") or "").strip()
            component_lines.append(f"• {title}{f' {version}' if version else ''}")
        details = "\n".join(component_lines) or result.message

        dialog = QMessageBox(parent)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle(
            QCoreApplication.translate(
                "ProjectSaveFlowService", "Требуются компоненты Python-среды"
            )
        )
        dialog.setText(
            QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Для подготовки проекта отсутствуют компоненты:",
            )
        )
        dialog.setInformativeText(
            details
            + "\n\n"
            + QCoreApplication.translate(
                "ProjectSaveFlowService",
                "Общий runtime-профиль не изменяет уже существующие профили: "
                "для другого набора версий будет создан отдельный каталог.",
            )
        )

        installable = bool(components) and all(
            bool(component.get("installable", False)) for component in components
        )
        network_allowed = any(
            bool(component.get("network_allowed", False)) for component in components
        )
        install_button = None
        if installable:
            install_button = dialog.addButton(
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "Скачать и установить"
                )
                if network_allowed
                else QCoreApplication.translate(
                    "ProjectSaveFlowService", "Установить из локального кэша"
                ),
                QMessageBox.ButtonRole.AcceptRole,
            )
        python_missing = any(
            str(component.get("kind") or "") == "python" for component in components
        )
        uv_missing = any(
            str(component.get("kind") or "") == "tool"
            and str(component.get("id") or "") == "uv"
            for component in components
        )
        runtime_missing = any(
            str(component.get("kind") or "") in {"python_package", "runtime_profile"}
            for component in components
        )
        uv_button = None
        if uv_missing:
            uv_button = dialog.addButton(
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "Использовать существующий uv…"
                ),
                QMessageBox.ButtonRole.ActionRole,
            )
        existing_button = None
        if python_missing or runtime_missing:
            existing_button = dialog.addButton(
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "Использовать существующий runtime…"
                )
                if runtime_missing and not python_missing
                else QCoreApplication.translate(
                    "ProjectSaveFlowService", "Использовать существующий Python…"
                ),
                QMessageBox.ButtonRole.ActionRole,
            )
        cancel_button = dialog.addButton(
            QCoreApplication.translate("ProjectSaveFlowService", "Отмена"),
            QMessageBox.ButtonRole.RejectRole,
        )
        dialog.exec()
        clicked = dialog.clickedButton()

        if install_button is not None and clicked is install_button:
            parent.update_status_bar(
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "Установка общей Python-среды…"
                )
            )
            QCoreApplication.processEvents()
            result = prepare(install_missing=True)
            continue
        if uv_button is not None and clicked is uv_button:
            selected, _selected_filter = QFileDialog.getOpenFileName(
                parent,
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "Выберите исполняемый файл uv"
                ),
                "",
                QCoreApplication.translate(
                    "ProjectSaveFlowService", "uv executable (uv.exe uv);;All files (*)"
                ),
            )
            if not selected:
                continue
            result = prepare(uv_executable=selected)
            continue
        if existing_button is not None and clicked is existing_button:
            selected, _selected_filter = QFileDialog.getOpenFileName(
                parent,
                QCoreApplication.translate(
                    "ProjectSaveFlowService",
                    "Выберите существующий интерпретатор Python",
                ),
                "",
                QCoreApplication.translate(
                    "ProjectSaveFlowService",
                    "Python executable (python.exe python);;All files (*)",
                ),
            )
            if not selected:
                continue
            result = prepare(
                bootstrap_python=selected,
                existing_runtime_python=selected if runtime_missing else None,
            )
            continue
        if clicked is cancel_button or clicked is None:
            return preparation_type(
                status="cancelled",
                message=QCoreApplication.translate(
                    "ProjectSaveFlowService",
                    "Подготовка Python-среды отменена; файлы проекта уже сохранены.",
                ),
                project_root=Path(project_dir),
                workspace_root=Path(workspace_root),
            )

    return preparation_type(
        status="failed",
        message=QCoreApplication.translate(
            "ProjectSaveFlowService",
            "Не удалось выбрать совместимые компоненты Python-среды после "
            "нескольких попыток.",
        ),
        project_root=Path(project_dir),
        workspace_root=Path(workspace_root),
    )


def _project_target_for_strategy(strategy: SaveStrategy) -> str:
    from ros_integration.save_strategy import Ros2SaveStrategy

    if isinstance(strategy, Ros2SaveStrategy):
        return SAVE_TARGET_ROS2
    if isinstance(strategy, InputEmulationSaveStrategy):
        return SAVE_TARGET_SCREPH_AUTOMATE
    if isinstance(strategy, PyAutoGuiSaveStrategy):
        return SAVE_TARGET_PYAUTOGUI
    return "internal"


def _require_ros_code_mode(handler, project_target: str) -> None:
    if project_target != SAVE_TARGET_ROS2:
        return
    manager = handler.main_window_ref.canvas_controller.data_manager
    # Choosing the ROS output requests source delivery in this project. This
    # owner operation advances its revision; no global CV preference is edited.
    manager.cv_delivery_state.set_mode("code")


def _resolve_code_context_json_path(data_manager, project_json_path: str) -> str:
    return project_json_path


def _selected_ui_language(handler: "MainWindowActionHandler") -> str:
    main_window = handler.main_window_ref
    translation_manager = getattr(main_window, "translation_manager", None)
    get_current_language = getattr(
        translation_manager,
        "get_current_language",
        None,
    )
    if callable(get_current_language):
        language = str(get_current_language() or "").strip()
        if language:
            return validate_project_language(language)

    settings_manager = getattr(main_window, "settings_manager", None)
    get_setting = getattr(settings_manager, "get_setting", None)
    if callable(get_setting):
        language = str(get_setting("language", None) or "").strip()
        if language:
            return validate_project_language(language)
    raise RuntimeError("Current UI language is unavailable")


def _agent_guide_path_for_save(
    *,
    program_mode: object,
    project_target: str,
    language_code: str,
) -> str:
    language = validate_project_language(language_code)
    path = resolve_agent_instructions_path(
        program_mode,
        language,
        project_target=project_target,
    )
    if not path.is_file():
        raise FileNotFoundError(path)
    return os.fspath(path)


def _cv_delivery_matches_live_project(handler, project_json_path: str) -> bool:
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile
    import json

    payload = json.loads(Path(project_json_path).read_bytes())
    saved = project_cv_delivery_profile(payload)
    owner = handler.main_window_ref.canvas_controller.data_manager
    current = owner.cv_delivery_state.profile
    if saved != current or payload.get("project_info", {}).get("project_id") != owner.current_project_id:
        handler._result_document_error = "Project or CV delivery mode changed; save the active project again."
        return False
    return True


def _build_cv_documents_after_save(handler, project_json_path: str) -> None:
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery
    from .project_job_runner import run_project_job

    if not _cv_delivery_matches_live_project(handler, project_json_path):
        raise ValueError(handler._result_document_error)
    run_project_job(
        lambda: build_cv_project_delivery(project_json_path),
        label=QCoreApplication.translate("ProjectSaveFlowService", "Подготовка схем обработки проекта…"),
    )
    if not _cv_delivery_matches_live_project(handler, project_json_path):
        raise ValueError(handler._result_document_error)


def _build_agent_documents_after_save(
    project_json_path: str,
    profile,
) -> None:
    """Run the experimental adapter after every successful canonical save."""

    from screen_selector.selector.persistence.agent_document_adapter import (
        build_agent_document_projection,
    )

    from .project_job_runner import run_project_job

    result = run_project_job(
        lambda: build_agent_document_projection(project_json_path, profile),
        label=QCoreApplication.translate(
            "ProjectSaveFlowService", "Подготовка документов проекта…"
        ),
    )
    if result.enabled:
        logger.info(
            "Experimental agent document projection published: "
            "context=%s context_bytes=%s sources=%s source_bytes=%s",
            result.context_path,
            result.context_size_bytes,
            result.source_document_count,
            result.source_document_bytes,
        )


def _resolve_save_location_for_profile(
    handler: "MainWindowActionHandler",
    profile,
    *,
    default_project_dir: str,
    default_project_name: str,
) -> Optional[tuple[str, str, str]]:
    default_project_dir = FileSettingsApplicator(
        getattr(handler.main_window_ref, "settings_manager", None)
    ).initial_save_directory(default_project_dir)
    scope = normalize_save_profile(profile).save_scope
    if scope == SAVE_SCOPE_CURRENT:
        own = current_project_destination(handler)
        if own is not None:
            return own
    return _choose_save_location(
        handler,
        scope,
        base_dir=default_project_dir,
        offered_name=_offered_project_name(
            handler, default_project_dir, default_project_name
        ),
    )
