"""Lazy, presentation-keyed host for personal full-image CV panels."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from runtime.qt_jobs import JobStatus

from screen_selector.cv.async_ops.scheduler import CVPanelScheduledJobPort
from screen_selector.cv.panel.context_adapters import build_presentation_panel_ports
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVPanelExecutionContext,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    canvas_operation_succeeded,
)
from screen_selector.selector.application.presentation_processing_view_model import (
    PresentationProcessingViewModel,
    PresentationProcessingViewState,
)
from screen_selector.selector.ui.cv_panel import CVPanel
from screen_selector.selector.ui.image_inspection.presentation_processing_view import (
    PresentationProcessingPanelView,
)

logger = logging.getLogger(__name__)


class PresentationProcessingStack(QWidget):
    """One panel per working presentation, independent from pane count."""

    def __init__(
        self,
        *,
        main_window,
        workspace,
        presentation_controller,
        processing_controller,
        scheduler,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._main_window = main_window
        self._workspace = workspace
        self._presentations = presentation_controller
        self._processing = processing_controller
        self._view_model = PresentationProcessingViewModel(processing_controller)
        self._scheduler = scheduler
        self._panels: dict[str, CVPanel] = {}
        self._panel_views: dict[str, PresentationProcessingPanelView] = {}
        self._building: set[str] = set()
        self._embedded_hosts: dict[str, QWidget] = {}
        self._panel_enabled_state: dict[str, PresentationProcessingViewState] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        self.status_label = QLabel(self)
        self.configure_button = QPushButton(self)
        self.configure_button.clicked.connect(self.configure_active_pane)
        self.stack = QStackedWidget(self)
        self.placeholder = QLabel(self.stack)
        self.placeholder.setWordWrap(True)
        self.stack.addWidget(self.placeholder)
        root.addWidget(self.status_label)
        root.addWidget(self.configure_button)
        root.addWidget(self.stack, 1)

        workspace.active_pane_changed.connect(self._show_for_pane)
        pane_attached = getattr(workspace, "pane_attached", None)
        if pane_attached is None:
            pane_attached = workspace.pane_added
        pane_detached = getattr(workspace, "pane_detached", None)
        if pane_detached is None:
            pane_detached = workspace.pane_removed
        pane_attached.connect(self._attach_pane)
        pane_detached.connect(self._on_pane_removed)
        workspace_committed = getattr(workspace, "workspace_committed", None)
        if workspace_committed is not None:
            workspace_committed.connect(self._on_workspace_committed)
        presentation_controller.assignment_changed.connect(
            lambda pane_id, _presentation_id: self._on_assignment_changed(pane_id)
        )
        presentation_controller.presentation_updated.connect(
            lambda _spec: self._refresh_all_pane_buttons()
        )
        presentation_controller.frame_changed.connect(
            lambda _presentation_id, _frame: self._refresh_all_pane_buttons()
        )
        presentation_controller.presentation_removed.connect(self._remove_panel)
        processing_controller.processing_state_changed.connect(
            lambda presentation_id, _state: self._sync_panel_enabled(presentation_id)
        )
        scheduler.owner_running_changed.connect(
            self._on_scheduler_owner_running_changed
        )
        for pane in workspace.panes():
            self._attach_pane(pane)
        self.retranslate_ui()
        self._show_for_pane(workspace.active_pane())

    def retranslate_ui(self) -> None:
        self.configure_button.setText(self.tr("Настроить обработку"))
        self.placeholder.setText(
            self.tr(
                "Выберите рабочее представление или создайте его из активного изображения."
            )
        )
        for presentation_id, panel in tuple(self._panels.items()):
            panel.retranslate_ui()
            panel_view = self._panel_views.get(presentation_id)
            if panel_view is not None:
                panel_view.retranslate_ui()
        self._refresh_all_pane_buttons()

    def panel_for(self, presentation_id: str, *, create: bool = False):
        normalized = str(presentation_id or "")
        panel = self._panels.get(normalized)
        if panel is None and create:
            panel = self._create_panel(normalized)
        return panel

    def configure_active_pane(self) -> None:
        self.configure_pane(self._workspace.active_pane().pane_id)

    def can_configure_pane(self, pane_id: str) -> bool:
        presentation_id = self._presentations.assignment(pane_id)
        spec = self._presentations.spec(presentation_id)
        return bool(
            spec is not None
            and (
                (spec.kind is CanvasPresentationKind.FROZEN_INSPECTION and bool(spec.provenance.get("case_id")))
                or
                spec.kind is CanvasPresentationKind.PROCESSED_RASTER
                or self._processing.can_create_working_copy(presentation_id)
            )
        )

    def configure_pane(self, pane_id: str):
        """Reuse the pane editor, or return frozen results to their variant."""
        spec = self._presentations.spec(self._presentations.assignment(pane_id))
        if spec is not None and spec.kind is CanvasPresentationKind.FROZEN_INSPECTION:
            ensure_capture_ui = getattr(self._main_window, "ensure_capture_ui", None)
            if callable(ensure_capture_ui):
                ensure_capture_ui(show=False)
            main_panel = getattr(self._main_window, "cv_panel_widget", None)
            lab = getattr(getattr(main_panel, "pipeline_editor", None), "variant_lab", None)
            if lab is None:
                self.status_label.setText(self.tr("Редактор вариантов недоступен."))
                return None
            try:
                editor = lab.edit_inspection(spec.provenance)
            except ValueError as exc:
                self.status_label.setText(str(exc))
                return None
            self._main_window.capture_tabs.setCurrentWidget(self._main_window.cv_panel_scroll)
            dock = getattr(self._main_window, "capture_dock", None)
            if dock is not None:
                dock.show()
                dock.raise_()
            self._main_window.cv_panel_scroll.ensureWidgetVisible(main_panel.pipeline_stage, 0, 0)
            main_panel.pipeline_stage_scroll.ensureWidgetVisible(lab.toggle, 0, 0)
            return editor
        return self.ensure_editor_for_pane(pane_id, create_working_copy=True)

    def ensure_editor_for_pane(
        self,
        pane_id: str,
        *,
        create_working_copy: bool = False,
    ):
        presentation_id = self._presentations.assignment(pane_id)
        spec = self._presentations.spec(presentation_id)
        if spec is None:
            logger.warning(
                "Presentation CV configure ignored: pane=%s has no presentation",
                pane_id,
            )
            return None
        logger.info(
            "Presentation CV configure requested: pane=%s presentation=%s kind=%s",
            pane_id,
            presentation_id,
            spec.kind.value,
        )
        if spec.kind is not CanvasPresentationKind.PROCESSED_RASTER:
            if not create_working_copy:
                return None
            if not self._processing.can_create_working_copy(presentation_id):
                logger.warning(
                    "Presentation CV configure is unavailable for kind=%s pane=%s",
                    spec.kind.value,
                    pane_id,
                )
                return None
            spec = self._processing.create_working_copy(
                pane_id=pane_id,
                input_presentation_id=presentation_id,
                label=f"Working {len(self._panels) + 1}",
            )
        activated = self._workspace.activate_pane(pane_id)
        activation_succeeded = canvas_operation_succeeded(activated)
        if not activation_succeeded:
            logger.warning(
                "Presentation CV editor prepared without canvas activation: "
                "pane=%s presentation=%s",
                pane_id,
                spec.presentation_id,
            )
        panel = self.panel_for(spec.presentation_id, create=True)
        if panel.parentWidget() is self.stack:
            self.stack.setCurrentWidget(panel)
        self._refresh_active()
        logger.info(
            "Presentation CV editor prepared: pane=%s presentation=%s "
            "canvas_activated=%s",
            pane_id,
            spec.presentation_id,
            activation_succeeded,
        )
        return panel

    def mount_editor_for_pane(self, pane_id: str, host: QWidget):
        """Mount the pane's existing CV editor into its settings dialog."""

        panel = self.ensure_editor_for_pane(
            pane_id,
            create_working_copy=False,
        )
        if panel is None:
            self.release_editor_host(host)
            return None
        presentation_id = self._presentations.assignment(pane_id)
        current_host = self._embedded_hosts.get(presentation_id)
        if current_host is not None and current_host is not host:
            self.release_editor_host(current_host)
        self.release_editor_host(host, except_panel=panel)
        if panel.parentWidget() is not host:
            if self.stack.indexOf(panel) >= 0:
                self.stack.removeWidget(panel)
            panel.setParent(host)
            host.layout().addWidget(
                panel,
                0,
                Qt.AlignmentFlag.AlignTop,
            )
        self._embedded_hosts[presentation_id] = host
        panel.show()
        self._sync_panel_enabled(presentation_id)
        logger.info(
            "Presentation CV editor mounted: pane=%s presentation=%s host=%s",
            pane_id,
            presentation_id,
            host.objectName(),
        )
        return panel

    def release_editor_host(
        self,
        host: QWidget,
        *,
        except_panel: CVPanel | None = None,
    ) -> None:
        """Return editors from a closing dialog to the hidden parking stack."""

        for presentation_id, mounted_host in tuple(self._embedded_hosts.items()):
            panel = self._panels.get(presentation_id)
            if mounted_host is not host or panel is None or panel is except_panel:
                continue
            if host.layout() is not None:
                host.layout().removeWidget(panel)
            panel.hide()
            self.stack.addWidget(panel)
            self._embedded_hosts.pop(presentation_id, None)
            logger.info(
                "Presentation CV editor unmounted: presentation=%s host=%s",
                presentation_id,
                host.objectName(),
            )

    def _create_panel(self, presentation_id: str) -> CVPanel:
        spec = self._presentations.spec(presentation_id)
        if spec is None or spec.kind is not CanvasPresentationKind.PROCESSED_RASTER:
            raise ValueError("personal CV panel requires processed_raster presentation")
        state = self._processing.processing_state(presentation_id)
        input_frame = self._presentations.frame(state.input_presentation_id)
        if input_frame is None:
            raise RuntimeError("working presentation input is unavailable")
        owner_id = f"presentation:{presentation_id}"
        token = CVExecutionContextToken(
            owner_id=owner_id,
            source_revision=input_frame.source_revision,
            context_revision=input_frame.context_revision,
            request_revision=0,
            presentation_id=presentation_id,
            material_revision=input_frame.material_revision,
        )
        context = CVPanelExecutionContext.presentation_full_image(
            owner_id=owner_id,
            context_token=token,
            settings_snapshot=self._settings_snapshot(),
        )
        jobs = CVPanelScheduledJobPort(
            self._scheduler,
            owner_id=owner_id,
            on_submit=lambda _request, presentation_id=presentation_id: self._processing.mark_queued(
                presentation_id,
                _request.execution_recipe_hash,
            ),
            on_finished=lambda result, presentation_id=presentation_id: self._job_finished(
                presentation_id,
                result,
            ),
            manage_panel_controls=False,
        )
        self._building.add(presentation_id)
        ports = build_presentation_panel_ports(
            context=context,
            input_provider=lambda presentation_id=presentation_id: self._processing.input_snapshot(
                presentation_id
            ),
            state=state.draft_recipe,
            result_callback=lambda result, presentation_id=presentation_id: self._accept_result(
                presentation_id,
                result,
            ),
            state_callback=lambda draft, presentation_id=presentation_id: self._save_draft(
                presentation_id,
                draft,
            ),
            jobs=jobs,
        )
        try:
            panel = CVPanel(
                self._main_window,
                execution_context=context,
                context_ports=ports,
            )
        finally:
            self._building.discard(presentation_id)
        panel.setObjectName(f"presentationCvPanel_{presentation_id}")
        registrar = getattr(
            self._main_window,
            "_register_presentation_history",
            None,
        )
        if callable(registrar):
            try:
                registrar(panel, presentation_id=presentation_id)
            except Exception:
                # Unified history is an enhancement of the editor, not a
                # prerequisite for opening per-presentation CV settings.  A
                # snapshot containing an unsupported value must not strand
                # the newly created panel outside the stack.
                logger.exception(
                    "Presentation CV history registration failed; editor "
                    "remains available: presentation=%s",
                    presentation_id,
                )
        panel_view = PresentationProcessingPanelView(panel)
        self._panels[presentation_id] = panel
        self._panel_views[presentation_id] = panel_view
        self.stack.addWidget(panel)
        panel.apply_btn.pressed.connect(
            lambda presentation_id=presentation_id: self._log_apply_pressed(
                presentation_id
            )
        )
        self._sync_panel_enabled(presentation_id)
        logger.info(
            "Presentation CV panel created: presentation=%s owner=%s",
            presentation_id,
            owner_id,
        )
        return panel

    def _accept_result(self, presentation_id: str, result) -> None:
        try:
            accepted = self._processing.accept_worker_result(
                presentation_id,
                result,
            )
        except Exception as exc:
            logger.exception(
                "Presentation CV result handling failed: presentation=%s",
                presentation_id,
            )
            self._processing.mark_job_failed(
                presentation_id,
                stale=False,
                message=str(exc) or "Presentation CV result handling failed.",
            )
            accepted = False
        else:
            if not accepted:
                self._processing.mark_job_failed(
                    presentation_id,
                    stale=False,
                    message=(
                        "Presentation CV result was rejected because its owner, "
                        "recipe, source revision, or payload is no longer valid."
                    ),
                )
        self._sync_panel_enabled(presentation_id)
        logger.info(
            "Presentation CV result handled: presentation=%s accepted=%s",
            presentation_id,
            bool(accepted),
        )

    def _job_finished(self, presentation_id: str, result) -> None:
        if result.status is JobStatus.SUCCEEDED:
            logger.info(
                "Presentation CV job finished: presentation=%s status=%s",
                presentation_id,
                result.status.value,
            )
        else:
            error = getattr(result, "error", None)
            self._processing.mark_job_failed(
                presentation_id,
                stale=result.status is JobStatus.STALE,
                message=str(getattr(error, "message", "") or result.status.value),
            )
            logger.warning(
                "Presentation CV job finished: presentation=%s status=%s error=%s",
                presentation_id,
                result.status.value,
                str(getattr(error, "message", "") or ""),
            )
        # The scheduler emits owner_running_changed(False) only after it has
        # cleared the lane.  That event is the sole idle transition for the UI.

    def _on_scheduler_owner_running_changed(
        self,
        owner_id: str,
        _running: bool,
    ) -> None:
        prefix = "presentation:"
        normalized = str(owner_id or "")
        if normalized.startswith(prefix):
            self._sync_panel_enabled(normalized[len(prefix) :])

    def _save_draft(self, presentation_id: str, draft) -> None:
        if presentation_id in self._building:
            return
        self._processing.update_draft(presentation_id, draft)
        self._sync_panel_enabled(presentation_id)

    def _log_apply_pressed(self, presentation_id: str) -> None:
        state = self._processing.processing_state(presentation_id)
        panel = self._panels.get(presentation_id)
        logger.info(
            "Presentation CV apply pressed: presentation=%s enabled=%s "
            "processing_status=%s state_revision=%s ui_mode=%s "
            "single_method=%s blocker=%s",
            presentation_id,
            bool(panel is not None and panel.apply_btn.isEnabled()),
            state.status.value,
            state.state_revision,
            state.draft_recipe.get("ui_mode", ""),
            state.draft_recipe.get("single_method", ""),
            self._processing.run_blocker(presentation_id),
        )

    def _attach_pane(self, pane) -> None:
        pane.set_presentation_processing_enabled(True)
        pane.configure_cv_requested.connect(self.configure_pane)
        self._sync_pane_configure_button(pane.pane_id)
        logger.info("Presentation CV controls attached: pane=%s", pane.pane_id)

    def _on_pane_removed(self, _pane_id: str) -> None:
        logger.info("Presentation CV pane removed: pane=%s", _pane_id)
        QTimer.singleShot(0, self._processing.cleanup_orphans)
        self._refresh_active()

    def _on_workspace_committed(self, _envelope: object) -> None:
        self._refresh_all_pane_buttons()
        self._show_for_pane(self._workspace.active_pane())
        QTimer.singleShot(0, self._processing.cleanup_orphans)

    def _on_assignment_changed(self, pane_id: str) -> None:
        logger.info(
            "Presentation CV pane assignment changed: pane=%s presentation=%s",
            pane_id,
            self._presentations.assignment(pane_id),
        )
        self._sync_pane_configure_button(pane_id)
        if pane_id == self._workspace.active_pane().pane_id:
            self._refresh_active()
        QTimer.singleShot(0, self._processing.cleanup_orphans)

    def _show_for_pane(self, pane) -> None:
        presentation_id = self._presentations.assignment(pane.pane_id)
        spec = self._presentations.spec(presentation_id)
        if spec is not None and spec.kind is CanvasPresentationKind.PROCESSED_RASTER:
            panel = self.panel_for(presentation_id)
            if panel is not None:
                if panel.parentWidget() is self.stack:
                    self.stack.setCurrentWidget(panel)
                self._sync_panel_enabled(presentation_id)
        else:
            self.stack.setCurrentWidget(self.placeholder)
        self._refresh_active()

    def _refresh_active(self) -> None:
        pane = self._workspace.active_pane()
        presentation_id = self._presentations.assignment(pane.pane_id)
        spec = self._presentations.spec(presentation_id)
        if spec is None:
            self.status_label.setText(self.tr("Представление недоступно"))
            self.configure_button.setEnabled(False)
            pane_button = getattr(pane, "configure_cv_button", None)
            if pane_button is not None:
                pane_button.setEnabled(False)
            return
        self.status_label.setText(
            f"{spec.label} · {self._presentation_status_text(spec.status.value)}"
        )
        self.configure_button.setEnabled(self.can_configure_pane(pane.pane_id))
        self._sync_pane_configure_button(pane.pane_id)
        if spec.kind is CanvasPresentationKind.PROCESSED_RASTER:
            self._sync_panel_enabled(presentation_id)

    def _presentation_status_text(self, status: str) -> str:
        if status == "loading":
            return self.tr("Загрузка")
        if status == "ready":
            return self.tr("Готово")
        if status == "stale":
            return self.tr("Устарело")
        if status == "invalid":
            return self.tr("Недопустимо")
        if status == "error":
            return self.tr("Ошибка")
        if status == "unavailable":
            return self.tr("Недоступно")
        return status

    def _refresh_all_pane_buttons(self) -> None:
        for pane in self._workspace.panes():
            self._sync_pane_configure_button(pane.pane_id)
        self._refresh_active()

    def _sync_pane_configure_button(self, pane_id: str) -> None:
        pane = self._workspace.pane(pane_id)
        if pane is None:
            return
        button = getattr(pane, "configure_cv_button", None)
        if button is None:
            return
        enabled = self.can_configure_pane(pane_id)
        button.setEnabled(enabled)
        spec = self._presentations.spec(self._presentations.assignment(pane_id))
        if spec is not None and spec.kind is CanvasPresentationKind.FROZEN_INSPECTION:
            button.setToolTip(self.tr("Редактировать вариант в основной панели компьютерного зрения"))
            return
        button.setToolTip(
            self.tr("Настроить отдельную схему обработки для этого представления")
            if enabled
            else self.tr(
                "Обработка доступна для исходного изображения и рабочих растровых представлений"
            )
        )

    def _sync_panel_enabled(self, presentation_id: str) -> None:
        panel = self._panels.get(presentation_id)
        panel_view = self._panel_views.get(presentation_id)
        if panel is None or panel_view is None:
            return
        running = panel.context_ports.jobs.is_running
        view_state = self._view_model.state_for(
            presentation_id,
            scheduler_running=running,
        )
        if self._panel_enabled_state.get(presentation_id) != view_state:
            panel_view.apply_state(view_state)
            processing = self._processing.processing_state(presentation_id)
            spec = self._presentations.spec(presentation_id)
            frame = self._presentations.frame(presentation_id)
            logger.info(
                "Presentation CV apply availability changed: presentation=%s "
                "enabled=%s running=%s blocker=%s processing_status=%s "
                "spec_status=%s frame_status=%s",
                presentation_id,
                view_state.can_apply,
                view_state.running,
                view_state.blocker or "none",
                processing.status.value,
                getattr(getattr(spec, "status", None), "value", ""),
                getattr(getattr(frame, "status", None), "value", ""),
            )
            self._panel_enabled_state[presentation_id] = view_state

    def view_state(
        self, presentation_id: str
    ) -> PresentationProcessingViewState | None:
        """Expose the rendered state without exposing mutable widget state."""

        return self._panel_enabled_state.get(str(presentation_id or ""))

    def _remove_panel(self, presentation_id: str) -> None:
        normalized = str(presentation_id or "")
        self._embedded_hosts.pop(normalized, None)
        self._panel_enabled_state.pop(normalized, None)
        self._panel_views.pop(normalized, None)
        panel = self._panels.pop(normalized, None)
        if panel is None:
            return
        self.stack.removeWidget(panel)
        panel.shutdown()
        panel.deleteLater()
        logger.info("Presentation CV panel removed: presentation=%s", normalized)
        self._refresh_active()

    def _settings_snapshot(self) -> dict:
        settings = getattr(self._main_window, "settings_manager", None)
        getter = getattr(settings, "get_all_settings", None)
        if not callable(getter):
            getter = getattr(settings, "get_all", None)
        payload = getter() if callable(getter) else {}
        return dict(payload or {})
