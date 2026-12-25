from __future__ import annotations

import hashlib
import json
import logging
import os
import traceback
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Any, Optional

from PySide6.QtCore import QCoreApplication, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QStatusBar, QToolButton

from ide_interaction.code_mode_settings import load_code_mode

from .save_profile_service import (
    get_code_tool_display_name,
    normalize_save_profile,
)

logger = logging.getLogger(__name__)
# The bridge can legally spend several minutes in command discovery, a
# configured readiness delay and per-attachment retries without updating the
# marker. Keep this diagnostic above that bounded workflow to avoid false
# alarms; it is attention, not failure evidence.
CODEX_MARKER_ACTIVE_STALE_SECONDS = 600.0
CODE_TOOL_ENVIRONMENT_FIX_CODES = frozenset(
    {
        "adapter_launch_failed",
        "adapter_unavailable",
        "adapter_version_unsupported",
        "backend_disabled",
        "backend_unavailable",
        "failed_codex_commands_unavailable",
        "failed_missing_codex_file_command",
        "failed_missing_codex_sidebar_command",
        "unsupported_target",
    }
)
CODE_TOOL_NEW_TASK_REQUIRED_CODES = frozenset(
    {
        "failed_attach_file_command",
        "failed_attach_files_command",
        "failed_insert_composer_command",
        "failed_request_too_large",
        "failed_pending_queue_full",
        "failed_attachment_changed",
        "failed_attachment_outside_workspace",
        "failed_invalid_attachment_manifest",
        "failed_invalid_agent_handoff_v2",
        "failed_invalid_request_id",
        "failed_workspace_mismatch",
    }
)
RECORDED_AUTOMATION_CONTEXT_ROLE = "recorded_automation_context"


@dataclass(frozen=True)
class CodeToolDispatchResult:
    """Typed local result; it never claims model/turn/result visibility."""

    status: str
    code: str = ""
    message: str = ""
    details: str = ""
    request_path: Optional[Path] = None
    attempts: int = 0
    tool_name: str = ""

    @property
    def accepted(self) -> bool:
        # ``starting`` is only a deferred handshake.  No request artifact has
        # been committed yet, so callers must not count it as an accepted task.
        return self.status == "queued"


class _WindowsUiAutomationModeDisabledError(RuntimeError):
    code = "windows_ui_automation_mode_disabled"


def _has_recorded_automation_context(delivery_resources: tuple) -> bool:
    return any(
        str(getattr(resource, "semantic_role", "") or "").strip()
        == RECORDED_AUTOMATION_CONTEXT_ROLE
        for resource in delivery_resources
    )


def _recorded_automation_context_mode_guard(handler: Any, delivery_resources: tuple):
    if not _has_recorded_automation_context(delivery_resources):
        return None

    def allowed() -> bool:
        from .mode_feature_profiles import selector_capability_allowed_for_owner
        from .selector_mode import SelectorCapability

        return selector_capability_allowed_for_owner(
            getattr(handler, "main_window_ref", None),
            SelectorCapability.WINDOWS_UI_AUTOMATION,
            context="CodeToolService.recorded_automation_context",
        )

    return allowed


def _windows_ui_automation_mode_blocked_result() -> CodeToolDispatchResult:
    return CodeToolDispatchResult(
        status="blocked",
        code="windows_ui_automation_mode_disabled",
        message=QCoreApplication.translate(
            "CodeToolService",
            "Код по записи с контекстом Windows UI доступен только в общем режиме "
            "и режиме автоматизации GUI."
        ),
    )


def create_backend(mode: str, *, settings_manager=None):
    from ide_interaction.code_interaction import create_backend as _create_backend

    return _create_backend(mode, settings_manager=settings_manager)


def _get_cached_profile_backend(handler, mode: str):
    cached_backend = getattr(handler, "_save_profile_code_tool_backend", None)
    cached_mode = str(
        getattr(handler, "_save_profile_code_tool_backend_mode", "") or ""
    ).strip().lower()
    normalized_mode = str(mode or "").strip().lower()
    if (
        cached_backend is not None
        and cached_mode
        and cached_mode == normalized_mode
        and str(getattr(cached_backend, "mode", "") or "").strip().lower()
        == normalized_mode
    ):
        return cached_backend
    return None


def _set_cached_profile_backend(handler, mode: str, backend) -> None:
    setattr(handler, "_save_profile_code_tool_backend", backend)
    setattr(
        handler,
        "_save_profile_code_tool_backend_mode",
        str(mode or "").strip().lower(),
    )


def _clear_cached_profile_backend(handler) -> None:
    setattr(handler, "_save_profile_code_tool_backend", None)
    setattr(handler, "_save_profile_code_tool_backend_mode", "")


def _get_handler_save_profile(handler):
    getter = getattr(handler, "get_save_profile", None)
    if callable(getter):
        try:
            return getter()
        except Exception:
            logger.exception("Failed to get the save profile from the handler")
    return None


def _is_code_tool_open_after_save_enabled(handler) -> bool:
    profile = _get_handler_save_profile(handler)
    if profile is not None:
        return bool(normalize_save_profile(profile).open_code_tool_after_save)
    return bool(getattr(handler, "code_tool_autostart_enabled", False))


def _get_configured_code_tool_mode(handler) -> str:
    profile = _get_handler_save_profile(handler)
    if profile is not None:
        return str(normalize_save_profile(profile).code_tool_mode or "").strip().lower()
    settings_manager = getattr(
        getattr(handler, "main_window_ref", None),
        "settings_manager",
        None,
    )
    return load_code_mode(settings_manager, context="CodeToolService")


