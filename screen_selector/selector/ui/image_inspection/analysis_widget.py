"""Bottom-dock image analysis workspace."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLayout,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QPushButton,
    QWidget,
)

from screen_selector.selector.domain.display_transform import DisplayTransform
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.line_profile import LineProfile
from screen_selector.selector.domain.measurement import LineMeasurement

from .histogram_widget import HistogramDisplayWidget
from .line_profile_widget import LineProfileWidget
from .compare_evidence_widget import CompareEvidenceWidget


TONE_PROFILE_CONTENT_MIN_HEIGHT = 300


class ImageAnalysisWidget(QWidget):
    display_transform_changed = Signal(object)
    profile_mode_toggled = Signal(bool)
    profile_copy_requested = Signal()
    profile_export_requested = Signal(str)
    measurement_selected = Signal(str)
    measurement_delete_requested = Signal()
    measurement_undo_requested = Signal()
    measurement_redo_requested = Signal()
    calibration_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorImageAnalysis")
        self._initial_splitter_sizes_applied = False
        self.setMinimumSize(0, 0)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        root = QHBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.tabs = QTabWidget(self)
        self._calibration_allowed = False
        self._calibration_source_available = False
        self.calibration_button = QPushButton(self.tabs)
        self.calibration_button.setObjectName("imageInspectorCameraCalibration")
        self.calibration_button.clicked.connect(self.calibration_requested.emit)
        self.tabs.setCornerWidget(self.calibration_button, Qt.Corner.TopRightCorner)
        self.calibration_button.hide()
        self.tabs.setMinimumSize(0, 0)
        self.tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.tone_profile_page = QWidget(self.tabs)
        self.tone_profile_page.setMinimumSize(0, 0)
        self.tone_profile_page.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        page_layout = QHBoxLayout(self.tone_profile_page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        self.tone_profile_scroll = QScrollArea(self.tone_profile_page)
        self.tone_profile_scroll.setObjectName("analysisToneProfileScroll")
        self.tone_profile_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.tone_profile_scroll.setWidgetResizable(True)
        self.tone_profile_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.tone_profile_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.tone_profile_scroll.setMinimumSize(0, 0)
        self.tone_profile_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self.tone_profile_content = QWidget(self.tone_profile_scroll)
        self.tone_profile_content.setMinimumSize(
            0,
            TONE_PROFILE_CONTENT_MIN_HEIGHT,
        )
        self.tone_profile_content.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.MinimumExpanding,
        )
        tone_profile_layout = QHBoxLayout(self.tone_profile_content)
        tone_profile_layout.setContentsMargins(0, 0, 0, 0)

        self.splitter = QSplitter(
            Qt.Orientation.Horizontal,
            self.tone_profile_content,
        )
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        self.histogram_widget = HistogramDisplayWidget(self.splitter)
        self.profile_widget = LineProfileWidget(self.splitter)
        for panel in (self.histogram_widget, self.profile_widget):
            panel.setMinimumWidth(0)
            panel.setSizePolicy(
                QSizePolicy.Policy.Ignored,
                QSizePolicy.Policy.MinimumExpanding,
            )
        self.splitter.addWidget(self.histogram_widget)
        self.splitter.addWidget(self.profile_widget)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 2)
        tone_profile_layout.addWidget(self.splitter)
        self.tone_profile_scroll.setWidget(self.tone_profile_content)
        page_layout.addWidget(self.tone_profile_scroll)
        self.compare_evidence_widget = CompareEvidenceWidget(self.tabs)
        self.tabs.addTab(self.tone_profile_page, "")
        self.tabs.addTab(self.compare_evidence_widget, "")
        root.addWidget(self.tabs)

        self.histogram_widget.transform_changed.connect(
            self.display_transform_changed.emit
        )
        self.profile_widget.profile_mode_toggled.connect(
            self.profile_mode_toggled.emit
        )
        self.profile_widget.copy_requested.connect(
            self.profile_copy_requested.emit
        )
        self.profile_widget.export_path_selected.connect(
            self.profile_export_requested.emit
        )
        self.profile_widget.measurement_selected.connect(
            self.measurement_selected.emit
        )
        self.profile_widget.delete_requested.connect(
            self.measurement_delete_requested.emit
        )
        self.profile_widget.undo_requested.connect(
            self.measurement_undo_requested.emit
        )
        self.profile_widget.redo_requested.connect(
            self.measurement_redo_requested.emit
        )
        self.retranslate_ui()
        self.set_source(None)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._initial_splitter_sizes_applied:
            QTimer.singleShot(0, self._apply_initial_splitter_sizes)

    def _apply_initial_splitter_sizes(self) -> None:
        if self._initial_splitter_sizes_applied or not self.isVisible():
            return
        available = max(0, self.splitter.width() - self.splitter.handleWidth())
        if available <= 0:
            return
        histogram_width = (available * 2) // 5
        self.splitter.setSizes(
            (histogram_width, available - histogram_width),
        )
        self._initial_splitter_sizes_applied = True

    def retranslate_ui(self) -> None:
        self.calibration_button.setText(self.tr("Калибровка камеры…"))
        self.calibration_button.setAccessibleName(self.calibration_button.text())
        self.tabs.setTabText(
            self.tabs.indexOf(self.tone_profile_page),
            self.tr("Гистограмма и профиль"),
        )
        self.tabs.setTabText(
            self.tabs.indexOf(self.compare_evidence_widget),
            self.tr("Сравнение и сведения"),
        )
        self.histogram_widget.retranslate_ui()
        self.profile_widget.retranslate_ui()
        self.compare_evidence_widget.retranslate_ui()

    def show_compare_evidence(self) -> None:
        self.tabs.setCurrentWidget(self.compare_evidence_widget)

    def show_tone_profile(self) -> None:
        self.tabs.setCurrentWidget(self.tone_profile_page)

    def set_source(self, source: CanvasImageSource | None) -> None:
        self.histogram_widget.set_source(source)
        self.profile_widget.set_source_available(source is not None)
        metadata = getattr(getattr(source, "context", None), "metadata", {})
        self._calibration_source_available = bool(isinstance(metadata, dict) and (
            metadata.get("live_source") or metadata.get("capture_source_type") in {
                "camera", "stream", "video_file", "image_sequence", "media_files"}))
        self.calibration_button.setVisible(self._calibration_allowed and self._calibration_source_available)

    def set_calibration_available(self, allowed: bool) -> None:
        self._calibration_allowed = bool(allowed)
        self.calibration_button.setVisible(self._calibration_allowed and self._calibration_source_available)

    def set_source_resolution(self, resolution) -> None:
        source = getattr(resolution, "source", None)
        sampled_layer = str(
            getattr(resolution, "sampled_layer", "material:source")
            or "material:source"
        )
        self.histogram_widget.set_source_layer(sampled_layer)
        self.set_source(source)

    def set_display_transform(self, transform: DisplayTransform) -> None:
        self.histogram_widget.set_transform(transform)

    def set_profile(self, profile: LineProfile | None) -> None:
        self.profile_widget.set_profile(profile)

    def set_profile_mode(self, enabled: bool) -> None:
        self.profile_widget.set_profile_mode(enabled)

    def set_measurements(
        self,
        measurements: tuple[LineMeasurement, ...],
        selected_id: str,
    ) -> None:
        self.profile_widget.set_measurements(measurements, selected_id)

    def set_measurement_undo_state(
        self,
        can_undo: bool,
        can_redo: bool,
    ) -> None:
        self.profile_widget.set_undo_state(can_undo, can_redo)
