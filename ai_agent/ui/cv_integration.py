"""Processing-panel integration surface for the built-in agent."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

import json
import logging
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.adapters.cv_display import (
    build_cv_context_chips,
)
from ai_agent.adapters.cv_state import (
    build_cv_state_snapshot,
)
from ai_agent.context_builder import build_context_snapshot
from ai_agent.contracts import ActionResult, ActionStatus, AgentContextSnapshot
from ai_agent.settings_access import AIAgentSettingsAccess, agent_refusal_text
from ai_agent.ui.cv_workspace import open_cv_agent_workspace_window

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CVAgentSurfaceState:
    """Read-only presentation model for the compact CV agent surface."""

    context: AgentContextSnapshot
    context_chips: tuple[tuple[str, str], ...] = ()
    status: ActionStatus | None = None
    message: str = ""
    error_code: str = ""
    cv_state: Any = field(default_factory=lambda: MappingProxyType({}))


def build_cv_agent_surface_state(
    context: AgentContextSnapshot,
    result: ActionResult | None = None,
) -> CVAgentSurfaceState:
    raw_chips = context.metadata.get("context_chips", ())
    chips: list[tuple[str, str]] = []
    if isinstance(raw_chips, (list, tuple)):
        for item in raw_chips:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "").strip()
            value = str(item.get("value") or "").strip()
            if label and value:
                chips.append((label, value))

    payload = {}
    if result is not None:
        candidate = result.preview_payload or result.output_payload
        if isinstance(candidate, dict):
            payload = candidate
    cv_state = payload.get("cv_state")
    if not isinstance(cv_state, dict):
        metadata_state = context.metadata.get("cv_state")
        cv_state = metadata_state if isinstance(metadata_state, dict) else {}

    return CVAgentSurfaceState(
        context=context,
        context_chips=tuple(chips),
        status=result.status if result is not None else None,
        message=result.message if result is not None else "",
        error_code=result.error_code if result is not None else "",
        cv_state=MappingProxyType(dict(cv_state)),
    )


class CVAgentPanel(QGroupBox):
    """Compact read-only Agent surface embedded into the processing panel."""

    def __init__(self, cv_panel: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent or cv_panel)
        if cv_panel is None:
            raise ValueError("CVAgentPanel requires cv_panel")
        self.cv_panel = cv_panel
        self.runtime: AIAgentRuntime | None = None
        self.context = build_cv_agent_context(cv_panel)
        self.surface_state = build_cv_agent_surface_state(self.context)
        self._minimum_height_sync_pending = False

        self.context_label = QLabel(self)
        self.context_label.setTextFormat(Qt.TextFormat.PlainText)
        self.context_label.setWordWrap(True)
        self.context_chips_label = QLabel(self)
        self.context_chips_label.setTextFormat(Qt.TextFormat.PlainText)
        self.context_chips_label.setWordWrap(True)
        self.status_label = QLabel(self)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.state_view = QPlainTextEdit(self)
        self.state_view.setReadOnly(True)
        self.state_view.setMaximumHeight(160)
        # The compact surface still needs a useful work area for its JSON
        # snapshot.  A soft size hint is not enough here: an undersized parent
        # layout may legally compress QPlainTextEdit almost to its frame.
        self.state_view.setMinimumHeight(
            min(self.state_view.sizeHint().height(), self.state_view.maximumHeight())
        )
        self.refresh_btn = QPushButton(self)
        self.explain_btn = QPushButton(self)
        self.workspace_btn = QPushButton(self)

        button_row = QHBoxLayout()
        button_row.addWidget(self.refresh_btn)
        button_row.addWidget(self.explain_btn)
        button_row.addWidget(self.workspace_btn)
        button_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(self.context_label)
        layout.addWidget(self.context_chips_label)
        layout.addLayout(button_row)
        layout.addWidget(self.status_label)
        layout.addWidget(self.state_view)

        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )

        self.refresh_btn.clicked.connect(self.refresh_state)
        self.explain_btn.clicked.connect(self.explain_in_workspace)
        self.workspace_btn.clicked.connect(self.open_workspace)
        self.retranslate_ui()
        self.refresh_state()
        self._schedule_content_minimum_height_sync()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._schedule_content_minimum_height_sync()

    def _schedule_content_minimum_height_sync(self) -> None:
        if self._minimum_height_sync_pending:
            return
        self._minimum_height_sync_pending = True
        QTimer.singleShot(0, self._sync_content_minimum_height)

    def _sync_content_minimum_height(self) -> None:
        """Keep every row and the state work area usable inside host layouts."""

        self._minimum_height_sync_pending = False
        panel_layout = self.layout()
        panel_layout.activate()
        required_height = self.sizeHint().height()
        if panel_layout.hasHeightForWidth():
            required_height = max(
                required_height,
                panel_layout.totalHeightForWidth(max(1, self.width())),
            )
        if required_height != self.minimumHeight():
            self.setMinimumHeight(required_height)

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("Agent"))
        set_compact_icon(self.refresh_btn, self.tr("Обновить контекст CV без запуска алгоритмов"), glyph="refresh")
        self.explain_btn.setText(self.tr("Объяснить"))
        self.explain_btn.setToolTip(
            self.tr("Записать объяснение текущего CV состояния в workspace.")
        )
        self.workspace_btn.setText(self.tr("Workspace"))
        self.workspace_btn.setToolTip(
            self.tr("Открыть рабочее окно агента без отправки запроса.")
        )
        self._render_surface_state()

    def refresh_state(self) -> None:
        runtime = ensure_cv_agent_runtime(self.cv_panel)
        if runtime is None:
            self.runtime = None
            self._show_error(
                "agent.cv.settings_manager_missing",
                self.tr("CV-агент недоступен: settings_manager не найден."),
            )
            return
        self.runtime = runtime
        self.context = build_cv_agent_context(self.cv_panel)
        result = runtime.preview_action(
            ActionRequest(
                kind="cv.explain_current_state",
                context=self.context,
            )
        )
        self.show_result(result)

    def show_result(self, result: ActionResult) -> None:
        self.surface_state = build_cv_agent_surface_state(self.context, result)
        self._render_surface_state()

    def _render_surface_state(self) -> None:
        model = self.surface_state
        context = model.context
        subject = context.subject_id or self.tr("cv_panel")
        self.context_label.setText(
            self.tr("Контекст: {source} / {subject}").format(
                source=context.source,
                subject=subject,
            )
        )
        self.context_chips_label.setText(
            " | ".join(f"{label}: {value}" for label, value in model.context_chips)
            or self.tr("Контекстные параметры отсутствуют")
        )

        if model.status is None:
            self.status_label.setText(self.tr("Статус: не обновлён"))
            self.state_view.setPlainText(
                json.dumps(dict(model.cv_state), ensure_ascii=False, indent=2, default=str)
            )
            self._schedule_content_minimum_height_sync()
            return

        status = model.status.value
        lines = [self.tr("Статус: {status}").format(status=status)]
        if model.message:
            lines.append(model.message)
        if model.error_code:
            lines.append(self.tr("Код: {code}").format(code=model.error_code))
        self.status_label.setText("\n".join(lines))

        if model.cv_state:
            self.state_view.setPlainText(
                json.dumps(
                    dict(model.cv_state),
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                )
            )
        else:
            self.state_view.setPlainText(
                json.dumps(
                    {
                        "status": model.status.value,
                        "error_code": model.error_code,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        self._schedule_content_minimum_height_sync()

    def open_workspace(self) -> None:
        self._open_workspace(submit_initial_task=False)

    def explain_in_workspace(self) -> None:
        self._open_workspace(submit_initial_task=True)

    def _show_error(self, code: str, message: str) -> None:
        logger.error("%s: %s", code, message)
        self.surface_state = CVAgentSurfaceState(
            context=self.context,
            context_chips=self.surface_state.context_chips,
            status=ActionStatus.FAILED,
            message=message,
            error_code=code,
        )
        self._render_surface_state()

    def _open_workspace(self, *, submit_initial_task: bool) -> None:
        runtime = self.runtime or ensure_cv_agent_runtime(self.cv_panel)
        if runtime is None:
            self._show_error(
                "agent.cv.settings_manager_missing",
                self.tr("CV-агент недоступен: settings_manager не найден."),
            )
            return
        self.runtime = runtime
        self.context = build_cv_agent_context(self.cv_panel)
        parent = _main_window_for_cv_panel(self.cv_panel) or self.cv_panel
        open_cv_agent_workspace_window(
            parent,
            runtime=runtime,
            initial_task=self.tr("Объясни текущее состояние CV"),
            context=self.context,
            submit_initial_task=submit_initial_task,
        )


def install_cv_agent_panel(
    cv_panel: QWidget,
    parent_layout: QVBoxLayout | None = None,
) -> CVAgentPanel:
    """Install or return the compact CV agent surface."""

    existing = getattr(cv_panel, "ai_agent_cv_panel", None)
    if isinstance(existing, CVAgentPanel):
        if parent_layout is not None and parent_layout.indexOf(existing) < 0:
            parent_layout.addWidget(existing)
        return existing

    panel = CVAgentPanel(cv_panel, parent=cv_panel)
    setattr(cv_panel, "ai_agent_cv_panel", panel)
    if parent_layout is not None:
        parent_layout.addWidget(panel)
    return panel


def cv_agent_refusal(cv_panel: QWidget) -> str:
    """Why the panel's agent cannot be opened, for the person; "" when it can."""
    if ensure_cv_agent_runtime(cv_panel) is None:
        return QCoreApplication.translate(
            "AgentCvIntegration", "agent.cv.settings_manager_missing: CV agent runtime is unavailable.")
    settings = AIAgentSettingsAccess(_settings_manager_for_cv_panel(cv_panel)).load()
    return "" if settings.enabled else agent_refusal_text("agent.disabled")