def _resolve_backend(handler):
    profile = _get_handler_save_profile(handler)
    mode = _get_configured_code_tool_mode(handler)
    if not mode or mode == "none":
        if profile is not None:
            _clear_cached_profile_backend(handler)
        return None
    if profile is not None:
        cached_backend = _get_cached_profile_backend(handler, mode)
        if cached_backend is not None:
            return cached_backend
    settings_manager = getattr(handler.main_window_ref, "settings_manager", None)
    try:
        backend = create_backend(mode, settings_manager=settings_manager)
    except Exception:
        logger.exception("Failed to create the code tool backend: %s", mode)
        backend = None
    if profile is not None:
        if backend is not None:
            _set_cached_profile_backend(handler, mode, backend)
        else:
            _clear_cached_profile_backend(handler)
    if backend is not None:
        return backend
    # Preserve the manager fallback for callers that do not have a save
    # profile (older action handlers still rely on the manager-owned backend).
    if profile is None:
        manager = getattr(handler, "_code_interaction_manager", None)
        getter = getattr(manager, "get_backend", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                logger.exception("Failed to get the backend from CodeInteractionManager")
    return None


def _bind_selector_navigation_session(
    handler: Any,
    backend: object,
    workspace: Path,
    canonical_project_path: Path | None = None,
) -> object | None:
    """Publish navigation only for the Code session opened by this handler."""

    session_id = str(getattr(backend, "navigation_session_id", "") or "").strip()
    main_window = getattr(handler, "main_window_ref", None)
    if not session_id or main_window is None:
        return None
    if canonical_project_path is None:
        canvas = getattr(main_window, "canvas_controller", None)
        raw_path = str(
            getattr(canvas, "current_project_file_path", "") or ""
        ).strip()
        canonical_project_path = Path(raw_path) if raw_path else None
    if canonical_project_path is None or not canonical_project_path.is_file():
        logger.info(
            "Code↔Selector navigation is not bound: the canonical project has not been saved yet"
        )
        return None
    existing = getattr(main_window, "_code_navigation_session_binding", None)
    if (
        existing is not None
        and not bool(getattr(existing, "_closed", True))
        and str(getattr(existing, "session_id", "")) == session_id
        and os.path.normcase(os.path.abspath(os.fspath(getattr(existing, "workspace", ""))))
        == os.path.normcase(os.path.abspath(os.fspath(workspace)))
        and os.path.normcase(
            os.path.abspath(os.fspath(getattr(existing, "canonical_project_path", "")))
        )
        == os.path.normcase(os.path.abspath(os.fspath(canonical_project_path)))
    ):
        return existing
    try:
        from ide_interaction.codegen.navigation.session_transport import (
            NavigationBindingError,
            bind_selector_session,
        )

        return bind_selector_session(
            main_window,
            session_id,
            workspace,
            canonical_project_path,
        )
    except (NavigationBindingError, OSError, TypeError, ValueError) as exc:
        logger.info("Code↔Selector navigation is unavailable for the current session: %s", exc)
        return None


def _publish_dispatch_result(handler: Any, result: CodeToolDispatchResult) -> None:
    """Expose a bounded, truthful status without opening a second modal dialog."""

    if not result.tool_name:
        configured_name = str(
            getattr(handler, "_active_code_tool_display_name", "") or ""
        ).strip()
        result = replace(
            result,
            tool_name=configured_name or QCoreApplication.translate('CodeToolService', "Инструмент кода"),
        )
    setattr(handler, "_last_code_tool_dispatch_result", result)
    _update_persistent_dispatch_indicator(handler, result)
    main_window = getattr(handler, "main_window_ref", None)
    status_bar_getter = getattr(main_window, "statusBar", None)
    if not callable(status_bar_getter):
        return
    try:
        status_bar = status_bar_getter()
        if status_bar is None:
            return
        message = result.message or result.status
        if result.code and result.status == "failed":
            message = f"{message} [{result.code}]"
        status_bar.showMessage(message, 12_000 if result.status == "failed" else 8_000)
    except Exception:
        logger.exception("Failed to show the code tool preparation status")


def _persistent_indicator(handler: Any) -> Optional[QToolButton]:
    existing = getattr(handler, "_code_tool_handoff_status_button", None)
    if isinstance(existing, QToolButton):
        return existing
    main_window = getattr(handler, "main_window_ref", None)
    status_bar_getter = getattr(main_window, "statusBar", None)
    if not callable(status_bar_getter):
        return None
    try:
        status_bar = status_bar_getter()
    except Exception:
        logger.exception("Failed to get the status bar for the handoff indicator")
        return None
    if not isinstance(status_bar, QStatusBar):
        return None
    button = QToolButton(status_bar)
    button.setObjectName("codeToolHandoffStatusButton")
    button.setAutoRaise(True)
    button.setVisible(False)
    button.clicked.connect(
        lambda _checked=False, owner=handler: _show_dispatch_result_actions(owner)
    )
    status_bar.addPermanentWidget(button)
    setattr(handler, "_code_tool_handoff_status_button", button)
    return button


def _indicator_text(result: CodeToolDispatchResult) -> str:
    tool_name = result.tool_name or QCoreApplication.translate('CodeToolService', "Инструмент кода")
    if result.status == "starting":
        return QCoreApplication.translate('CodeToolService', "{tool}: запуск…").format(tool=tool_name)
    if result.status == "queued":
        return QCoreApplication.translate('CodeToolService', "{tool}: задача в очереди").format(tool=tool_name)
    if result.status == "preparing":
        return QCoreApplication.translate('CodeToolService', "{tool}: подготовка…").format(tool=tool_name)
    if result.status == "prepared":
        return QCoreApplication.translate('CodeToolService', "{tool}: файлы приложены, prompt скопирован").format(
            tool=tool_name
        )
    if result.status == "failed":
        return QCoreApplication.translate('CodeToolService', "{tool}: требуется действие").format(tool=tool_name)
    if result.status == "cancelled":
        return QCoreApplication.translate('CodeToolService', "{tool}: задача отменена").format(tool=tool_name)
    if result.status == "attention":
        return QCoreApplication.translate('CodeToolService', "{tool}: проверьте IDE").format(tool=tool_name)
    return ""


def _update_persistent_dispatch_indicator(
    handler: Any,
    result: CodeToolDispatchResult,
) -> None:
    button = _persistent_indicator(handler)
    if button is None:
        return
    text = _indicator_text(result)
    if not text:
        button.setVisible(False)
        return
    button.setText(text)
    tooltip = result.message or result.status
    if result.code:
        tooltip += f"\ncode={result.code}"
    if result.request_path is not None:
        tooltip += f"\nrequest={result.request_path}"
    if result.details:
        tooltip += f"\n{result.details}"
    button.setToolTip(tooltip)
    button.setVisible(True)


def _show_dispatch_result_actions(handler: Any) -> None:
    result = getattr(handler, "_last_code_tool_dispatch_result", None)
    if not isinstance(result, CodeToolDispatchResult):
        return
    main_window = getattr(handler, "main_window_ref", None)
    box = QMessageBox(main_window)
    box.setWindowTitle(QCoreApplication.translate('CodeToolService', "Передача задачи в инструмент кода"))
    box.setIcon(
        QMessageBox.Icon.Warning
        if result.status in {"failed", "cancelled"}
        else QMessageBox.Icon.Information
    )
    box.setText(result.message or result.status)
    details = "\n".join(
        item
        for item in (
            f"status={result.status}",
            f"code={result.code}" if result.code else "",
            f"request={result.request_path}" if result.request_path else "",
            result.details,
        )
        if item
    )
    if details:
        box.setDetailedText(details)

    if result.code in {
        "adapter_launch_failed",
        "adapter_unavailable",
        "adapter_version_unsupported",
    }:
        box.setInformativeText(
            QCoreApplication.translate('CodeToolService',
                "Проверьте «Настройки и инструменты → Код и IDE → Codex VS Code», "
                "затем перезапустите или перезагрузите окно VS Code."
            )
        )
    elif result.code in {
        "failed_codex_commands_unavailable",
        "failed_missing_codex_file_command",
        "failed_missing_codex_sidebar_command",
    }:
        box.setInformativeText(
            QCoreApplication.translate('CodeToolService',
                "Установите или включите OpenAI Codex extension в VS Code, "
                "затем повторите подготовку либо сохраните проект заново."
            )
        )
    elif result.code == "unsupported_target":
        box.setInformativeText(
            QCoreApplication.translate('CodeToolService', "Смените инструмент в настройках сохранения проекта.")
        )
    retry_button = None
    if (
        result.status in {"failed", "cancelled"}
        and result.code not in CODE_TOOL_ENVIRONMENT_FIX_CODES
    ):
        retry_button = box.addButton(
            QCoreApplication.translate('CodeToolService', "Сохранить и создать новую задачу"),
            QMessageBox.ButtonRole.AcceptRole,
        )
    settings_button = box.addButton(
        QCoreApplication.translate('CodeToolService', "Сменить инструмент / настройки сохранения"),
        QMessageBox.ButtonRole.ActionRole,
    )
    open_ide_button = box.addButton(
        QCoreApplication.translate('CodeToolService', "Запустить / открыть IDE"),
        QMessageBox.ButtonRole.ActionRole,
    )
    request_button = None
    if result.request_path is not None:
        request_button = box.addButton(
            QCoreApplication.translate('CodeToolService', "Открыть папку запроса"),
            QMessageBox.ButtonRole.ActionRole,
        )
    box.addButton(QMessageBox.StandardButton.Close)
    box.exec()
    clicked = box.clickedButton()
    if clicked is retry_button:
        retry = getattr(handler, "quick_save", None)
        if callable(retry):
            retry()
    elif clicked is settings_button:
        open_settings = getattr(handler, "open_save_settings", None)
        if callable(open_settings):
            open_settings()
    elif clicked is open_ide_button:
        open_code_tool = getattr(handler, "open_code_tool", None)
        if callable(open_code_tool):
            open_code_tool()
    elif clicked is request_button and result.request_path is not None:
        request_parent = Path(result.request_path).parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(request_parent)))


