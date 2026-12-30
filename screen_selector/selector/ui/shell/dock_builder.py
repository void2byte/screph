from uuid import uuid4

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFrame,
    QScrollArea,
    QSizePolicy,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from application_plugins.workspace_ui import WorkspaceSurface, gated_surface
from screen_selector.capture.widget import ScreenCaptureWidget
from screen_selector.cv.action_consumer.ui import ActionCvReviewPanel
from screen_selector.selector.ui.cv_panel import CVPanel
from screen_selector.selector.ui.feature_assets_review_widget import (
    FeatureAssetsReviewWidget,
)
from ui_common.scroll_area import install_scroll_area_content_guard


def _bind_timeline_preview_width(timeline, info_scroll) -> None:
    """Supply presentation geometry without giving Capture an Inspector owner."""
    setter = getattr(timeline, "set_hover_preview_width_provider", None)
    if callable(setter):
        setter(info_scroll.viewport().width)


class DockBuilder:
    def build(self, mw) -> tuple[WorkspaceSurface, ...]:
        from application_test_lab.context_help import DemoHelpButton
        mw.tools_dock = QDockWidget(mw)
        try:
            mw.tools_dock.setObjectName("tools_dock")
        except Exception:
            pass

        # Mount each empty surface in its final parent. Reparenting a populated
        # dock makes Qt propagate style and parent changes through every page.
        tools_host = QWidget(mw.tools_dock)
        tools_host.setObjectName("selectorToolsHost")
        tools_surface = gated_surface(
            "selector.tools", tools_host, dock=mw.tools_dock,
            get_title=mw.tools_dock.windowTitle, set_title=mw.tools_dock.setWindowTitle,
        )
        tools_scroll = QScrollArea(tools_host)
        tools_scroll.setWidget(mw.tools_panel)
        tools_scroll.setWidgetResizable(True)
        tools_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tools_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        install_scroll_area_content_guard(
            tools_scroll,
            mw.tools_panel,
            preserve_vertical=True,
            fixed_width=mw.tools_panel.BTN_WIDTH_L + mw.tools_panel.PANEL_WIDTH_EXTRA,
        )
        try:
            tools_scroll.setFrameShape(QFrame.Shape.NoFrame)
        except Exception:
            pass
        mw.tools_scroll = tools_scroll

        # File commands and the project name stay above the scrolled tools,
        # so a short dock never hides Open and Save.
        tools_host_layout = QVBoxLayout(tools_host)
        tools_host_layout.setContentsMargins(0, 0, 0, 0)
        tools_host_layout.setSpacing(0)
        margin = mw.tools_panel.PANEL_MARGIN
        project_bar_row = QVBoxLayout()
        project_bar_row.setContentsMargins(margin, margin, margin, margin)
        project_bar_row.addWidget(mw.tools_panel.take_project_bar())
        tools_host_layout.addLayout(project_bar_row)
        project_bar_edge = QFrame(tools_host)
        project_bar_edge.setObjectName("selectorToolsProjectBarEdge")
        project_bar_edge.setFrameShape(QFrame.Shape.HLine)
        project_bar_edge.setFrameShadow(QFrame.Shadow.Sunken)
        tools_host_layout.addWidget(project_bar_edge)
        tools_host_layout.addWidget(tools_scroll, 1)

        mw.tools_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        try:
            if hasattr(mw.tools_panel, "refresh_scroll_content_size"):
                mw.tools_panel.refresh_scroll_content_size()
            tools_scroll.setMinimumWidth(
                mw.tools_panel.sizeHint().width()
                + tools_scroll.verticalScrollBar().sizeHint().width()
                + 2
            )
            # Closable keeps the dock's view action enabled: Qt disables it
            # otherwise, and the menu item, its shortcut and the panel switch
            # could not hide the dock. The custom title bar has no close button.
            mw.tools_dock.setFeatures(
                QDockWidget.DockWidgetFeature.DockWidgetClosable
                | QDockWidget.DockWidgetFeature.DockWidgetMovable
                | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            )
        except Exception:
            pass
        mw.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, mw.tools_dock)
        from .tools_dock_title_bar import ToolsDockTitleBar

        mw.tools_dock_title_bar = ToolsDockTitleBar(
            mw.tools_dock, settings_manager=mw.settings_manager
        )
        mw.canvas_help_button = mw.tools_dock_title_bar.demo_help_button
        mw.tools_dock.setTitleBarWidget(mw.tools_dock_title_bar)

        mw.info_dock = QDockWidget(QCoreApplication.translate('SelectorDockBuilder', "Информация"), mw)
        try:
            mw.info_dock.setObjectName("info_dock")
        except Exception:
            pass
        info_scroll = QScrollArea(mw)
        info_scroll.setWidgetResizable(True)
        info_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        info_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # MainInfoPanelView owns its content-derived minimum height. A second
        # preferred-size guard competes with it when tabs differ in size,
        # repeatedly toggling the scrollbar and starving native GTK redraws.
        try:
            info_scroll.setFrameShape(QFrame.Shape.NoFrame)
        except Exception:
            pass
        mw.info_panel_scroll = info_scroll
        from .info_dock_tabs import InfoDockTabs

        mw.info_dock_tabs = InfoDockTabs(mw.info_dock, info_scroll)
        # The adjacent chat page is independent of inspector visibility.
        inspector_surface = gated_surface(
            "selector.inspector", info_scroll, layout=info_scroll.parentWidget().layout(),
            get_title=mw.info_dock.windowTitle, set_title=mw.info_dock.setWindowTitle,
        )
        info_scroll.setWidget(mw.info_panel_widget)
        mw.info_panel_widget.opened_by_command.connect(mw.info_dock_tabs.show_information)
        mw.info_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        mw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, mw.info_dock)

        capture_dock = QDockWidget(QCoreApplication.translate('SelectorDockBuilder', "Работа с изображениями"), mw)
        capture_dock.setObjectName("capture_dock")
        mw.capture_container = QWidget(capture_dock)
        image_surface = gated_surface(
            "selector.image_work", mw.capture_container, dock=capture_dock,
            get_title=capture_dock.windowTitle, set_title=capture_dock.setWindowTitle,
        )
        mw.capture_layout = QVBoxLayout(mw.capture_container)
        mw.capture_layout.setContentsMargins(5, 5, 5, 5)
        mw.capture_timeline_host = QWidget(mw.capture_container)
        mw.capture_timeline_host.setObjectName("capture_shared_timeline_host")
        mw.capture_timeline_host.setProperty(
            "capture_timeline_controls_variant", "full"
        )
        mw.capture_timeline_host.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Maximum,
        )
        mw.capture_timeline_layout = QVBoxLayout(mw.capture_timeline_host)
        mw.capture_timeline_layout.setContentsMargins(0, 0, 0, 0)
        mw.capture_timeline_layout.setSpacing(0)
        mw.capture_layout.addWidget(mw.capture_timeline_host)
        mw.capture_tabs = QTabWidget(mw.capture_container)
        mw.capture_layout.addWidget(mw.capture_tabs, 1)
        settings_manager = getattr(mw, "settings_manager", None)
        mw.screen_capture_widget = ScreenCaptureWidget(
            mw.translation_manager,
            settings_manager=settings_manager,
        )
        from screen_selector.selector.application.camera_calibration_workspace import CameraCalibrationWorkspace
        mw.camera_calibration_workspace = CameraCalibrationWorkspace(
            mw, mw.screen_capture_widget,
            mw.screen_capture_widget.controller.view.ui_manager.source_panel,
        )
        from screen_selector.selector.application.action_recording_workspace import ActionRecordingWorkspace
        mw.action_recording_workspace = ActionRecordingWorkspace(
            mw, mw.screen_capture_widget,
            mw.screen_capture_widget.controller.view.ui_manager.source_panel,
        )
        mount_capture_timeline = getattr(
            mw.screen_capture_widget,
            "mount_timeline_presentation",
            None,
        )
        if callable(mount_capture_timeline):
            timeline = mount_capture_timeline(mw.capture_timeline_host)
            _bind_timeline_preview_width(timeline, info_scroll)
        mw.screen_capture_widget.timeline_presentation_host_changed.connect(
            lambda host: _bind_timeline_preview_width(host, info_scroll)
        )
        mw.screen_capture_widget.storage_settings_requested.connect(
            lambda: mw.open_related_settings("storage")
        )
        from screen_selector.cv.providers import (
            build_default_temporal_provider_registry,
            build_temporal_provider_registry,
        )
        from screen_selector.cv.result_store.paths import get_cv_results_dir
        from screen_selector.cv.result_store.temporal_store import (
            TemporalRunStoreService,
        )
        from screen_selector.cv.temporal.contracts import TemporalProjectBinding
        from screen_selector.cv.temporal.project_query import (
            ProjectBoundTemporalRunQueryService,
        )
        from screen_selector.cv.temporal.service import TemporalRunService
        from screen_selector.selector.application.temporal_markup_service import (
            TemporalMarkupProjectOwner,
        )

        mw.capture_temporal_source_service = (
            mw.screen_capture_widget.temporal_source_service
        )
        mw.temporal_run_store_service = TemporalRunStoreService(
            get_cv_results_dir() / "temporal"
        )
        mw.temporal_run_service = TemporalRunService(mw.temporal_run_store_service)
        from functools import partial
        from runtime.ml.sequence_environment import SequenceModelEnvironment
        sequence_models = SequenceModelEnvironment(settings_manager=settings_manager)
        mw.temporal_provider_registry = build_default_temporal_provider_registry(
            sequence_model_environment=sequence_models)
        mw.temporal_provider_registry_builder = partial(
            build_temporal_provider_registry, sequence_model_environment=sequence_models)
        unsaved_project_ref = f"unsaved-project:{uuid4().hex}"

        def _temporal_project_context() -> TemporalProjectBinding:
            canvas = getattr(mw, "canvas_controller", None)
            registry = getattr(mw, "undo_context_registry", None)
            generation = int(
                getattr(
                    registry,
                    "project_generation",
                    getattr(canvas, "_project_generation", 0),
                )
                or 0
            )
            project_path = str(
                getattr(canvas, "current_project_file_path", "") or ""
            ).strip()
            project_ref = project_path or unsaved_project_ref
            return TemporalProjectBinding(project_ref, generation)

        mw.temporal_project_context_provider = _temporal_project_context
        mw.temporal_markup_project_owner = TemporalMarkupProjectOwner()

        def _temporal_markup_service():
            canvas = getattr(mw, "canvas_controller", None)
            project_path = str(
                getattr(canvas, "current_project_file_path", "") or ""
            ).strip()
            binding = mw.temporal_project_context_provider()
            return mw.temporal_markup_project_owner.resolve(
                project_path,
                project_generation=binding.project_generation,
                project_history=getattr(mw, "project_undo_service", None),
                element_lookup=lambda element_id: mw.canvas_controller.elements_cache.get(element_id),
            )

        mw.temporal_markup_service_provider = _temporal_markup_service
        mw.temporal_project_run_query_service = ProjectBoundTemporalRunQueryService(
            mw.temporal_run_store_service.query_service(),
            mw.temporal_project_context_provider,
        )
        mw.capture_tabs.addTab(mw.screen_capture_widget, QCoreApplication.translate('SelectorDockBuilder', "Захват"))

        scheduler = getattr(mw, "cv_execution_scheduler", None)
        if scheduler is None:
            mw.cv_panel_widget = CVPanel(mw)
        else:
            from screen_selector.cv.async_ops.scheduler import CVPanelScheduledJobPort
            from screen_selector.cv.panel.context_adapters import (
                build_main_panel_execution_context,
                build_main_panel_ports,
            )

            main_context = build_main_panel_execution_context(mw)
            main_ports = build_main_panel_ports(mw, main_context)
            main_ports.jobs = CVPanelScheduledJobPort(
                scheduler,
                owner_id=main_context.owner_id,
            )
            mw.cv_panel_widget = CVPanel(
                mw,
                execution_context=main_context,
                context_ports=main_ports,
            )
        roi_router = getattr(mw, "canvas_roi_source_router", None)
        bind_roi_panel = getattr(roi_router, "bind_panel", None)
        if callable(bind_roi_panel):
            bind_roi_panel(mw.cv_panel_widget)
        from screen_selector.selector.ui.canvas.widgets.cv_compute_prompt import (CanvasCVComputePrompt)
        from screen_selector.selector.application.deferred_cv_binding import (
            DeferredCVBindingController,
        )

        mw.canvas_cv_compute_prompt = CanvasCVComputePrompt(mw, mw.cv_panel_widget)
        mw.deferred_cv_binding = DeferredCVBindingController(mw, mw.cv_panel_widget)
        from ai_agent.activity import agent_action_running
        from screen_selector.selector.ui.canvas.widgets.cv_settings_overlay import CanvasCVSettings

        mw.canvas_cv_settings = CanvasCVSettings(
            mw, mw.cv_panel_widget, agent_acting=agent_action_running)
        mw.cv_panel_scroll = QScrollArea(mw.capture_container)
        mw.cv_panel_scroll.setObjectName("selectorRoiAnalysisScroll")
        mw.cv_panel_scroll.setMinimumSize(0, 0)
        mw.cv_panel_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Ignored,
        )
        mw.cv_panel_scroll.setWidgetResizable(True)
        mw.cv_panel_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        mw.cv_panel_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        mw.cv_panel_scroll.setWidget(mw.cv_panel_widget)
        install_scroll_area_content_guard(
            mw.cv_panel_scroll,
            mw.cv_panel_widget,
        )
        mw.cv_panel_widget.cv_columns_splitter.follow_viewport(mw.cv_panel_scroll.viewport())
        mw.capture_tabs.addTab(
            mw.cv_panel_scroll,
            QCoreApplication.translate("SelectorDockBuilder", "Компьютерное зрение"),
        )
        for page, topic in ((mw.screen_capture_widget, "capture"), (mw.cv_panel_scroll, "processing")):
            button = DemoHelpButton(topic, settings_manager, mw.capture_tabs)
            mw.capture_tabs.tabBar().setTabButton(
                mw.capture_tabs.indexOf(page), QTabBar.ButtonPosition.RightSide, button)

        from screen_selector.cv.sequences.adapters import (
            CaptureSequenceContextAdapter,
            SequenceAgentContextAdapter,
            SequenceCanvasPresentationAdapter,
            SequenceCVAuthoringAdapter,
            SequenceEvidenceHandoffAdapter,
            SequenceExperimentAdapter,
            SequenceNamedArtifactAdapter,
            SequenceQualificationAdapter,
            SequenceResultQueryAdapter,
            SequenceTrackingReviewAdapter,
        )
        from screen_selector.cv.temporal.export import (
            TemporalArtifactExportService,
        )
        from screen_selector.cv.sequences.adapters.timeline import (
            SequenceTimelineAdapter,
        )
        from screen_selector.cv.sequences.application import (
            SequenceWorkspaceViewModel,
        )
        from screen_selector.cv.tracking import (
            TemporalTrackingReviewQueryAdapter,
            TrackQualityProjectionService,
            TrackingCandidateQueryService,
        )
        from screen_selector.cv.sequences.ui import SequenceWorkspace
        from screen_selector.selector.persistence.sequence_experiment_artifacts import (
            SelectorSequenceExperimentPersistenceAdapter,
        )
        from screen_selector.selector.persistence.quality_record_artifacts import (
            SelectorProjectQualityRecordReader,
        )
        from screen_selector.selector.persistence.temporal_tracking_review import (
            SelectorTemporalTrackingReviewPort,
        )
        from screen_selector.selector.persistence.named_graph_artifacts import (
            SelectorProjectNamedGraphArtifactPort,
        )

        def _sequence_project_ref() -> str:
            return mw.temporal_project_context_provider().project_ref

        def _sequence_project_revision() -> int:
            return mw.temporal_project_context_provider().project_generation

        def _capture_call(name: str, default):
            callback = getattr(mw.screen_capture_widget, name, None)
            return callback() if callable(callback) else default

        def _freeze_sequence_range(start_frame: int, end_frame: int):
            freezer = getattr(
                mw.capture_temporal_source_service,
                "freeze_range",
                None,
            )
            if not callable(freezer):
                raise RuntimeError(
                    "Capture temporal source does not support frozen ranges."
                )
            return freezer(start_frame, end_frame)

        mw.sequence_context_adapter = CaptureSequenceContextAdapter(
            project_ref=_sequence_project_ref,
            project_revision=_sequence_project_revision,
            timeline_state=mw.capture_temporal_source_service.revision_snapshot,
            frame_count=lambda: int(_capture_call("get_frame_count", 0)),
            current_frame=lambda: int(_capture_call("get_current_frame_number", 0)),
            freeze_range=_freeze_sequence_range,
        )
        sequence_temporal_query = mw.temporal_project_run_query_service
        mw.sequence_result_query_adapter = SequenceResultQueryAdapter(
            sequence_temporal_query,
            require_output_schema_presentation=True,
        )
        mw.sequence_evidence_handoff_adapter = SequenceEvidenceHandoffAdapter(
            mw.sequence_result_query_adapter,
            TemporalArtifactExportService(sequence_temporal_query),
        )
        sequence_data_manager = getattr(
            getattr(mw, "canvas_controller", None),
            "data_manager",
            None,
        )
        mw.sequence_experiment_persistence_adapter = (
            SelectorSequenceExperimentPersistenceAdapter(
                sequence_data_manager,
                current_project_ref=_sequence_project_ref,
            )
            if sequence_data_manager is not None
            else None
        )
        mw.sequence_quality_record_reader = (
            SelectorProjectQualityRecordReader(sequence_data_manager)
            if sequence_data_manager is not None
            else None
        )
        mw.sequence_qualification_adapter = (
            SequenceQualificationAdapter(
                mw.sequence_quality_record_reader,
            )
            if mw.sequence_quality_record_reader is not None
            else None
        )
        mw.sequence_tracking_review_port = (
            SelectorTemporalTrackingReviewPort(sequence_data_manager)
            if sequence_data_manager is not None
            else None
        )

        def _sequence_current_asset_revisions(context):
            snapshot = _freeze_sequence_range(
                context.scope.start_frame,
                context.scope.end_frame,
            )
            if (
                snapshot.timeline_id != context.timeline_id
                or snapshot.timeline_revision != context.timeline_revision
            ):
                raise RuntimeError(
                    "Capture timeline changed before tracking review command."
                )
            expected_count = context.scope.end_frame - context.scope.start_frame + 1
            if len(snapshot.entries) != expected_count:
                raise RuntimeError(
                    "Capture range changed before tracking review command."
                )
            revisions = {}
            for entry in snapshot.entries:
                asset_id = entry.source_frame_ref.asset_id
                revision_id = entry.source_frame_ref.asset_revision_id
                previous = revisions.get(asset_id)
                if previous is not None and previous != revision_id:
                    raise RuntimeError(
                        "Capture range contains conflicting asset revisions."
                    )
                revisions[asset_id] = revision_id
            return revisions

        mw.sequence_tracking_review_adapter = (
            SequenceTrackingReviewAdapter(
                query_service=sequence_temporal_query,
                review_owner=mw.sequence_tracking_review_port,
                markup_service=mw.temporal_markup_service_provider,
                project_binding=mw.temporal_project_context_provider,
                current_revisions=_sequence_current_asset_revisions,
            )
            if mw.sequence_tracking_review_port is not None
            else None
        )
        panel_context_ports = getattr(
            mw.cv_panel_widget,
            "context_ports",
            None,
        )
        recipe_port = getattr(panel_context_ports, "recipe", None)
        if sequence_data_manager is not None and recipe_port is not None:
            bind_graph_owner = getattr(
                recipe_port,
                "bind_named_graph_artifact_owner",
                None,
            )
            if callable(bind_graph_owner):
                bind_graph_owner(
                    SelectorProjectNamedGraphArtifactPort(sequence_data_manager)
                )
        list_compiled_artifacts = getattr(
            recipe_port,
            "list_compiled_artifacts",
            None,
        )
        capture_compiled_artifact = getattr(
            recipe_port,
            "capture_compiled_artifact",
            None,
        )
        mw.sequence_named_artifact_adapter = (
            SequenceNamedArtifactAdapter(
                lambda: list_compiled_artifacts(
                    panel=mw.cv_panel_widget,
                ),
                lambda artifact_ref: capture_compiled_artifact(
                    panel=mw.cv_panel_widget,
                    artifact_ref=artifact_ref,
                ),
                temporal_provider_registry=(mw.temporal_provider_registry),
            )
            if (
                callable(list_compiled_artifacts)
                and callable(capture_compiled_artifact)
            )
            else None
        )

        def _sequence_method_descriptors():
            descriptors = tuple(mw.temporal_provider_registry.descriptors())
            artifact_adapter = mw.sequence_named_artifact_adapter
            if artifact_adapter is not None:
                descriptors = (
                    *descriptors,
                    *artifact_adapter.descriptors(),
                )
            return descriptors

        mw.sequence_workspace_view_model = SequenceWorkspaceViewModel(
            _sequence_method_descriptors,
            mw.sequence_result_query_adapter,
            defer_presentation_queries=True,
            experiment_adapter=SequenceExperimentAdapter(
                mw.sequence_result_query_adapter
            ),
            experiment_persistence=(mw.sequence_experiment_persistence_adapter),
            qualification_adapter=mw.sequence_qualification_adapter,
            evidence_handoff=mw.sequence_evidence_handoff_adapter,
            tracking_candidate_adapter=TrackingCandidateQueryService(
                mw.sequence_result_query_adapter,
                review_query=(
                    TemporalTrackingReviewQueryAdapter(mw.sequence_tracking_review_port)
                    if mw.sequence_tracking_review_port is not None
                    else None
                ),
            ),
            tracking_quality_adapter=TrackQualityProjectionService(
                mw.sequence_result_query_adapter
            ),
        )

        video_workspace = getattr(
            mw.cv_panel_widget,
            "video_cv_workspace",
            None,
        )

        def _activate_sequence_authoring(handoff) -> None:
            workspace = getattr(mw, "sequence_workspace", None)
            inline_settings = getattr(workspace, "inline_settings", None)
            show_inline = getattr(inline_settings, "show_for_handoff", None)
            if not callable(show_inline):
                raise RuntimeError("Inline Sequence settings are unavailable.")
            show_inline(handoff)

        def _project_sequence_authoring_state(state) -> None:
            workspace = getattr(mw, "sequence_workspace", None)
            accept_state = getattr(
                workspace,
                "accept_authoring_state",
                None,
            )
            if callable(accept_state):
                accept_state(state)

        mw.sequence_cv_authoring_adapter = SequenceCVAuthoringAdapter(
            mw.sequence_context_adapter,
            _activate_sequence_authoring,
            authoring_host=video_workspace,
            authoring_state_sink=_project_sequence_authoring_state,
            resolve_authored_artifact=(
                mw.sequence_named_artifact_adapter.resolve
                if mw.sequence_named_artifact_adapter is not None
                else None
            ),
        )
        mw.sequence_execution_adapter = getattr(
            video_workspace,
            "sequence_execution_adapter",
            None,
        )
        mw.sequence_workspace = SequenceWorkspace(
            context_adapter=mw.sequence_context_adapter,
            view_model=mw.sequence_workspace_view_model,
            authoring_adapter=mw.sequence_cv_authoring_adapter,
            execution_adapter=mw.sequence_execution_adapter,
            tracking_review_adapter=mw.sequence_tracking_review_adapter,
            parent=mw,
        )
        canvas_controller = getattr(mw, "canvas_controller", None)
        from screen_selector.selector.application.sequence_canvas_dual_view import (
            SequenceCanvasDualViewPresenter,
        )

        dual_view_presenter = None
        presentation_controller = getattr(
            mw,
            "canvas_presentation_controller",
            None,
        )
        open_canvas_comparison = getattr(mw, "open_canvas_comparison", None)
        if (
            callable(
                getattr(
                    mw.capture_temporal_source_service,
                    "build_live_packet",
                    None,
                )
            )
            and presentation_controller is not None
            and callable(open_canvas_comparison)
        ):
            dual_view_presenter = SequenceCanvasDualViewPresenter(
                source_service=mw.capture_temporal_source_service,
                presentation_controller=presentation_controller,
                open_canvas_comparison=open_canvas_comparison,
            )
        mw.sequence_canvas_presentation_adapter = SequenceCanvasPresentationAdapter(
            getattr(canvas_controller, "projection_hub", None),
            dual_view_presenter=dual_view_presenter,
        )
        mw.sequence_workspace.set_canvas_presentation_adapter(
            mw.sequence_canvas_presentation_adapter
        )

        def _bind_sequence_timeline_host(host) -> None:
            if host is None:
                mw.sequence_workspace.set_timeline_adapter(None)
                mw.sequence_timeline_adapter = None
                return
            adapter = SequenceTimelineAdapter(
                host,
                parent=mw.sequence_workspace,
            )
            mw.sequence_workspace.set_timeline_adapter(
                adapter,
                forward_navigation=False,
            )
            mw.sequence_timeline_adapter = adapter

        timeline_host_getter = getattr(
            mw.screen_capture_widget,
            "get_timeline_presentation_host",
            None,
        )
        if callable(timeline_host_getter):
            _bind_sequence_timeline_host(timeline_host_getter())
        timeline_host_changed = getattr(
            mw.screen_capture_widget,
            "timeline_presentation_host_changed",
            None,
        )
        connect_timeline_host_changed = getattr(
            timeline_host_changed,
            "connect",
            None,
        )
        if callable(connect_timeline_host_changed):
            connect_timeline_host_changed(_bind_sequence_timeline_host)

        sequence_playhead_requested = getattr(
            mw.sequence_workspace,
            "playhead_requested",
            None,
        )
        connect_sequence_playhead = getattr(
            sequence_playhead_requested,
            "connect",
            None,
        )
        capture_go_to_frame = getattr(
            mw.screen_capture_widget,
            "go_to_frame",
            None,
        )
        if callable(connect_sequence_playhead) and callable(capture_go_to_frame):
            connect_sequence_playhead(capture_go_to_frame)
        authoring_state_changed = getattr(
            video_workspace,
            "sequence_authoring_state_changed",
            None,
        )
        connect_authoring_state = getattr(
            authoring_state_changed,
            "connect",
            None,
        )
        if callable(connect_authoring_state):

            def _accept_sequence_authoring_state(state) -> None:
                try:
                    mw.sequence_cv_authoring_adapter.accept_authoring_state(state)
                except RuntimeError:
                    # Binding/context changes invalidate late Qt publications;
                    # the strict adapter deliberately drops them.
                    return

            connect_authoring_state(_accept_sequence_authoring_state)

        def _sequence_workspace_is_active() -> bool:
            binder = getattr(
                mw,
                "sequence_dock_tab_binder",
                None,
            )
            return bool(binder is not None and binder.is_active)

        mw.sequence_agent_context_adapter = SequenceAgentContextAdapter(
            mw.sequence_workspace_view_model.snapshot,
            active_provider=_sequence_workspace_is_active,
        )

        def _refresh_sequence_workspace_if_visible(*_args) -> None:
            if _sequence_workspace_is_active():
                mw.sequence_workspace.schedule_refresh_from_host()

        frame_selected = getattr(
            mw.screen_capture_widget,
            "frame_selected",
            None,
        )
        selected_connect = getattr(frame_selected, "connect", None)
        if callable(selected_connect):
            selected_connect(
                lambda frame_index: (
                    mw.sequence_workspace.follow_playhead(frame_index)
                    if _sequence_workspace_is_active()
                    else None
                )
            )
        frame_captured = getattr(
            mw.screen_capture_widget,
            "frame_captured",
            None,
        )
        captured_connect = getattr(frame_captured, "connect", None)
        if callable(captured_connect):
            captured_connect(_refresh_sequence_workspace_if_visible)

        mw.feature_assets_review_widget = FeatureAssetsReviewWidget(
            mw.capture_container
        )
        mw.capture_tabs.addTab(mw.feature_assets_review_widget, QCoreApplication.translate('SelectorDockBuilder', "Признаки"))
        image_analysis_widget = getattr(mw, "image_analysis_widget", None)
        if image_analysis_widget is None:
            raise RuntimeError(
                "Image analysis widget was not created before dock assembly."
            )
        mw.capture_tabs.addTab(
            image_analysis_widget,
            QCoreApplication.translate(
                "SelectorDockBuilder",
                "Инспектор изображения",
            ),
        )

        mw.capture_container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        mw.capture_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored
        )
        try:
            mw.screen_capture_widget.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
            )
        except Exception:
            pass

        # Pages manage their own overflow, so their tall size hints must not lock
        # the user-controlled dock; its floor is the content minimum (timeline
        # strip and tab bar, well above SELECTOR_CAPTURE_MIN_HEIGHT). No explicit
        # minimum here: QDockWidgetLayout expands an explicit minimum by the
        # largest content minimum ever laid out (a hover-expanded timeline), so
        # the dock could never shrink back and kept Canvas small (317 px floor
        # against a 222 px content minimum in a 1100x700 window).
        capture_dock.setAllowedAreas(
            Qt.DockWidgetArea.BottomDockWidgetArea | Qt.DockWidgetArea.TopDockWidgetArea
        )
        try:
            capture_dock.setFeatures(
                QDockWidget.DockWidgetFeature.DockWidgetClosable
                | QDockWidget.DockWidgetFeature.DockWidgetMovable
                | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            )
        except Exception:
            pass

        mw.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, capture_dock)
        mw.capture_dock = capture_dock
        from .capture_dock_title_bar import CaptureDockTitleBar

        mw.capture_dock_title_bar = CaptureDockTitleBar(capture_dock, timeline_visible=True)
        capture_dock.setTitleBarWidget(mw.capture_dock_title_bar)

        def _set_timeline_visible(visible):
            focus = QApplication.focusWidget()
            if not visible and focus is not None and mw.capture_timeline_host.isAncestorOf(focus):
                mw.capture_dock_title_bar.setFocus(Qt.FocusReason.OtherFocusReason)
            mw.capture_timeline_host.setVisible(visible)

        mw.capture_dock_title_bar.timeline_visibility_changed.connect(
            _set_timeline_visible
        )
        mw.cv_dock = None

        from screen_selector.selector.ui.shell.sequence_dock_tab import (
            install_sequence_dock_tab,
        )

        install_sequence_dock_tab(mw)

        action_cv_review_dock = QDockWidget(QCoreApplication.translate('SelectorDockBuilder', "Проверка разметки действий"), mw)
        try:
            action_cv_review_dock.setObjectName("action_cv_review_dock")
        except Exception:
            pass
        mw.action_cv_review_widget = ActionCvReviewPanel(
            action_cv_review_dock,
            settings_manager=getattr(mw, "settings_manager", None),
        )
        action_cv_review_dock.setWidget(mw.action_cv_review_widget)
        action_cv_review_dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.TopDockWidgetArea
        )
        try:
            action_cv_review_dock.setFeatures(
                QDockWidget.DockWidgetFeature.DockWidgetClosable
                | QDockWidget.DockWidgetFeature.DockWidgetMovable
                | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            )
            action_cv_review_dock.setMinimumSize(420, 360)
            action_cv_review_dock.resize(760, 640)
        except Exception:
            pass
        mw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, action_cv_review_dock)
        # Hidden first: a dock that is made floating while it is not hidden is
        # shown by Qt at once, as a window of its own, before the main window.
        action_cv_review_dock.setVisible(False)
        try:
            action_cv_review_dock.setFloating(True)
            action_cv_review_dock.resize(760, 640)
        except Exception:
            pass
        mw.action_cv_review_dock = action_cv_review_dock
        try:
            mw.cv_panel_widget._load_recent_sessions()
        except Exception:
            pass

        mw.tools_dock.setVisible(True)
        mw.info_dock.setVisible(True)
        mw.capture_dock.setVisible(True)
        from . import dock_corners

        dock_corners.apply(mw)
        return tools_surface, inspector_surface, image_surface