def open_cv_agent_workspace(cv_panel: QWidget, *, roi_target=None, initial_task="", submit_initial_task=False, quick=False):
    runtime = ensure_cv_agent_runtime(cv_panel)
    if runtime is None:
        _show_cv_launcher_error(
            cv_panel,
            "agent.cv.settings_manager_missing",
            "CV agent is unavailable: settings_manager is missing.",
        )
        return None
    settings_manager = _settings_manager_for_cv_panel(cv_panel)
    settings = AIAgentSettingsAccess(settings_manager).load()
    if not settings.enabled:
        _show_cv_launcher_error(
            cv_panel,
            "agent.cv.disabled",
            agent_refusal_text("agent.disabled"),
        )
        return None
    parent = _main_window_for_cv_panel(cv_panel) or cv_panel
    from screen_selector.cv.auto_tune.roi_chat import ROIChatTarget
    from ai_agent.ui.cv_workspace import open_roi_agent_workspace
    target = roi_target
    try:
        target = target or ROIChatTarget(cv_panel)
        window = open_roi_agent_workspace(parent, settings_manager=settings_manager,
            target=target, panel=cv_panel, initial_task=initial_task,
            submit=submit_initial_task, project_path=_project_path_for_cv_panel(cv_panel), quick=quick)
    except (ValueError, RuntimeError) as exc:
        if target is not None:
            target.close()
        _show_cv_launcher_error(cv_panel, "agent.cv.roi_unavailable", str(exc))
        return None
    _clear_cv_launcher_error(cv_panel)
    return window


