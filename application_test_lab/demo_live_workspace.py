"""Live authoring adapter over the demonstration's existing execution owner."""
from collections import deque
from copy import deepcopy
import json
from pathlib import Path
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from .demo_authoring import MAX_SCRIPT_BYTES, ScriptStore, default_scene, validate_script, validated_parameter
from .demo_script_catalog import scene_cards
from .demo_timing import emit_timing


class DemoLiveWorkspace(QObject):
    """No executor or animation timer: snapshots follow DemoEditorSession."""

    changed = Signal()
    document_changed = Signal(dict)
    rejected = Signal(str)
    closed = Signal()

    def __init__(self, session):
        super().__init__(session)
        self.session, self.ex = session, session.ex
        self.cards = scene_cards(self.ex.scenario_id)
        self._document = self._expanded(validated_parameter(
            self.ex.parameters.get("demo_script", ""), self.ex.scenario_id))
        self._started = set()
        self._finished = {}
        self._active = []
        self._commands = {}
        self._live_values = {}
        self._runtime_cache_key = None
        self._runtime_cache = None
        self._events = deque(maxlen=160)
        self._message = ""
        self._saved_path = None
        self._saved_value = None
        self._center_baseline = deepcopy(self._document)
        self._pending_document = None
        self._persistence_status = "saved"
        self._persistence_message = ""
        self._closed = False
        self._last_changed = 0.
        signal = getattr(self.ex, "presentation_event", None)
        self._connection = signal.connect(self._on_event) if signal is not None else None

    def _expanded(self, document):
        value = deepcopy(document)
        value["scenes"] = {card.key: deepcopy(value["scenes"].get(card.key, default_scene(card)))
                           for card in self.cards}
        return value

    def document(self):
        return deepcopy(self._document)

    def _runtime_values(self):
        raw = self.ex.parameters.get("demo_script", "")
        if raw != self._runtime_cache_key or self._runtime_cache is None:
            self._runtime_cache = self._expanded(validated_parameter(raw, self.ex.scenario_id))
            self._runtime_cache_key = raw
        return self._runtime_cache

    def _checked(self, document, *, allow_closed=False):
        if self._closed and not allow_closed:
            raise ValueError(self.tr("Показ уже завершён"))
        if not isinstance(document, dict) or document.get("scenario_id") != self.ex.scenario_id:
            raise ValueError(self.tr("Сценарий относится к другой демонстрации"))
        return self._expanded(validate_script(document))

    def _reject(self, error):
        self._message = str(error)
        self.rejected.emit(self._message)
        self.refresh(force=True)

    def save_document(self, document):
        """Save a future-run draft without modifying the running generators."""
        try:
            value = self._checked(document, allow_closed=True)
        except ValueError as error:
            self._reject(error)
            raise
        self._message = ""
        return self._publish(value, (), ())

    def _publish(self, value, applied, deferred):
        self._persist(value)
        changed = value != self._document
        self._document = deepcopy(value)
        result = {"applied_scene_keys": list(applied), "deferred_scene_keys": list(deferred),
                  "saved_path": self._saved_path}
        if changed:
            self.document_changed.emit(self.document())
        self._send_document(applied, deferred)
        self.refresh(force=True)
        return result

    def _send_document(self, applied=(), deferred=()):
        if self._pending_document is not None or self._document == self._center_baseline:
            return
        if self._closed:
            self._persistence_status = "error"
            self._persistence_message = self.tr("Показ завершён; правки сохранены в папке запуска")
            return
        request_id = uuid4().hex
        self._pending_document = {"request_id": request_id, "document": self.document()}
        self._persistence_status = "pending"
        self._persistence_message = self.tr("Копия сохранена в папке запуска; ожидается подтверждение центра")
        emit_timing(self.ex, "demo_editor_document", request_id=request_id,
                    document=self.document(), base_document=deepcopy(self._center_baseline),
                    applied_scene_keys=list(applied), deferred_scene_keys=list(deferred),
                    saved_path=self._saved_path)

    def acknowledge_document(self, acknowledgement):
        """A finite receipt confirms persistence; it never changes live execution."""
        from .demo_document_protocol import validate_document_ack
        ack = validate_document_ack(acknowledgement)
        pending = self._pending_document
        if (pending is None or ack["request_id"] != pending["request_id"]
                or ack["scenario_id"] != self.ex.scenario_id):
            return {"accepted": False, "error": "No matching pending demonstration document"}
        if ack["status"] == "rejected":
            self._pending_document = None
            self._persistence_status = "error"
            self._persistence_message = ack["error"]
            self.refresh(force=True)
            return {"accepted": True}
        merged = self._expanded(ack["document"])
        local = self.document()
        for key in local["scenes"]:
            for field in local["scenes"][key]:
                if local["scenes"][key][field] == pending["document"]["scenes"][key][field]:
                    local["scenes"][key][field] = deepcopy(merged["scenes"][key][field])
        local = validate_script(local)
        self._persist(local)
        self._center_baseline = merged
        self._pending_document = None
        changed = local != self._document
        self._document = local
        self._persistence_status = "saved"
        self._persistence_message = self.tr("Сценарий сохранён в центре и в папке запуска")
        if changed:
            self.document_changed.emit(self.document())
        self._send_document()
        self.refresh(force=True)
        return {"accepted": True}

    def _persist(self, value):
        output = getattr(self.ex, "output", None)
        if output is not None and value != self._saved_value:
            store = ScriptStore(Path(output) / "edited-scripts", use_builtin=False)
            self._saved_path = str(store.save(value))
            self._saved_value = deepcopy(value)

    @staticmethod
    def _speech(scene):
        from screph_character.speech_score import parse_score
        texts = [scene.get("speech_text", ""), scene.get("result_speech", "")]
        texts.extend(command["speech_text"] for command in scene.get("commands", ())
                     if command["kind"] == "caption")
        return {parse_score(text).speech_text for text in texts if parse_score(text).speech_text.strip()}

    def _verify_speech(self, previous, updated):
        if not self.ex.parameters.get("narration_enabled", False):
            return
        from .narration import narration_asset
        from .narration_locales import current_narration_locale, localized_text
        voice = getattr(self.ex, "demo_narration", None)
        locale = getattr(voice, "locale", None) or self.ex.parameters.get("narration_locale", "auto")
        if locale == "auto":
            locale = current_narration_locale()
        resolver = getattr(voice, "text_resolver", None) or localized_text
        for text in sorted(self._speech(updated) - self._speech(previous)):
            try:
                narration_asset(resolver(text, locale), root=getattr(voice, "asset_directory", None),
                                locale=locale)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
                raise ValueError(self.tr("Для новой реплики нет готовой озвучки. Сохраните сценарий для следующего запуска.")
                                 + " " + str(error)) from error

    def apply_document(self, document):
        """Atomically apply only unstarted scenes while the shared clock is paused."""
        try:
            value = self._checked(document)
            if not self.session._user_paused or not self.ex.clock.paused:
                raise ValueError(self.tr("Приостановите показ перед применением сценария"))
            if getattr(self.ex, "advancing", False):
                raise ValueError(self.tr("Дождитесь завершения текущего действия"))
            runtime = validated_parameter(self.ex.parameters.get("demo_script", ""), self.ex.scenario_id)
            runtime_values = self._runtime_values()
            applied, deferred = [], []
            for key, scene in value["scenes"].items():
                if scene == runtime_values["scenes"][key]:
                    continue
                if key in self._started:
                    deferred.append(key)
                    continue
                if not next(card for card in self.cards if card.key == key).commands_supported:
                    # Native nested scenes may have captured their values already.
                    deferred.append(key)
                    continue
                self._verify_speech(runtime_values["scenes"][key], scene)
                applied.append(key)
            for key in applied:
                runtime["scenes"][key] = deepcopy(value["scenes"][key])
            # Validation and all local audio checks precede this single mutation.
            self._persist(value)
            self.ex.parameters = {**self.ex.parameters,
                                  "demo_script": json.dumps(runtime, ensure_ascii=False)}
            if applied:
                emit_timing(self.ex, "demo_editor_runtime_applied", applied_scene_keys=applied)
            self._message = (self.tr("Изменения применены к будущим сценам") if applied else
                             self.tr("Изменения сохранены для следующего запуска"))
            if deferred:
                self._message += self.tr("; начатые и вложенные сцены не переигрываются")
            return self._publish(value, applied, deferred)
        except ValueError as error:
            self._reject(error)
            raise

    def scene_entered(self, scene):
        self._started.add(scene.key)
        self._active.append(scene.key)
        self._commands[scene.key] = {}
        base = self._runtime_values()["scenes"].get(scene.key, {})
        self._live_values[scene.key] = {**deepcopy(base), **deepcopy(scene.values)}
        if hasattr(scene, "commands"):
            self._live_values[scene.key]["commands"] = deepcopy(scene.commands)
        self.refresh(force=True)

    def scene_left(self, scene):
        status = getattr(scene, "evidence", {}).get("status", "completed")
        self._finished[scene.key] = status
        if scene.key in self._active:
            self._active.remove(scene.key)
        self.refresh(force=True)

    def command_started(self, scene, index):
        self._commands.setdefault(scene.key, {})[index] = {
            "status": "running", "started_s": self._active_time(), "finished_s": None}
        self.refresh(force=True)

    def command_finished(self, scene, index):
        row = self._commands.setdefault(scene.key, {}).setdefault(index, {})
        row.update(status="completed", finished_s=self._active_time())
        self.refresh(force=True)

    def _active_time(self):
        clock = getattr(self.ex, "clock", None)
        return round(clock.elapsed(), 3) if clock is not None else 0.

    def _on_event(self, event):
        if self._closed:
            return
        kind = event.get("event", "")
        if kind == "demo_editor_gesture":
            key, gesture = event["scene"], event["gesture"]
            if key in self._document["scenes"]:
                gestures = self._document["scenes"][key]["gestures"]
                if not any(item["id"] == gesture["id"] for item in gestures):
                    gestures.append(deepcopy(gesture))
                    self.document_changed.emit(self.document())
        if kind in {"audio_start", "audio_end", "demo_gesture_start", "demo_gesture_end",
                    "wait_pending", "wait_end", "demo_editor_error"}:
            self._events.append({"kind": kind, "label": event.get("text") or event.get("reason") or kind,
                                 "scene_key": self._active[-1] if self._active else "",
                                 "active_s": event.get("active_s", self._active_time())})
        if kind == "demo_editor_error":
            self._message = event.get("error", "")
        self.refresh()

    def refresh(self, *, force=False):
        now = monotonic()
        if not self._closed and (force or now - self._last_changed >= .2):
            self._last_changed = now
            self.changed.emit()

    def snapshot(self):
        scenes, timeline = [], []
        runtime = self._runtime_values()
        current = self._active[-1] if self._active else ""
        for card in self.cards:
            state = ("running" if card.key in self._active else
                     self._finished.get(card.key, "upcoming"))
            values = self._live_values.get(card.key, runtime["scenes"][card.key])
            scenes.append({"key": card.key, "title": values["title"], "status": state})
            for index, command in enumerate(values["commands"]):
                label = {"action": card.action, "narration": values["speech_text"],
                         "caption": command.get("text", ""), "focus": command.get("target", ""),
                         "pause": self.tr("Пауза %s с") % command.get("seconds", 0)}[command["kind"]]
                progress = self._commands.get(card.key, {}).get(index, {})
                timeline.append({"scene_key": card.key, "command_index": index, "kind": command["kind"],
                                 "label": label, "status": "upcoming", "started_s": None,
                                 "finished_s": None, **progress})
        return {"scenario_id": self.ex.scenario_id, "paused": self.session._user_paused,
                "closed": self._closed, "active_s": self._active_time(), "scene_key": current,
                "scenes": scenes, "timeline": timeline, "events": list(self._events),
                "status": "closed" if self._closed else "paused" if self.session._user_paused else "playing",
                "message": self._message or self.session.status_message,
                "saved_path": self._saved_path,
                "persistence_status": self._persistence_status,
                "persistence_message": self._persistence_message,
                "hold_seconds": self.session.hold_seconds,
                "restore_available": bool(self.session._zoom_record and self.session.zoom is not None
                                          and self.session.zoom.busy),
                "release_available": self.session.actor is not None}

    def toggle_pause(self):
        self.session.invoke(self.session.toggle_pause)
        self.refresh(force=True)

    def restore_zoom(self):
        self.session.invoke(self.session.restore_zoom)
        self.refresh(force=True)

    def release_character(self):
        self.session.invoke(self.session.release_character)
        self.refresh(force=True)

    def set_hold_seconds(self, seconds):
        if not 0 <= seconds <= 60:
            raise ValueError(self.tr("Удержание зума должно быть от 0 до 60 секунд"))
        self.session.hold_seconds = float(seconds)

    def cancel(self):
        if not self._closed:
            self.ex.cancel()

    def save_recovery_json(self, text):
        """Keep unfinished JSON as inert text within this execution's artifacts."""
        output = getattr(self.ex, "output", None)
        if output is None or len(text.encode("utf-8")) > MAX_SCRIPT_BYTES:
            return None
        path = Path(output) / "demo-live-draft.json.txt"
        if path.is_symlink():
            raise ValueError(self.tr("Недопустимый путь черновика"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._connection is not None:
            QObject.disconnect(self._connection)
            self._connection = None
        self.closed.emit()
