"""Embeddable collector dialog.

Dependencies: PySide6, ``ui_common`` and ``screph_input.mouse_tracks``.

The host supplies file locations and receives a saved XML path. This module
does not import Screph settings, devices, services or application lifecycle.
"""

from __future__ import annotations

from ui_common import notifications

from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QFrame,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QStyle,
    QTableView,
    QVBoxLayout,
)

from .canvas import TrackCanvas
from .controls import ModeButton
from .sprites import MODE_COLORS
from .table import TrackTableModel
from screph_input.mouse_tracks import MouseTrack, MouseTrackError, load_mouse_tracks, save_mouse_tracks


class MouseTrackCollectorDialog(QDialog):
    set_selected = Signal(str)

    def __init__(
        self,
        parent=None,
        *,
        initial_directory: Path,
        read_only_paths: tuple[Path, ...] = (),
    ) -> None:
        super().__init__(parent)
        self.setObjectName("mouseTrackCollector")
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint, True)
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self.directory = Path(initial_directory)
        self.initial_directory = self.directory
        self.read_only_paths = {p.resolve() for p in read_only_paths}
        self.path: Path | None = None
        self.dirty = False
        self._recording_error = ""
        self.model = TrackTableModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.proxy.setDynamicSortFilter(False)
        field_layout = QVBoxLayout(self)
        field_layout.setContentsMargins(0, 0, 0, 0)
        field_layout.setSpacing(0)
        self.canvas = TrackCanvas(self)
        field_layout.addWidget(self.canvas)
        self.controls = QFrame(self)
        self.controls.setObjectName("trackCollectorControls")
        self.controls.setAutoFillBackground(True)
        layout = QVBoxLayout(self.controls)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(7)
        heading = QHBoxLayout()
        self.menu_title = QLabel(self.controls)
        title_font = QFont("Bahnschrift", 15)
        title_font.setBold(True)
        self.menu_title.setFont(title_font)
        heading.addWidget(self.menu_title)
        heading.addStretch()
        self.field_button = self._button("trackReturnToField", self.return_to_field)
        self.field_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay)
        )
        heading.addWidget(self.field_button)
        layout.addLayout(heading)
        game_row = QHBoxLayout()
        game_row.setSpacing(6)
        self.mode_group = QButtonGroup(self)
        self.mode_buttons = {}
        for mode in self.canvas.game.MODES:
            button = ModeButton(
                mode, self.canvas.arcade_painter.sprites.icon(mode), self.controls
            )
            self.mode_group.addButton(button)
            self.mode_buttons[mode] = button
            game_row.addWidget(button)
        self.mode_buttons[self.canvas.game.mode].setChecked(True)
        game_row.addSpacing(10)
        self.mode_label = QLabel(self.controls)
        self.mode_label.setWordWrap(True)
        mode_font = QFont(self.font())
        mode_font.setBold(True)
        self.mode_label.setFont(mode_font)
        game_row.addWidget(self.mode_label, 1)
        layout.addLayout(game_row)
        self.instructions = QLabel(self.controls)
        self.instructions.setWordWrap(True)
        layout.addWidget(self.instructions)
        file_row = QHBoxLayout()
        self.new_button = self._button("trackSetNew", self.new_set)
        self.open_button = self._button("trackSetOpen", self.open_set)
        self.save_button = self._button("trackSetSave", self.save_set)
        for button in (self.new_button, self.open_button, self.save_button):
            file_row.addWidget(button)
        file_row.addStretch()
        self.use_button = self._button("trackSetUse", self.use_set)
        file_row.addWidget(self.use_button)
        layout.addLayout(file_row)
        self.file_label = QLabel(self)
        self.file_label.setWordWrap(True)
        self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.file_label)
        self.review_button = self._button("trackReviewToggle", self._toggle_review)
        self.review_button.setCheckable(True)
        layout.addWidget(self.review_button)
        self.table = QTableView(self)
        self.table.setObjectName("mouseTrackTable")
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive
        )
        self.table.horizontalHeader().setResizeContentsPrecision(64)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.table.hide()
        self.progress = QLabel(self)
        self.progress.setWordWrap(True)
        self.progress.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.progress)
        bottom = QHBoxLayout()
        self.delete_button = self._button("trackDeleteSelected", self.delete_selected)
        self.undo_button = self._button("trackUndoLast", self.undo_last)
        self.close_button = self._button("trackCollectorClose", self.reject)
        bottom.addWidget(self.delete_button)
        bottom.addWidget(self.undo_button)
        bottom.addStretch()
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)
        self.menu_button = self._button("trackOpenMenu", self.toggle_controls)
        self._menu_corner = 0
        self.menu_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPause)
        )
        self.mode_group.buttonClicked.connect(self._configure_game)
        self.canvas.track_collected.connect(self._append_track)
        self.canvas.progress_changed.connect(self._refresh_status)
        self.canvas.recording_error.connect(self._show_recording_error)
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.delete_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.table)
        self.delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.delete_shortcut.activated.connect(self.delete_selected)
        self.undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        self.undo_shortcut.activated.connect(self.undo_last)
        self.controls_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.controls_shortcut.activated.connect(self.toggle_controls)
        self.return_shortcuts = []
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.controls)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self.return_to_field)
            self.return_shortcuts.append(shortcut)
        self.retranslate_ui()
        self.controls.hide()

    def _button(self, name, slot):
        button = QPushButton(self)
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        return button

    def _configure_game(self, *_):
        button = self.mode_group.checkedButton()
        self.canvas.configure(button.mode)
        self.mode_label.setText(button.accessibleName())
        self._apply_menu_style()
        self._recording_error = ""
        self._refresh_status()

    def return_to_field(self):
        if not self.controls.isHidden():
            self.toggle_controls()

    def toggle_controls(self):
        opening = self.controls.isHidden()
        if opening:
            self.menu_button.hide()
            self.canvas.set_capture_enabled(False)
            self.controls.show()
            self._position_controls()
            self.controls.raise_()
            self.field_button.setFocus()
        else:
            self.table.clearSelection()
            self.canvas.set_preview([])
            self.controls.hide()
            self._recording_error = ""
            self.canvas.set_capture_enabled(True)
            self.canvas.setFocus()
            self.menu_button.show()
            self._position_menu_button()
        self._refresh_status()

    def _toggle_review(self):
        self.table.setVisible(self.review_button.isChecked())
        if self.review_button.isChecked():
            self.table.resizeColumnsToContents()
        self._position_controls()

    def _position_controls(self):
        if not hasattr(self, "controls") or self.controls.isHidden():
            return
        hint = self.controls.sizeHint()
        width = hint.width()
        if not self.table.isHidden():
            width = max(width, self.table.horizontalHeader().length() + 32)
        width = min(width, self.width() - 16)
        height = min(hint.height(), self.height() - 16)
        top = (self.height() - height) // 2 if self.table.isHidden() else 8
        self.controls.setGeometry((self.width() - width) // 2, top, width, height)

    def _position_menu_button(self):
        if not hasattr(self, "menu_button"):
            return
        self.menu_button.adjustSize()
        right = self.width() - self.menu_button.width() - 10
        bottom = self.height() - self.menu_button.height() - 10
        corners = ((right, 10), (right, bottom), (10, 10), (10, bottom))
        # Keep the current corner when possible. Never jump underneath the cursor
        # after a hit: that would send Leave to the field and cancel the new segment.
        order = (self._menu_corner, *(i for i in range(4) if i != self._menu_corner))
        for index in order:
            x, y = corners[index]
            box = QRectF(
                x, y, self.menu_button.width(), self.menu_button.height()
            ).adjusted(-3, -3, 3, 3)
            if box.contains(self.canvas._cursor) or any(
                box.intersects(QRectF(*target.rect()))
                for target in self.canvas.game.targets
            ):
                continue
            self._menu_corner = index
            self.menu_button.move(x, y)
            break
        self.menu_button.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_controls()
        self._position_menu_button()

    def _append_track(self, track: MouseTrack):
        self.model.append(track)
        self.dirty = True
        self._recording_error = ""
        self._refresh_status()

    def _selected_rows(self):
        return [
            self.proxy.mapToSource(i).row()
            for i in self.table.selectionModel().selectedRows()
        ]

    def _selection_changed(self, *_):
        self.canvas.set_preview(
            [(row + 1, self.model.tracks[row]) for row in self._selected_rows()]
        )
        self._refresh_status()

    def delete_selected(self):
        rows = self._selected_rows()
        if rows:
            self.canvas.set_recording(False)
            self.table.clearSelection()
            self.model.remove(rows)
            self.dirty = True
            self._refresh_status()

    def undo_last(self):
        if self.model.tracks:
            self.canvas.recorder.cancel()
            self.table.clearSelection()
            self.model.remove([len(self.model.tracks) - 1])
            self.dirty = True
            self._refresh_status()

    def _show_recording_error(self, detail):
        self._recording_error = detail
        self._refresh_status()

    def _refresh_status(self):
        count = len(self.model.tracks)
        self.file_label.setText(
            self.tr("Новый набор") if self.path is None else str(self.path)
        )
        self.setWindowModified(self.dirty)
        self.progress.setText(
            self.tr(
                "Треков: {count} · Попаданий: {hits} · До следующих 50 треков: {remaining}"
            ).format(count=count, hits=self.canvas.game.hits, remaining=50 - count % 50)
        )
        if self._recording_error:
            self.progress.setText(self._recording_error)
        self.save_button.setEnabled(count > 0)
        self.use_button.setEnabled(count > 0)
        self.undo_button.setEnabled(count > 0)
        self.delete_button.setEnabled(bool(self._selected_rows()))
        self.canvas.set_status_text(self.progress.text())
        self._position_menu_button()

    def _discard_or_save(self) -> bool:
        self.canvas.set_recording(False)
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self,
            self.tr("Несохранённые треки"),
            self.tr("Сохранить изменения набора перед продолжением?"),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_set()
        return answer == QMessageBox.StandardButton.Discard

    def new_set(self):
        if not self._discard_or_save():
            return
        self.model.replace([])
        self.path = None
        self.dirty = False
        self.canvas.game.hits = 0
        self.canvas.game.hamster.reset()
        self.canvas.game.tank_report.reset()
        self._configure_game()

    def open_set(self):
        self.canvas.set_recording(False)
        selected, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Открыть набор треков"),
            str(self.directory),
            self.tr("Треки мыши (*.xml)"),
        )
        if not selected:
            return
        # Saving the current set may rewrite the selected file: read it afterwards.
        if not self._discard_or_save():
            return
        try:
            tracks = load_mouse_tracks(Path(selected))
        except MouseTrackError as exc:
            self._file_error(exc)
            return
        self.model.replace(tracks)
        self.path = Path(selected).resolve()
        self.directory = self.path.parent
        self.dirty = False
        self._configure_game()

    def save_set(self) -> bool:
        self.canvas.set_recording(False)
        if not self.model.tracks:
            return False
        suggested = (
            self.path
            if self.path and self.path not in self.read_only_paths
            else self.initial_directory / "MyMouseTracks.xml"
        )
        path = self._choose_save_path(suggested)
        if path is None:
            return False
        if path.resolve() in self.read_only_paths:
            self._file_error(
                self.tr(
                    "Встроенный набор доступен только для чтения. Выберите другой файл."
                )
            )
            return False
        try:
            saved = save_mouse_tracks(path, self.model.tracks)
        except MouseTrackError as exc:
            self._file_error(exc)
            return False
        self.path = saved
        self.directory = saved.parent
        self.dirty = False
        self._refresh_status()
        return True

    def _choose_save_path(self, suggested: Path) -> Path | None:
        # Let Qt add the suffix BEFORE it checks whether the file is overwritten.
        try:
            suggested.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._file_error(exc)
            return None
        dialog = QFileDialog(
            self,
            self.tr("Сохранить набор треков"),
            str(suggested.parent),
            self.tr("Треки мыши (*.xml)"),
        )
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("xml")
        dialog.selectFile(suggested.name)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                return Path(dialog.selectedFiles()[0])
            return None
        finally:
            dialog.deleteLater()

    def use_set(self):
        self.canvas.set_recording(False)
        if not self.model.tracks:
            return
        if self.dirty or self.path is None:
            if not self.save_set():
                return
        try:
            load_mouse_tracks(self.path)
        except MouseTrackError as exc:
            self._file_error(exc)
            return
        self.set_selected.emit(str(self.path))
        self.accept()

    def _file_error(self, error):
        notifications.warning(self, self.tr("Ошибка набора треков"), str(error))

    def reject(self):
        if self._discard_or_save():
            super().reject()

    def closeEvent(self, event):
        if self._discard_or_save():
            event.accept()
        else:
            event.ignore()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "canvas"):
            self.retranslate_ui()
        if (
            event.type() == QEvent.Type.ActivationChange
            and not self.isActiveWindow()
            and hasattr(self, "canvas")
        ):
            self.canvas.set_recording(False)
            self.canvas.timer.stop()
        elif event.type() == QEvent.Type.ActivationChange and hasattr(self, "canvas"):
            self.canvas._update_timer()
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.ApplicationPaletteChange,
            QEvent.Type.PaletteChange,
        ) and hasattr(self, "menu_button"):
            self._apply_menu_style()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Сбор треков мыши[*]"))
        self.new_button.setText(self.tr("Новый набор"))
        self.open_button.setText(self.tr("Открыть…"))
        self.save_button.setText(self.tr("Сохранить как…"))
        self.use_button.setText(self.tr("Использовать набор"))
        self.menu_title.setText(self.tr("Меню игры"))
        names = (
            self.tr("Мишени"),
            self.tr("Мультяшки"),
            self.tr("Танки 8-bit"),
            self.tr("Хомяк и миллиарды"),
        )
        tips = (
            self.tr("Мишени — точность и длинные движения"),
            self.tr("Мультяшки — попади мячом в квадратного персонажа"),
            self.tr("Танки 8-bit — бросай гранаты и пополняй сводку потерь"),
            self.tr("Хомяк и миллиарды — собирай монеты и множители"),
        )
        for button, name, tip in zip(self.mode_buttons.values(), names, tips):
            button.setText(name)
            button.setAccessibleName(name)
            button.setToolTip(tip)
        self.mode_label.setText(self.mode_group.checkedButton().accessibleName())
        self.instructions.setText(
            self.tr(
                "Первый клик задаёт старт. Следующие попадания сохраняют треки. Пробел — пауза."
            )
        )
        self.delete_button.setText(self.tr("Удалить выбранные"))
        self.undo_button.setText(self.tr("Убрать последний"))
        self.close_button.setText(self.tr("Выйти из сбора"))
        self.undo_button.setToolTip(self.tr("Убрать последний трек · Ctrl+Z"))
        self.table.setAccessibleName(self.tr("Записанные треки и статистика"))
        self.table.setToolTip(
            self.tr(
                "Выберите строки для сравнения. Номер трека, рисунок линии и форма маркера различают траектории; стрелки показывают направление. Пустой маркер — старт, заполненный — финиш. Нажмите заголовок для сортировки по признаку."
            )
        )
        self.review_button.setText(self.tr("Треки и статистика"))
        self.field_button.setText(self.tr("Вернуться к игре · Enter"))
        self.field_button.setToolTip(
            self.tr("Закрыть меню и вернуться к полю · Enter / Esc")
        )
        self.menu_button.setText(self.tr("Меню · Esc"))
        self.menu_button.setToolTip(self.tr("Пауза, выбор режима и сохранение треков"))
        self.menu_button.setAccessibleName(self.tr("Открыть меню игры"))
        self._apply_menu_style()
        self.canvas.retranslate_ui()
        self.model.retranslate_ui()
        self._refresh_status()
        self._position_controls()

    def _apply_menu_style(self):
        accent = MODE_COLORS[self.mode_group.checkedButton().mode]
        # QSS palette() values are resolved at polish time. Repolish this menu
        # after an application palette switch, without touching the host theme.
        self.controls.setStyleSheet("")
        self.controls.setPalette(self.palette())
        self.menu_button.setStyleSheet("")
        self.menu_button.setPalette(self.palette())
        self.controls.setStyleSheet(f"""
            QFrame#trackCollectorControls {{
                background: palette(window); border: 2px solid palette(mid); border-radius: 14px;
            }}
            QPushButton {{
                padding: 7px 10px; border-radius: 7px; border: 1px solid palette(mid);
                background: palette(button); color: palette(button-text);
            }}
            QPushButton:hover {{ border-color: palette(text); }}
            QPushButton:focus {{ border: 2px solid palette(highlight); padding: 6px 9px; }}
            QPushButton:checked {{ background: palette(highlight); color: palette(highlighted-text); }}
            QPushButton:disabled {{ color: palette(mid); }}
            QPushButton#trackReturnToField {{ background: {accent}; color: #24344d; font-weight: bold; }}
        """)
        self.menu_button.setStyleSheet(
            "padding: 6px 10px; border-radius: 7px; border: 1px solid palette(mid); background: palette(button); color: palette(button-text);"
        )