def ensure_cv_agent_runtime(cv_panel: object) -> AIAgentRuntime | None:
    main_window = _main_window_for_cv_panel(cv_panel)
    runtime = (
        getattr(main_window, "ai_agent_runtime", None)
        if main_window
        else getattr(cv_panel, "ai_agent_runtime", None)
    )
    if not isinstance(runtime, AIAgentRuntime):
        settings_manager = _settings_manager_for_cv_panel(cv_panel)
        if settings_manager is None:
            logger.error("agent.cv.settings_manager_missing")
            return None
        runtime = AIAgentRuntime(settings_manager=settings_manager)
        if main_window is not None:
            setattr(main_window, "ai_agent_runtime", runtime)
        else:
            setattr(cv_panel, "ai_agent_runtime", runtime)
    runtime.attach("cv", cv_panel)
    if callable(getattr(getattr(cv_panel, "result_ready", None), "connect", None)):
        try:
            from ai_agent.integrations.cv_signal_bridge import (
                install_cv_signal_bridge,
            )

            install_cv_signal_bridge(cv_panel, runtime)
        except Exception:
            logger.exception("agent.cv.signal_bridge_install_failed")
    return runtime


def _show_cv_launcher_error(cv_panel: object, code: str, message: str) -> None:
    logger.error("%s: %s", code, message)
    agent_panel = getattr(cv_panel, "ai_agent_cv_panel", None)
    show_error = getattr(agent_panel, "_show_error", None)
    if callable(show_error):
        show_error(code, message)
    controls = getattr(cv_panel, "processing_agent_controls", None)
    if controls is not None:
        controls.launcher.setToolTip(message)
        controls.set_quick_status(message)