def _codex_marker_timer_registry(handler: Any) -> dict[str, QTimer]:
    registry = getattr(handler, "_codex_marker_projection_timers", None)
    if not isinstance(registry, dict):
        registry = {}
        setattr(handler, "_codex_marker_projection_timers", registry)
    return registry


def suspend_code_tool_handoff_for_project_transition(handler: Any) -> None:
    """Pause project-bound timers without discarding recoverable old state."""

    if bool(getattr(handler, "_code_tool_handoff_transition_suspended", False)):
        return
    setattr(handler, "_code_tool_handoff_transition_suspended", True)
    main_window = getattr(handler, "main_window_ref", None)
    navigation_binding = getattr(
        main_window,
        "_code_navigation_session_binding",
        None,
    )
    if navigation_binding is not None:
        setattr(
            handler,
            "_suspended_code_navigation_context",
            (
                getattr(navigation_binding, "session_id", ""),
                getattr(navigation_binding, "workspace", None),
                getattr(navigation_binding, "canonical_project_path", None),
                getattr(navigation_binding, "adapter", None),
            ),
        )
        try:
            navigation_binding.close()
        except Exception:
            logger.exception("Failed to close the navigation binding when switching projects")
        setattr(main_window, "_code_navigation_session_binding", None)
    selection_projector = getattr(
        main_window,
        "selection_ide_handoff_service",
        None,
    )
    suspend_selection = getattr(
        selection_projector,
        "suspend_for_project_transition",
        None,
    )
    if callable(suspend_selection):
        suspend_selection()
    for attribute in (
        "_codex_generation_dispatch_timers",
        "_codex_marker_projection_timers",
    ):
        registry = getattr(handler, attribute, None)
        if not isinstance(registry, dict):
            continue
        for timer in tuple(registry.values()):
            try:
                timer.stop()
            except Exception:
                logger.exception(
                    "Failed to pause the handoff timer: %s",
                    attribute,
                )


def resume_code_tool_handoff_after_project_transition_abort(handler: Any) -> None:
    """Resume timers only when the old project was never mutated."""

    if not bool(getattr(handler, "_code_tool_handoff_transition_suspended", False)):
        return
    setattr(handler, "_code_tool_handoff_transition_suspended", False)
    main_window = getattr(handler, "main_window_ref", None)
    navigation_context = getattr(
        handler,
        "_suspended_code_navigation_context",
        None,
    )
    setattr(handler, "_suspended_code_navigation_context", None)
    if navigation_context and main_window is not None:
        session_id, workspace, canonical_project_path, adapter = navigation_context
        try:
            from ide_interaction.codegen.navigation.session_transport import (
                bind_selector_session,
            )

            bind_selector_session(
                main_window,
                session_id,
                workspace,
                canonical_project_path,
                adapter=adapter,
            )
        except (OSError, RuntimeError, TypeError, ValueError):
            logger.exception(
                "Failed to restore the navigation binding after cancelling the project switch"
            )
    selection_projector = getattr(
        main_window,
        "selection_ide_handoff_service",
        None,
    )
    resume_selection = getattr(
        selection_projector,
        "resume_after_project_transition_abort",
        None,
    )
    if callable(resume_selection):
        resume_selection()
    for attribute in (
        "_codex_generation_dispatch_timers",
        "_codex_marker_projection_timers",
    ):
        registry = getattr(handler, attribute, None)
        if not isinstance(registry, dict):
            continue
        for timer in tuple(registry.values()):
            try:
                timer.start()
            except Exception:
                logger.exception(
                    "Failed to resume the handoff timer: %s",
                    attribute,
                )


def reset_code_tool_handoff_for_project_transition(handler: Any) -> None:
    """Detach in-process handoff state from a project that is no longer active."""

    setattr(handler, "_code_tool_handoff_transition_suspended", False)
    setattr(handler, "_suspended_code_navigation_context", None)
    main_window = getattr(handler, "main_window_ref", None)
    selection_projector = getattr(
        main_window,
        "selection_ide_handoff_service",
        None,
    )
    reset_selection_handoff = getattr(
        selection_projector,
        "reset_for_project_transition",
        None,
    )
    if callable(reset_selection_handoff):
        reset_selection_handoff()

    current_epoch = int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0)
    setattr(handler, "_code_tool_handoff_epoch", current_epoch + 1)
    jobs = getattr(main_window, "_agent_handoff_jobs", None)
    if jobs is not None:
        jobs.cancel_owner(handler)
    handler._codex_cli_dispatch_pending = False
    for attribute in (
        "_codex_generation_dispatch_timers",
        "_codex_marker_projection_timers",
    ):
        registry = getattr(handler, attribute, None)
        if not isinstance(registry, dict):
            continue
        for timer in tuple(registry.values()):
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                logger.exception(
                    "Failed to stop the handoff timer when switching projects: %s",
                    attribute,
                )
        registry.clear()
    setattr(handler, "_last_code_tool_dispatch_result", None)
    setattr(handler, "_active_code_tool_display_name", "")
    indicator = getattr(handler, "_code_tool_handoff_status_button", None)
    if isinstance(indicator, QToolButton):
        indicator.setVisible(False)


def _same_request_path(left: Optional[Path], right: Path) -> bool:
    if left is None:
        return False
    try:
        return os.path.normcase(os.path.abspath(os.fspath(left))) == os.path.normcase(
            os.path.abspath(os.fspath(right))
        )
    except Exception:
        return False


_CODEX_V2_REQUEST_HANDOFF_FIELDS = frozenset(
    {
        "schema",
        "schema_version",
        "adapter_profile_id",
        "adapter_profile_version",
        "delivery_id",
        "task_id",
        "task_sha256_bytes",
        "generation_id",
        "manifest_sha256_bytes",
        "workspace",
        "bundle_path",
        "bundle_sha256_bytes",
        "visual_evidence_policy",
        "maximum_state",
        "projection_strategy_id",
        "projection_strategy_version",
        "request_id",
    }
)
_CODEX_V2_MARKER_HANDOFF_FIELDS = (
    _CODEX_V2_REQUEST_HANDOFF_FIELDS
    | {"request_path", "attachments", "delivery_state"}
)


