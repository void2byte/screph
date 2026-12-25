"""Local scene authoring; playback receives a separate document snapshot."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QTabWidget,
    QVBoxLayout, QWidget,
)

from ..demo_authoring import (
    FOCUS_TARGETS, MAX_SCRIPT_BYTES, ScriptStore, default_scene, empty_script,
    export_agent_brief, validate_script,
)
from ..demo_script_catalog import scene_cards
from ..demonstrations import DEMONSTRATIONS
from ui_common.non_blocking_dialogs import show_non_blocking_dialog


class DemoScriptEditor(QWidget):
    """Bounded scene browser with debounced, recoverable local saves."""

    scenario_selected = Signal(str)
    editor_run_requested = Signal(str)
    TIMINGS = ("pointer_move", "before_click", "click_hold", "feedback", "drag", "scroll")

    def __init__(self, parent=None, *, store=None, live_mode=False):
        super().__init__(parent)
        self.setObjectName("applicationTestLabDemoScriptEditor")
        self.store = store if store is not None else ScriptStore()
        self._live_mode = live_mode
        self._documents = {}
        self._orphan_titles = {}
        self._cards = {}
        self._history = {}
        self._scenario_id = ""
        self._key = ""
        self._loading = False
        self._commands = []
        self._save_error = ""
        self._errors = {}
        self._load_errors = {}
        self._dirty = set()
        self._running = False
        self._status_kind = ""
        self._export_dialog = None
        self._import_dialog = None
        self._captured_ids = set()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(450)
        self._timer.timeout.connect(self.save)
        self._build_ui()
        self.retranslate_ui()
        application = QApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.save)

    def _named(self, widget, name):
        widget.setObjectName("demoScript" + name)
        return widget

    def _build_ui(self):
        layout = QVBoxLayout(self)
        self.scenarios = self._named(QComboBox(self), "Scenario")
        for definition in DEMONSTRATIONS:
            self.scenarios.addItem(definition.title, definition.scenario_id)
        self.scenarios.currentIndexChanged.connect(self._choose_scenario)
        layout.addWidget(self.scenarios)
        self.notice = QLabel(self)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        browser = QWidget(self.splitter)
        browser_layout = QVBoxLayout(browser)
        browser_layout.setContentsMargins(0, 0, 0, 0)
        self.search = self._named(QLineEdit(browser), "Search")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        browser_layout.addWidget(self.search)
        self.scenes = self._named(QListWidget(browser), "Scenes")
        self.scenes.currentItemChanged.connect(self._choose_scene)
        browser_layout.addWidget(self.scenes)
        self.details = QWidget(self.splitter)
        detail_layout = QVBoxLayout(self.details)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.scene_title = QLabel(self.details)
        self.scene_title.setWordWrap(True)
        detail_layout.addWidget(self.scene_title)
        self.source = QLabel(self.details)
        self.source.setWordWrap(True)
        self.source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_layout.addWidget(self.source)
        self.tabs = self._named(QTabWidget(self.details), "SceneTabs")
        detail_layout.addWidget(self.tabs, 1)
        self.texts = QWidget(self.tabs)
        text_layout = QVBoxLayout(self.texts)
        self.text_fields = {}
        self.text_labels = {}
        for field in ("title", "visual_text", "speech_text", "result_text", "result_speech"):
            label = QLabel(self.texts)
            edit = self._named(QPlainTextEdit(self.texts), field)
            if field == "title":
                edit.setMaximumHeight(60)
            edit.setTabChangesFocus(True)
            edit.textChanged.connect(self._changed)
            text_layout.addWidget(label)
            text_layout.addWidget(edit, 1)
            self.text_fields[field] = edit
            self.text_labels[field] = label
        self.speech_status = QLabel(self.texts)
        self.speech_status.setWordWrap(True)
        text_layout.addWidget(self.speech_status)
        self.tabs.addTab(self.texts, "")
        self.timing_page = QWidget(self.tabs)
        self.timing_form = QFormLayout(self.timing_page)
        self.minimum_seconds = self._seconds("MinimumSeconds", 300)
        self.timing_form.addRow(QLabel(self.timing_page), self.minimum_seconds)
        self.timing_controls = {}
        for field in self.TIMINGS:
            row = QWidget(self.timing_page)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            enabled = self._named(QCheckBox(row), field + "Override")
            spin = self._seconds(field, 30, 0.01 if field in ("pointer_move", "drag", "scroll") else 0)
            spin.setEnabled(False)
            enabled.toggled.connect(spin.setEnabled)
            enabled.toggled.connect(self._changed)
            row_layout.addWidget(enabled)
            row_layout.addWidget(spin, 1)
            self.timing_controls[field] = (enabled, spin)
            self.timing_form.addRow(QLabel(self.timing_page), row)
        self.timing_note = QLabel(self.timing_page)
        self.timing_note.setWordWrap(True)
        self.timing_form.addRow(self.timing_note)
        self.tabs.addTab(self.timing_page, "")
        self.command_page = QWidget(self.tabs)
        command_layout = QVBoxLayout(self.command_page)
        self.command_notice = QLabel(self.command_page)
        self.command_notice.setWordWrap(True)
        command_layout.addWidget(self.command_notice)
        self.command_list = self._named(QListWidget(self.command_page), "Commands")
        self.command_list.currentRowChanged.connect(self._show_command)
        command_layout.addWidget(self.command_list, 1)
        buttons = QHBoxLayout()
        self.add_kind = self._named(QComboBox(self.command_page), "AddKind")
        for kind in ("pause", "caption", "focus"):
            self.add_kind.addItem(kind, kind)
        buttons.addWidget(self.add_kind, 1)
        self.command_buttons = {}
        for key, handler in (("add", self._add_command), ("delete", self._delete_command),
                             ("up", lambda: self._move_command(-1)), ("down", lambda: self._move_command(1))):
            button = self._named(QPushButton(self.command_page), "Command" + key.title())
            button.clicked.connect(handler)
            buttons.addWidget(button)
            self.command_buttons[key] = button
        command_layout.addLayout(buttons)
        self.command_form = QFormLayout()
        self.command_seconds = self._seconds("CommandSeconds", 300)
        self.command_text = self._named(QPlainTextEdit(self.command_page), "CommandText")
        self.command_speech = self._named(QPlainTextEdit(self.command_page), "CommandSpeech")
        self.command_target = self._named(QComboBox(self.command_page), "CommandTarget")
        for target in FOCUS_TARGETS:
            self.command_target.addItem(target, target)
        for widget in (self.command_text, self.command_speech):
            widget.setTabChangesFocus(True)
            widget.textChanged.connect(self._edit_command)
        self.command_seconds.valueChanged.connect(self._edit_command)
        self.command_target.currentIndexChanged.connect(self._edit_command)
        for widget in (self.command_seconds, self.command_text, self.command_speech, self.command_target):
            self.command_form.addRow(QLabel(self.command_page), widget)
        command_layout.addLayout(self.command_form)
        self.tabs.addTab(self.command_page, "")
        self.notes = self._named(QPlainTextEdit(self.tabs), "AgentNotes")
        self.notes.setTabChangesFocus(True)
        self.notes.textChanged.connect(self._changed)
        self.tabs.addTab(self.notes, "")
        from .demo_motion_editor import DemoMotionEditor
        self.motion = DemoMotionEditor(self.tabs)
        self.motion.changed.connect(self._changed)
        self.tabs.addTab(self.motion, "")
        from screph_character.score_editor import SpeechScoreEditor
        self.score = SpeechScoreEditor(self.text_fields["speech_text"], self.text_fields["result_speech"], self.tabs,
                                       compact=self._live_mode)
        self.score.edit_text_requested.connect(self._focus_speech_text)
        self.tabs.addTab(self.score, "")
        actions = QVBoxLayout()
        self.buttons = {}
        for key, handler in (("save", lambda: self.save(explicit=True)), ("undo", self._undo), ("reset", self._reset),
                             ("accept", self._accept_source), ("export", self._browse_export),
                             ("import", self._browse_import), ("copy", self._copy_brief),
                             ("preview", lambda: self.editor_run_requested.emit(self._scenario_id))):
            button = self._named(QPushButton(self), key.title())
            button.clicked.connect(handler)
            self.buttons[key] = button
            if self._live_mode and key not in ("undo", "reset"):
                button.hide()
        primary_actions = QHBoxLayout()
        for key in ("save", "undo", "reset", "copy"):
            primary_actions.addWidget(self.buttons[key])
        primary_actions.addStretch(1)
        for key in ("export", "import", "preview"):
            primary_actions.addWidget(self.buttons[key])
        actions.addLayout(primary_actions)
        source_actions = QHBoxLayout()
        source_actions.addWidget(self.buttons["accept"])
        source_actions.addStretch(1)
        actions.addLayout(source_actions)
        focus_order = ("save", "undo", "reset", "copy", "export", "import", "preview", "accept")
        for previous, following in zip(focus_order, focus_order[1:]):
            QWidget.setTabOrder(self.buttons[previous], self.buttons[following])
        layout.addWidget(self.splitter, 1)
        layout.addLayout(actions)
        self.status = self._named(QLabel(self), "Status")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes((280, 820))

    def _seconds(self, name, maximum, minimum=0):
        spin = self._named(QDoubleSpinBox(self), name)
        spin.setRange(minimum, maximum)
        spin.setDecimals(2)
        spin.setSingleStep(0.1)
        spin.valueChanged.connect(self._changed)
        return spin

    def _choose_scenario(self):
        if not self._loading:
            scenario_id = str(self.scenarios.currentData() or "")
            self.set_scenario(scenario_id)
            self.scenario_selected.emit(scenario_id)

    def set_scenario(self, scenario_id):
        if self._scenario_id == scenario_id:
            return
        if self._scenario_id:
            self.save()
        self._timer.stop()
        self._loading = True
        try:
            self._scenario_id = scenario_id
            self._key = ""
            self._cards = {card.key: card for card in scene_cards(scenario_id)}
            if scenario_id not in self._documents:
                try:
                    self._documents[scenario_id] = self.store.load(scenario_id)
                except Exception as exc:
                    self._documents[scenario_id] = empty_script(scenario_id)
                    self._load_errors[scenario_id] = str(exc)
                    self._errors[scenario_id] = str(exc)
            self._save_error = self._errors.get(scenario_id, "")
            self._status_kind = ""
            self.scenarios.setCurrentIndex(self.scenarios.findData(scenario_id))
            self.scenes.clear()
            for card in self._cards.values():
                item = QListWidgetItem(card.title, self.scenes)
                item.setData(Qt.ItemDataRole.UserRole, card.key)
                item.setToolTip(card.key)
            for key, scene in self._documents[scenario_id]["scenes"].items():
                if key not in self._cards:
                    self._orphan_titles[(scenario_id, key)] = scene["title"]
            for (owner, key), title in self._orphan_titles.items():
                if owner == scenario_id and key not in self._cards:
                    item = QListWidgetItem(title, self.scenes)
                    item.setData(Qt.ItemDataRole.UserRole, key)
                    item.setToolTip(key)
            self.search.clear()
        finally:
            self._loading = False
        self.scenes.setCurrentRow(0)
        if not self._cards:
            self.details.setEnabled(False)
        self._update_status()

    def _choose_scene(self, item, previous=None):
        if self._loading:
            return
        self.save()
        self._key = str(item.data(Qt.ItemDataRole.UserRole)) if item else ""
        self._load_scene()

    def _scene(self):
        if not self._key:
            return None
        card = self._cards.get(self._key)
        scene = self._documents[self._scenario_id]["scenes"].get(self._key)
        return deepcopy(scene if scene is not None else default_scene(card) if card else None)

    def _load_scene(self):
        scene = self._scene()
        self.details.setEnabled(scene is not None)
        if scene is None:
            self.scene_title.setText(self.tr("Удалённая сцена сброшена; отмена правки возвращает сохранённые данные."))
            self._loading = True
            try:
                for edit in self.text_fields.values():
                    edit.clear()
                self.notes.clear()
            finally:
                self._loading = False
            self._update_status()
            return
        self._loading = True
        try:
            card = self._cards.get(self._key)
            self.scene_title.setText(scene["title"])
            action = str(card.action).splitlines()[0] if card and card.action else ""
            if len(action) > 160:
                action = action[:157] + "…"
            self.source.setText(self.tr("Действие: {action}\nИсточник: {source}").format(action=action, source=card.source) if card else self.tr("Сцена удалена из исходного сценария. Данные доступны для просмотра и экспорта; «Сбросить сцену» удаляет их из правок."))
            self.source.setToolTip(str(card.action) if card else self._key)
            self.source.setAccessibleDescription(str(card.action) if card else self.source.text())
            for field, edit in self.text_fields.items():
                edit.setPlainText(scene.get(field, ""))
                result = field.startswith("result_")
                visible = not result or bool(scene["result_text"] or scene["result_speech"] or (card and (card.result_text or card.result_speech)))
                edit.setVisible(visible)
                edit.setReadOnly(card is None or (result and self._lost_result(scene, card)))
                self.text_labels[field].setVisible(visible)
            self.minimum_seconds.setValue(scene["minimum_seconds"])
            for field, (enabled, spin) in self.timing_controls.items():
                enabled.setChecked(field in scene["timing"])
                spin.setValue(scene["timing"].get(field, spin.minimum()))
            self.notes.setPlainText(scene["agent_notes"])
            self.notes.setReadOnly(card is None)
            self._commands = deepcopy(scene["commands"])
            self.motion.set_gestures(scene["gestures"])
            self._refresh_commands(0)
            self.command_page.setEnabled(bool(card and card.commands_supported))
            self.timing_page.setEnabled(bool(card and card.commands_supported))
        finally:
            self._loading = False
        self.score.refresh()
        self._update_status()

    def _focus_speech_text(self, edit):
        self.tabs.setCurrentWidget(self.texts)
        edit.setFocus(Qt.FocusReason.OtherFocusReason)
        edit.ensureCursorVisible()

    def _read_scene(self):
        scene = self._scene()
        if scene is None:
            return None
        for field, edit in self.text_fields.items():
            scene[field] = edit.toPlainText()
        scene["minimum_seconds"] = self.minimum_seconds.value()
        scene["timing"] = {field: spin.value() for field, (enabled, spin) in self.timing_controls.items() if enabled.isChecked()}
        scene["agent_notes"] = self.notes.toPlainText()
        scene["commands"] = deepcopy(self._commands)
        scene["gestures"] = self.motion.gestures()
        return scene

    def _flush(self, *, remember=True):
        if self._loading or not self._key or self._key not in self._cards:
            return
        scenes = self._documents[self._scenario_id]["scenes"]
        before = scenes.get(self._key)
        scene = self._read_scene()
        after = None if scene == default_scene(self._cards[self._key]) else scene
        if before == after:
            return
        self._dirty.add(self._scenario_id)
        if remember:
            self._history.setdefault((self._scenario_id, self._key), []).append(deepcopy(before))
        if after is None:
            scenes.pop(self._key, None)
        else:
            scenes[self._key] = after
        self._decorate_scenes()

    def _changed(self, *_):
        if self._loading or not self._key:
            return
        self._timer.start()
        self._status_kind = "pending"
        self._update_status()

    def save(self, *_, explicit=False):
        if not self._scenario_id or self._loading:
            return False
        self._timer.stop()
        self._flush()
        document = self._documents[self._scenario_id]
        try:
            if self._scenario_id in self._load_errors and not explicit:
                self.show_error(self._load_errors[self._scenario_id])
                return False
            stale = bool(self._stale_keys(document))
            normalized = validate_script(document, require_current=not stale)
            if self._scenario_id in self._dirty or (explicit and self._scenario_id in self._load_errors):
                if stale:
                    self.store.save(normalized, require_current=False)
                else:
                    self.store.save(normalized)
            self._documents[self._scenario_id] = normalized
            self._dirty.discard(self._scenario_id)
            self._load_errors.pop(self._scenario_id, None)
            self._errors.pop(self._scenario_id, None)
            self._save_error = ""
            self._status_kind = ("stale" if stale else
                                 "saved" if self.store.path_for(self._scenario_id).exists() else "")
        except Exception as exc:
            self._save_error = str(exc)
            self._errors[self._scenario_id] = self._save_error
            self._status_kind = "error"
        self._update_status()
        self._decorate_scenes()
        return not self._save_error and self._status_kind != "stale"

    def document_for(self, scenario_id):
        """Return an independent current snapshot, flushing the active fields."""
        if scenario_id == self._scenario_id:
            self._flush()
        if scenario_id not in self._documents:
            self._documents[scenario_id] = self.store.load(scenario_id)
        if scenario_id in self._load_errors:
            raise ValueError(self._load_errors[scenario_id])
        return deepcopy(validate_script(self._documents[scenario_id]))

    def replace_document(self, document):
        """Replace an explicitly validated author snapshot, preserving selection."""
        value = validate_script(document)
        identity, selected = value["scenario_id"], self._key
        self._timer.stop()
        self._documents[identity] = deepcopy(value)
        self._dirty.discard(identity)
        self._errors.pop(identity, None)
        self._load_errors.pop(identity, None)
        self._history = {key: history for key, history in self._history.items() if key[0] != identity}
        self._scenario_id = ""
        self.set_scenario(identity)
        self.select_scene(selected)

    def select_scene(self, key):
        """Select a scene for authoring; this never moves playback."""
        for row in range(self.scenes.count()):
            if self.scenes.item(row).data(Qt.ItemDataRole.UserRole) == key:
                self.scenes.setCurrentRow(row)
                return

    def record_gesture(self, event):
        """Persist an IPC gesture against the reviewed source, without losing drafts."""
        from ..demo_choreography import validate_gesture
        scenario_id, key = event["scenario_id"], event["scene"]
        gesture = validate_gesture(event["gesture"])
        if gesture["id"] in self._captured_ids:
            return
        self._flush()
        document = self.document_for(scenario_id)
        card = next((card for card in scene_cards(scenario_id) if card.key == key), None)
        if card is None or event["source_hash"] != card.source_hash:
            raise ValueError("Основа записанного жеста изменилась; проверьте сцену")
        before = deepcopy(document["scenes"].get(key))
        scene = document["scenes"].setdefault(key, default_scene(card))
        if any(item["id"] == gesture["id"] for item in scene["gestures"]):
            self._captured_ids.add(gesture["id"])
            return
        scene["gestures"].append(gesture)
        normalized = validate_script(document)
        self.store.save(normalized)
        self._documents[scenario_id] = normalized
        self._captured_ids.add(gesture["id"])
        self._history.setdefault((scenario_id, key), []).append(before)
        self._dirty.discard(scenario_id)
        if scenario_id == self._scenario_id:
            if key == self._key:
                self._load_scene()
            self._decorate_scenes()
            self._status_kind = "saved"
            self._update_status()

    def record_document(self, event):
        """Receive a live-window revision without overwriting another draft."""
        from ..demo_authoring import merge_script_documents
        identity = event["scenario_id"]
        base, incoming = event["base_document"], event["document"]
        if base.get("scenario_id") != identity or incoming.get("scenario_id") != identity:
            raise ValueError("Правки относятся к другой демонстрации")
        local = self.document_for(identity)
        merged = merge_script_documents(base, local, incoming)
        self.store.save(merged)
        if identity == self._scenario_id:
            self.replace_document(merged)
        else:
            self._documents[identity] = merged
        self._dirty.discard(identity)
        self._status_kind = "saved"
        self._update_status()
        return deepcopy(merged)

    def _stale_keys(self, document):
        return [key for key, scene in document["scenes"].items()
                if key not in self._cards or scene["source_hash"] != self._cards[key].source_hash
                or self._lost_result(scene, self._cards.get(key))]

    @staticmethod
    def _lost_result(scene, card):
        return bool(card and not card.result_text and (scene["result_text"] or scene["result_speech"]))

    def _accept_source(self):
        self._flush()
        if self._key in self._cards and self._key in self._documents[self._scenario_id]["scenes"]:
            scene = self._documents[self._scenario_id]["scenes"][self._key]
            self._history.setdefault((self._scenario_id, self._key), []).append(deepcopy(scene))
            scene["source_hash"] = self._cards[self._key].source_hash
            if self._lost_result(scene, self._cards[self._key]):
                scene["result_text"] = ""
                scene["result_speech"] = ""
            if scene == default_scene(self._cards[self._key]):
                self._documents[self._scenario_id]["scenes"].pop(self._key)
            self._dirty.add(self._scenario_id)
            self._load_scene()
            self.save()

    def _undo(self):
        if not self._key:
            return
        self._flush()
        history = self._history.get((self._scenario_id, self._key), [])
        if history:
            previous = history.pop()
            scenes = self._documents[self._scenario_id]["scenes"]
            if previous is None:
                scenes.pop(self._key, None)
            else:
                scenes[self._key] = previous
            self._dirty.add(self._scenario_id)
            self._load_scene()
            self.save()

    def _reset(self):
        if not self._key:
            return
        self._flush()
        scenes = self._documents[self._scenario_id]["scenes"]
        if self._key in scenes:
            self._history.setdefault((self._scenario_id, self._key), []).append(deepcopy(scenes.pop(self._key)))
            self._dirty.add(self._scenario_id)
        self._load_scene()
        self.save()

    def _filter(self, text):
        query = text.casefold().strip()
        for row in range(self.scenes.count()):
            item = self.scenes.item(row)
            key = item.data(Qt.ItemDataRole.UserRole)
            card = self._cards.get(key)
            edit = (self._read_scene() if key == self._key else
                    self._documents[self._scenario_id]["scenes"].get(key))
            if edit is None and card:
                edit = default_scene(card)
            searchable = " ".join((key, edit["title"], edit["visual_text"], edit["speech_text"], edit["agent_notes"])) if edit else key
            item.setHidden(query not in searchable.casefold())

    def _decorate_scenes(self):
        if not self._scenario_id:
            return
        edits = self._documents[self._scenario_id]["scenes"]
        for row in range(self.scenes.count()):
            item = self.scenes.item(row)
            key = item.data(Qt.ItemDataRole.UserRole)
            card = self._cards.get(key)
            edit = edits.get(key)
            title = edit["title"] if edit else card.title if card else self._orphan_titles[(self._scenario_id, key)]
            if card is None:
                title = self.tr("{title} · сцена удалена").format(title=title) if edit else self.tr("{title} · сброшена").format(title=title)
            elif edit and edit != default_scene(card):
                title = self.tr("{title} · основа изменена").format(title=title) if edit["source_hash"] != card.source_hash else self.tr("{title} · правки").format(title=title)
            item.setText(title)

    def _refresh_commands(self, row):
        was_loading = self._loading
        self._loading = True
        try:
            self.command_list.clear()
            for command in self._commands:
                text = self._command_summary(command)
                self.command_list.addItem(text)
                self.command_list.item(self.command_list.count() - 1).setToolTip(
                    str(self._cards[self._key].action) if command["kind"] == "action" and self._key in self._cards else text)
            self.command_list.setCurrentRow(min(row, len(self._commands) - 1))
        finally:
            self._loading = was_loading
        self._show_command(self.command_list.currentRow())

    def _show_command(self, row):
        was_loading = self._loading
        self._loading = True
        try:
            command = self._commands[row] if 0 <= row < len(self._commands) else {}
            kind = command.get("kind")
            self.command_buttons["delete"].setEnabled(kind in ("pause", "caption", "focus"))
            self.command_buttons["up"].setEnabled(row > 0)
            self.command_buttons["down"].setEnabled(0 <= row < len(self._commands) - 1)
            for widget, visible in ((self.command_seconds, kind in ("pause", "caption")),
                                    (self.command_text, kind == "caption"),
                                    (self.command_speech, kind == "caption"),
                                    (self.command_target, kind == "focus")):
                widget.setVisible(visible)
                self.command_form.labelForField(widget).setVisible(visible)
            self.command_seconds.setValue(command.get("seconds", 1))
            self.command_text.setPlainText(command.get("text", ""))
            self.command_speech.setPlainText(command.get("speech_text", ""))
            self.command_target.setCurrentIndex(self.command_target.findData(command.get("target", FOCUS_TARGETS[0])))
        finally:
            self._loading = was_loading

    def _edit_command(self, *_):
        if self._loading:
            return
        row = self.command_list.currentRow()
        if not 0 <= row < len(self._commands):
            return
        command = self._commands[row]
        kind = command["kind"]
        if kind in ("pause", "caption"):
            command["seconds"] = self.command_seconds.value()
        if kind == "caption":
            command["text"] = self.command_text.toPlainText()
            command["speech_text"] = self.command_speech.toPlainText()
        if kind == "focus":
            command["target"] = self.command_target.currentData()
        self.command_list.item(row).setText(self._command_summary(command))
        self._changed()

    def _command_summary(self, command):
        text = self._command_names()[command["kind"]]
        if "seconds" in command:
            text += self.tr(" · {seconds} с").format(seconds=command["seconds"])
        if command["kind"] == "caption":
            text += " · " + command["text"].replace("\n", " ")[:60]
        if command["kind"] == "focus":
            index = self.command_target.findData(command["target"])
            text += " · " + self.command_target.itemText(index)
        return text

    def _add_command(self):
        kind = self.add_kind.currentData()
        command = {"kind": kind}
        if kind == "pause":
            command["seconds"] = 1.0
        elif kind == "caption":
            command.update(text=self.tr("Новая реплика"), speech_text=self.tr("Новая реплика"), seconds=1.0)
        else:
            command["target"] = FOCUS_TARGETS[0]
        row = self.command_list.currentRow() + 1
        self._commands.insert(row, command)
        self._refresh_commands(row)
        self._changed()

    def _delete_command(self):
        row = self.command_list.currentRow()
        if 0 <= row < len(self._commands) and self._commands[row]["kind"] not in ("action", "narration"):
            self._commands.pop(row)
            self._refresh_commands(row)
            self._changed()

    def _move_command(self, offset):
        row = self.command_list.currentRow()
        if 0 <= row < len(self._commands) and 0 <= row + offset < len(self._commands):
            self._commands[row], self._commands[row + offset] = self._commands[row + offset], self._commands[row]
            self._refresh_commands(row + offset)
            self._changed()

    def _browse_export(self):
        if self._export_dialog is not None:
            self._export_dialog.raise_()
            return
        dialog = QFileDialog(self)
        dialog.setWindowTitle(self.tr("Экспорт сценария"))
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter(self.tr("Сценарий JSON (*.json)"))
        dialog.setDefaultSuffix("json")
        dialog.selectFile(self._scenario_id + ".json")
        dialog.fileSelected.connect(self.export_json)
        dialog.finished.connect(lambda: setattr(self, "_export_dialog", None))
        self._export_dialog = dialog
        show_non_blocking_dialog(dialog)

    def export_json(self, path):
        self._flush()
        try:
            document = validate_script(self._documents[self._scenario_id], require_current=False)
            Path(path).write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self.status.setText(self.tr("Сценарий экспортирован: {path}").format(path=path))
        except Exception as exc:
            self.show_error(exc)

    def _browse_import(self):
        if self._import_dialog is not None:
            self._import_dialog.raise_()
            return
        dialog = QFileDialog(self)
        dialog.setWindowTitle(self.tr("Импорт сценария текущей демонстрации"))
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        dialog.setNameFilter(self.tr("Сценарий JSON (*.json)"))
        dialog.fileSelected.connect(self.import_json)
        dialog.finished.connect(lambda: setattr(self, "_import_dialog", None))
        self._import_dialog = dialog
        show_non_blocking_dialog(dialog)

    def import_json(self, path):
        """Validate and atomically save before replacing the current draft."""
        try:
            source = Path(path)
            if source.stat().st_size > MAX_SCRIPT_BYTES:
                raise ValueError(self.tr("Документ демонстрации превышает 256 КБ"))
            document = validate_script(json.loads(source.read_text(encoding="utf-8")))
            if document["scenario_id"] != self._scenario_id:
                raise ValueError(self.tr("Для импорта выберите демонстрацию, которой принадлежит файл"))
            self.store.save(document)
        except Exception as exc:
            self.show_error(exc)
            return False
        scenario_id = self._scenario_id
        self._timer.stop()
        self._documents[scenario_id] = document
        self._dirty.discard(scenario_id)
        self._load_errors.pop(scenario_id, None)
        self._errors.pop(scenario_id, None)
        self._history = {key: value for key, value in self._history.items() if key[0] != scenario_id}
        self._orphan_titles = {key: value for key, value in self._orphan_titles.items() if key[0] != scenario_id}
        self._scenario_id = ""
        self._key = ""
        self.set_scenario(scenario_id)
        self.status.setText(self.tr("Проверенный сценарий импортирован и сохранён: {path}").format(path=path))
        return True

    def _copy_brief(self):
        self._flush()
        try:
            QApplication.clipboard().setText(export_agent_brief(self._documents[self._scenario_id]))
            self.status.setText(self.tr("Задание скопировано. Отправьте его агенту самостоятельно."))
        except Exception as exc:
            self.show_error(exc)

    def show_error(self, error):
        self._save_error = str(error)
        self._errors[self._scenario_id] = self._save_error
        self._status_kind = "error"
        self._update_status()

    def _update_status(self):
        if self._save_error:
            self.status.setText(self.tr("Не удалось сохранить или проверить сценарий: {error}. Правки остаются в редакторе.").format(error=self._save_error))
        elif self._status_kind == "pending":
            self.status.setText(self.tr("Сохранение изменений…"))
        elif self._status_kind == "saved":
            self.status.setText(self.tr("Сохранено локально: {path}").format(path=self.store.path_for(self._scenario_id)))
        elif self._status_kind == "stale":
            self.status.setText(self.tr("Исходный сценарий изменился. Просмотрите сцены и примите новую основу; запуск пока недоступен."))
        else:
            self.status.setText(self.tr("Выберите сцену. Правки сохраняются локально автоматически."))
        if self._live_mode and not self._save_error and self._status_kind != "stale":
            self.status.setText(self.tr("Форма и JSON описывают один сценарий. Применение к текущему показу — отдельной кнопкой."))
        scene = self._read_scene() if self._key else None
        card = self._cards.get(self._key)
        lost_result = bool(scene and self._lost_result(scene, card))
        stale = bool(scene and card and (scene["source_hash"] != card.source_hash or lost_result))
        self.buttons["accept"].setVisible(stale)
        self.buttons["accept"].setText(self.tr("Принять основу и удалить старый результат") if lost_result else self.tr("Принять новую основу"))
        self.buttons["accept"].setAccessibleName(self.buttons["accept"].text())
        if stale and not self._save_error:
            self.status.setText(self.tr("В текущей сцене больше нет отдельного результата. Сохранённые тексты показаны только для чтения. Принятие основы явно удалит эту пару; экспорт сохранит её, отмена правки вернёт.") if lost_result else self.tr("Основа выбранной сцены изменилась. Сверьте тексты и команды, затем нажмите «Принять новую основу»."))
        if scene and card is None and not self._save_error:
            self.status.setText(self.tr("Сцена удалена из исходного сценария. Экспортируйте нужные данные и сбросьте её для запуска; отмена правки возвращает данные в редактор."))
        if scene:
            from ..narration import normalized_text
            try:
                changed = card is None or any(normalized_text(scene[name]) != normalized_text(getattr(card, name))
                                             for name in ("speech_text", "result_speech"))
            except ValueError:
                changed = True  # Keep incomplete author text editable; validation blocks playback.
            captions = any(c["kind"] == "caption" for c in self._commands)
            self.speech_status.setText(self.tr("Речевой текст изменён: для озвучки нужен новый готовый клип. Редактор не создаёт аудио.") if changed or captions else self.tr("Речевой текст совпадает с исходным сценарием. Аудио здесь не создаётся."))
        try:
            self.document_for(self._scenario_id)
            runnable = self.score.valid_scores()
        except (ValueError, KeyError):
            runnable = False
        self.buttons["preview"].setEnabled(not self._running and runnable)
        if self._live_mode:
            self.status.setVisible(bool(self._save_error or stale))

    def set_running(self, running):
        # Edits affect the next plan; the active RunPlan already owns its snapshot.
        self._running = running
        self.buttons["preview"].setEnabled(not running)
        self.notice.setText(self.tr("Показ идёт. Правки сохраняются для следующего запуска.") if running else self.tr("Сохранение не отправляет данные агенту. Изменения применяются в следующем запуске."))
        self._update_status()

    def _command_names(self):
        return {"narration": self.tr("Реплика сцены"), "action": self.tr("Обязательное действие"),
                "pause": self.tr("Пауза"), "caption": self.tr("Дополнительная реплика"), "focus": self.tr("Фокус интерфейса")}

    def retranslate_ui(self):
        # Never reload author text on LanguageChange.
        self.search.setPlaceholderText(self.tr("Поиск сцены или текста"))
        self.search.setAccessibleName(self.tr("Поиск сцены"))
        self.scenarios.setAccessibleName(self.tr("Демонстрация для редактирования"))
        self.scenes.setAccessibleName(self.tr("Сцены демонстрации"))
        self.command_list.setAccessibleName(self.tr("Команды выбранной сцены"))
        self.set_running(self._running)
        for index in range(self.scenarios.count()):
            self.scenarios.setItemText(index, QCoreApplication.translate("ApplicationTestLabCatalog", DEMONSTRATIONS[index].title))
        labels = {"title": self.tr("Заголовок сцены"), "visual_text": self.tr("Экранный текст"),
                  "speech_text": self.tr("Речевой текст"), "result_text": self.tr("Экранный текст результата"),
                  "result_speech": self.tr("Речевой текст результата")}
        for field, label in labels.items():
            self.text_labels[field].setText(label)
            self.text_labels[field].setBuddy(self.text_fields[field])
            self.text_fields[field].setAccessibleName(label)
        for index, title in enumerate((self.tr("Тексты"), self.tr("Длительности"), self.tr("Команды"), self.tr("Заметки агенту"))):
            self.tabs.setTabText(index, title)
        self.tabs.setTabText(self.tabs.indexOf(self.score), self.tr("Партитура Скрепа"))
        self.score.retranslate_ui()
        self.motion.notice.setText(self.tr("Записанные пути и зум приостанавливают продвижение сценария. Метки в реплике выполняются параллельно; редактируйте их во вкладке «Партитура Скрепа». Пробел останавливает показ; клик по указателю записывает курсор, Ctrl + колесо — зум, правый клик — действия."))
        self.notes.setPlaceholderText(self.tr("Что изменить или проверить в этой сцене; эти заметки не исполняются."))
        self.notes.setAccessibleName(self.tr("Заметки агенту для выбранной сцены"))
        self.timing_form.labelForField(self.minimum_seconds).setText(self.tr("Минимальная длительность сцены"))
        timing_labels = (self.tr("Движение указателя"), self.tr("Перед нажатием"), self.tr("Удержание нажатия"), self.tr("Показ результата"), self.tr("Перетаскивание"), self.tr("Прокрутка"))
        for field, label in zip(self.TIMINGS, timing_labels):
            enabled, spin = self.timing_controls[field]
            self.timing_form.labelForField(enabled.parentWidget()).setText(label)
            enabled.setText(self.tr("Задать"))
            enabled.setAccessibleName(self.tr("Задать длительность: {name}").format(name=label))
            spin.setAccessibleName(label)
        for spin in (self.minimum_seconds, self.command_seconds, *(pair[1] for pair in self.timing_controls.values())):
            spin.setSuffix(self.tr(" с"))
        self.minimum_seconds.setAccessibleName(self.tr("Минимальная длительность сцены"))
        self.timing_note.setText(self.tr("Абсолютные секунды. Незаданные длительности используют штатные настройки. Ожидание операций не сокращается."))
        self.command_notice.setText(self.tr("Реплика и обязательное действие присутствуют ровно один раз; их можно перемещать внутри сцены. Порядок обязательных действий между сценами фиксирован из-за зависимостей. Дополнительная реплика показывается при включённом режиме «Показывать подсказки». Если команды недоступны, сцена поддерживает только тексты."))
        names = self._command_names()
        for index in range(self.add_kind.count()):
            self.add_kind.setItemText(index, names[self.add_kind.itemData(index)])
        self.add_kind.setAccessibleName(self.tr("Тип новой команды"))
        for key, title in (("add", self.tr("Добавить")), ("delete", self.tr("Удалить")), ("up", self.tr("Вверх")), ("down", self.tr("Вниз"))):
            if key == "delete":
                self.command_buttons[key].setText(title)
                self.command_buttons[key].setAccessibleName(title)
            else:
                labels = {"add": self.tr("Добавить команду в сцену"),
                          "up": self.tr("Переместить команду вверх"),
                          "down": self.tr("Переместить команду вниз")}
                set_compact_icon(self.command_buttons[key], labels[key], glyph=key)
        for widget, label in ((self.command_seconds, self.tr("Длительность")), (self.command_text, self.tr("Экранная реплика")), (self.command_speech, self.tr("Речевая реплика")), (self.command_target, self.tr("Цель фокуса"))):
            self.command_form.labelForField(widget).setText(label)
            widget.setAccessibleName(label)
        focus_names = (self.tr("Инструмент создания"), self.tr("Вкладки структуры"), self.tr("Область обработки"), self.tr("Расчёт"), self.tr("Голосовая разметка"), self.tr("Голосовая задача"))
        for index, name in enumerate(focus_names):
            self.command_target.setItemText(index, name)
        self.tabs.setTabText(self.tabs.indexOf(self.motion), self.tr("Движения и зум"))
        for key, title in (("save", self.tr("Сохранить")), ("undo", self.tr("Отменить правку сцены")), ("reset", self.tr("Сбросить сцену")), ("accept", self.tr("Принять новую основу")), ("export", self.tr("Экспорт JSON…")), ("import", self.tr("Импорт JSON…")), ("copy", self.tr("Копировать задание агенту")), ("preview", self.tr("Запустить с записью жестов"))):
            if key in ("save", "undo", "copy"):
                glyph = "clipboard" if key == "copy" else key
                label = self.tr("Сохранить сценарий демонстрации") if key == "save" else title
                tooltip = self.tr("Копировать задание в буфер обмена. Агенту ничего не отправляется.") if key == "copy" else None
                set_compact_icon(self.buttons[key], label, glyph=glyph, tooltip=tooltip)
            else:
                self.buttons[key].setText(title)
                self.buttons[key].setAccessibleName(title)
        self.buttons["import"].setToolTip(self.tr("Заменить текущий черновик проверенным JSON этой демонстрации и атомарно сохранить. Импорт требует актуальной основы; старые документы сначала просматриваются в редакторе."))
        self._refresh_commands(self.command_list.currentRow())
        self._decorate_scenes()
        self._update_status()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def closeEvent(self, event):
        self.save()
        super().closeEvent(event)

    def hideEvent(self, event):
        self.save()
        super().hideEvent(event)
