"""Native controls for the timeline's tools, shown frames, markers and view."""
from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QPalette
from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QSizePolicy, QStylePainter, QWidget,
)
from ui_common.compact_icons import set_compact_icon

from .header_controls import control_group, menu_button, set_icon_with_text, tool_button

PRESENTATION_MODES = ("compact", "on_hover", "expanded")


class _FrameScopeLabel(QLabel):
    """Keep long authored names from displacing the frame count and controls."""

    def sizeHint(self):
        size = super().sizeHint()
        size.setWidth(min(size.width(), self.fontMetrics().horizontalAdvance("M" * 24)))
        return size

    def minimumSizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance("…"), super().minimumSizeHint().height())

    def paintEvent(self, event):
        with QStylePainter(self) as painter:
            painter.drawItemText(
                self.contentsRect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.palette(), self.isEnabled(),
                self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                             self.contentsRect().width()),
                QPalette.ColorRole.WindowText,
            )


class TimelinePresentationToolbar(QWidget):
    """Four groups of the strip: pointer tools, shown frames, markers, view.

    The view button gathers everything set once and left alone: how the strip
    is presented, what hovering a frame shows, the tracks dialog and the
    host's settings entry. The header may take the tools and view groups and
    place them among its other groups; the buttons and signals stay here.
    """

    presentation_mode_requested = Signal(str)
    interaction_tool_requested = Signal(str)
    previous_marker_requested = Signal()
    next_marker_requested = Signal()
    tracks_requested = Signal()
    live_hover_preview_toggled = Signal(bool)
    hover_popup_preview_toggled = Signal(bool)
    thumbnail_markup_toggled = Signal(bool)
    show_all_frames_requested = Signal(bool)
    nearest_visible_frame_requested = Signal()
    markup_crop_toggled = Signal(bool)
    markup_crop_reset_requested = Signal()

    GROUP_SPACING = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("timelinePresentationToolbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(self.GROUP_SPACING)
        self._frame_scope = None
        self._hidden_playhead = (None, None)
        self._marker_track_title = ""
        self._markup_crop = (False, False, 0)
        self._host_menu_actions = []
        self._full_timeline_tooltip = None
        self.tools_group = self._build_tools_group()
        self.scope_group = self._build_scope_group()
        self.marker_group = self._build_marker_group()
        self.view_group = self._build_view_group()
        for group in (self.tools_group, self.scope_group, self.marker_group, self.view_group):
            layout.addWidget(group)
        self.retranslate_ui()
        self.sync("expanded", "selection", False, False)

    def _build_tools_group(self):
        self.selection_tool = tool_button(self, "timelineSelectionTool", checkable=True)
        self.navigation_tool = tool_button(self, "timelineHandTool", checkable=True)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for button, tool in ((self.selection_tool, "selection"), (self.navigation_tool, "navigation")):
            group.addButton(button)
            button.clicked.connect(
                lambda _checked=False, value=tool: self.interaction_tool_requested.emit(value))
        return control_group(self, (self.selection_tool, self.navigation_tool), "timelineToolsGroup")

    def _build_scope_group(self):
        self.full_timeline_button = tool_button(self, "timelineShowAllFrames", checkable=True)
        self.full_timeline_button.clicked.connect(
            lambda checked: self.show_all_frames_requested.emit(checked))
        self.frame_scope_label = _FrameScopeLabel(self)
        self.frame_scope_label.setObjectName("timelineFrameScopeName")
        self.frame_scope_label.setTextFormat(Qt.TextFormat.PlainText)
        self.frame_scope_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.frame_scope_count_label = QLabel(self)
        self.frame_scope_count_label.setObjectName("timelineFrameScopeCount")
        self.frame_scope_count_label.setTextFormat(Qt.TextFormat.PlainText)
        self.frame_scope_count_label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        # Shown only while the filter hides frames: how many, why, and the way back.
        self.hidden_frames_button = tool_button(self, "timelineHiddenFrames")
        self.hidden_frames_button.clicked.connect(
            lambda _checked=False: self.show_all_frames_requested.emit(True))
        self.hidden_frames_button.hide()
        # Shown only while the playhead is outside the frame filter. Canvas
        # keeps that frame; the strip has no cell for it and must say so.
        self.hidden_playhead_button = menu_button(self, "timelineHiddenPlayhead")
        self.hidden_playhead_menu = self.hidden_playhead_button.menu()
        self.nearest_visible_frame_action = QAction(self)
        self.nearest_visible_frame_action.setObjectName("timelineGoToNearestVisibleFrame")
        self.nearest_visible_frame_action.triggered.connect(
            lambda _checked=False: self.nearest_visible_frame_requested.emit())
        self.show_hidden_frame_action = QAction(self)
        self.show_hidden_frame_action.setObjectName("timelineShowAllFramesForPlayhead")
        self.show_hidden_frame_action.triggered.connect(
            lambda _checked=False: self.show_all_frames_requested.emit(True))
        self.hidden_playhead_menu.addAction(self.nearest_visible_frame_action)
        self.hidden_playhead_menu.addAction(self.show_hidden_frame_action)
        self.hidden_playhead_button.hide()
        group = control_group(self, (
            self.full_timeline_button, self.frame_scope_label,
            self.frame_scope_count_label, self.hidden_frames_button, self.hidden_playhead_button,
        ), "timelineScopeGroup")
        group.layout().setSpacing(4)
        for widget in (self.full_timeline_button, self.frame_scope_label, self.frame_scope_count_label):
            widget.hide()
        group.hide()
        return group

    def _build_marker_group(self):
        self.previous_marker = tool_button(self, "timelinePreviousMarker")
        self.next_marker = tool_button(self, "timelineNextMarker")
        self.previous_marker.clicked.connect(self.previous_marker_requested.emit)
        self.next_marker.clicked.connect(self.next_marker_requested.emit)
        return control_group(self, (self.previous_marker, self.next_marker), "timelineMarkerGroup")

    def _build_view_group(self):
        # Offered by a host that knows the markup of frames; hidden otherwise.
        self.markup_crop_button = tool_button(self, "timelineMarkupCrop", checkable=True)
        self.markup_crop_button.clicked.connect(lambda checked: self.markup_crop_toggled.emit(checked))
        self.markup_crop_button.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.markup_crop_reset_action = QAction(self.markup_crop_button)
        self.markup_crop_reset_action.setObjectName("timelineMarkupCropResetImages")
        self.markup_crop_reset_action.triggered.connect(
            lambda _checked=False: self.markup_crop_reset_requested.emit())
        self.markup_crop_button.addAction(self.markup_crop_reset_action)
        self.markup_crop_button.hide()
        self.view_button = menu_button(self, "timelineViewMenuButton")
        menu = self.view_menu = self.view_button.menu()
        menu.setObjectName("timelineViewMenu")
        self.mode_section = menu.addSection("")
        mode_group = QActionGroup(menu)
        mode_group.setExclusive(True)
        self.presentation_mode_actions = {}
        for mode in PRESENTATION_MODES:
            action = menu.addAction("")
            action.setObjectName(f"timelinePresentationMode_{mode}")
            action.setCheckable(True)
            action.setData(mode)
            mode_group.addAction(action)
            self.presentation_mode_actions[mode] = action
        # triggered: the user's choice only; sync() restores the saved mode silently.
        mode_group.triggered.connect(
            lambda action: self.presentation_mode_requested.emit(action.data()))
        self.preview_section = menu.addSection("")
        self.live_hover_preview_action = QAction(self)
        self.live_hover_preview_action.setObjectName("timelineCanvasHoverPreview")
        self.hover_popup_preview_action = QAction(self)
        self.hover_popup_preview_action.setObjectName("timelinePopupHoverPreview")
        # Offered by a host that knows the markup of frames; hidden otherwise.
        self.thumbnail_markup_action = QAction(self)
        self.thumbnail_markup_action.setObjectName("timelineThumbnailMarkup")
        self.thumbnail_markup_action.setVisible(False)
        for action in (self.live_hover_preview_action, self.hover_popup_preview_action,
                       self.thumbnail_markup_action):
            action.setCheckable(True)
            menu.addAction(action)
        self.live_hover_preview_action.triggered.connect(
            lambda checked: self.live_hover_preview_toggled.emit(checked))
        self.hover_popup_preview_action.triggered.connect(
            lambda checked: self.hover_popup_preview_toggled.emit(checked))
        self.thumbnail_markup_action.triggered.connect(
            lambda checked: self.thumbnail_markup_toggled.emit(checked))
        menu.addSeparator()
        self.tracks_action = QAction(self)
        self.tracks_action.setObjectName("timelineTrackProfiles")
        self.tracks_action.triggered.connect(lambda _checked=False: self.tracks_requested.emit())
        menu.addAction(self.tracks_action)
        self._host_menu_separator = menu.addSeparator()
        self._host_menu_separator.setVisible(False)
        return control_group(self, (self.markup_crop_button, self.view_button), "timelineViewGroup")

    def take_tools_group(self):
        """Hand the pointer tools to a host that places them among its groups."""
        self.layout().removeWidget(self.tools_group)
        return self.tools_group

    def take_view_group(self):
        """Hand the view commands to a host that places them among its groups."""
        self.layout().removeWidget(self.view_group)
        return self.view_group

    def set_host_menu_actions(self, actions):
        """List host-owned entries (settings pages) at the end of the view menu."""
        actions = [action for action in actions or () if action is not None]
        for action in self._host_menu_actions:
            self.view_menu.removeAction(action)
        self._host_menu_actions = actions
        for action in actions:
            self.view_menu.addAction(action)
        self._host_menu_separator.setVisible(bool(actions))

    def presentation_mode(self):
        """The mode checked in the view menu, or None before the first sync."""
        return next((mode for mode, action in self.presentation_mode_actions.items()
                     if action.isChecked()), None)

    def sync(self, mode, tool, can_previous, can_next, track_title="",
             live_hover_preview=False, hover_popup_preview=True,
             thumbnail_markup=True, thumbnail_markup_available=False):
        action = self.presentation_mode_actions.get(mode)
        if action is not None:
            action.setChecked(True)
        self.selection_tool.setChecked(tool == "selection")
        self.navigation_tool.setChecked(tool == "navigation")
        self.live_hover_preview_action.setChecked(live_hover_preview)
        self.hover_popup_preview_action.setChecked(hover_popup_preview)
        self.thumbnail_markup_action.setChecked(thumbnail_markup)
        self.thumbnail_markup_action.setVisible(thumbnail_markup_available)
        self.previous_marker.setEnabled(can_previous)
        self.next_marker.setEnabled(can_next)
        if track_title != self._marker_track_title:
            self._marker_track_title = track_title
            self._retranslate_marker_navigation()

    def _retranslate_marker_navigation(self):
        """Name the lane the marker commands act on, not only highlight it."""
        title = self._marker_track_title
        for control, glyph, with_track, without_track in (
            (self.previous_marker, "marker-prev",
             self.tr("Предыдущая отметка дорожки «{track}» (Ctrl+Shift+M)"),
             self.tr("Предыдущая отметка выбранной дорожки (Ctrl+Shift+M)")),
            (self.next_marker, "marker-next",
             self.tr("Следующая отметка дорожки «{track}» (Shift+M)"),
             self.tr("Следующая отметка выбранной дорожки (Shift+M)")),
        ):
            text = with_track.format(track=title) if title else without_track
            set_compact_icon(control, text, glyph=glyph)
            control.setAccessibleDescription(title)

    def set_hidden_playhead(self, frame, nearest_frame):
        """Explain a playhead outside the frame filter and offer the ways back.

        Both values are canonical zero-based frames. ``nearest_frame`` is None
        when the filter is empty or navigation is unavailable.
        """
        self._hidden_playhead = (frame, nearest_frame)
        self._retranslate_hidden_playhead()

    def _retranslate_hidden_playhead(self):
        frame, nearest_frame = self._hidden_playhead
        self.hidden_playhead_button.setVisible(frame is not None)
        if frame is None:
            return
        text = self.tr("Кадр {frame} скрыт").format(frame=frame + 1)
        tooltip = self.tr(
            "Текущий кадр {frame} не входит в показанные кадры, поэтому на ленте нет его отметки. "
            "Canvas продолжает показывать этот кадр. Нажмите, чтобы перейти к ближайшему "
            "показанному кадру или показать все кадры."
        ).format(frame=frame + 1)
        set_icon_with_text(self.hidden_playhead_button, text, text, glyph="eye-off", tooltip=tooltip)
        self.hidden_playhead_button.setAccessibleDescription(tooltip)
        self.nearest_visible_frame_action.setEnabled(nearest_frame is not None)
        self.nearest_visible_frame_action.setText(
            self.tr("Перейти к ближайшему показанному кадру ({frame})").format(
                frame=nearest_frame + 1)
            if nearest_frame is not None
            else self.tr("Нет показанных кадров для перехода")
        )
        self.show_hidden_frame_action.setText(self.tr("Показать все кадры"))

    def set_compact_mode(self, enabled=True):
        self.layout().setSpacing(9 if enabled else self.GROUP_SPACING)

    def set_markup_crop(self, *, visible, checked, image_choices=0):
        """Show the switch "all images cropped to their markup" and its state.

        ``image_choices`` is the number of images the user has set separately
        on Canvas; this switch does not change them.
        """
        self._markup_crop = (bool(visible), bool(checked), max(0, int(image_choices)))
        self._retranslate_markup_crop()

    def _retranslate_markup_crop(self):
        visible, checked, image_choices = self._markup_crop
        button = self.markup_crop_button
        button.setVisible(visible)
        button.setChecked(checked)
        tooltip = self.tr(
            "Показывать все изображения обрезанными по разметке: на ленте и на Canvas остаётся область "
            "вокруг рамок с отступом не меньше 20 пикселей. Изображение без разметки показывается целиком. "
            "Сами изображения и координаты разметки не меняются."
        )
        if image_choices:
            tooltip += "\n" + self.tr(
                "Изображений с отдельным выбором на Canvas: {count}. Этот переключатель их не меняет; "
                "сбросить отдельный выбор можно в контекстном меню."
            ).format(count=image_choices)
        set_compact_icon(button, self.tr("Только разметка: все изображения"), glyph="markup-crop",
                         tooltip=tooltip)
        self.markup_crop_reset_action.setText(
            self.tr("Сбросить отдельный выбор изображений ({count})").format(count=image_choices))
        self.markup_crop_reset_action.setEnabled(image_choices > 0)

    def set_frame_scope(self, *, show_all, label, visible_count, total_count, visible=True):
        self._frame_scope = (show_all, label, visible_count, total_count, visible)
        self.scope_group.setVisible(visible)
        for widget in (self.full_timeline_button, self.frame_scope_label, self.frame_scope_count_label):
            widget.setVisible(visible)
        self.full_timeline_button.setChecked(show_all)
        scope = self.tr("Весь проект") if show_all else (
            self.tr("Ветка: {name}").format(name=label) if label else self.tr("Только размеченные")
        )
        count = self.tr("{visible} / {total}").format(visible=visible_count, total=total_count)
        summary = self.tr("{scope}. Показано кадров: {visible} из {total}.").format(
            scope=scope, visible=visible_count, total=total_count,
        )
        if not show_all:
            # The filter follows Canvas objects and features only; say so
            # where the user reads the count, including the empty "0 / N".
            summary += "\n" + self.tr(
                "Показаны кадры с объектами и признаками Canvas. Результаты обработки "
                "и последовательности сами по себе кадр не добавляют. "
                "«Все кадры» возвращает полную ленту."
            )
        if self.frame_scope_label.text() != scope:
            self.frame_scope_label.setText(scope)
            self.frame_scope_label.updateGeometry()
        self.frame_scope_label.setToolTip(summary)
        self.frame_scope_label.setAccessibleName(scope)
        self.frame_scope_count_label.setText(count)
        self.frame_scope_count_label.setToolTip(summary)
        self.frame_scope_count_label.setAccessibleName(summary)
        hidden_count = 0 if show_all else max(0, total_count - visible_count)
        self.hidden_frames_button.setVisible(visible and hidden_count > 0)
        if hidden_count:
            text = self.tr("Скрыто {count}").format(count=hidden_count)
            action = self.tr("Скрыто {count} — показать все").format(count=hidden_count)
            reason = (self.tr("Скрыто кадров: {count}. На ленте только кадры с разметкой ветки «{name}».")
                      if label else self.tr("Скрыто кадров: {count}. На ленте только кадры с разметкой."))
            set_icon_with_text(
                self.hidden_frames_button, text, action, glyph="eye-off",
                tooltip=reason.format(count=hidden_count, name=label) + "\n"
                + self.tr("Нажмите, чтобы показать все кадры на ленте и весь граф."))
        # Say what the next click does; the state itself is the label beside the button.
        tooltip = self.tr("{scope}. Показано кадров: {visible} из {total}.").format(
            scope=scope, visible=visible_count, total=total_count,
        ) + "\n" + (
            self.tr("Нажмите, чтобы снова показывать только кадры с разметкой.") if show_all
            else self.tr("Нажмите, чтобы показать все кадры на ленте и весь граф.")
        )
        # Called on every refresh: touch the button only when its text changed.
        if tooltip != self._full_timeline_tooltip:
            self._full_timeline_tooltip = tooltip
            set_compact_icon(self.full_timeline_button, self.tr("Все кадры"), glyph="frames-all",
                             tooltip=tooltip)
            self.full_timeline_button.setAccessibleName(self.tr("Показывать весь граф и все кадры"))

    def retranslate_ui(self):
        self._full_timeline_tooltip = None
        self.hidden_frames_button._timeline_presentation = None
        if self._frame_scope is not None:
            show_all, label, visible_count, total_count, visible = self._frame_scope
            self.set_frame_scope(show_all=show_all, label=label, visible_count=visible_count,
                                 total_count=total_count, visible=visible)
        self.hidden_playhead_button._timeline_presentation = None
        self._retranslate_hidden_playhead()
        set_compact_icon(self.selection_tool, self.tr("Выделение интервала (V)"), glyph="cursor",
                         tooltip=self.tr("Выделение интервала (V); Ctrl — добавить, Alt — перемещать курсор"))
        set_compact_icon(self.navigation_tool, self.tr("Рука (H)"), glyph="hand",
                         tooltip=self.tr("Рука (H): перетащите видимый диапазон; Alt — перемещать курсор"))
        set_compact_icon(self.view_button, self.tr("Вид таймлайна"), glyph="settings",
                         tooltip=self.tr("Режим ленты, предпросмотр кадров при наведении, дорожки и настройки"))
        self.mode_section.setText(self.tr("Режим представления таймлайна"))
        for mode, text, tooltip in (
            ("compact", self.tr("Компактно"),
             self.tr("Лента свёрнута в полосу с точками кадров")),
            ("on_hover", self.tr("По наведению"),
             self.tr("Лента свёрнута и раскрывается, пока над ней указатель")),
            ("expanded", self.tr("Развёрнуто"),
             self.tr("Миниатюры кадров и дорожки показаны всегда")),
        ):
            self.presentation_mode_actions[mode].setText(text)
            self.presentation_mode_actions[mode].setToolTip(tooltip)
        self.preview_section.setText(self.tr("Предпросмотр при наведении"))
        self.live_hover_preview_action.setText(self.tr("Показывать кадр на канвасе при наведении"))
        self.hover_popup_preview_action.setText(self.tr("Показывать всплывающее превью кадра"))
        self.thumbnail_markup_action.setText(self.tr("Показывать разметку на превью кадров"))
        self.thumbnail_markup_action.setToolTip(self.tr(
            "Рисует снимок разметки на миниатюрах ленты и во всплывающем превью. "
            "Снимок обновляется, когда кадр уходит с канваса."))
        set_compact_icon(self.tracks_action, self.tr("Дорожки…"), glyph="tracks",
                         tooltip=self.tr("Видимость, порядок и профили дорожек"))
        self._retranslate_marker_navigation()
        self._retranslate_markup_crop()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