def _clear_cv_launcher_error(cv_panel: object) -> None:
    """The chat is open; the line under its button already shows the requests of the open chats."""
    agent_panel = getattr(cv_panel, "ai_agent_cv_panel", None)
    if agent_panel is not None and agent_panel.surface_state.status is ActionStatus.FAILED:
        agent_panel.refresh_state()
    controls = getattr(cv_panel, "processing_agent_controls", None)
    if controls is not None:
        controls.sync_agent()


def build_cv_agent_context(cv_panel: object) -> AgentContextSnapshot:
    state = build_cv_state_snapshot(cv_panel)
    chips = build_cv_context_chips(state)
    workspace = state.get("workspace") if isinstance(state, dict) else {}
    sequence_context = (
        workspace.get("sequence")
        if isinstance(workspace, dict)
        and isinstance(workspace.get("sequence"), dict)
        else {}
    )
    method = ""
    mode = state.get("mode") if isinstance(state, dict) else {}
    if isinstance(mode, dict):
        method = str(mode.get("method") or mode.get("current_mode") or "").strip()
    metadata = {
        "context_chips": chips,
        "cv_state": state,
    }
    if sequence_context.get("active"):
        metadata["sequence_context"] = dict(sequence_context)
    return build_context_snapshot(
        source="cv",
        competence="cv",
        subject_type="cv_panel",
        subject_id=method or type(cv_panel).__name__,
        project_path=_project_path_for_cv_panel(cv_panel),
        metadata=metadata,
    )


def _main_window_for_cv_panel(cv_panel: object) -> object | None:
    return getattr(cv_panel, "mw", None) or getattr(cv_panel, "main_window", None)


def _settings_manager_for_cv_panel(cv_panel: object) -> object | None:
    main_window = _main_window_for_cv_panel(cv_panel)
    settings_manager = getattr(main_window, "settings_manager", None)
    if settings_manager is not None:
        return settings_manager
    return getattr(cv_panel, "settings_manager", None)


def _project_path_for_cv_panel(cv_panel: object) -> str:
    main_window = _main_window_for_cv_panel(cv_panel)
    canvas = getattr(main_window, "canvas_controller", None)
    canonical = str(getattr(canvas, "current_project_file_path", "") or "").strip()
    if canonical:
        return canonical
    for subject in (cv_panel, main_window):
        if subject is None:
            continue
        for attr in ("current_project_path", "project_path", "save_file_path"):
            value = str(getattr(subject, attr, "") or "").strip()
            if value:
                return value
    return ""