def _record_codex_v2_marker_evidence(
    request_path: Path,
    marker: dict[str, Any],
    *,
    control_store=None,
) -> bool:
    """Record only evidence correlated to the exact committed v2 request."""

    marker_handoff = marker.get("agent_handoff_v2")
    if not isinstance(marker_handoff, dict):
        return False
    status = str(marker.get("status") or "").strip()
    if status in PENDING_STATUSES_FOR_EVIDENCE:
        kind = "transport_accepted"
        strength = "host"
        delivery_state = "adapter_accepted"
    elif status == "context_attached_prompt_copied_for_user":
        kind = "prompt_copied_for_user"
        strength = "transport"
        delivery_state = "prepared_for_user"
    else:
        return False
    try:
        from ide_interaction.codex_vscode.codex_protocol import (
            load_codex_request_artifact,
        )
        from ide_interaction.agent_handoff_v2.adapters import (
            load_and_validate_delivery_bundle,
        )
        from ide_interaction.agent_handoff_v2.adapters.bundle_io import (
            bounded_file_sha256,
        )
        from ide_interaction.agent_handoff_v2.adapters.delivery_resources import MAX_TRANSPORT_BYTES
        from ide_interaction.agent_handoff_v2.control_store import ControlStore
        from ide_interaction.agent_handoff_v2.receipts import (
            export_delivery_receipt,
        )

        request = Path(request_path)
        if len(request.parents) < 3:
            raise ValueError("Codex request path has no workspace parent")
        workspace = request.parents[2].resolve(strict=True)
        request_payload = load_codex_request_artifact(
            request,
            workspace=workspace,
            expected_request_id=request.stem,
        )
        request_handoff = request_payload.get("agent_handoff_v2")
        if (
            not isinstance(request_handoff, dict)
            or set(request_handoff) != _CODEX_V2_REQUEST_HANDOFF_FIELDS
            or set(marker_handoff) != _CODEX_V2_MARKER_HANDOFF_FIELDS
            or str(marker.get("id") or "") != request.stem
            or str(marker.get("request_path") or "") != str(request.resolve())
            or str(marker_handoff.get("request_path") or "")
            != str(request.resolve())
            or marker_handoff.get("delivery_state") != "materialized"
            or any(
                marker_handoff.get(key) != request_handoff.get(key)
                for key in _CODEX_V2_REQUEST_HANDOFF_FIELDS
            )
        ):
            raise ValueError("Codex marker/request correlation failed")
        delivery_id = str(request_handoff["delivery_id"])
        request_id = str(request_handoff["request_id"])
        if request_id != request.stem:
            raise ValueError("Codex request id is inconsistent")
        request_manifest = request_payload.get("attachment_manifest")
        marker_attachments = marker_handoff.get("attachments")
        if (
            not isinstance(request_manifest, list)
            or not isinstance(marker_attachments, list)
            or len(request_manifest) != len(marker_attachments)
        ):
            raise ValueError("Codex marker attachment correlation failed")
        for index, (manifest_item, marker_item) in enumerate(
            zip(request_manifest, marker_attachments)
        ):
            if not isinstance(manifest_item, dict) or not isinstance(
                marker_item, dict
            ):
                raise ValueError("Codex marker attachment is invalid")
            attachment_path = Path(
                str(manifest_item.get("path") or "")
            ).resolve(strict=True)
            relative = attachment_path.relative_to(workspace)
            expected_marker_attachment = {
                "resource_id": f"startup_{index}",
                "role": (
                    "transport_bundle"
                    if attachment_path
                    == Path(str(request_handoff["bundle_path"])).resolve(
                        strict=True
                    )
                    else "startup_resource"
                ),
                "path": str(attachment_path),
                "uri": "workspace://" + relative.as_posix(),
                "media_type": "application/octet-stream",
                "load_policy": "eager",
                "required": True,
                "sha256": str(manifest_item.get("sha256") or ""),
                "size_bytes": manifest_item.get("size_bytes"),
            }
            if marker_item != expected_marker_attachment:
                raise ValueError("Codex marker attachment metadata changed")

        store = control_store or ControlStore()
        snapshot = store.delivery_snapshot(delivery_id)
        delivery = snapshot["delivery"]
        attempts = list(snapshot.get("attempts") or ())
        if not attempts:
            raise ValueError("Codex delivery has no committed attempt")
        latest_attempt = attempts[-1]
        if (
            str(latest_attempt.get("transport_request_id") or "")
            != request_id
            or str(latest_attempt.get("state") or "") == "started"
        ):
            raise ValueError("Codex marker is not for the latest request")
        task = store.task_for_delivery(delivery_id)
        bundle_root = Path(str(delivery.get("bundle_path") or "")).resolve(
            strict=True
        )
        transport_path = Path(
            str(request_handoff["bundle_path"])
        ).resolve(strict=True)
        if transport_path != bundle_root / "transport.json":
            raise ValueError("Codex marker bundle path is inconsistent")
        transport, bundle_task, _attachments = (
            load_and_validate_delivery_bundle(
                transport_path=transport_path,
                workspace=workspace,
                expected_task=task,
            )
        )
        projection = transport.get("projection_strategy")
        if not isinstance(projection, dict):
            raise ValueError("Codex transport projection is invalid")
        transport_digest = bounded_file_sha256(
            root=workspace,
            path=transport_path,
            limit=MAX_TRANSPORT_BYTES,
            label="Codex transport bundle",
        )
        expected_metadata = {
            "schema": "screph.agent_handoff.transport.v2",
            "schema_version": "2.0.0",
            "adapter_profile_id": str(delivery["adapter_profile_id"]),
            "adapter_profile_version": str(
                delivery["adapter_profile_version"]
            ),
            "delivery_id": delivery_id,
            "task_id": task.task_id,
            "task_sha256_bytes": str(transport["task_sha256_bytes"]),
            "generation_id": task.generation_id,
            "manifest_sha256_bytes": task.manifest_sha256_bytes,
            "workspace": str(workspace),
            "bundle_path": str(transport_path),
            "bundle_sha256_bytes": transport_digest,
            "visual_evidence_policy": "inspect_when_needed",
            "maximum_state": "prepared_for_user",
            "projection_strategy_id": str(projection["id"]),
            "projection_strategy_version": str(projection["version"]),
            "request_id": request_id,
        }
        if request_handoff != expected_metadata or bundle_task != task:
            raise ValueError("Codex request/control-plane correlation failed")
        store.record_external_evidence(
            delivery_id=delivery_id,
            kind=kind,
            producer="screph-codex-vscode-bridge/0.0.23",
            strength=strength,
            summary={
                "status": status,
                "request_id": str(marker.get("id") or ""),
                "details": str(marker.get("details") or "")[:4096],
            },
            delivery_state=delivery_state,
            transport_request_id=request_id,
        )
        export_delivery_receipt(store, delivery_id)
        return True
    except Exception:
        logger.exception(
            "Failed to save strictly correlated Codex v2 evidence: %s",
            request_path,
        )
        return False


