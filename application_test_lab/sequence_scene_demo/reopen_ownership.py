"""Evidence for this lesson's single synchronous Projects Open of thirteen PNGs."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QImage
from shiboken6 import isValid

from screen_selector.capture.domain.project_timeline_state import (
    project_timeline_state_path, read_project_timeline_state,
)
from screen_selector.selector.persistence.project_location import resolve_project_location
from .fixture import COUNT, fixture_root


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return sha256(encoded(value).encode("utf-8")).hexdigest()


def qimage_rgb_digest(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    raw, stride, width = bytes(image.constBits()), image.bytesPerLine(), image.width() * 3
    return sha256(b"".join(raw[y * stride:y * stride + width] for y in range(image.height()))).hexdigest()


def specs_data(specs):
    result = []
    for spec in specs:
        row = asdict(spec)
        row = {key: value for key, value in row.items() if not key.startswith("fingerprint_")}
        row["path"] = str(Path(spec.path).resolve(strict=True))
        result.append(row)
    return json.loads(encoded(result))


def source_data(scope, expected_pixels):
    scope._require_idle()
    specs = scope.frames.get_timeline_media_source_specs()
    if len(specs) != COUNT or scope.widget.get_frame_count() != COUNT:
        raise AssertionError("Reopen ownership requires exactly thirteen PNG sources")
    pixels = []
    for index, (spec, expected) in enumerate(zip(specs, expected_pixels, strict=True)):
        path = Path(spec.path).resolve(strict=True)
        if spec.kind != "image_file" or path.suffix.lower() != ".png" or str(path) != expected["path"]:
            raise AssertionError("Reopen ownership only supports individual PNG files")
        length = expected["size_bytes"]
        if path.stat().st_size != length:
            raise AssertionError("Scene PNG byte length changed")
        with path.open("rb") as stream:
            data = stream.read(length + 1)
        byte_digest = sha256(data).hexdigest()
        if len(data) != length or byte_digest != expected["sha256"]:
            raise AssertionError("Scene PNG bytes changed")
        # Decode and consult Capture only after the bounded bytes match our target.
        image = QImage.fromData(data)
        live = scope.widget.get_frame(index)
        if image.isNull() or live is None or live.isNull():
            raise AssertionError("Reopened scene pixels are unavailable")
        rgb = qimage_rgb_digest(image)
        if live.size() != image.size() or qimage_rgb_digest(live.toImage()) != rgb:
            raise AssertionError("Reopened Capture pixels differ from their source bytes")
        pixels.append(dict(path=str(path), size_bytes=len(data), sha256=byte_digest, rgb_sha256=rgb,
                           dimensions=[image.width(), image.height()]))
    frozen = scope.widget.temporal_source_service.freeze_range(0, COUNT - 1)
    return dict(specs=specs_data(specs), entries=[asdict(entry) for entry in frozen.entries], pixels=pixels), frozen


def saved_target(scope, path, canonical, entry_digest, canonical_digest, manifest, frozen):
    """Detach the already verified Save result; never recover/read a package here."""
    scope._require_idle()
    path, canonical = Path(path).resolve(strict=True), Path(canonical).resolve(strict=True)
    if resolve_project_location(path).canonical_path != canonical:
        raise AssertionError("Saved canonical location changed")
    files = {str(path): entry_digest, str(canonical): canonical_digest}
    sidecar = project_timeline_state_path(canonical)
    files[str(sidecar)] = sha256(sidecar.read_bytes()).hexdigest()
    state = read_project_timeline_state(canonical)
    expected_pixels = [dict(path=binding[3], size_bytes=(fixture_root() / frame["file"]).stat().st_size,
                           sha256=frame["sha256"], rgb_sha256=frame["rgb_sha256"], dimensions=manifest["dimensions"])
                       for binding, frame in zip(scope._owned_binding[3], manifest["frames"], strict=True)]
    series, current = source_data(scope, expected_pixels)
    if (state is None or state.kind != "media" or state.frame_count != COUNT
            or specs_data(state.sources) != series["specs"] or current.entries != frozen.entries
            or (state.timeline_id, state.timeline_revision) != (current.timeline_id, current.timeline_revision)):
        raise AssertionError("Saved timeline is not the exact scene source")
    for actual, expected in zip(series["pixels"], manifest["frames"], strict=True):
        if (actual["sha256"] != expected["sha256"] or actual["rgb_sha256"] != expected["rgb_sha256"]
                or actual["dimensions"] != manifest["dimensions"]):
            raise AssertionError("Saved scene source bytes differ from the fixture")
    if any(sha256(Path(name).read_bytes()).hexdigest() != expected for name, expected in files.items()):
        raise AssertionError("Saved project bytes changed")
    return encoded(dict(entry=str(path), canonical=str(canonical), files=files, series=series,
                        project_id=scope.ex.selector.canvas_controller.data_manager.current_project_id,
                        current_frame=state.current_frame))


class ReopenOwnership(QObject):
    """One pending target and immutable JSON receipts; no source mutation in slots."""
    _TIMELINE = ("captured_frames_cleared", "set_external_media_sources", "timeline_identity_restored")

    def __init__(self, scope, button, target):
        super().__init__()  # The scope retains this observer beyond dialog.accept().
        self.scope, self.button, self.target = scope, button, target
        self.canvas = scope.ex.selector.canvas_controller
        self.pressed = self.released = self.detached = False
        self.error = ""
        self.candidate = self.accepted = None
        self.events, self.settings_events, self.connections = [], [], []
        self.receipt = dict(target=json.loads(target), before=None, candidate=None, confirm=None,
                            settings_rejection=None, candidate_snapshot_error="")
        self.initial = encoded(self.snapshot())
        self.initial_settings = deepcopy(scope._settings_binding())
        # The picker can return '/' on Windows; the saved sidecar resolves its
        # exact paths to native spelling. Predict this one transition before Open.
        self.reopened_settings = deepcopy(self.initial_settings)
        for setting, spec in zip(self.reopened_settings["source_paths"],
                                 self.receipt["target"]["series"]["specs"], strict=True):
            if str(Path(setting["path"]).resolve(strict=True)) != spec["path"]:
                raise AssertionError("Saved Open target differs from source settings")
            setting["path"] = spec["path"]
        self.cleared_settings = dict(self.initial_settings, source_type="screen", source_path="",
                                     source_paths=[], stream_url="")
        self.receipt["expected_settings_sha256"] = [digest(self.cleared_settings), digest(self.reopened_settings)]
        self.check_source()
        button.installEventFilter(self)
        for signal, slot in ((self.canvas.project_data_loaded, self._loaded),
                             (scope.frames.timeline_revision_changed, self._timeline),
                             (scope.settings.source_settings_changed, self._settings)):
            self.connections.append(signal.connect(slot, Qt.ConnectionType.DirectConnection))
        self.publish()

    def snapshot(self):
        scope, selector = self.scope, self.scope.ex.selector
        canvas, capture, source = selector.canvas_controller, scope.capture, scope.source
        current_capture = selector.screen_capture_widget.controller
        sequence = selector.sequence_workspace.snapshot
        return dict(project_path=str(Path(canvas.current_project_file_path).resolve()),
                    project_id=canvas.data_manager.current_project_id,
                    canvas_generation=canvas._project_generation,
                    undo_generation=selector.undo_context_registry.project_generation,
                    sequence_project_revision=sequence.context.project_revision if sequence is not None else None,
                    owner_objects=[id(canvas), id(selector.screen_capture_widget), id(current_capture),
                                   id(current_capture.source_controller), id(current_capture.model.frame_manager)],
                    **scope.widget.temporal_source_service.revision_snapshot(),
                    source_operation_counter=source._media_import_lifecycle.operation.generation,
                    frame_count=scope.widget.get_frame_count(), current_frame=scope.widget.get_current_frame_number(),
                    selection=asdict(scope.widget.get_timeline_selection_snapshot()),
                    binding=scope._binding(), settings_guard_sha256=digest(scope._settings_binding()),
                    flags=dict(widget_pending=scope.widget.has_pending_media_import(),
                               source_pending=source.is_media_update_pending, active_import=source.has_active_media_import(),
                               recording=capture.is_recording(), paused=capture.is_paused(),
                               playback=capture.playback_controller.is_playing, stream=source.is_stream_active))

    @staticmethod
    def stable(snapshot):
        return encoded({key: value for key, value in snapshot.items()
                        if key not in {"current_frame", "selection", "sequence_project_revision"}})

    def check_source(self):
        target = json.loads(self.target)
        canvas = self.scope.ex.selector.canvas_controller
        if (str(Path(canvas.current_project_file_path).resolve()) != target["entry"]
                or canvas.data_manager.current_project_id != target["project_id"]
                or str(resolve_project_location(target["entry"]).canonical_path) != target["canonical"]
                or any(sha256(Path(path).read_bytes()).hexdigest() != value for path, value in target["files"].items())):
            raise AssertionError("Projects Open target path, UUID or saved bytes changed")
        series, frozen = source_data(self.scope, target["series"]["pixels"])
        if encoded(series) != encoded(target["series"]):
            raise AssertionError("Projects Open changed ordered specs, frame identities or pixel bytes")
        return frozen

    def reject(self, error):
        self.error = self.error or str(error)
        self.scope.ex.context.session_tainted = True
        self.publish()

    def observe(self, action):
        if self.detached or self.error:
            return
        try:
            action()
        except Exception as error:
            self.reject(error)  # Never unwind through Qt signal/event dispatch.

    def eventFilter(self, watched, event):
        if watched is self.button and event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease}:
            if event.button() == Qt.MouseButton.LeftButton and self.button.rect().contains(event.position().toPoint()):
                if event.type() == QEvent.Type.MouseButtonPress:
                    self.observe(self._press)
                else:
                    self.observe(self._release)
        return False

    def _press(self):
        if self.pressed or not self.button.isEnabled():
            raise AssertionError("Projects Open has no unique enabled native press")
        current = self.snapshot()
        if self.stable(current) != self.stable(json.loads(self.initial)):
            raise AssertionError("Capture changed before Projects Open press")
        self.check_source()
        self.pressed = True
        self.receipt["before"] = current
        self.publish()

    def _release(self):
        if not self.pressed or self.released or not self.button.isDown():
            raise AssertionError("Projects Open has no matching native release")
        self.released = True  # Event filter runs before the existing clicked/load handler.

    def _timeline(self, payload):
        def record():
            if (not self.released or self.candidate is not None or len(self.events) >= len(self._TIMELINE)
                    or payload.get("reason") != self._TIMELINE[len(self.events)]):
                raise AssertionError("Unexpected timeline transition during/after Projects Open")
            self.events.append(dict(payload))
        self.observe(record)

    def _settings(self, _settings):
        def record():
            actual = self.scope._settings_binding()
            value = digest(actual)
            if self.candidate is not None or not self.released:
                expected = self.reopened_settings if self.candidate is not None else self.initial_settings
                message = "Source settings changed outside Projects Open"
            else:
                if self.settings_events and self.settings_events[-1] == value:
                    return  # Fingerprint enrichment preserves the guard's settings projection.
                expected = self.cleared_settings if not self.settings_events else self.reopened_settings
                message = "Unexpected source settings transition during Projects Open"
            if value != digest(expected):
                self.receipt["settings_rejection"] = dict(
                    accepted_events=len(self.settings_events), expected_sha256=digest(expected), actual_sha256=value,
                    changed_fields=sorted(key for key in actual.keys() | expected.keys()
                                          if actual.get(key) != expected.get(key)))
                raise AssertionError(message)
            if self.candidate is None and self.released:
                self.settings_events.append(value)
        self.observe(record)

    def _loaded(self):
        if self.detached:
            return
        try:
            current = self.snapshot()
            if self.receipt["candidate"] is None:
                self.receipt["candidate"] = current
        except Exception as error:
            self.receipt["candidate_snapshot_error"] = f"{type(error).__name__}: {error}"
            self.reject(error)
            return
        def record():
            before = self.receipt["before"]
            if (not self.released or self.candidate is not None or before is None
                    or len(self.events) != 3 or len(self.settings_events) != 2
                    or current["owner_objects"] != before["owner_objects"]
                    or current["canvas_generation"] <= before["canvas_generation"]
                    or current["undo_generation"] != current["canvas_generation"]
                    or current["current_frame"] != json.loads(self.target)["current_frame"]):
                raise AssertionError("Projects Open has no unambiguous completed project transition")
            self.check_source()
            if self.stable(self.snapshot()) != self.stable(current):
                raise AssertionError("Capture changed while verifying Projects Open")
            self.candidate = encoded(current)
            self.publish()
        self.observe(record)
        self.publish()  # Publish observed facts even when an earlier sticky error blocks acceptance.

    def confirm(self):
        if self.error or self.detached or self.candidate is None:
            raise AssertionError(self.error or "No completed Projects Open candidate")
        try:
            current = self.snapshot()
            if self.accepted is None:
                self.receipt["confirm"] = current
            if self.stable(current) != self.stable(json.loads(self.candidate)):
                raise AssertionError("Projects Open candidate was replaced")
            frozen = self.check_source()
            if self.stable(self.snapshot()) != self.stable(current):
                raise AssertionError("Capture changed during ownership confirmation")
            if self.accepted is None:
                self.accepted = self.candidate
            return frozen
        except Exception as error:
            self.reject(error)
            raise
        finally:
            self.publish()

    def require_unchanged_initial(self):
        if self.error or self.detached or self.events:
            raise AssertionError(self.error or "Projects Open ownership is unconfirmed")
        if self.stable(self.snapshot()) != self.stable(json.loads(self.initial)):
            raise AssertionError("Unconfirmed Projects Open changed the source")
        self.check_source()

    def disconnect_observers(self):
        if self.detached:
            return
        self.detached = True
        if isValid(self.button):
            self.button.removeEventFilter(self)
        for connection in self.connections:
            QObject.disconnect(connection)
        self.connections.clear()
        self.publish()

    def publish(self):
        self.scope.ex.final_evidence["sequence_reopen_ownership"] = json.loads(encoded(dict(
            self.receipt, press_observed=self.pressed, release_observed=self.released,
            events=self.events, settings_events=self.settings_events, error=self.error,
            accepted=json.loads(self.accepted) if self.accepted else None, observers_detached=self.detached)))
