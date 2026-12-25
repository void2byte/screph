"""The window of recordings of user actions into folders, on this or another computer."""

from __future__ import annotations

from pathlib import Path
import platform

from PySide6.QtCore import QEvent, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui_common.compact_icons import set_compact_icon
from ..application.folder_recordings import LOCAL, FolderRecordingError, FolderRecordings, error_row, message_for

COMMAND = {"kind": "command", "command": []}
_ID, _FOLDER = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1


class FolderRecordingWindow(QWidget):
    """Shows the recordings of their owner and passes the user's commands on. Closing it stops nothing."""

    visibility_changed = Signal(bool)

    def __init__(self, recordings: FolderRecordings, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.recordings = recordings
        self._windows_job = self._start_job = ""
        self._mine: dict[str, str] = {}  # job id -> what to say when it is done
        self.setObjectName("folderRecordingWindow")
        self._build()
        self.retranslate_ui()
        self._fill_machines()
        settings = recordings._settings()
        self.overlay_check.setChecked(settings.show_overlay)
        self.folder_edit.setText(str(recordings.default_folder()))
        recordings.changed.connect(self._show_recordings)
        recordings.job_finished.connect(self._job_finished)
        self._machine_changed()
        self._show_recordings()
        self.resize(620, 720)

    # Construction

    def _build(self) -> None:
        self.form_group = QGroupBox(self)
        form = QFormLayout(self.form_group)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

        self.machine_combo = QComboBox(self.form_group)
        self.machine_combo.setObjectName("recordingMachine")
        self.machine_combo.setEditable(True)
        self.machine_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.machine_label = QLabel(self.form_group)
        form.addRow(self.machine_label, self.machine_combo)

        self.command_edit = QLineEdit(self.form_group)
        self.command_edit.setObjectName("recordingConnectCommand")
        self.command_label = QLabel(self.form_group)
        form.addRow(self.command_label, self.command_edit)

        self.window_combo = QComboBox(self.form_group)
        self.window_combo.setObjectName("recordingWindow")
        self.window_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.window_combo.setMinimumContentsLength(16)
        self.refresh_button = QPushButton(self.form_group)
        self.refresh_button.setObjectName("recordingWindowsRefresh")
        self.window_label = QLabel(self.form_group)
        form.addRow(self.window_label, self._row(self.window_combo, self.refresh_button))

        self.folder_edit = QLineEdit(self.form_group)
        self.folder_edit.setObjectName("recordingFolder")
        self.browse_button = QPushButton(self.form_group)
        self.browse_button.setObjectName("recordingFolderBrowse")
        self.folder_label = QLabel(self.form_group)
        form.addRow(self.folder_label, self._row(self.folder_edit, self.browse_button))

        self.description_edit = QPlainTextEdit(self.form_group)
        self.description_edit.setObjectName("recordingDescription")
        self.description_edit.setTabChangesFocus(True)
        self.description_edit.setMinimumHeight(3 * self.fontMetrics().lineSpacing() + 12)
        self.description_edit.setMaximumHeight(5 * self.fontMetrics().lineSpacing() + 12)
        self.description_label = QLabel(self.form_group)
        form.addRow(self.description_label, self.description_edit)

        self.overlay_check = QCheckBox(self.form_group)
        self.overlay_check.setObjectName("recordingOverlay")
        form.addRow(self.overlay_check)
        self.timeline_check = QCheckBox(self.form_group)
        self.timeline_check.setObjectName("recordingToTimeline")
        self.timeline_check.setChecked(True)
        form.addRow(self.timeline_check)

        self.start_button = QPushButton(self.form_group)
        self.start_button.setObjectName("recordingStart")
        self.message_label = self._text_label("recordingMessage")
        row = QHBoxLayout()
        row.addWidget(self.start_button)
        row.addWidget(self.message_label, 1)
        form.addRow(row)

        self.rules_group = QGroupBox(self)
        self.rules_label = self._text_label("recordingRules")
        QVBoxLayout(self.rules_group).addWidget(self.rules_label)

        self.list_group = QGroupBox(self)
        self.list = QTreeWidget(self.list_group)
        self.list.setObjectName("recordingList")
        self.list.setRootIsDecorated(False)
        self.list.setColumnCount(5)
        self.list.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.list.header().setStretchLastSection(False)
        self.list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.pause_button, self.snapshot_button, self.stop_button = (
            QPushButton(self.list_group) for _ in range(3))
        self.add_button, self.open_button, self.add_folder_button = (
            QPushButton(self.list_group) for _ in range(3))
        for button, name in ((self.pause_button, "recordingPause"), (self.snapshot_button, "recordingSnapshot"),
                             (self.stop_button, "recordingStop"), (self.add_button, "recordingAdd"),
                             (self.open_button, "recordingOpenFolder"), (self.add_folder_button, "recordingAddFolder")):
            button.setObjectName(name)
        commands = QHBoxLayout()
        for button in (self.pause_button, self.snapshot_button, self.open_button):
            commands.addWidget(button)
        commands.addStretch(1)
        commands.addWidget(self.stop_button)
        commands.addWidget(self.add_button)
        list_layout = QVBoxLayout(self.list_group)
        list_layout.addWidget(self.list, 1)
        list_layout.addLayout(commands)
        list_layout.addWidget(self.add_folder_button, 0, Qt.AlignmentFlag.AlignLeft)

        top = QWidget(self)
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.addWidget(self.form_group)
        top_layout.addWidget(self.rules_group)
        top_layout.addStretch(1)
        self.scroll = scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(top)
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(scroll)
        splitter.addWidget(self.list_group)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        QVBoxLayout(self).addWidget(splitter)

        self.machine_combo.currentIndexChanged.connect(self._machine_changed)
        self.machine_combo.lineEdit().editingFinished.connect(self._machine_changed)
        self.command_edit.editingFinished.connect(self._machine_changed)
        self.refresh_button.clicked.connect(self.refresh_windows)
        self.browse_button.clicked.connect(self._choose_folder)
        self.window_combo.currentIndexChanged.connect(self._sync_actions)
        self.start_button.clicked.connect(self._start)
        self.list.currentItemChanged.connect(lambda *_: self._sync_actions())
        self.pause_button.clicked.connect(self._pause_or_resume)
        self.snapshot_button.clicked.connect(lambda: self._command("snapshot"))
        self.stop_button.clicked.connect(lambda: self._command("stop"))
        self.add_button.clicked.connect(lambda: self._add(self._selected().get("folder", "")))
        self.open_button.clicked.connect(self._open_folder)
        self.add_folder_button.clicked.connect(self._add_from_folder)

    @staticmethod
    def _row(field: QWidget, button: QPushButton) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(button)
        return row

    def _text_label(self, name: str) -> QLabel:
        label = QLabel(self)
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Запись действий в папку"))
        self.form_group.setTitle(self.tr("Новая запись"))
        self.machine_label.setText(self.tr("Компьютер:"))
        self.machine_combo.setToolTip(self.tr(
            "Этот компьютер или другой с Windows. Для SSH введите адрес или имя из настроек SSH: вход должен "
            "проходить по ключу, без вопросов. Модуль записи копируется туда сам."))
        self.command_label.setText(self.tr("Команда:"))
        self.command_edit.setPlaceholderText("ssh -T host python -m screph_action_recording.node")
        self.command_edit.setToolTip(self.tr(
            "Любая команда, чей ввод и вывод доходят до модуля screph_action_recording.node на записываемом "
            "компьютере. Команда нигде не сохраняется."))
        self.window_label.setText(self.tr("Окно:"))
        self.window_combo.setPlaceholderText(message_for("window_required"))
        set_compact_icon(self.refresh_button, self.tr("Обновить список окон"), glyph="refresh")
        self.folder_label.setText(self.tr("Папка:"))
        self.folder_edit.setToolTip(self.tr("Внутри создаётся отдельная папка этой записи. Сама она не удаляется."))
        set_compact_icon(self.browse_button, self.tr("Выбрать папку записей"), glyph="folder-open")
        self.description_label.setText(self.tr("Описание для агента:"))
        self.description_edit.setPlaceholderText(self.tr(
            "Что показано в записи и что с ней сделать. Например: разметить окно входа, лишние кадры удалить."))
        self.overlay_check.setText(self.tr("Показывать рамку и подсказку на записываемом экране"))
        self.timeline_check.setText(self.tr("После записи добавить её на таймлайн клипом"))
        self.start_button.setText(self.tr("Начать запись"))
        self.rules_group.setTitle(self.tr("Что записывается"))
        self.list_group.setTitle(self.tr("Записи"))
        self.list.setHeaderLabels([self.tr("Окно"), self.tr("Состояние"), self.tr("Время"),
                                   self.tr("Действий"), self.tr("Кадров")])
        set_compact_icon(self.snapshot_button, self.tr("Добавить снимок в запись"), glyph="camera")
        self.stop_button.setText(self.tr("Остановить"))
        self.add_button.setText(self.tr("Добавить на таймлайн"))
        set_compact_icon(self.open_button, self.tr("Открыть папку записи"), glyph="folder-external")
        self.add_folder_button.setText(self.tr("Добавить запись из папки…"))
        for index in range(self.machine_combo.count()):
            data = self.machine_combo.itemData(index) or {}
            if data.get("kind") != "ssh":
                self.machine_combo.setItemText(index, self._machine_name(data))
        self._show_rules()
        self.scroll.setMinimumWidth(self.scroll.widget().minimumSizeHint().width()
                                    + self.scroll.verticalScrollBar().sizeHint().width())
        self._show_recordings()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    # Choice of the machine and the window

    def _machine_name(self, machine: dict) -> str:
        return {"local": self.tr("Этот компьютер"),
                "command": self.tr("Другой способ: команда подключения")}.get(machine["kind"]) or machine["name"]

    def _fill_machines(self) -> None:
        self.machine_combo.blockSignals(True)
        for machine in (*self.recordings.machines(), COMMAND):
            self.machine_combo.addItem(self._machine_name(machine), machine)
        last = self.recordings._settings().folder_machine
        self.machine_combo.setCurrentIndex(max(0, self.machine_combo.findText(last) if last else 0))
        self.machine_combo.blockSignals(False)

    def machine(self) -> dict:
        text = self.machine_combo.currentText().strip()
        index = self.machine_combo.findText(text)
        machine = dict(self.machine_combo.itemData(index) if index >= 0 else {"kind": "ssh", "name": text})
        if machine["kind"] == "command":
            from screph_action_recording.machines import split_command

            machine["command"] = split_command(self.command_edit.text())
        return machine

    def _machine_changed(self, *_args) -> None:
        machine = self.machine()
        by_command = machine["kind"] == "command"
        self.command_edit.setVisible(by_command)
        self.command_label.setVisible(by_command)
        self._show_rules()
        if machine != getattr(self, "_listed_machine", None):
            self.window_combo.clear()
            if self.isVisible():
                self.refresh_windows()
        self._sync_actions()

    def refresh_windows(self) -> None:
        machine = self.machine()
        self._chosen_window = self.window_combo.currentData()
        self.window_combo.clear()
        self._listed_machine = machine
        if machine["kind"] == "command" and not machine["command"]:
            self._say(self.tr("Введите команду подключения."))
            return
        self._say(self.tr("Читаю список окон…"))
        self._windows_job = self._try(lambda: self.recordings.list_windows(machine))
        self._sync_actions()

    def _take_windows(self, job: dict) -> None:
        self._windows_job = ""
        if job["state"] == "failed":
            self._say(job["error"], job["details"])
            return
        rows = job["result"]["windows"]
        processes = [row["process"] for row in rows]
        for row in rows:
            # A window is found again after a restart of its program by the process name, unless several are open.
            unique = processes.count(row["process"]) == 1
            choice = {"process": row["process"]} if unique and row["process"] else {"handle": row["handle"]}
            text = "{title} · {process}".format(title=row["title"] or row["class_name"], process=row["process"])
            self.window_combo.addItem(self.tr("{window} (свёрнуто)").format(window=text) if row["minimized"] else text,
                                      choice)
            self.window_combo.setItemData(self.window_combo.count() - 1, text, Qt.ItemDataRole.ToolTipRole)
        # The person chooses: a first row taken by itself would record another program.
        choices = [self.window_combo.itemData(index) for index in range(self.window_combo.count())]
        self.window_combo.setCurrentIndex(choices.index(self._chosen_window) if self._chosen_window in choices else -1)
        self._say("" if rows else self.tr("На этом компьютере нет открытых окон."))
        self._sync_actions()

    def _choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, self.tr("Папка записей"), self.folder_edit.text())
        if chosen:
            self.folder_edit.setText(chosen)

    def _show_rules(self) -> None:
        from screph_action_recording.notice import notice_texts

        remote = self.machine()["kind"] != "local"
        texts = notice_texts(remote=remote, place=platform.node() if remote else "")
        self.rules_label.setText("\n".join(f"• {line}" for line in texts["lines"][:-1]))

    # Commands

    def _try(self, action, done: str = "") -> str:
        """Start a job and remember that its answer belongs to this window."""
        try:
            job = action()
        except (FolderRecordingError, ValueError, OSError) as error:
            row = error_row(error)
            self._say(row["error"], row["details"])
            return ""
        self._mine[job["job_id"]] = done
        return job["job_id"]

    def _start(self) -> None:
        folder = self.folder_edit.text().strip()
        self._say(self.tr("Запускаю запись…"))
        self._start_job = self._try(lambda: self.recordings.start(
            machine=self.machine(), window=self.window_combo.currentData() or {},
            folder="" if folder == str(self.recordings.default_folder()) else folder,
            description=self.description_edit.toPlainText(), overlay=self.overlay_check.isChecked(),
            to_timeline=self.timeline_check.isChecked()),
            self.tr("Запись идёт. Кадры сохраняются в папку записи."))
        self._sync_actions()

    def _command(self, operation: str) -> None:
        texts = {"stop": self.tr("Запись закончена."), "snapshot": self.tr("Снимок добавлен в запись."),
                 "pause": self.tr("Запись на паузе."), "resume": self.tr("Запись продолжается.")}
        self._try(lambda: self.recordings.command(self._selected().get("id", ""), operation), texts[operation])
        self._sync_actions()

    def _pause_or_resume(self) -> None:
        self._command("resume" if self._selected().get("state") == "paused" else "pause")

    def _add(self, folder: str) -> None:
        if folder:
            self._say(self.tr("Добавляю запись на таймлайн…"))
            self._try(lambda: self.recordings.add_to_timeline(folder), self.tr("Запись добавлена на таймлайн клипом."))
            self._sync_actions()

    def _add_from_folder(self) -> None:
        self._add(QFileDialog.getExistingDirectory(
            self, self.tr("Папка с записью действий"), self.folder_edit.text()))

    def _open_folder(self) -> None:
        folder = self._selected().get("folder")
        if folder and Path(folder).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _job_finished(self, job: dict) -> None:
        done = self._mine.pop(job["job_id"], None)
        if job["job_id"] == self._windows_job:
            self._take_windows(job)
            return
        if job["job_id"] == self._start_job:
            self._start_job = ""
        if job["state"] == "failed":
            if done is not None or job["kind"] == "add":
                self._say(job["error"], job["details"])
        elif done:
            self._say(done)
        elif job["kind"] == "add":
            self._say(self.tr("Запись добавлена на таймлайн клипом."))
        self._sync_actions()

    # Presentation

    def _say(self, text: str, details: str = "") -> None:
        self.message_label.setText(text)
        self.message_label.setToolTip(details if details != text else "")

    def _selected(self) -> dict:
        item = self.list.currentItem()
        key = item.data(0, _ID) if item is not None else None
        return next((row for row in self.recordings.recordings() if row["id"] == key), {})

    def _state_text(self, row: dict) -> str:
        return {"recording": self.tr("идёт"), "starting": self.tr("запускается"), "paused": self.tr("на паузе"),
                "finished": self.tr("закончена"), "failed": self.tr("не удалась")}.get(
                    row["state"], self.tr("прервана"))

    def _show_recordings(self) -> None:
        rows = self.recordings.recordings()
        chosen = self.list.currentItem().data(0, _ID) if self.list.currentItem() is not None else None
        if [self.list.topLevelItem(index).data(0, _ID) for index in range(self.list.topLevelItemCount())] != [
                row["id"] for row in rows]:
            self.list.clear()
            for row in rows:
                item = QTreeWidgetItem(self.list)
                item.setData(0, _ID, row["id"])
                for column in (2, 3, 4):
                    item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if row["id"] == chosen:
                    self.list.setCurrentItem(item)
            if self.list.currentItem() is None and rows:
                self.list.setCurrentItem(self.list.topLevelItem(0))
        for index, row in enumerate(rows):
            item, window, machine = self.list.topLevelItem(index), row.get("window") or {}, row.get("machine") or LOCAL
            name = str(window.get("title") or window.get("process") or Path(row["folder"]).name)
            seconds = int(row.get("elapsed_ms") or 0) // 1000
            item.setText(0, name if machine["kind"] == "local" else f"{name} · {machine['name']}")
            item.setText(1, self._state_text(row))
            item.setText(2, f"{seconds // 60}:{seconds % 60:02d}")
            item.setText(3, str(row.get("actions", 0)))
            item.setText(4, str(row.get("frames", 0)))
            item.setToolTip(0, "\n".join(filter(None, (name, row["folder"], str(row.get("error") or "")))))
        self._sync_actions()

    def _sync_actions(self, *_args) -> None:
        blocker = self.recordings.blocker()
        row = self._selected()
        running, paused = bool(row.get("running")), row.get("state") == "paused"
        self.start_button.setEnabled(not blocker and not self._start_job and self.window_combo.currentData() is not None)
        self.refresh_button.setEnabled(not blocker and not self._windows_job)
        self.pause_button.setEnabled(running)
        set_compact_icon(self.pause_button, self.tr("Продолжить запись") if paused else self.tr("Поставить на паузу"),
                         glyph="play" if paused else "pause")
        self.snapshot_button.setEnabled(running and not paused)
        self.stop_button.setEnabled(running)
        self.add_button.setEnabled(bool(row) and not running and not blocker)
        self.open_button.setEnabled(bool(row))
        self.add_folder_button.setEnabled(not blocker)
        if blocker:
            self._say(message_for(blocker))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.recordings.set_watched(True)
        if not event.spontaneous() and not self.window_combo.count() and not self._windows_job:
            self.refresh_windows()
        self.visibility_changed.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not event.spontaneous():
            self.recordings.set_watched(False)
            self.visibility_changed.emit(False)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)