PENDING_STATUSES_FOR_EVIDENCE = frozenset(
    {
        "pending_user_send",
        "pending_codex_readiness_unconfirmed",
    }
)


def _start_codex_marker_projection(handler: Any, request_path: Path) -> None:
    """Keep late bridge failure/prepared states visible in the Selector UI."""

    from ide_interaction.codex_vscode.bridge_response_monitor import (
        ACTIVE_STATUSES,
        FINAL_STATUSES,
        PENDING_STATUSES,
        bridge_marker_path,
    )

    request = Path(request_path)
    request_key = os.path.normcase(os.path.abspath(os.fspath(request)))
    registry = _codex_marker_timer_registry(handler)
    previous = registry.pop(request_key, None)
    if previous is not None:
        previous.stop()
        previous.deleteLater()

    parent = getattr(handler, "main_window_ref", None)
    timer = QTimer(parent) if parent is not None else QTimer()
    timer.setInterval(500)
    marker_path = bridge_marker_path(request)
    projection_epoch = int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0)
    state = {
        "last_status": "",
        "active_since": None,
        "stale_published": False,
    }

    def stop() -> None:
        registry.pop(request_key, None)
        timer.stop()
        timer.deleteLater()

    def poll() -> None:
        if bool(
            getattr(handler, "_code_tool_handoff_transition_suspended", False)
        ):
            return
        if int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0) != (
            projection_epoch
        ):
            stop()
            return
        latest = getattr(handler, "_last_code_tool_dispatch_result", None)
        if (
            not isinstance(latest, CodeToolDispatchResult)
            or not _same_request_path(latest.request_path, request)
        ):
            # A newer Save/request owns the visible state. A late marker from
            # this request must never overwrite it.
            stop()
            return
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception:
            logger.exception(
                "Failed to read the Codex marker for UI projection: %s",
                marker_path,
            )
            return
        status = str(marker.get("status") or "").strip()
        details = str(marker.get("details") or "").strip()
        if not status:
            return
        if status == state["last_status"]:
            active_since = state["active_since"]
            if (
                status in ACTIVE_STATUSES
                and active_since is not None
                and not state["stale_published"]
                and monotonic() - float(active_since)
                >= CODEX_MARKER_ACTIVE_STALE_SECONDS
            ):
                state["stale_published"] = True
                _publish_dispatch_result(
                    handler,
                    CodeToolDispatchResult(
                        status="attention",
                        code="bridge_status_stale",
                        message=(
                            QCoreApplication.translate(
                                "SelectorMessages",
                                "Статус bridge давно не обновлялся. Откройте VS Code и "
                                "проверьте задачу; Screph не считает её завершённой.",
                            )
                        ),
                        details=details,
                        request_path=request,
                        attempts=latest.attempts,
                    ),
                )
            return
        state["last_status"] = status
        state["active_since"] = monotonic() if status in ACTIVE_STATUSES else None
        state["stale_published"] = False
        _record_codex_v2_marker_evidence(request, marker)

        if status in ACTIVE_STATUSES:
            _publish_dispatch_result(
                handler,
                CodeToolDispatchResult(
                    status="preparing",
                    code=status,
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "VS Code прикладывает файлы и копирует prompt для Codex.",
                        )
                    ),
                    details=details,
                    request_path=request,
                    attempts=latest.attempts,
                ),
            )
            return
        if status in PENDING_STATUSES:
            _publish_dispatch_result(
                handler,
                CodeToolDispatchResult(
                    status="queued",
                    code=status,
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Задача Codex ожидает действия в VS Code. Выполните «Screph: "
                            "Prepare Next or Retry Task in Codex», вставьте скопированный "
                            "prompt в Codex, проверьте его и нажмите Send вручную.",
                        )
                    ),
                    details=details,
                    request_path=request,
                    attempts=latest.attempts,
                ),
            )
            return
        if status in {
            "context_commands_accepted_readiness_probe_used",
            "context_attached_prompt_copied_for_user",
        }:
            _publish_dispatch_result(
                handler,
                CodeToolDispatchResult(
                    status="prepared",
                    code=status,
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Bridge приложил файлы и скопировал prompt. Откройте VS Code, "
                            "вставьте prompt в Codex, проверьте задачу и нажмите Send "
                            "вручную.",
                        )
                    ),
                    details=details,
                    request_path=request,
                    attempts=latest.attempts,
                ),
            )
            stop()
            return
        if (
            status in FINAL_STATUSES
            or status.startswith("failed_")
            or status.startswith("rejected_")
        ):
            cancelled = status == "cancelled_user"
            needs_environment_fix = status in CODE_TOOL_ENVIRONMENT_FIX_CODES
            needs_new_task = status in CODE_TOOL_NEW_TASK_REQUIRED_CODES
            _publish_dispatch_result(
                handler,
                CodeToolDispatchResult(
                    status="cancelled" if cancelled else "failed",
                    code=status,
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Задача Codex отменена. Сохраните проект ещё раз, чтобы "
                            "создать новую задачу.",
                        )
                        if cancelled
                        else (
                            QCoreApplication.translate(
                                "SelectorMessages",
                                "Интеграция Codex в VS Code недоступна. Установите или "
                                "включите OpenAI Codex extension, затем повторите "
                                "подготовку командой «Screph: Prepare Next or Retry Task "
                                "in Codex» либо сохраните проект заново.",
                            )
                            if needs_environment_fix
                            else (
                                (
                                    QCoreApplication.translate(
                                        "SelectorMessages",
                                        "Данные или контракт задачи Codex изменились либо "
                                        "не прошли проверку. Посмотрите details, исправьте "
                                        "проект/workspace/bridge и сохраните проект ещё "
                                        "раз, чтобы создать новую задачу.",
                                    )
                                )
                                if needs_new_task
                                else (
                                    QCoreApplication.translate(
                                        "SelectorMessages",
                                        "Подготовка задачи Codex завершилась ошибкой. Если "
                                        "request ещё виден в VS Code, выполните «Screph: "
                                        "Prepare Next or Retry Task in Codex»; иначе "
                                        "сохраните проект ещё раз, чтобы создать новую "
                                        "задачу.",
                                    )
                                )
                            )
                        )
                    ),
                    details=details,
                    request_path=request,
                    attempts=latest.attempts,
                ),
            )
            if cancelled:
                stop()

    registry[request_key] = timer
    timer.timeout.connect(poll)
    poll()
    if request_key in registry:
        timer.start()


def _codex_dispatch_timer_registry(handler: Any) -> dict[str, QTimer]:
    registry = getattr(handler, "_codex_generation_dispatch_timers", None)
    if not isinstance(registry, dict):
        registry = {}
        setattr(handler, "_codex_generation_dispatch_timers", registry)
    return registry


def _path_revision_token(
    path: Optional[Path],
) -> Optional[tuple[int, int, int, str]]:
    """Content-bound immutable-input guard for deferred Codex preparation."""

    if path is None:
        return None
    try:
        stat = path.stat()
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        return None
    return (
        int(stat.st_mtime_ns),
        int(stat.st_size),
        int(stat.st_ino),
        digest,
    )


