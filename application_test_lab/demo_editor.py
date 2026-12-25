"""Record/replay presentation gestures on the managed runner's live scene."""
from copy import deepcopy
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QEvent, QObject, QPointF, QTimer, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit, QWidget
from shiboken6 import isValid

from .demo_choreography import interpolate, resolve_target, validate_gesture, widget_identity, widget_target
from .demo_timing import emit_timing


def editor_session(execution):
    session = getattr(execution, "demo_editor", None)
    if session is None:
        session = execution.demo_editor = DemoEditorSession(execution)
    return session


def block_execution(execution):
    session = getattr(execution, "demo_editor", None)
    return session is not None and session.blocking()


class DemoEditorSession(QObject):
    """One live owner; capture affects only presentation, never semantic clicks."""
    def __init__(self, execution):
        super().__init__(execution)
        self.ex = execution
        self.enabled = bool(execution.parameters.get("editor_mode", False))
        self.scene = None
        self._scene_stack = []
        self.host = self.cursor = self.actor = self.zoom = None
        self.workspace = self.workspace_window = None
        self.hold_seconds = 2.
        self.status_message = ""
        self._actor_connections = []
        self._scene_started = self._excluded = 0.
        self._pending = []
        self._replay = self._drag = self._zoom_record = None
        self._blocked_since = None
        self._manual = self._clock_owned = self._voice_owned = self._cursor_owned = False
        self._user_paused = False
        self._native_playback = None
        self._native_owned = False
        self._error = ""
        self._menu = None
        self._prepare = None
        self._fallback_cursor = None
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.ex.finishing.connect(self.close)
        if hasattr(self.ex, "defer"):
            self.ex.defer(self.close)
        if self.enabled:
            from .demo_live_workspace import DemoLiveWorkspace
            from .ui.demo_live_workspace import DemoLiveWorkspaceWindow
            self.workspace = DemoLiveWorkspace(self)
            self.workspace_window = DemoLiveWorkspaceWindow(self.workspace)
            self.workspace_window.show()
            QApplication.instance().installEventFilter(self)
            self.timer.start()

    def enter_scene(self, scene):
        if self.scene is not None:
            self._scene_stack.append((self.scene, self._scene_started, self._excluded, self._pending))
        self.scene = scene
        self._scene_started = self.ex.clock.elapsed()
        self._excluded = 0.
        self._pending = deepcopy(scene.values.get("gestures", []))
        if self.workspace is not None:
            self.workspace.scene_entered(scene)
        if self.enabled or self._pending:
            self.timer.start()
            self._sync_host()

    def leave_scene(self, scene):
        if self.scene is not scene:
            return
        if self.workspace is not None:
            self.workspace.scene_left(scene)
        self._cancel_motion()
        self.scene = None
        self._pending.clear()
        if self._scene_stack:
            self.scene, self._scene_started, self._excluded, self._pending = self._scene_stack.pop()
        if not self.enabled:
            self.timer.stop()

    def _sync_host(self):
        host = getattr(self.ex, "host", None)
        if host is None:
            presentation = getattr(self.ex, "presentation", None)
            host = getattr(presentation, "host", None)
        if not isinstance(host, QWidget) or not isValid(host) or not host.isVisible():
            return False
        cursor = getattr(self.ex, "cursor", None)
        if not isinstance(cursor, QWidget):
            cursor = getattr(getattr(self.ex, "presentation", None), "cursor", None)
        if not isinstance(cursor, QWidget) or not isValid(cursor) or cursor.parentWidget() is not host:
            cursor = next((child for child in host.findChildren(QWidget)
                           if child.objectName() == "ScrephTourCursor"), None)
        companion = getattr(self.ex, "demonstration_character", None)
        actor = getattr(getattr(companion, "director", None), "actor", None)
        if actor is not None and not isValid(actor):
            actor = None
        if host is not self.host:
            if self._drag or self._replay or self._zoom_record:
                raise RuntimeError("Окно демонстрации сменилось во время записанного жеста")
            self._release_host()
            self.host = host
        if cursor is None:
            from .guided_tour.overlay import TourCursor
            cursor = self._fallback_cursor = TourCursor(host, active_clock=self.ex.clock)
            cursor.setProperty("robotSurfaceOverlay", True)
            cursor.position = QPointF(host.width() * .75, host.height() * .75)
            cursor._has_position = True
            cursor.show()
        self.cursor = cursor
        if actor is not self.actor:
            self._release_actor()
            self.actor = actor
            if actor is not None and self.enabled:
                actor.set_editor_draggable(True, authoring_guard=lambda: not getattr(self.ex, "advancing", False) and self.scene is not None and self._replay is None)
                self._actor_connections = [actor.editorDragStarted.connect(lambda position: self.invoke(self._character_start, position)),
                                           actor.editorDragFinished.connect(lambda points: self.invoke(self._character_end, points))]
                QApplication.instance().removeEventFilter(self)
                QApplication.instance().installEventFilter(self)
        return True

    def _release_actor(self):
        if self.actor is not None and isValid(self.actor):
            for connection in self._actor_connections:
                QObject.disconnect(connection)
            self.actor.set_editor_draggable(False)
        self._actor_connections.clear()
        self.actor = None

    def _release_host(self):
        self._release_actor()
        if self._fallback_cursor is not None and isValid(self._fallback_cursor):
            self._fallback_cursor.stop()
            self._fallback_cursor.deleteLater()
        self._fallback_cursor = None
        if self.zoom is not None:
            self.zoom.close()
            self.zoom = None
        self.host = self.cursor = None

    def _scene_time(self):
        return max(0., self.ex.clock.elapsed() - self._scene_started - self._excluded)

    def register_native_playback(self, playback):
        """A native lesson owns its phase timer and shared narrator pause."""
        self._native_playback = playback
        self._native_owned = False

    def _begin_block(self, *, manual=False, freeze_cursor=True):
        if self._blocked_since is None:
            self._blocked_since = monotonic()
            self._blocked_active = self.ex.clock.elapsed()
        if freeze_cursor and self.cursor is not None and not self._cursor_owned:
            self._cursor_owned = self.cursor._paused_at is None
            if self._cursor_owned:
                self.cursor.pause()
        if manual and not self._manual:
            self._manual = True
            self._clock_owned = not self.ex.clock.paused
            if self._clock_owned:
                self.ex.clock.pause()
            native = self._native_playback
            self._native_owned = native is not None and native.state in {"running", "narrating", "finishing"}
            if self._native_owned:
                native.pause()
            voice = getattr(self.ex, "demo_narration", None)
            self._voice_owned = (voice is not None and voice.busy and self._clock_owned
                                 and not (native is not None and getattr(native, "narration", None) is voice))
            if self._voice_owned:
                voice.pause()
            emit_timing(self.ex, "demo_editor_pause", paused=True)
        if self.workspace is not None:
            self.workspace.refresh(force=True)

    def _end_block(self):
        if self._blocked_since is None:
            return
        wall_elapsed = monotonic() - self._blocked_since
        active_elapsed = self.ex.clock.elapsed() - self._blocked_active
        self._excluded += active_elapsed
        if self._clock_owned:
            self.ex.clock.resume()
        if self._voice_owned:
            self.ex.demo_narration.resume()
        if self.cursor is not None and isValid(self.cursor) and self._cursor_owned:
            clock = getattr(self.cursor, "clock", None)
            if getattr(self.cursor, "tracing", False) and hasattr(clock, "started"):
                clock.started += active_elapsed
            self.cursor.resume()
        waiting = getattr(self.ex, "waiting", None)
        if waiting is not None:
            if isinstance(waiting, tuple):
                self.ex.waiting = (waiting[0], waiting[1], waiting[2] + wall_elapsed)
            else:
                waiting.deadline += wall_elapsed
                waiting.started += wall_elapsed
        if self._manual:
            emit_timing(self.ex, "demo_editor_pause", paused=False, duration_s=round(wall_elapsed, 3))
        self._manual = False
        if self._native_owned and self._native_playback is not None:
            if self.closed:
                self._native_playback.stop()
            elif self._native_playback.state == "paused":
                self._native_playback.play()
        self._native_owned = False
        self._blocked_since = None
        self._manual = self._clock_owned = self._voice_owned = self._cursor_owned = False
        if self.workspace is not None:
            self.workspace.refresh(force=True)

    def blocking(self):
        self._tick()
        if self._error:
            error, self._error = self._error, ""
            raise RuntimeError(error)
        return self._blocked_since is not None

    @property
    def pending(self):
        return bool(self._pending or self._replay or self._blocked_since is not None)

    @property
    def waiting_for_character(self):
        return self._prepare is not None or bool(self._pending and self._needs_character(self._pending[0]))

    @property
    def replay_paused(self):
        return self._replay is not None and "paused_since" in self._replay

    def _needs_character(self, gesture):
        return self.ex.parameters.get("character_enabled", False) and gesture["kind"] in {"zoom", "character", "character_action"}

    def _character_ready(self):
        return self.actor is not None and self.actor.power.powered and not self.actor.power.busy

    def _prepare_character(self, callback):
        self._prepare = {"started": monotonic(), "callback": callback}
        self._begin_block(manual=True)

    def _tick(self):
        if self.closed or self._error:
            return
        if self.workspace is not None:
            self.workspace.refresh()
        try:
            if self.scene is None:
                return
            if not self._sync_host():
                return
            if self._prepare:
                if self._character_ready():
                    callback = self._prepare["callback"]
                    self._prepare = None
                    callback()
                elif monotonic() - self._prepare["started"] > 15.:
                    raise TimeoutError("Персонаж не готов к редакторскому действию")
            elif self._drag and self._drag.get("follow"):
                point = QCursor.pos()
                if self.host.rect().contains(self.host.mapFromGlobal(point)):
                    self._sample_cursor(QPointF(point))
            elif self._replay is not None:
                self._advance_replay()
            elif (self._blocked_since is None and not self.ex.clock.paused and self._pending
                  and self._scene_time() >= self._pending[0]["at_seconds"]):
                if self._needs_character(self._pending[0]) and not self._character_ready():
                    self._pending_actor_since = getattr(self, "_pending_actor_since", monotonic())
                    if monotonic() - self._pending_actor_since > 15.:
                        raise TimeoutError("Персонаж не готов к записанному действию")
                else:
                    self._start_replay(self._pending.pop(0))
                    self._pending_actor_since = monotonic()
            elif self._zoom_record is not None and self._zoom_record.get("committed") and not self.zoom.busy:
                self._zoom_record = None
                if not self._user_paused:
                    self._end_block()
        except Exception as exc:
            self._capture_error(exc)

    def _capture_error(self, error):
        self._error = str(error) or type(error).__name__
        self.ex.final_evidence.setdefault("demo_editor_errors", []).append(self._error)
        emit_timing(self.ex, "demo_editor_error", error=self._error)
        self._cancel_motion()

    def invoke(self, callback, *args, **kwargs):
        """Contain Qt signal failures and deliver them to the scenario boundary."""
        if self.closed or self._error:
            return
        try:
            return callback(*args, **kwargs)
        except Exception as exc:
            self._capture_error(exc)

    def _cursor_position(self, xy):
        if self.cursor is None:
            raise RuntimeError("Курсор демонстрации отсутствует")
        self.cursor.position = QPointF(xy[0] * self.host.width(), xy[1] * self.host.height())
        self.cursor._has_position = True
        self.cursor.show()
        self.cursor.raise_()
        self.cursor._request_repaint()
        signal = getattr(self.cursor, "position_changed", None)
        if signal is not None:
            signal.emit(QPointF(self.cursor.position))

    def _start_replay(self, gesture):
        if widget_identity(self.host) != gesture["host"]:
            raise ValueError("Окно записанного жеста ещё не открыто или изменилось")
        if gesture["kind"] in {"character", "character_action"} and self.actor is None:
            emit_timing(self.ex, "demo_gesture_skipped", gesture_id=gesture["id"], reason="character_disabled")
            self.ex.final_evidence.setdefault("demo_gestures", []).append({"id": gesture["id"], "kind": gesture["kind"], "status": "skipped", "reason": "character_disabled"})
            return
        if gesture["kind"] == "zoom":
            from screph_character.presentation.zoom import ElementZoom
            from .demo_visual_cues import MINIMUM_ZOOM_SECONDS
            gesture = dict(gesture, hold_seconds=max(gesture["hold_seconds"],
                MINIMUM_ZOOM_SECONDS - gesture["seconds"] * 2 - ElementZoom.LIFT_SECONDS))
        companion = getattr(self.ex, "demonstration_character", None)
        if companion is not None:
            companion.scene_actions.cancel("editor_control")
        self._begin_block(freeze_cursor=gesture["kind"] not in {"character", "character_action"})
        self._replay = {"gesture": gesture, "started": monotonic()}
        self._replay["expected_seconds"] = gesture["seconds"]
        if gesture["kind"] == "zoom":
            from screph_character.presentation.zoom import ElementZoom
            target = resolve_target(self.host, gesture["target"])
            self.zoom = ElementZoom(self.host, actor=self.actor)
            replay = self._replay
            self.zoom.finished.connect(lambda reason: replay.update(zoom_reason=reason))
            self._replay["expected_seconds"] = (gesture["seconds"] * 2 + gesture["hold_seconds"]
                + ElementZoom.LIFT_SECONDS + (ElementZoom.APPROACH_SECONDS + ElementZoom.GRIP_SECONDS if self.actor else 0.))
            if not self.zoom.start(target, scale=gesture["scale"], seconds=gesture["seconds"],
                                   hold_seconds=gesture["hold_seconds"]):
                emit_timing(self.ex, "demo_zoom_start_failed", gesture_id=gesture["id"],
                            failure=self.zoom.last_start_failure)
                raise RuntimeError("Не удалось запустить записанный зум")
        elif gesture["kind"] == "character":
            points = [(point["x"], point["y"]) for point in gesture["points"]]
            if not self.actor.replay_presenter_path(points, seconds=gesture["seconds"]):
                raise RuntimeError("Не удалось повторить перемещение персонажа")
        elif gesture["kind"] == "character_action":
            target = resolve_target(self.host, gesture["target"]) if "target" in gesture else None
            if not self.actor.play_editor_action(gesture["action"], seconds=gesture["seconds"], target=target,
                                                 reduced_motion=self.ex.parameters.get("reduced_motion", False)):
                raise RuntimeError("Не удалось выполнить действие персонажа")
            self._replay["action_run_id"] = self.actor.editor_action.run_id
        elif gesture["kind"] in {"focus", "press"}:
            target = resolve_target(self.host, gesture["target"])
            point = target.mapTo(self.host, target.rect().center())
            start = self.cursor.position if self.cursor is not None else QPointF(point)
            self._replay["path"] = [{"t": 0., "x": start.x() / self.host.width(), "y": start.y() / self.host.height()},
                                    {"t": 1., "x": point.x() / self.host.width(), "y": point.y() / self.host.height()}]
            self._replay["target"] = target
        else:
            self._cursor_position(interpolate(gesture["points"], 0.))
        emit_timing(self.ex, "demo_gesture_start", gesture_id=gesture["id"], kind=gesture["kind"], expected_seconds=self._replay["expected_seconds"])

    def _advance_replay(self):
        if self.replay_paused:
            return
        gesture = self._replay["gesture"]
        elapsed = monotonic() - self._replay["started"]
        fraction = min(1., elapsed / gesture["seconds"])
        if gesture["kind"] in {"cursor", "focus", "press"}:
            self._cursor_position(interpolate(gesture.get("points") or self._replay["path"], fraction))
            done = fraction >= 1.
        elif gesture["kind"] == "character":
            done = not self.actor.busy
        elif gesture["kind"] == "character_action":
            done = (not self.actor.editor_action_busy
                    or self.actor.editor_action.run_id != self._replay["action_run_id"])
        else:
            done = not self.zoom.busy
        if not done:
            if elapsed > gesture["seconds"] * 2 + gesture.get("hold_seconds", 0.) + 15.:
                raise TimeoutError("Записанный жест не завершился")
            return
        expected = self._replay["expected_seconds"]
        row = {"id": gesture["id"], "kind": gesture["kind"], "status": "completed",
               "actual_seconds": round(elapsed, 3), "expected_seconds": round(expected, 3),
               "duration_matches": abs(elapsed - expected) <= max(.25, expected * .15)}
        if "source" in self._replay:
            row["source"] = self._replay["source"]
        if gesture["kind"] == "character_action":
            receipt = next((item for item in reversed(self.actor.editor_action.records)
                            if item["run_id"] == self._replay["action_run_id"]), None)
            reason = receipt["reason"] if receipt is not None else "other_pose_owner"
            row.update(action=gesture["action"], action_run_id=self._replay["action_run_id"], reason=reason,
                       status="completed" if reason == "completed" else "interrupted",
                       actor_seconds=receipt["actual_seconds"] if receipt is not None else None)
        elif gesture["kind"] == "zoom":
            reason = self._replay.get("zoom_reason", "other_pose_owner")
            row.update(reason=reason, status="completed" if reason == "completed" else "interrupted")
        if self._replay.get("pause_seconds"):
            row.update(manual_pause_seconds=round(self._replay["pause_seconds"], 3),
                       wall_seconds=round(elapsed + self._replay["pause_seconds"], 3))
        path = gesture.get("points") or self._replay.get("path")
        if path:
            expected_point = interpolate(path, 1.)
            actual_point = (self.actor.presenter_position if gesture["kind"] == "character" else
                            (self.cursor.position.x() / self.host.width(), self.cursor.position.y() / self.host.height()))
            row.update(expected_point=list(expected_point), final_point=list(actual_point),
                       position_matches=max(abs(actual - target) for actual, target in zip(actual_point, expected_point)) <= .01)
        if gesture["kind"] in {"focus", "press"}:
            target = self._replay["target"]
            if not isValid(target) or not target.isVisibleTo(self.host):
                raise RuntimeError("Элемент указания исчез во время жеста")
            self.cursor._set_target(target)
            if gesture["kind"] == "press":
                self.cursor.click_pulse()
        self.ex.final_evidence.setdefault("demo_gestures", []).append(row)
        emit_timing(self.ex, "demo_gesture_end", **row)
        self._replay = None
        if self.zoom is not None:
            self.zoom.close()
            self.zoom = None
        if not self._user_paused:
            self._end_block()
        if row["status"] == "interrupted":
            raise RuntimeError("Записанный жест прерван: "+row["reason"])

    def _new_gesture(self, kind, at_seconds, seconds):
        return {"id": uuid4().hex, "kind": kind, "at_seconds": round(at_seconds, 3),
                "seconds": round(max(.1, min(30., seconds)), 3), "host": widget_identity(self.host)}

    def _record(self, gesture):
        gesture = validate_gesture(gesture)
        from .demo_script_catalog import scene_cards
        card = next(card for card in scene_cards(self.ex.scenario_id) if card.key == self.scene.key)
        row = {"scene": self.scene.key, "source_hash": card.source_hash, "gesture": gesture}
        self.ex.final_evidence.setdefault("demo_editor_gestures", []).append(row)
        emit_timing(self.ex, "demo_editor_gesture", **row)

    def _normalized(self, position):
        point = self.host.mapFromGlobal(position.toPoint())
        return max(0., min(1., point.x() / max(1, self.host.width()))), max(0., min(1., point.y() / max(1, self.host.height())))

    def _character_start(self, position):
        if self.scene is None or self._replay:
            return
        self._drag = {"kind": "character", "started": monotonic(), "at": self._scene_time()}
        self._begin_block(manual=True, freeze_cursor=False)

    def _character_end(self, points):
        if self._drag is None or self._drag["kind"] != "character":
            return
        points = list(points)
        if len(points) >= 2:
            gesture = self._new_gesture("character", self._drag["at"], monotonic() - self._drag["started"])
            if len(points) > 128:
                points = [points[round(index * (len(points) - 1) / 127)] for index in range(128)]
            gesture["points"] = [{"t": round(index / (len(points) - 1), 6), "x": float(x), "y": float(y)}
                                 for index, (x, y) in enumerate(points)]
            self._record(gesture)
        self._drag = None
        if not self._user_paused:
            self._end_block()

    def toggle_pause(self):
        if self.scene is None:
            return
        if self._drag and self._drag.get("follow"):
            self._finish_cursor_recording()
            self._user_paused = False
            if self.replay_paused:
                self._resume_replay()
            else:
                self._end_block()
        elif self._zoom_record:
            self._user_paused = False
            self.restore_zoom()
        elif self._replay is not None:
            if self.replay_paused:
                self._user_paused = False
                self._resume_replay()
            else:
                self._replay["paused_since"] = monotonic()
                self._user_paused = True
                if self.zoom is not None:
                    self.zoom.set_paused(True)
                self._begin_block(manual=True)
        elif self._blocked_since is None:
            self._user_paused = True
            self._begin_block(manual=True)
        elif self._drag is None and self._replay is None:
            self._user_paused = False
            self._end_block()

    def _resume_replay(self):
        seconds = monotonic() - self._replay.pop("paused_since")
        self._replay["started"] += seconds
        self._replay["pause_seconds"] = self._replay.get("pause_seconds", 0.) + seconds
        if self.zoom is not None:
            self.zoom.set_paused(False)
        self._end_block()
        self._begin_block(freeze_cursor=self._replay["gesture"]["kind"] not in {"character", "character_action"})

    def _sample_cursor(self, global_position):
        xy = self._normalized(global_position)
        self._cursor_position(xy)
        points = self._drag["points"]
        if points and points[-1][1:] == xy:
            return
        if len(points) >= 128:
            points[:] = points[::2]
        points.append((monotonic() - self._drag["started"], *xy))

    def _finish_cursor_recording(self):
        if not self._drag or self._drag["kind"] != "cursor":
            return
        elapsed = max(.001, monotonic() - self._drag["started"])
        points = self._drag["points"]
        points.append((elapsed, *points[-1][1:]))
        if len(points) > 128:
            points = points[::2] + [points[-1]]
        gesture = self._new_gesture("cursor", self._drag["at"], elapsed)
        gesture["points"] = [{"t": round(t / elapsed, 6), "x": x, "y": y} for t, x, y in points]
        self._record(gesture)
        self._drag = None
        self.host.setProperty("demoCursorRecording", False)
        self.status_message = ""

    def context_character_action(self, action, widget=None):
        from screph_character.action_catalog import ACTION_BY_NAME, TARGET_ACTIONS
        if self._replay or self._zoom_record or self.actor is None:
            return
        if not self._character_ready():
            self._prepare_character(lambda: self.context_character_action(action, widget))
            return
        gesture = self._new_gesture("character_action", self._scene_time(), ACTION_BY_NAME[action].seconds)
        gesture["action"] = action
        if action in TARGET_ACTIONS:
            gesture["target"] = widget_target(self.host, widget)
        self._record(gesture)
        self._start_replay(gesture)

    def context_focus(self, widget, *, press=False):
        if self._replay or self._zoom_record or not isValid(widget):
            return
        gesture = self._new_gesture("press" if press else "focus", self._scene_time(), .6)
        gesture["target"] = widget_target(self.host, widget)
        self._record(gesture)
        self._start_replay(gesture)

    def context_zoom(self, widget, scale):
        if self._replay or self._drag or not isValid(widget):
            return
        if self.ex.parameters.get("character_enabled", False) and not self._character_ready():
            self._prepare_character(lambda: self.context_zoom(widget, scale))
            return
        if self._zoom_record:
            self._zoom_record["scale"] = scale
            self._zoom_record["peak"] = max(scale, self._zoom_record["peak"])
            self.zoom.set_scale(scale)
            return
        from screph_character.presentation.zoom import ElementZoom
        self._zoom_record = {"at": self._scene_time(), "target": widget_target(self.host, widget), "scale": scale, "peak": scale}
        self._begin_block(manual=True)
        self.zoom = ElementZoom(self.host, actor=self.actor)
        if not self.zoom.start(widget, scale=scale, seconds=.8, interactive=True):
            raise RuntimeError("Не удалось увеличить выбранный элемент")

    def begin_character_drag(self):
        self.status_message = self.tr("Перетащите Скрепа")

    def _context_menu(self, widget, global_position):
        if self._replay or self._drag:
            return False
        character = self.actor is not None and self.actor.presenter_contains(global_position.toPoint())
        if not character and (widget is self.host or widget is self.cursor or widget.property("robotSurfaceOverlay")):
            return False
        self._user_paused = True
        self._begin_block(manual=True)
        if self._menu is not None and isValid(self._menu):
            self._menu.close()
        from .ui.demo_context_menu import DemoContextMenu
        self._menu = DemoContextMenu(self, widget, character=character)
        self._menu.popup(global_position.toPoint())
        return True

    def restore_zoom(self):
        if self._zoom_record and not self._zoom_record.get("committed"):
            record = self._zoom_record
            gesture = self._new_gesture("zoom", record["at"], .8)
            gesture.update(target=record["target"], scale=record["peak"], hold_seconds=self.hold_seconds)
            self._record(gesture)
            record["committed"] = True
            self.zoom.finish()

    def release_character(self):
        if self.actor is not None:
            self.actor.clear_editor_position()

    def _wheel(self, widget, event):
        if self._replay or self._drag or event.angleDelta().y() == 0:
            return False
        if self.zoom is None or not self.zoom.busy:
            if event.angleDelta().y() < 0 or widget is self.host:
                return False
            scale = max(1., min(4., 1.25 ** (event.angleDelta().y() / 120)))
            self.context_zoom(widget, scale)
        elif self._zoom_record and not self._zoom_record.get("committed"):
            value = max(1., min(4., self._zoom_record["scale"] * 1.25 ** (event.angleDelta().y() / 120)))
            self._zoom_record["scale"] = value
            self._zoom_record["peak"] = max(value, self._zoom_record["peak"])
            self.zoom.set_scale(value)
            if value <= 1.:
                self.restore_zoom()
        return True

    def eventFilter(self, watched, event):
        if (not self.enabled or self.closed or self.scene is None or self.host is None
                or getattr(self.ex, "advancing", False) or not isinstance(watched, QWidget)):
            return False
        if not isValid(self.host) or watched.window() is not self.host.window():
            return False
        try:
            kind = event.type()
            if kind == QEvent.Type.Close and watched is self.host and self._blocked_since is not None:
                self.ex.cancel()
                return False
            if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
                # Editing product text never doubles as a playback shortcut.
                if isinstance(watched, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
                    return False
                if isinstance(watched, QComboBox) and watched.isEditable():
                    return False
                self.toggle_pause()
                return True
            if self._drag and self._drag.get("follow"):
                if kind == QEvent.Type.MouseMove:
                    self._sample_cursor(event.globalPosition())
                    return True
                if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
                    return True
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.RightButton:
                widget = QApplication.widgetAt(event.globalPosition().toPoint()) or watched
                if widget is not self.host and not self.host.isAncestorOf(widget):
                    widget = watched
                return self._context_menu(widget, event.globalPosition())
            if kind == QEvent.Type.ContextMenu:
                if self._menu is not None and isValid(self._menu) and self._menu.isVisible():
                    return True
                return self._context_menu(watched, QPointF(event.globalPos()))
            if kind == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                widget = QApplication.widgetAt(event.globalPosition().toPoint()) or watched
                if widget is not self.host and not self.host.isAncestorOf(widget):
                    widget = watched
                if widget is self.host or self.host.isAncestorOf(widget):
                    return self._wheel(widget, event)
            if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and self._zoom_record:
                self.restore_zoom()
                return True
            if (self._replay is not None and not self.replay_paused) or self._zoom_record or self.cursor is None or not isValid(self.cursor):
                return False
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                point = QPointF(self.host.mapFromGlobal(event.globalPosition().toPoint()))
                if self._user_paused and self.cursor.isVisible() and (point - self.cursor.position).manhattanLength() <= 26.:
                    self._drag = {"kind": "cursor", "started": monotonic(), "at": self._scene_time(),
                                  "points": [(0., *self._normalized(event.globalPosition()))], "follow": True}
                    self._begin_block(manual=True)
                    self.host.setProperty("demoCursorRecording", True)
                    self.status_message = self.tr("Запись курсора")
                    return True
        except Exception as exc:
            self._capture_error(exc)
        return False

    def _cancel_motion(self):
        if self.actor is not None and isValid(self.actor) and hasattr(self.actor, "cancel_editor_action"):
            self.actor.cancel_editor_action()
        if self.zoom is not None:
            self.zoom.close()
            self.zoom = None
        self._replay = self._drag = self._zoom_record = self._prepare = None
        if self.host is not None and isValid(self.host):
            self.host.setProperty("demoCursorRecording", False)
        self._user_paused = False
        self._end_block()

    def close(self, *_):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        if self.enabled:
            QApplication.instance().removeEventFilter(self)
        self._cancel_motion()
        if self._menu is not None and isValid(self._menu):
            self._menu.close()
        self._release_host()
        self.scene = None
        if self.workspace is not None:
            self.workspace.close()
        if self.workspace_window is not None and isValid(self.workspace_window):
            self.workspace_window.hide()
            self.workspace_window.deleteLater()
        self.workspace_window = None
