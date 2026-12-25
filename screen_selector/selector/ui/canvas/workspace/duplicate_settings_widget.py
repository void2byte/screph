"""Per-pane settings dialogs for duplicate canvas presentations."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.canvas_duplicate_settings import (
    CanvasCropSourceMode,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    canvas_operation_succeeded,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationDisplayMode,
    CanvasPresentationKind,
    CanvasPresentationStatus,
)
from ui_common.close_on_outside_click import install_close_on_outside_click

logger = logging.getLogger(__name__)


class CanvasPaneSettingsDialog(QDialog):
    """Minimal non-modal settings window bound to exactly one canvas pane."""

    def __init__(
        self,
        *,
        pane_id: str,
        workspace,
        presentation_controller,
        processing_widget=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pane_id = str(pane_id)
        self._workspace = workspace
        self._presentations = presentation_controller
        self._processing_widget = processing_widget
        logger.info("Canvas pane settings dialog created: pane=%s", self._pane_id)

        self.setObjectName(f"canvasPaneSettingsDialog_{self._pane_id}")
        self.setModal(False)
        self.resize(560, 480)
        install_close_on_outside_click(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName(f"canvasPaneSettingsTabs_{self._pane_id}")
        root.addWidget(self.tabs, 1)

        self.scroll = QScrollArea(self.tabs)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.tabs.addTab(self.scroll, self.tr("Представление"))

        self.body = QWidget(self.scroll)
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setSpacing(6)
        self.scroll.setWidget(self.body)

        self.identity_label = QLabel(self.body)
        self.identity_label.setWordWrap(True)
        self.form.addRow(self.tr("Экземпляр:"), self.identity_label)

        self.name_edit = QLineEdit(self.body)
        self.name_edit.setObjectName(f"canvasPaneSettingsName_{self._pane_id}")
        self.name_edit.setToolTip(self.tr("Название, показанное над этим canvas."))
        self.name_edit.editingFinished.connect(self._apply_name)
        self.form.addRow(self.tr("Название:"), self.name_edit)

        self.presentation_combo = QComboBox(self.body)
        self.presentation_combo.setObjectName(
            f"canvasPaneSettingsPresentation_{self._pane_id}"
        )
        self.presentation_combo.setToolTip(
            self.tr("Материал, отображаемый только в этом экземпляре.")
        )
        self.presentation_combo.currentIndexChanged.connect(self._apply_presentation)
        self.form.addRow(self.tr("Представление:"), self.presentation_combo)

        self.display_combo = QComboBox(self.body)
        self.display_combo.setObjectName(f"canvasPaneSettingsDisplay_{self._pane_id}")
        for label, mode in (
            (self.tr("Результат"), CanvasPresentationDisplayMode.RESULT.value),
            (self.tr("Градации серого"), CanvasPresentationDisplayMode.GRAYSCALE.value),
            (self.tr("Инверсия"), CanvasPresentationDisplayMode.INVERTED.value),
            (self.tr("Псевдоцвет"), CanvasPresentationDisplayMode.FALSE_COLOR.value),
        ):
            self.display_combo.addItem(label, mode)
        self.display_combo.setToolTip(
            self.tr("Локальный способ показа результата CV в этом экземпляре.")
        )
        self.display_combo.currentIndexChanged.connect(self._apply_display_mode)
        self.form.addRow(self.tr("Показ:"), self.display_combo)

        self.linked_check = QCheckBox(
            self.tr("Синхронизировать масштаб и перемещение"),
            self.body,
        )
        self.linked_check.setObjectName(f"canvasPaneSettingsLinked_{self._pane_id}")
        self.linked_check.toggled.connect(self._apply_linked)
        self.form.addRow(self.tr("Навигация:"), self.linked_check)

        self.crop_source_combo = QComboBox(self.body)
        self.crop_source_combo.setObjectName(
            f"canvasPaneSettingsCropSource_{self._pane_id}"
        )
        self.crop_source_combo.addItem(
            self.tr("Из текущего представления"),
            CanvasCropSourceMode.ACTIVE_PANE.value,
        )
        self.crop_source_combo.addItem(
            self.tr("Всегда из исходного изображения"),
            CanvasCropSourceMode.CANONICAL_SOURCE.value,
        )
        self.crop_source_combo.setToolTip(
            self.tr(
                "Источник пикселей для начального вида и области обработки, когда выделение "
                "создано в этом экземпляре."
            )
        )
        self.crop_source_combo.currentIndexChanged.connect(self._apply_crop_source)
        self.form.addRow(self.tr("Источник вырезки:"), self.crop_source_combo)

        self.processing_page = QWidget(self.tabs)
        processing_layout = QVBoxLayout(self.processing_page)
        processing_layout.setContentsMargins(6, 6, 6, 6)
        processing_layout.setSpacing(6)
        self.processing_intro = QWidget(self.processing_page)
        self.processing_intro.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Maximum,
        )
        processing_intro_layout = QVBoxLayout(self.processing_intro)
        processing_intro_layout.setContentsMargins(0, 0, 0, 0)
        processing_intro_layout.setSpacing(6)
        self.processing_status_label = QLabel(self.processing_intro)
        self.processing_status_label.setWordWrap(True)
        processing_intro_layout.addWidget(self.processing_status_label)
        self.processing_create_button = QPushButton(
            self.tr("Создать обработку"),
            self.processing_intro,
        )
        self.processing_button = self.processing_create_button
        self.processing_create_button.setObjectName(
            f"canvasPaneSettingsProcessing_{self._pane_id}"
        )
        self.processing_create_button.setToolTip(
            self.tr("Создать рабочее представление и настроить его цепочку обработки здесь.")
        )
        self.processing_create_button.clicked.connect(self._open_processing)
        processing_intro_layout.addWidget(self.processing_create_button)
        processing_layout.addWidget(
            self.processing_intro,
            0,
            Qt.AlignmentFlag.AlignTop,
        )

        self.processing_scroll = QScrollArea(self.processing_page)
        self.processing_scroll.setWidgetResizable(True)
        self.processing_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.processing_host = QWidget(self.processing_scroll)
        self.processing_host_layout = QVBoxLayout(self.processing_host)
        self.processing_host_layout.setContentsMargins(0, 0, 0, 0)
        self.processing_host_layout.setSpacing(0)
        self.processing_scroll.setWidget(self.processing_host)
        processing_layout.addWidget(self.processing_scroll)
        self.processing_tab_index = self.tabs.addTab(
            self.processing_page,
            self.tr("Обработка"),
        )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close,
            self,
        )
        buttons.rejected.connect(self.close)
        root.addWidget(buttons)
        self.refresh()

    @property
    def pane_id(self) -> str:
        return self._pane_id

    def refresh(self) -> None:
        pane = self._workspace.pane(self._pane_id)
        if pane is None:
            self.close()
            return
        pane_letter = "A" if self._pane_id == "primary" else self._pane_id[-1:].upper()
        name = str(pane.title_label.text())
        self.setWindowTitle(
            self.tr("Представление {pane} · настройки").format(pane=pane_letter)
        )
        self.identity_label.setText(f"{pane_letter} · {name}")
        self.name_edit.setText(name)

        current_presentation = self._presentations.assignment(self._pane_id)
        presentation_blocker = QSignalBlocker(self.presentation_combo)
        self.presentation_combo.clear()
        for spec in self._presentations.specs():
            self.presentation_combo.addItem(str(spec.label), spec.presentation_id)
        index = self.presentation_combo.findData(current_presentation)
        if index >= 0:
            self.presentation_combo.setCurrentIndex(index)
        del presentation_blocker

        display_blocker = QSignalBlocker(self.display_combo)
        display_index = self.display_combo.findData(pane.presentation_display_mode)
        if display_index >= 0:
            self.display_combo.setCurrentIndex(display_index)
        del display_blocker
        spec = self._presentations.spec(current_presentation)
        frame = self._presentations.frame(current_presentation)
        self.display_combo.setEnabled(
            spec is not None
            and spec.kind is not CanvasPresentationKind.SOURCE
            and frame is not None
            and frame.status is CanvasPresentationStatus.READY
        )

        linked_blocker = QSignalBlocker(self.linked_check)
        self.linked_check.setChecked(bool(pane.linked))
        self.linked_check.setEnabled(self._pane_id != self._workspace.PRIMARY_PANE_ID)
        self.linked_check.setToolTip(
            self.tr("Окно A всегда является якорем синхронизации.")
            if self._pane_id == self._workspace.PRIMARY_PANE_ID
            else self.tr("Включить общую навигацию с другими связанными окнами.")
        )
        del linked_blocker

        crop_blocker = QSignalBlocker(self.crop_source_combo)
        crop_index = self.crop_source_combo.findData(
            self._workspace.crop_source_mode_for(self._pane_id)
        )
        if crop_index >= 0:
            self.crop_source_combo.setCurrentIndex(crop_index)
        del crop_blocker
        self._refresh_processing_editor(current_presentation)

    def _apply_name(self) -> None:
        pane = self._workspace.pane(self._pane_id)
        if pane is not None:
            previous = str(pane.title_label.text())
            current = self.name_edit.text()
            pane.title_label.setText(current)
            if previous != current:
                logger.info(
                    "Canvas pane setting changed: pane=%s setting=name previous=%r current=%r",
                    self._pane_id,
                    previous,
                    current,
                )
            self.refresh()

    def _apply_presentation(self, index: int) -> None:
        presentation_id = self.presentation_combo.itemData(index)
        if presentation_id:
            previous = self._presentations.assignment(self._pane_id)
            assigned = self._presentations.assign(
                self._pane_id,
                str(presentation_id),
            )
            logger.info(
                "Canvas pane setting changed: pane=%s setting=presentation "
                "previous=%s current=%s accepted=%s",
                self._pane_id,
                previous,
                presentation_id,
                canvas_operation_succeeded(assigned),
            )

    def _apply_display_mode(self, index: int) -> None:
        pane = self._workspace.pane(self._pane_id)
        mode = self.display_combo.itemData(index)
        if pane is not None and mode:
            previous = pane.presentation_display_mode
            pane.set_presentation_display_mode(str(mode))
            logger.info(
                "Canvas pane setting changed: pane=%s setting=display_mode "
                "previous=%s current=%s",
                self._pane_id,
                previous,
                mode,
            )

    def _apply_linked(self, linked: bool) -> None:
        accepted = self._workspace.set_pane_linked(self._pane_id, linked)
        logger.info(
            "Canvas pane setting changed: pane=%s setting=linked current=%s accepted=%s",
            self._pane_id,
            bool(linked),
            canvas_operation_succeeded(accepted),
        )

    def _apply_crop_source(self, index: int) -> None:
        mode = self.crop_source_combo.itemData(index)
        if mode:
            accepted = self._workspace.set_crop_source_mode_for(
                self._pane_id,
                str(mode),
            )
            logger.info(
                "Canvas pane setting changed: pane=%s setting=crop_source "
                "current=%s accepted=%s",
                self._pane_id,
                mode,
                canvas_operation_succeeded(accepted),
            )

    def _processing_available(self) -> bool:
        checker = getattr(self._processing_widget, "can_configure_pane", None)
        return bool(callable(checker) and checker(self._pane_id))

    def _open_processing(self) -> None:
        configure = getattr(self._processing_widget, "configure_pane", None)
        panel = None
        if callable(configure):
            panel = configure(self._pane_id)
        logger.info(
            "Canvas pane CV settings requested: pane=%s available=%s editor_prepared=%s",
            self._pane_id,
            self._processing_available(),
            panel is not None,
        )
        spec = self._presentations.spec(self._presentations.assignment(self._pane_id))
        if (
            panel is not None
            and spec is not None
            and spec.kind is CanvasPresentationKind.FROZEN_INSPECTION
        ):
            self.close()
            return
        self.refresh()
        self.tabs.setCurrentWidget(self.processing_page)

    def _refresh_processing_editor(self, presentation_id: str) -> None:
        spec = self._presentations.spec(presentation_id)
        available = self._processing_available()
        is_processed = bool(
            spec is not None and spec.kind is CanvasPresentationKind.PROCESSED_RASTER
        )
        panel = None
        mount = getattr(self._processing_widget, "mount_editor_for_pane", None)
        if is_processed and callable(mount):
            panel = mount(self._pane_id, self.processing_host)
        elif callable(getattr(self._processing_widget, "release_editor_host", None)):
            self._processing_widget.release_editor_host(self.processing_host)

        if panel is not None:
            self.processing_status_label.setText(
                self.tr("Параметры обработки применяются только к этому представлению.")
            )
            self.processing_create_button.hide()
            self.processing_scroll.show()
            return

        self.processing_scroll.hide()
        self.processing_create_button.setVisible(available)
        self.processing_create_button.setEnabled(available)
        is_variant = (
            spec is not None and spec.kind is CanvasPresentationKind.FROZEN_INSPECTION
        )
        self.processing_create_button.setText(
            self.tr("Редактировать вариант")
            if is_variant
            else self.tr("Создать обработку")
        )
        if is_variant:
            self.processing_status_label.setText(
                self.tr(
                    "Результат зафиксирован в сравнении вариантов. Откройте его вариант "
                    "в существующем редакторе основной панели компьютерного зрения."
                )
            )
        elif available:
            self.processing_status_label.setText(
                self.tr(
                    "Обработка ещё не создана. Создайте рабочее представление, "
                    "чтобы выбрать операцию и настроить параметры."
                )
            )
        else:
            self.processing_status_label.setText(
                self.tr("Обработка недоступна для выбранного представления.")
            )

    def closeEvent(self, event) -> None:
        release = getattr(self._processing_widget, "release_editor_host", None)
        if callable(release):
            release(self.processing_host)
        logger.info("Canvas pane settings dialog closed: pane=%s", self._pane_id)
        super().closeEvent(event)


class CanvasDuplicateSettingsController(QObject):
    """Own one reusable settings dialog per canvas pane."""

    def __init__(
        self,
        *,
        main_window,
        workspace,
        presentation_controller,
        processing_widget=None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._main_window = main_window
        self._workspace = workspace
        self._presentations = presentation_controller
        self._processing_widget = processing_widget
        self._dialogs: dict[str, CanvasPaneSettingsDialog] = {}
        self._attached_panes: set[str] = set()

        pane_attached = getattr(workspace, "pane_attached", None)
        if pane_attached is None:
            pane_attached = workspace.pane_added
        pane_detached = getattr(workspace, "pane_detached", None)
        if pane_detached is None:
            pane_detached = workspace.pane_removed
        pane_attached.connect(self._attach_pane)
        pane_detached.connect(self._remove_pane)
        workspace_committed = getattr(workspace, "workspace_committed", None)
        if workspace_committed is not None:
            workspace_committed.connect(lambda _envelope: self.refresh_open_dialogs())
        for signal_name in (
            "presentation_registered",
            "presentation_updated",
            "presentation_removed",
            "assignment_changed",
            "frame_changed",
        ):
            signal = getattr(presentation_controller, signal_name, None)
            if signal is not None:
                signal.connect(lambda *_args: self.refresh_open_dialogs())
        workspace.pane_linked_changed.connect(
            lambda *_args: self.refresh_open_dialogs()
        )
        workspace.crop_source_mode_changed.connect(
            lambda *_args: self.refresh_open_dialogs()
        )
        for pane in workspace.panes():
            self._attach_pane(pane)

    def dialog_for(self, pane_id: str) -> CanvasPaneSettingsDialog | None:
        return self._dialogs.get(str(pane_id or ""))

    def open_for_pane(self, pane_id: str) -> CanvasPaneSettingsDialog | None:
        pane_id = str(pane_id or "")
        pane = self._workspace.pane(pane_id)
        if pane is None:
            logger.warning(
                "Canvas pane settings open rejected: pane=%s reason=pane_missing",
                pane_id,
            )
            return None

        presentation_id = self._presentations.assignment(pane_id)
        spec = self._presentations.spec(presentation_id)
        frame = self._presentations.frame(presentation_id)
        activated = self._workspace.activate_pane(pane_id)
        if not canvas_operation_succeeded(activated):
            # An unavailable/stale presentation is intentionally not eligible for
            # canvas interaction, but its settings dialog is the recovery path.
            # Keep the last compatible interaction pane active and still expose
            # this pane's isolated presentation/CV settings.
            logger.warning(
                "Canvas pane settings opened without interaction activation: "
                "pane=%s active_pane=%s presentation=%s kind=%s spec_status=%s "
                "frame_status=%s",
                pane_id,
                self._workspace.active_pane().pane_id,
                presentation_id,
                getattr(getattr(spec, "kind", None), "value", ""),
                getattr(getattr(spec, "status", None), "value", ""),
                getattr(getattr(frame, "status", None), "value", ""),
            )

        pane.setFocus(Qt.FocusReason.MouseFocusReason)
        pane.scroll_area.setFocus(Qt.FocusReason.MouseFocusReason)
        dialog = self._dialogs.get(pane_id)
        reused = dialog is not None
        if dialog is None:
            dialog = CanvasPaneSettingsDialog(
                pane_id=pane_id,
                workspace=self._workspace,
                presentation_controller=self._presentations,
                processing_widget=self._processing_widget,
                parent=self._main_window,
            )
            self._dialogs[pane_id] = dialog
        dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        logger.info(
            "Canvas pane settings dialog opened: pane=%s presentation=%s "
            "interaction_activated=%s reused=%s",
            pane_id,
            presentation_id,
            activated,
            reused,
        )
        return dialog

    def refresh_open_dialogs(self) -> None:
        for dialog in tuple(self._dialogs.values()):
            if dialog.isVisible():
                dialog.refresh()

    def _attach_pane(self, pane) -> None:
        if pane.pane_id in self._attached_panes:
            return
        self._attached_panes.add(pane.pane_id)
        pane.set_duplicate_settings_managed(True)
        pane.settings_requested.connect(self.open_for_pane)
        logger.info("Canvas pane settings attached: pane=%s", pane.pane_id)

    def _remove_pane(self, pane_id: str) -> None:
        pane_id = str(pane_id or "")
        self._attached_panes.discard(pane_id)
        dialog = self._dialogs.pop(pane_id, None)
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()
        logger.info("Canvas pane settings detached: pane=%s", pane_id)