def _schedule_codex_generation(
    *,
    handler: Any,
    sender,
    workspace: Path,
    project_json: Optional[Path],
    guide: Optional[Path],
    mode_guard=None,
) -> CodeToolDispatchResult:
    """Prepare one Codex task after a non-blocking bridge startup handshake."""

    workspace_key = os.path.normcase(os.path.abspath(os.fspath(workspace)))
    registry = _codex_dispatch_timer_registry(handler)
    previous = registry.pop(workspace_key, None)
    if previous is not None:
        _publish_dispatch_result(
            handler,
            CodeToolDispatchResult(
                status="skipped",
                code="replaced_by_newer_save",
                message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Предыдущая неподготовленная задача Codex заменена более новым "
                        "сохранением.",
                    )
                ),
            ),
        )
        try:
            previous.stop()
            previous.deleteLater()
        except Exception:
            logger.exception("Failed to replace the pending Codex preparation")

    parent = getattr(handler, "main_window_ref", None)
    timer = QTimer(parent) if parent is not None else QTimer()
    timer.setInterval(250)
    dispatch_epoch = int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0)
    deadline = monotonic() + 20.0
    initial_revisions = {
        "project_json": _path_revision_token(project_json),
        "guide": _path_revision_token(guide),
    }
    state = {"attempts": 0, "finished": False}

    def finish(result: CodeToolDispatchResult) -> None:
        if state["finished"]:
            return
        state["finished"] = True
        registry.pop(workspace_key, None)
        try:
            timer.stop()
            timer.deleteLater()
        except Exception:
            logger.exception("Failed to finish the Codex preparation timer")
        if int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0) != (
            dispatch_epoch
        ):
            return
        if mode_guard is not None and not mode_guard():
            result = _windows_ui_automation_mode_blocked_result()
        _publish_dispatch_result(handler, result)
        if result.status == "queued" and result.request_path is not None:
            _start_codex_marker_projection(handler, result.request_path)

    def attempt() -> None:
        if state["finished"]:
            return
        if bool(
            getattr(handler, "_code_tool_handoff_transition_suspended", False)
        ):
            return
        if int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0) != (
            dispatch_epoch
        ):
            state["finished"] = True
            registry.pop(workspace_key, None)
            timer.stop()
            timer.deleteLater()
            return
        if mode_guard is not None and not mode_guard():
            finish(_windows_ui_automation_mode_blocked_result())
            return
        state["attempts"] += 1
        current_revisions = {
            "project_json": _path_revision_token(project_json),
            "guide": _path_revision_token(guide),
        }
        if current_revisions != initial_revisions:
            finish(
                CodeToolDispatchResult(
                    status="failed",
                    code="input_changed",
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Проект или guide изменился во время запуска Codex. Сохраните "
                            "проект ещё раз, чтобы подготовить актуальную задачу.",
                        )
                    ),
                    attempts=state["attempts"],
                )
            )
            return
        try:
            request_path = sender(
                workspace=workspace,
                project_json_path=project_json,
                guide_path=guide,
            )
        except Exception as exc:
            code = str(getattr(exc, "code", "") or "").strip()
            if code == "adapter_starting" and monotonic() < deadline:
                if state["attempts"] == 1:
                    _publish_dispatch_result(
                        handler,
                        CodeToolDispatchResult(
                            status="starting",
                            code=code,
                            message=(
                                QCoreApplication.translate(
                                    "SelectorMessages",
                                    "Codex запускается; подготовка задачи продолжится "
                                    "после готовности bridge.",
                                )
                            ),
                            details=str(exc),
                            attempts=state["attempts"],
                        ),
                    )
                return
            terminal_code = code or "code_tool_dispatch_failed"
            if terminal_code == "adapter_request_invalid":
                terminal_message = (
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Проект сохранён, но handoff не подготовлен: проверьте workspace, "
                        "project/guide и вложения, затем повторите сохранение.",
                    )
                )
            elif terminal_code == "unsupported_target":
                terminal_message = (
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Проект сохранён, но выбранный инструмент не поддерживает "
                        "generation task.",
                    )
                )
            else:
                terminal_message = (
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Проект сохранён, но задача Codex не подготовлена. "
                        "Откройте/обновите bridge и повторите подготовку.",
                    )
                )
            finish(
                CodeToolDispatchResult(
                    status="failed",
                    code=terminal_code,
                    message=terminal_message,
                    details=str(exc),
                    attempts=state["attempts"],
                )
            )
            logger.warning(
                "Codex generation task was not prepared: code=%s attempts=%s",
                terminal_code,
                state["attempts"],
                exc_info=True,
            )
            return

        if request_path:
            finish(
                CodeToolDispatchResult(
                    status="queued",
                    code="request_materialized",
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Запрос Codex записан локально. Проверьте вложения и выполните "
                            "«Screph: Prepare Next or Retry Task in Codex», затем вставьте "
                            "скопированный prompt в Codex, проверьте его и нажмите Send.",
                        )
                    ),
                    request_path=Path(request_path),
                    attempts=state["attempts"],
                )
            )
            return

        if monotonic() >= deadline:
            finish(
                CodeToolDispatchResult(
                    status="failed",
                    code="adapter_unavailable",
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Проект сохранён, но Codex Bridge не стал доступен. Откройте "
                            "bridge и повторите подготовку.",
                        )
                    ),
                    attempts=state["attempts"],
                )
            )
        elif state["attempts"] == 1:
            # A sender may return no path while its own startup/open operation
            # is still in progress.  Make that state visible immediately
            # instead of leaving the previous save message on the status bar.
            _publish_dispatch_result(
                handler,
                CodeToolDispatchResult(
                    status="starting",
                    code="adapter_starting",
                    message=(
                        QCoreApplication.translate(
                            "SelectorMessages",
                            "Codex запускается; после готовности запрос появится в очереди "
                            "VS Code.",
                        )
                    ),
                    attempts=state["attempts"],
                ),
            )

    registry[workspace_key] = timer
    timer.timeout.connect(attempt)
    attempt()
    if not state["finished"]:
        timer.start()
        return CodeToolDispatchResult(
            status="starting",
            code="adapter_starting",
            message=(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Codex запускается; после готовности запрос появится в очереди VS Code.",
                )
            ),
            attempts=state["attempts"],
        )
    return getattr(handler, "_last_code_tool_dispatch_result")


def get_code_tool_name(handler) -> str:
    backend = _resolve_backend(handler)
    if backend and backend.display_name:
        return backend.display_name
    return get_code_tool_display_name(_get_configured_code_tool_mode(handler))


def resolve_project_guide_path(
    project_dir: str, preferred_path: Optional[str] = None
) -> Optional[str]:
    del project_dir
    if not preferred_path:
        return None
    candidate = Path(preferred_path)
    return str(candidate) if candidate.is_file() else None


