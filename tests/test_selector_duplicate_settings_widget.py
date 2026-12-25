from __future__ import annotations
from screen_selector.selector.domain.selection_subject import SelectionSubject

from types import SimpleNamespace

from PySide6.QtCore import QObject, QSize, Signal, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationStatus,
)
from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler
from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
from screen_selector.selector.application.canvas.workspace.active_view_binding import (CanvasActiveViewBinding)
from screen_selector.selector.application.canvas.interaction.session import (CanvasInteractionSession)
from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.application.canvas.presentations.roi_source_router import (CanvasRoiSourceRouter)
from screen_selector.selector.application.presentation_processing_controller import (
    PresentationProcessingController,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import (
    CanvasDuplicateSettingsController,
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)
from screen_selector.selector.ui.image_inspection.presentation_processing_stack import (
    PresentationProcessingStack,
)
from ui_common.assets import load_icon


class _Presentations(QObject):
    presentation_registered = Signal(object)
    presentation_updated = Signal(object)
    presentation_removed = Signal(str)
    assignment_changed = Signal(str, str)
    frame_changed = Signal(str, object)

    def __init__(self) -> None:
        super().__init__()
        self._assignments = {"primary": "source", "view_b": "source"}
        self._source = SimpleNamespace(
            presentation_id="source",
            label="Source",
            kind=CanvasPresentationKind.SOURCE,
        )
        self._frame = SimpleNamespace(status=CanvasPresentationStatus.READY)

    def specs(self):
        return (self._source,)

    def spec(self, presentation_id):
        return self._source if presentation_id == "source" else None

    def frame(self, presentation_id):
        return self._frame if presentation_id == "source" else None

    def assignment(self, pane_id):
        return self._assignments.get(pane_id, "source")

    def assign(self, pane_id, presentation_id):
        self._assignments[pane_id] = presentation_id
        self.assignment_changed.emit(pane_id, presentation_id)
        return True


class _Processing(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.configured: list[str] = []

    def can_configure_pane(self, _pane_id: str) -> bool:
        return True

    def configure_pane(self, pane_id: str) -> None:
        self.configured.append(pane_id)


def _pane(pane_id: str, label: str) -> CanvasPaneWidget:
    view = QWidget()
    scroll = QScrollArea()
    scroll.setWidget(view)
    return CanvasPaneWidget(
        pane_id=pane_id,
        label=label,
        canvas_view=view,
        scroll_area=scroll,
        linked=True,
    )


def test_each_pane_opens_its_own_minimal_settings_dialog(qtbot):
    main = QWidget()
    qtbot.addWidget(main)
    root = QVBoxLayout(main)
    outside_button = QPushButton("Outside", main)
    root.addWidget(outside_button)
    workspace = CanvasWorkspaceWidget(primary_pane=_pane("primary", "View A"))
    workspace.set_pane_factory(_pane)
    workspace.set_split_vertical_layout()
    root.addWidget(workspace)
    presentations = _Presentations()
    processing = _Processing()
    controller = CanvasDuplicateSettingsController(
        main_window=main,
        workspace=workspace,
        presentation_controller=presentations,
        processing_widget=processing,
        parent=main,
    )
    main.show()

    for pane in workspace.panes():
        assert pane.settings_button.icon().isNull() is False
        assert pane.settings_button.iconSize() == QSize(14, 14)
        assert pane.settings_button.toolTip()
        assert pane.title_label.isReadOnly()
        assert pane.presentation_selector.isHidden()
    assert load_icon("settings_va.svg").isNull() is False

    view_b = workspace.pane("view_b")
    qtbot.mouseClick(view_b.settings_button, Qt.MouseButton.LeftButton)
    dialog_b = controller.dialog_for("view_b")

    assert dialog_b is not None
    assert dialog_b.isModal() is False
    assert dialog_b.isVisible()
    assert dialog_b.tabs.tabText(dialog_b.processing_tab_index) == "Обработка"
    assert dialog_b.processing_button.parentWidget() is dialog_b.processing_intro
    assert dialog_b.processing_page.isAncestorOf(dialog_b.processing_button)
    assert dialog_b.form.indexOf(dialog_b.processing_button) == -1
    assert workspace.active_pane() is view_b
    assert view_b.property("activePane") is True

    canonical_index = dialog_b.crop_source_combo.findData("canonical_source")
    dialog_b.crop_source_combo.setCurrentIndex(canonical_index)
    assert workspace.crop_source_mode_for("view_b") == "canonical_source"
    assert workspace.crop_source_mode_for("primary") == "active_pane"

    dialog_b.processing_button.click()
    assert processing.configured == ["view_b"]

    qtbot.mouseClick(
        workspace.primary_pane().settings_button,
        Qt.MouseButton.LeftButton,
    )
    dialog_a = controller.dialog_for("primary")
    qtbot.waitUntil(lambda: not dialog_b.isVisible())
    assert dialog_a is not None
    assert dialog_a is not dialog_b
    assert dialog_a.isVisible()
    assert workspace.active_pane() is workspace.primary_pane()

    qtbot.mouseClick(outside_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not dialog_a.isVisible())


def test_settings_dialog_remains_available_when_canvas_activation_is_rejected(
    qtbot,
    caplog,
):
    main = QWidget()
    qtbot.addWidget(main)
    workspace = CanvasWorkspaceWidget(primary_pane=_pane("primary", "View A"))
    workspace.set_pane_factory(_pane)
    workspace.set_split_vertical_layout()
    workspace.set_activation_guard(lambda pane: pane.pane_id != "view_b")
    presentations = _Presentations()
    processing = _Processing()
    controller = CanvasDuplicateSettingsController(
        main_window=main,
        workspace=workspace,
        presentation_controller=presentations,
        processing_widget=processing,
        parent=main,
    )
    main.show()

    with caplog.at_level("WARNING"):
        qtbot.mouseClick(
            workspace.pane("view_b").settings_button,
            Qt.MouseButton.LeftButton,
        )

    dialog_b = controller.dialog_for("view_b")
    assert dialog_b is not None
    assert dialog_b.isVisible()
    assert workspace.active_pane() is workspace.primary_pane()
    assert "settings opened without interaction activation" in caplog.text


class _Canonical(QObject):
    source_image_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        image = QImage(12, 9, QImage.Format.Format_RGBA8888)
        image.fill(QColor(15, 25, 35))
        self.image_source = CanvasImageSource.from_qimage(
            image,
            source_ref="dialog-integration",
        )
        self.source_revision = 2
        self.context_revision = 4


class _Settings:
    def get_all_settings(self):
        return {}


class _FrameView(QWidget):
    def apply_presentation_frame(self, frame) -> bool:
        self.presentation_frame = frame
        return True


def _integrated_pane(pane_id: str, label: str) -> CanvasPaneWidget:
    view = _FrameView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    return CanvasPaneWidget(
        pane_id=pane_id,
        label=label,
        canvas_view=view,
        scroll_area=scroll,
        linked=True,
    )


def test_real_cv_editors_remain_bound_to_their_a_and_b_dialogs(qtbot):
    main = QWidget()
    main.settings_manager = _Settings()
    qtbot.addWidget(main)
    canonical = _Canonical()
    workspace = CanvasWorkspaceWidget(
        primary_pane=_integrated_pane("primary", "View A")
    )
    workspace.set_pane_factory(_integrated_pane)
    presentations = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    scheduler = CVExecutionScheduler(main)
    processing = PresentationProcessingController(
        canvas_controller=canonical,
        presentation_controller=presentations,
    )
    stack = PresentationProcessingStack(
        main_window=main,
        workspace=workspace,
        presentation_controller=presentations,
        processing_controller=processing,
        scheduler=scheduler,
        parent=main,
    )
    controller = CanvasDuplicateSettingsController(
        main_window=main,
        workspace=workspace,
        presentation_controller=presentations,
        processing_widget=stack,
        parent=main,
    )
    workspace.set_split_vertical_layout()
    main.show()

    qtbot.mouseClick(
        workspace.primary_pane().settings_button,
        Qt.MouseButton.LeftButton,
    )
    dialog_a = controller.dialog_for("primary")
    assert dialog_a is not None
    assert dialog_a.tabs.tabText(dialog_a.processing_tab_index) == "Обработка"
    dialog_a.processing_create_button.click()
    presentation_a = presentations.assignment("primary")
    panel_a = stack.panel_for(presentation_a)
    assert panel_a is not None
    assert panel_a.parentWidget() is dialog_a.processing_host
    assert dialog_a.processing_scroll.isVisible()
    dialog_a.close()

    qtbot.mouseClick(
        workspace.pane("view_b").settings_button,
        Qt.MouseButton.LeftButton,
    )
    dialog_b = controller.dialog_for("view_b")
    assert dialog_b is not None
    assert dialog_b.tabs.tabText(dialog_b.processing_tab_index) == "Обработка"
    dialog_b.processing_create_button.click()
    presentation_b = presentations.assignment("view_b")
    panel_b = stack.panel_for(presentation_b)
    assert panel_b is not None
    assert panel_b is not panel_a
    assert panel_b.parentWidget() is dialog_b.processing_host
    assert dialog_b.processing_scroll.isVisible()
    dialog_b.close()

    qtbot.mouseClick(
        workspace.primary_pane().settings_button,
        Qt.MouseButton.LeftButton,
    )
    reopened_a = controller.dialog_for("primary")
    assert reopened_a is dialog_a
    assert panel_a.parentWidget() is reopened_a.processing_host
    assert panel_b.parentWidget() is stack.stack
    scheduler.shutdown()


def test_late_b_pane_focus_settings_and_crop_use_initialized_projection(qtbot):
    """Cover the production ordering: attach B while it is still hidden."""

    main = QWidget()
    main.settings_manager = _Settings()
    qtbot.addWidget(main)
    QVBoxLayout(main)
    canonical = _Canonical()
    hub = CanvasProjectionHub()
    canonical.projection_hub = hub
    canonical.view = None
    canonical.activate_interaction_view = (
        lambda context: setattr(canonical, "view", context.view) or True
    )
    canonical.finalize_interaction_for_view_switch = lambda **_kwargs: True

    def projected_pane(pane_id: str, label: str) -> CanvasPaneWidget:
        view = CanvasWidgetView()
        scroll = QScrollArea()
        scroll.setWidget(view)
        return CanvasPaneWidget(
            pane_id=pane_id,
            label=label,
            canvas_view=view,
            scroll_area=scroll,
            linked=True,
        )

    primary = projected_pane("primary", "View A")
    workspace = CanvasWorkspaceWidget(primary_pane=primary)
    workspace.set_pane_factory(projected_pane)
    assert hub.publish_source(
        canonical.image_source,
        canonical.image_source.context,
        source_revision=canonical.source_revision,
        context_revision=canonical.context_revision,
    )
    hub.register_pane(
        "primary",
        primary.canvas_view,
        visibility_owner=primary,
        initialize_hidden=True,
    )
    workspace.set_pane_lifecycle(
        attach=lambda pane: hub.register_pane(
            pane.pane_id,
            pane.canvas_view,
            visibility_owner=pane,
            initialize_hidden=True,
        ),
        detach=hub.unregister_pane,
    )
    presentations = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )

    class _Transform:
        def bind_view(self, view, scroll_area) -> None:
            self.view = view
            self.scroll_area = scroll_area

    binding = CanvasActiveViewBinding(
        canvas_controller=canonical,
        workspace=workspace,
        main_window=main,
        view_transform=_Transform(),
        projection_hub=hub,
        presentation_controller=presentations,
    )
    CanvasInteractionSession(
        canvas_controller=canonical,
        workspace=workspace,
        active_view_binding=binding,
        parent=workspace,
    )
    settings = CanvasDuplicateSettingsController(
        main_window=main,
        workspace=workspace,
        presentation_controller=presentations,
        processing_widget=_Processing(),
        parent=main,
    )
    main.layout().addWidget(workspace)
    main.show()

    assert workspace.set_split_vertical_layout().ok
    view_b = workspace.pane("view_b")
    assert view_b is not None
    assert view_b.presentation_status.status is CanvasPresentationStatus.READY
    assert view_b.presentation_status.stale is False
    assert view_b.presentation_status.canvas_read_only is False
    assert view_b.presentation_status.unmapped is False
    assert hub.pane_is_interaction_compatible("view_b")

    qtbot.mouseClick(view_b.activate_button, Qt.MouseButton.LeftButton)
    assert workspace.active_pane() is view_b
    assert binding.active_pane_id == "view_b"
    qtbot.mouseClick(view_b.settings_button, Qt.MouseButton.LeftButton)
    dialog = settings.dialog_for("view_b")
    assert dialog is not None
    assert dialog.isVisible()
    dialog.name_edit.setText("View B responsive")
    dialog.name_edit.editingFinished.emit()
    assert view_b.title_label.text() == "View B responsive"

    element = ScreenElement(1, 1, 5, 4, id="roi")
    main.canvas_controller = canonical
    canonical.selection_subject = SelectionSubject.element("roi")
    main.selection_manager = SimpleNamespace(
        selected_element_id="roi",
        get_element_by_id=lambda element_id: element if element_id == "roi" else None,
    )
    router = CanvasRoiSourceRouter(
        main_window=main,
        workspace=workspace,
        presentation_controller=presentations,
    )
    snapshot = router.capture_selected_roi(SimpleNamespace(mw=main))

    assert snapshot is not None
    assert snapshot.pane_id == "view_b"
    assert snapshot.presentation_id == ""
    assert snapshot.image.shape[:2] == (3, 4)
    assert snapshot.image[0, 0].tolist() == [35, 25, 15]
    dialog.close()
