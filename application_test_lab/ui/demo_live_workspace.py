"""Modeless authoring window for one running demonstration."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QFontDatabase, QTextCursor
from PySide6.QtWidgets import (
    QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..demo_authoring import MAX_SCRIPT_BYTES, merge_script_documents, validate_script
from .demo_script_editor import DemoScriptEditor


class _DraftStore:
    """Editor autosave shares the window's draft; it never invents a disk path."""
    def __init__(self, document, changed):
        self.value = deepcopy(document)
        self.changed = changed

    def load(self, identity):
        if identity != self.value["scenario_id"]:
            raise ValueError("A live editor belongs to one demonstration")
        return deepcopy(self.value)

    def save(self, document, *, require_current=True):
        value = validate_script(document, require_current=require_current)
        if value != self.value:
            self.value = deepcopy(value)
            self.changed(value)

    def path_for(self, identity):
        # The embedded editor uses exists() solely for its local-save status.
        return Path() / "__live_demo_draft__" / (identity + ".json")


class DemoLiveWorkspaceWindow(QWidget):
    """One draft, two editing views, and the existing runner's pause owner."""
    def __init__(self, adapter):
        super().__init__(None, Qt.WindowType.Window)
        self.setObjectName("demoLiveWorkspaceWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.adapter = adapter
        self._finished = self._closing = self._switching = self._updating = False
        self._json_dirty = False
        self._snapshot = {}
        self._last_edit_tab = 0
        self._timeline_signature = None
        self._store = _DraftStore(adapter.document(), self._draft_changed)
        self._source_base = deepcopy(self._store.value)
        self._remote_document = deepcopy(self._store.value)
        self._json_timer = QTimer(self)
        self._json_timer.setSingleShot(True)
        self._json_timer.setInterval(600)
        self._json_timer.timeout.connect(self._save_valid_json)
        self._build_ui()
        self._set_json(self._store.value)
        adapter.changed.connect(self._sync_state)
        adapter.document_changed.connect(self._accepted_document)
        adapter.rejected.connect(self._error)
        adapter.closed.connect(self._finish)
        self.retranslate_ui()
        self._sync_state()
        available = self.screen().availableGeometry()
        self.resize(min(1080, available.width() - 40), min(800, available.height() - 60))

    def _button(self, name, handler, parent=None):
        button = QPushButton(parent or self)
        button.setObjectName("demoLiveWorkspace" + name)
        button.clicked.connect(handler)
        return button

    def _build_ui(self):
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.title = QLabel(self)
        self.title.setWordWrap(True)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.pause = self._button("Pause", self.adapter.toggle_pause)
        self.stop = self._button("Stop", self.close)
        header.addWidget(self.title, 1)
        header.addWidget(self.pause)
        header.addWidget(self.stop)
        layout.addLayout(header)

        strip = QHBoxLayout()
        self.strip_headers, self.strip_values = [], []
        for name in ("Previous", "Current", "Upcoming"):
            card = QFrame(self)
            card.setFrameShape(QFrame.Shape.StyledPanel)
            column = QVBoxLayout(card)
            caption, value = QLabel(card), QLabel(card)
            value.setObjectName("demoLiveWorkspace" + name)
            value.setWordWrap(True)
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            column.addWidget(caption)
            column.addWidget(value, 1)
            self.strip_headers.append(caption)
            self.strip_values.append(value)
            strip.addWidget(card, 1)
        layout.addLayout(strip)
        self.current_action = QLabel(self)
        self.current_action.setObjectName("demoLiveWorkspaceAction")
        self.current_action.setWordWrap(True)
        self.current_action.setTextFormat(Qt.TextFormat.PlainText)
        self.current_action.hide()

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("demoLiveWorkspaceTabs")
        self.editor = DemoScriptEditor(self.tabs, store=self._store, live_mode=True)
        self.editor.set_scenario(self._store.value["scenario_id"])
        self.editor.scenarios.hide()
        self.editor.notice.hide()
        self.editor.source.hide()
        self.editor.tabs.setCurrentWidget(self.editor.score)
        self.tabs.addTab(self.editor, "")
        self.json_page = QWidget(self.tabs)
        json_layout = QVBoxLayout(self.json_page)
        json_layout.setContentsMargins(0, 0, 0, 0)
        self.json_note = QLabel(self.json_page)
        self.json_note.setWordWrap(True)
        json_layout.addWidget(self.json_note)
        self.json_edit = QPlainTextEdit(self.json_page)
        self.json_edit.setObjectName("demoLiveWorkspaceJson")
        self.json_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.json_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.json_edit.textChanged.connect(self._json_changed)
        json_layout.addWidget(self.json_edit, 1)
        self.format_json = self._button("FormatJson", self._format_json, self.json_page)
        json_layout.addWidget(self.format_json)
        self.tabs.addTab(self.json_page, "")
        self.history = QTreeWidget(self.tabs)
        self.history.setObjectName("demoLiveWorkspaceHistory")
        self.history.setColumnCount(3)
        self.history.setRootIsDecorated(False)
        self.history.setUniformRowHeights(True)
        self.history.setColumnWidth(0, 105)
        self.history.setColumnWidth(1, 195)
        self.tabs.addTab(self.history, "")
        self.tabs.currentChanged.connect(self._switch_tab)
        layout.addWidget(self.tabs, 1)

        self.policy = QLabel(self)
        self.policy.setWordWrap(True)
        layout.addWidget(self.policy)
        row = QHBoxLayout()
        self.save = self._button("Save", self._save)
        self.apply = self._button("Apply", self._apply)
        row.addWidget(self.save)
        row.addWidget(self.apply)
        row.addStretch()
        self.restore = self._button("RestoreZoom", self.adapter.restore_zoom)
        self.release = self._button("ReleaseCharacter", self.adapter.release_character)
        self.hold = QDoubleSpinBox(self)
        self.hold.setObjectName("demoLiveWorkspaceZoomHold")
        self.hold.setRange(0, 60)
        self.hold.setDecimals(1)
        self.hold.setValue(2)
        self.hold.valueChanged.connect(self._hold_changed)
        row.addWidget(self.restore)
        row.addWidget(self.hold)
        row.addWidget(self.release)
        layout.addLayout(row)
        self.status = QLabel(self)
        self.status.setObjectName("demoLiveWorkspaceStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)

    def _hold_changed(self, seconds):
        self.adapter.set_hold_seconds(seconds)

    def _set_json(self, document):
        self._updating = True
        try:
            self.json_edit.setPlainText(json.dumps(document, ensure_ascii=False, indent=2))
            self._json_dirty = False
        finally:
            self._updating = False

    def _json_changed(self):
        if not self._updating:
            self._json_dirty = True
            self._json_timer.start()

    def _parse_json(self):
        raw = self.json_edit.toPlainText()
        if len(raw.encode("utf-8")) > MAX_SCRIPT_BYTES:
            raise ValueError(self.tr("JSON превышает допустимый размер сценария."))
        value = validate_script(json.loads(raw))
        if value["scenario_id"] != self._store.value["scenario_id"]:
            raise ValueError(self.tr("В этом окне можно редактировать только запущенную демонстрацию."))
        return value

    def _document(self):
        if self._last_edit_tab == 1:
            return self._parse_json()
        return self.editor.document_for(self._store.value["scenario_id"])

    def _reconciled(self, candidate):
        return merge_script_documents(self._source_base, candidate, self._remote_document)

    def _publish(self, candidate, *, apply=False):
        value = self._reconciled(candidate)
        self._updating = True
        try:
            result = (self.adapter.apply_document(value) if apply else self.adapter.save_document(value))
            self._source_base = deepcopy(candidate)
            self._remote_document = self.adapter.document()
        finally:
            self._updating = False
        return result

    def _draft_changed(self, value):
        if self._finished or self._updating:
            return
        try:
            self._publish(value)
            if not self._json_dirty:
                self._set_json(value)
            self._show_persistence()
        except (ValueError, OSError) as error:
            self._error(str(error))

    def _accepted_document(self, value):
        # Acknowledgements must not replace an unfinished JSON or form edit.
        self._remote_document = deepcopy(value)
        if self._updating or self._json_dirty:
            return
        try:
            current = self.editor.document_for(value["scenario_id"])
        except ValueError:
            return
        try:
            merged = self._reconciled(current)
            canonical_current = merge_script_documents(current, current, current)
        except ValueError as error:
            self._error(str(error))
            return
        if merged == canonical_current:
            return
        if not self.editor._timer.isActive():
            self._store.value = deepcopy(merged)
            self._source_base = deepcopy(merged)
            self.editor.replace_document(merged)
            self._set_json(merged)

    def _save_valid_json(self):
        if self._finished or not self._json_dirty:
            return
        try:
            value = self._parse_json()
            self._publish(value)
            self._store.value = deepcopy(value)
            self._show_persistence()
        except (ValueError, OSError) as error:
            self._error(str(error))

    def _switch_tab(self, index):
        if self._switching or index == 2 or index == self._last_edit_tab:
            return
        self._switching = True
        try:
            if index == 1:
                value = self._reconciled(self.editor.document_for(self._store.value["scenario_id"]))
                self._store.save(value)
                self._set_json(value)
            else:
                value = self._reconciled(self._parse_json())
                self._store.save(value)
                self._json_dirty = False
                self.editor.replace_document(value)
            self._source_base = deepcopy(value)
            self._last_edit_tab = index
        except (ValueError, OSError) as error:
            self.tabs.setCurrentIndex(1 - index)
            self._error(str(error))
        finally:
            self._switching = False

    def _format_json(self):
        try:
            value = self._reconciled(self._parse_json())
            cursor = self.json_edit.textCursor()
            position = cursor.position()
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(json.dumps(value, ensure_ascii=False, indent=2))
            cursor.endEditBlock()
            cursor.setPosition(min(position, self.json_edit.document().characterCount() - 1))
            self.json_edit.setTextCursor(cursor)
            self._save_valid_json()
        except (ValueError, OSError) as error:
            self._error(str(error))

    def _save(self):
        try:
            value = self._document()
            self._publish(value)
            self._store.value = deepcopy(value)
            self._show_persistence()
            return True
        except (ValueError, OSError) as error:
            self._error(str(error))
            return False

    def _apply(self):
        try:
            result = self._publish(self._document(), apply=True)
            self.status.setText(str(result.get("message", "")) or self.adapter.snapshot().get("message", "")
                               or self.tr("Правки применены к ещё не начавшимся сценам."))
        except (ValueError, OSError) as error:
            self._error(str(error))

    def _error(self, message):
        self.status.setText(self.tr("Не удалось применить правки: {error}").format(error=message))

    def _show_persistence(self):
        state = self.adapter.snapshot()
        status = state.get("persistence_status", "pending")
        message = state.get("persistence_message", "")
        if status == "saved":
            message = message or self.tr("Центр разработки подтвердил сохранение сценария.")
        elif status in ("error", "rejected"):
            message = message or self.tr("Центр разработки не принял правки. Копия осталась в папке показа.")
        else:
            message = message or self.tr("Правки отправлены в центр разработки; ожидается подтверждение.")
        self.status.setText(message)
        self.status.setToolTip(str(state.get("saved_path", "")))

    def _sync_state(self):
        state = self.adapter.snapshot()
        self._snapshot = state
        persistence = (state.get("persistence_status"), state.get("persistence_message"))
        if persistence != getattr(self, "_persistence", persistence):
            self._show_persistence()
        self._persistence = persistence
        paused = bool(state.get("paused"))
        self.pause.setText(self.tr("Продолжить") if paused else self.tr("Пауза"))
        self.pause.setAccessibleName(self.pause.text())
        self.pause.setEnabled(not state.get("closed", False))
        self.apply.setEnabled(paused and not state.get("closed", False))
        self.restore.setEnabled(bool(state.get("restore_available")))
        self.release.setEnabled(bool(state.get("release_available")))
        with QSignalBlocker(self.hold):
            self.hold.setValue(state.get("hold_seconds", 2))
        scenes = state.get("scenes", [])
        key = state.get("scene_key")
        timeline = state.get("timeline", [])
        current = next((i for i, item in enumerate(timeline) if item.get("status") == "running"
                        and item.get("scene_key") == key), -1)
        if current < 0:
            current = next((i for i, item in enumerate(timeline) if item.get("status") == "upcoming"
                            and item.get("scene_key") == key), -1)
        previous = next((i for i in range(current - 1, -1, -1)
                         if timeline[i].get("status") == "completed"), -1)
        upcoming = next((i for i in range(current + 1, len(timeline))
                         if timeline[i].get("status") == "upcoming"), -1)
        for label, index in zip(self.strip_values, (previous, current, upcoming)):
            value = self._action_text(timeline[index]) if index >= 0 else self.tr("—")
            label.setToolTip(value)
            label.setText(value if len(value) <= 125 else value[:122].rstrip() + "…")
        active = float(state.get("active_s", 0))
        scene_title = next((scene["title"] for scene in scenes if scene.get("key") == key), "")
        self.title.setText(self.tr("{scene} · {time} · {state}").format(
            scene=scene_title or self.tr("Настройка демонстрации"),
            time=f"{int(active) // 60:02}:{int(active) % 60:02}",
            state=self.tr("Пауза") if paused else self.tr("Показ идёт")))
        self.current_action.setText(str(state.get("message") or scene_title or self.tr("Подготовка демонстрации…")))
        signature = tuple((item.get("scene_key"), item.get("label"), item.get("status"),
                           item.get("started_s")) for item in timeline)
        if signature != self._timeline_signature:
            self._timeline_signature = signature
            self.history.clear()
            titles = {scene["key"]: scene["title"] for scene in scenes}
            statuses = {"running": self.tr("Сейчас"), "completed": self.tr("Выполнено"),
                        "upcoming": self.tr("Далее")}
            for item in timeline:
                status = statuses.get(item.get("status"), str(item.get("status", "")))
                row = QTreeWidgetItem([status, titles.get(item.get("scene_key"), ""), self._action_text(item)])
                row.setToolTip(2, row.text(2))
                self.history.addTopLevelItem(row)

    def _action_text(self, item):
        from screph_character.speech_score import parse_score
        names = {"narration": self.tr("Озвучка"), "action": self.tr("Действие"),
                 "caption": self.tr("Реплика"), "focus": self.tr("Указание"), "pause": self.tr("Пауза")}
        label = str(item.get("label", ""))
        if item.get("kind") in ("narration", "caption"):
            label = parse_score(label).speech_text
        return names.get(item.get("kind"), self.tr("Действие")) + ": " + " ".join(label.split())

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Демонстрация — сценарий и Скреп"))
        for label, text in zip(self.strip_headers, (self.tr("Предыдущее действие"), self.tr("Сейчас"), self.tr("Следующее действие"))):
            label.setText(text)
        for button, text in ((self.stop, self.tr("Завершить показ")),
                             (self.save, self.tr("Сохранить сценарий")),
                             (self.apply, self.tr("Применить на паузе")),
                             (self.restore, self.tr("Вернуть зум")),
                             (self.release, self.tr("Автодвижение Скрепа")),
                             (self.format_json, self.tr("Проверить и оформить JSON"))):
            button.setText(text)
            button.setAccessibleName(text)
        self.tabs.setTabText(0, self.tr("Сцены и движения"))
        self.tabs.setTabText(1, self.tr("JSON сценария"))
        self.tabs.setTabText(2, self.tr("Ход показа"))
        self.history.setHeaderLabels([self.tr("Состояние"), self.tr("Сцена"), self.tr("Действие")])
        self.history.setAccessibleName(self.tr("Прошедшие и предстоящие действия демонстрации"))
        self.json_edit.setAccessibleName(self.tr("JSON сценария демонстрации"))
        self.json_note.setText(self.tr("Тот же сценарий, что в форме: реплики, команды, длительности и метки Скрепа. Ошибки JSON сохраняют набранный текст в редакторе."))
        self.policy.setText(self.tr("На паузе правки применяются к будущим сценам. Выбор сцены открывает её описание и не перемещает показ."))
        self.apply.setToolTip(self.tr("Поставьте показ на паузу. Изменённая озвучка требует заранее подготовленного аудиоклипа."))
        self.hold.setSuffix(self.tr(" с"))
        self.hold.setAccessibleName(self.tr("Удержание записанного зума"))
        self._timeline_signature = None
        self._sync_state()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _finish(self):
        if self._finished:
            return
        self._json_timer.stop()
        self.editor._timer.stop()
        try:
            self._publish(self._document())
        except (ValueError, OSError):
            self.adapter.save_recovery_json(self._raw_document_text())
        self._finished = True
        self.close()

    def _raw_document_text(self):
        if self._last_edit_tab == 1:
            return self.json_edit.toPlainText()
        value = deepcopy(self.editor._documents[self._store.value["scenario_id"]])
        if self.editor._key:
            value["scenes"][self.editor._key] = self.editor._read_scene()
        return json.dumps(value, ensure_ascii=False, indent=2)

    def closeEvent(self, event):
        if self._closing:
            event.accept()
            return
        if not self._finished and not self._save():
            self.adapter.save_recovery_json(self._raw_document_text())
        self._closing = True
        self._json_timer.stop()
        self.editor._timer.stop()
        if not self._finished:
            self.adapter.cancel()
        event.accept()