def send_code_context(
    handler,
    project_dir: str,
    project_json_path: str,
    guide_path: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    *,
    explicit_request: bool = False,
    auto_generate: bool | None = None,
    delivery_resources: tuple = (),
    objective: str | None = None,
    on_dispatch=None,
    cancelled=None,
    expected_presentation=None,
    coding_scope=None,
    project_file_policy: dict | None = None,
) -> CodeToolDispatchResult:
    if auto_generate is None:
        auto_generate = normalize_save_profile(_get_handler_save_profile(handler)).auto_start_code_agent
    if type(auto_generate) is not bool:
        raise ValueError("auto_generate must be a host-selected boolean")
    delivery_resources = tuple(delivery_resources)
    mode_guard = _recorded_automation_context_mode_guard(
        handler,
        delivery_resources,
    )
    if mode_guard is not None and not mode_guard():
        result = _windows_ui_automation_mode_blocked_result()
        _publish_dispatch_result(handler, result)
        return result
    configured_mode = _get_configured_code_tool_mode(handler)
    setattr(
        handler,
        "_active_code_tool_display_name",
        get_code_tool_display_name(configured_mode),
    )
    if not explicit_request and not _is_code_tool_open_after_save_enabled(handler):
        logger.info("Code tool context not sent: autostart is off")
        result = CodeToolDispatchResult(
            status="skipped",
            code="autostart_disabled",
            message=QCoreApplication.translate(
                "SelectorMessages",
                "Автоподготовка задачи после сохранения выключена.",
            ),
        )
        _publish_dispatch_result(handler, result)
        return result

    backend = _resolve_backend(handler)
    if backend is None:
        if configured_mode and configured_mode != "none":
            logger.warning(
                "Code tool context not sent: backend unavailable (%s)",
                configured_mode,
            )
            result = CodeToolDispatchResult(
                status="failed",
                code="backend_unavailable",
                message=QCoreApplication.translate(
                    "CodeToolService", "Инструмент кода недоступен.",
                ),
            )
        else:
            logger.info("Code tool context not sent: there is no active mode")
            result = CodeToolDispatchResult(
                status="skipped",
                code="mode_disabled",
                message=QCoreApplication.translate(
                    "CodeToolService", "Инструмент кода не выбран.",
                ),
            )
        _publish_dispatch_result(handler, result)
        return result
    backend_display_name = str(
        getattr(backend, "display_name", "")
        or getattr(backend, "mode", "")
        or ""
    ).strip()
    if backend_display_name:
        setattr(handler, "_active_code_tool_display_name", backend_display_name)
    if hasattr(backend, "is_enabled") and not backend.is_enabled():
        logger.info(
            "Code tool context not sent: the tool is disabled (%s)",
            backend.display_name or backend.mode or "unknown",
        )
        result = CodeToolDispatchResult(
            status="skipped",
            code="backend_disabled",
            message=QCoreApplication.translate(
                "SelectorMessages",
                "Инструмент кода отключен в настройках.",
            ),
        )
        _publish_dispatch_result(handler, result)
        return result

    try:
        project_json = Path(project_json_path) if project_json_path else None
        if project_file_policy is None:
            from ide_interaction.project_handoff_choice import choose_project_file_policy
            from PySide6.QtWidgets import QWidget
            owner = handler.main_window_ref
            project_file_policy = choose_project_file_policy(
                owner.settings_manager, owner if isinstance(owner, QWidget) else None)
            if project_file_policy is None:
                result = CodeToolDispatchResult(status="cancelled", code="project_handoff_cancelled")
                _publish_dispatch_result(handler, result)
                return result
        from ide_interaction.agent_handoff_v2.project_file_policy import normalize_project_file_policy
        project_file_policy = normalize_project_file_policy(project_file_policy)
        resolved_guide = resolve_project_guide_path(project_dir, guide_path)
        guide = Path(resolved_guide) if resolved_guide else None
        workspace = Path(workspace_dir or project_dir)
        if coding_scope is not None:
            from ide_interaction.agent_handoff_v2.coding_scope import CodingScope
            from screen_selector.selector.persistence.project_location import safe_project_path
            if not isinstance(coding_scope, CodingScope):
                raise ValueError("coding_scope must be issued by the host")
            coding_scope.revalidate()
            if safe_project_path(workspace) != coding_scope.workspace:
                raise ValueError("Code workspace does not match the host coding scope")
            if getattr(backend, "mode", "") not in {"codegen", "codex_cli"}:
                result = CodeToolDispatchResult(
                    status="failed", code="unsupported_target",
                    message=QCoreApplication.translate(
                        "CodeToolService", "Выбранный инструмент не поддерживает область работы с кодом.",
                    ),
                    attempts=1,
                )
                _publish_dispatch_result(handler, result)
                return result
        generation_sender = getattr(backend, "send_generation_request", None)
        if not callable(generation_sender):
            result = CodeToolDispatchResult(
                status="failed",
                code="unsupported_target",
                message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Выбранный инструмент не поддерживает generation task. Контекст "
                        "без задачи не отправлен.",
                    )
                ),
                attempts=1,
            )
            _publish_dispatch_result(handler, result)
            return result

        if delivery_resources or objective is not None or auto_generate is not None:
            # Freeze per-request arguments before deferred bridge/native jobs.
            generation_sender = partial(
                generation_sender,
                delivery_resources=tuple(delivery_resources),
                objective=objective,
                auto_generate=auto_generate,
                project_file_policy=project_file_policy,
            )
        if coding_scope is not None:
            generation_sender = partial(generation_sender, coding_scope=coding_scope)

        if str(getattr(backend, "mode", "") or "").strip().lower() == "codex_vscode":
            return _schedule_codex_generation(
                handler=handler,
                sender=generation_sender,
                workspace=workspace,
                project_json=project_json,
                guide=guide,
                mode_guard=mode_guard,
            )
        if getattr(backend, "mode", "") == "codex_cli":
            return _schedule_native_codex_generation(
                handler,
                generation_sender,
                workspace,
                project_json,
                guide,
                mode_guard=mode_guard,
                on_dispatch=on_dispatch,
                cancelled=cancelled,
                expected_presentation=expected_presentation,
            )
        request_path = generation_sender(
            workspace=workspace,
            project_json_path=project_json,
            guide_path=guide,
        )
        if request_path:
            _bind_selector_navigation_session(
                handler,
                backend,
                workspace,
                project_json,
            )
        if request_path:
            logger.info(
                "Unified code tool generation request saved: %s",
                request_path,
            )
            result = CodeToolDispatchResult(
                status="queued",
                code="request_materialized",
                message=(
                    QCoreApplication.translate(
                        "SelectorMessages",
                        "Запрос задачи инструмента кода записан в локальную очередь. "
                        "Готовность агента ещё не подтверждена.",
                    )
                ),
                request_path=Path(request_path),
                attempts=1,
            )
        else:
            result = CodeToolDispatchResult(
                status="failed",
                code="request_not_materialized",
                message=QCoreApplication.translate(
                    "SelectorMessages",
                    "Задача инструмента кода не была подготовлена.",
                ),
                attempts=1,
            )
        _publish_dispatch_result(handler, result)
        return result
    except Exception as exc:
        result = CodeToolDispatchResult(
            status="failed",
            code=str(getattr(exc, "code", "") or "").strip()
            or "code_tool_dispatch_failed",
            message=QCoreApplication.translate(
                "SelectorMessages",
                "Проект сохранён, но задача инструмента кода не подготовлена.",
            ),
            details=str(exc),
            attempts=1,
        )
        _publish_dispatch_result(handler, result)
        logger.exception("Failed to send the code tool context")
        return result


