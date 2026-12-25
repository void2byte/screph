from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QAction
from ui_common.compact_icons import set_compact_icon
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .header_controls import GROUP_INNER_SPACING, menu_button, set_icon_with_text, tool_button


class TimelineSelectionToolbar(QWidget):
    """Frame intervals: one quick command and one menu with everything else.

    The strip keeps "add the current frame"; the menu button shows how many
    intervals exist and holds the commands used less often.
    """

    add_current_frame_requested = Signal()
    start_interval_requested = Signal()
    finish_interval_requested = Signal()
    annotate_requested = Signal()
    clear_requested = Signal()
    focus_requested = Signal()
    export_requested = Signal()
    import_requested = Signal()
    export_otio_like_requested = Signal()
    import_otio_like_requested = Signal()
    details_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("timelineIntervalsGroup")
        self._snapshot: object | None = None
        self._details_expanded = False
        self._summary_text = ""
        self._interval_count = 0
        layout = self._layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(GROUP_INNER_SPACING)

        self.add_frame_button = tool_button(self, "timelineAddCurrentFrame")
        self.actions_button = menu_button(self, "timelineSelectionActions")
        menu = self.actions_button.menu()
        menu.setObjectName("timelineSelectionMenu")
        self.start_interval_action = QAction(self)
        self.start_interval_action.setObjectName("timelineStartInterval")
        self.finish_interval_action = QAction(self)
        self.finish_interval_action.setObjectName("timelineFinishInterval")
        self.focus_action = QAction(self)
        self.focus_action.setObjectName("timelineFocusSelection")
        self.details_action = QAction(self)
        self.details_action.setObjectName("timelineSelectionDetails")
        self.details_action.setCheckable(True)
        self.annotate_action = QAction(self)
        self.annotate_action.setObjectName("timelineAnnotateSelectionAction")
        self.annotate_action.setVisible(False)
        self.clear_action = QAction(self)
        self.clear_action.setObjectName("timelineClearSelection")

        self.add_frame_button.clicked.connect(self.add_current_frame_requested.emit)
        self.start_interval_action.triggered.connect(self.start_interval_requested.emit)
        self.finish_interval_action.triggered.connect(self.finish_interval_requested.emit)
        self.focus_action.triggered.connect(self.focus_requested.emit)
        self.details_action.toggled.connect(self.details_toggled.emit)
        self.annotate_action.triggered.connect(self.annotate_requested.emit)
        self.clear_action.triggered.connect(self.clear_requested.emit)

        menu.addAction(self.start_interval_action)
        menu.addAction(self.finish_interval_action)
        menu.addSeparator()
        menu.addAction(self.focus_action)
        menu.addAction(self.details_action)
        menu.addAction(self.annotate_action)
        menu.addSeparator()
        self._build_export_menu()
        self._build_import_menu()
        menu.addSeparator()
        menu.addAction(self.clear_action)
        layout.addWidget(self.add_frame_button)
        layout.addWidget(self.actions_button)
        self.retranslate_ui()
        self.set_snapshot(None)

    def set_frame_actions_enabled(
        self, *, can_add: bool, can_start: bool, can_finish: bool
    ) -> None:
        self.add_frame_button.setEnabled(can_add)
        self.start_interval_action.setEnabled(can_start)
        self.finish_interval_action.setEnabled(can_finish)

    def set_annotation_enabled(self, *, available: bool, enabled: bool) -> None:
        self.annotate_action.setVisible(available)
        self.annotate_action.setEnabled(enabled)

    def _build_export_menu(self) -> None:
        export_menu = self.export_menu = self.actions_button.menu().addMenu("")
        export_manifest_action = QAction(export_menu)
        export_otio_action = QAction(export_menu)
        export_manifest_action.triggered.connect(self.export_requested.emit)
        export_otio_action.triggered.connect(self.export_otio_like_requested.emit)
        export_menu.addAction(export_manifest_action)
        export_menu.addAction(export_otio_action)

    def _build_import_menu(self) -> None:
        import_menu = self.import_menu = self.actions_button.menu().addMenu("")
        import_manifest_action = QAction(import_menu)
        import_otio_action = QAction(import_menu)
        import_manifest_action.triggered.connect(self.import_requested.emit)
        import_otio_action.triggered.connect(self.import_otio_like_requested.emit)
        import_menu.addAction(import_manifest_action)
        import_menu.addAction(import_otio_action)

    def summary_text(self) -> str:
        """How many intervals exist and which one is active."""
        return self._summary_text

    def set_snapshot(self, snapshot: object | None) -> None:
        self._snapshot = snapshot
        selections = tuple(getattr(snapshot, "selections", ()) or ())
        active = getattr(snapshot, "active", None)
        count = len(selections)
        if active is not None and getattr(active, "is_draft", False):
            count += 1
        self._interval_count = count

        if active is not None and getattr(active, "interval", None) is not None:
            interval = active.interval
            self._summary_text = self.tr("{count} интервал(ов), активный {start}-{end}").format(
                count=count,
                start=interval.normalized_start_frame + 1,
                end=interval.normalized_end_frame + 1,
            )
        else:
            self._summary_text = (
                self.tr("{count} интервал(ов)").format(count=count)
                if count
                else self.tr("Нет выделения")
            )

        has_active_interval = (
            active is not None and getattr(active, "interval", None) is not None
        )
        self.focus_action.setEnabled(has_active_interval)
        self.export_menu.setEnabled(count > 0)
        self.details_action.setEnabled(count > 0)
        self.clear_action.setEnabled(count > 0)
        self._update_actions_button()

    def set_compact_mode(self, enabled=True):
        self._layout.setSpacing(GROUP_INNER_SPACING)

    def _update_actions_button(self):
        tooltip = "\n".join((
            self._summary_text,
            self.tr("Зажмите и протяните - выделить, Ctrl+протянуть - добавить"),
            self.tr("Интервалы, разметка, импорт и экспорт выделения"),
        ))
        set_icon_with_text(
            self.actions_button, str(self._interval_count) if self._interval_count else "",
            self.tr("Действия с интервалами"), glyph="intervals", tooltip=tooltip,
        )

    def set_details_expanded(self, expanded: bool) -> None:
        self._details_expanded = bool(expanded)
        blocked = self.details_action.blockSignals(True)
        try:
            self.details_action.setChecked(self._details_expanded)
        finally:
            self.details_action.blockSignals(blocked)

    def retranslate_ui(self) -> None:
        set_compact_icon(self.add_frame_button, self.tr("Добавить текущий кадр в выделение"),
                         glyph="frame-add", tooltip=self.tr("Добавить текущий кадр в выделение (Ctrl+Alt+Space)"))
        self.start_interval_action.setText(
            self.tr("Начать новый интервал (Ctrl+Shift+Home)")
        )
        self.finish_interval_action.setText(
            self.tr("Завершить интервал здесь (Ctrl+Shift+End)")
        )
        self.focus_action.setText(self.tr("Показать активный интервал целиком"))
        self.details_action.setText(self.tr("Редактор интервалов"))
        self.details_action.setToolTip(
            self.tr("Редактировать название, метки и заметку интервала"))
        self.annotate_action.setText(self.tr("Разметить выбранные кадры агентом…"))
        self.annotate_action.setToolTip(
            self.tr("Открыть задание ассистенту датасета для всех выделенных кадров")
        )
        self.clear_action.setText(self.tr("Очистить выделение"))
        self.export_menu.setTitle(self.tr("Экспорт"))
        self.import_menu.setTitle(self.tr("Импорт"))
        export_actions = self.export_menu.actions()
        if len(export_actions) >= 2:
            export_actions[0].setText(self.tr("Экспорт manifest"))
            export_actions[1].setText(self.tr("Экспорт OTIO-like"))
        import_actions = self.import_menu.actions()
        if len(import_actions) >= 2:
            import_actions[0].setText(self.tr("Импорт manifest"))
            import_actions[1].setText(self.tr("Импорт OTIO-like"))
        self.set_details_expanded(self._details_expanded)
        self.actions_button._timeline_presentation = None
        self.set_snapshot(self._snapshot)