def _schedule_native_codex_generation(
    handler,
    sender,
    workspace,
    project_json,
    guide,
    *,
    mode_guard=None,
    on_dispatch=None,
    cancelled=None,
    expected_presentation=None,
):
    from .handoff_jobs import handoff_jobs

    if getattr(handler, "_codex_cli_dispatch_pending", False):
        result = CodeToolDispatchResult(status="skipped", code="dispatch_busy",
            message=QCoreApplication.translate("CodeToolService", "Предыдущая задача Codex ещё подготавливается."))
        _publish_dispatch_result(handler, result)
        return result
    parent = getattr(handler, "main_window_ref", None)
    jobs = handoff_jobs(parent)
    handler._codex_cli_dispatch_pending = True
    epoch = int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0)
    revisions = (_path_revision_token(project_json), _path_revision_token(guide))

    def notify_dispatch(dispatch):
        if on_dispatch is None:
            return
        try:
            on_dispatch(dispatch)
        except Exception:
            logger.exception("Failed to report the Code handoff status to the owner")

    def execute(_request, token):
        def checkpoint():
            token.checkpoint()
            if cancelled is not None and cancelled():
                from llm.core.errors import LLMCancelledError
                raise LLMCancelledError()
            if mode_guard is not None and not mode_guard():
                raise _WindowsUiAutomationModeDisabledError()
            if revisions != (_path_revision_token(project_json), _path_revision_token(guide)):
                raise ValueError("Project or guide changed before Codex launch. Save again.")
        from llm.core.errors import LLMCancelledError
        from runtime.qt_jobs import JobCancelled
        try:
            checkpoint()
            options = ({"session_options": {"cancelled": cancelled}}
                       if cancelled is not None and expected_presentation != "desktop" else {})
            if expected_presentation is not None:
                options["expected_presentation"] = expected_presentation
            path = sender(workspace=workspace, project_json_path=project_json,
                          guide_path=guide, checkpoint=checkpoint, **options)
        except LLMCancelledError:
            raise JobCancelled("Code handoff cancelled") from None
        owner = getattr(sender.func if isinstance(sender, partial) else sender, "__self__", None)
        session = getattr(owner, "last_session", None)
        return {"path": str(path), "presentation": getattr(owner, "last_presentation", "custom"),
                "draft": bool(session and session.snapshot()["status"] == "draft")}

    def finished(result):
        handler._codex_cli_dispatch_pending = False
        if int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0) != epoch:
            notify_dispatch(CodeToolDispatchResult(status="failed", code="dispatch_stale"))
            return
        if mode_guard is not None and not mode_guard():
            dispatch = _windows_ui_automation_mode_blocked_result()
        elif result.ok:
            desktop = result.value["presentation"] == "desktop"
            draft = result.value.get("draft", False)
            dispatch = CodeToolDispatchResult(status="queued", code="desktop_draft_opened" if desktop else ("draft_prepared" if draft else "adapter_accepted"),
                message=(QCoreApplication.translate("CodeToolService", "Задача подготовлена для Codex Desktop. Проверьте аккаунт, модель и текст, затем нажмите Send.")
                         if desktop else (QCoreApplication.translate("CodeToolService", "Контекст подготовлен. Для запуска агента нажмите Start в окне Codex.") if draft else QCoreApplication.translate("CodeToolService", "Codex принял задачу. Выполнение и результат доступны в окне Codex."))),
                request_path=Path(result.value["path"]), attempts=1)
        else:
            was_cancelled = cancelled is not None and cancelled()
            dispatch = CodeToolDispatchResult(status="cancelled" if was_cancelled else "failed",
                code="cancelled" if was_cancelled else "codex_launch_failed",
                message=(QCoreApplication.translate("CodeToolService", "Подготовка задачи Codex отменена.")
                         if was_cancelled else QCoreApplication.translate("CodeToolService", "Проект сохранён, но Codex не запущен с задачей.")),
                details=result.error.message if result.error else "", attempts=1)
        _publish_dispatch_result(handler, dispatch)
        notify_dispatch(dispatch)
        if result.ok and result.value["presentation"] == "custom":
            from ide_interaction.codex_session_ui import show_coding_session
            show_coding_session(parent, workspace)

    jobs.submit(
        handler,
        execute,
        finished,
        current=lambda: (
            int(getattr(handler, "_code_tool_handoff_epoch", 0) or 0) == epoch
            and (mode_guard is None or mode_guard())
        ),
    )
    result = CodeToolDispatchResult(status="starting", code="preparing",
                                   message=QCoreApplication.translate("CodeToolService", "Подготовка задачи Codex…"))
    _publish_dispatch_result(handler, result)
    return result


def launch_code_tool(
    handler,
    project_dir: str,
    workspace_dir: Optional[str] = None,
    *,
    for_generation: bool = False,
) -> None:
    """Launches the selected code tool for the current project."""
    backend = _resolve_backend(handler)
    workspace = Path(workspace_dir or project_dir)
    logger.info(
        "Launching the code tool: project_dir=%s workspace_dir=%s backend=%s "
        "mode=%s display_name=%s",
        project_dir,
        workspace,
        backend,
        getattr(backend, "mode", None),
        getattr(backend, "display_name", None),
    )
    if backend is None:
        logger.info("No code tool set, launch skipped")
        return
    if for_generation and getattr(backend, "mode", "") == "codex_cli":
        # Generation owns the chosen UI; do not open a second empty window.
        return
    if getattr(backend, "mode", "") == "codex_cli":
        from runtime.qt_jobs import QtJobController
        previous = getattr(handler, "_codex_cli_open_job", None)
        if previous is not None and previous.is_running:
            return
        job = QtJobController(getattr(handler, "main_window_ref", None))
        handler._codex_cli_open_job = job
        def execute(_request, token):
            token.checkpoint()
            backend.open(workspace)
            return getattr(backend, "last_presentation", "")
        def finished(result):
            handler._codex_cli_open_job = None
            if not result.ok:
                _publish_dispatch_result(handler, CodeToolDispatchResult(
                    status="failed", code="codex_launch_failed",
                    message=QCoreApplication.translate("CodeToolService", "Не удалось открыть Codex."),
                    details=result.error.message if result.error else ""))
            elif result.value == "custom":
                from ide_interaction.codex_session_ui import show_coding_session
                show_coding_session(getattr(handler, "main_window_ref", None), workspace)
        job.finished.connect(finished)
        job.idle.connect(job.deleteLater)
        job.start("codex_open", execute, timeout_seconds=30)
        return
    if hasattr(backend, "is_enabled") and not backend.is_enabled():
        logger.info(
            "Code tool is disabled in the settings: %s",
            backend.display_name or backend.mode or "unknown",
        )
        return

    if backend.open(workspace):
        _bind_selector_navigation_session(handler, backend, workspace)
        logger.info("Code tool launched: %s", backend.display_name)
        return

    logger.error(
        "Failed to launch the code tool: %s",
        backend.display_name or backend.mode or "unknown",
    )
    handler._show_detailed_dialog(
        QCoreApplication.translate('CodeToolService', "Инструмент кода"),
        QCoreApplication.translate('CodeToolService', "Не удалось запустить {tool_name}.").format(
            tool_name=backend.display_name or QCoreApplication.translate('CodeToolService', "инструмент кода")
        ),
        details=traceback.format_exc(),
        icon=QMessageBox.Icon.Warning,
    )
