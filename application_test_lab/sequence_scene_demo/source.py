"""Visible Capture import; ownership is adopted only after exact confirmation."""
from pathlib import Path

from PySide6.QtWidgets import QDialogButtonBox, QFileDialog, QSpinBox

from ..applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from ..guided_tour.panel_focus import FullSourceFraming
from .fixture import COUNT, SIZE
from .gestures import enter_number
from .reopen_ownership import ReopenOwnership, qimage_rgb_digest, saved_target


class SceneCaptureScope(OwnedPhotoCaptureScope):
    def __init__(self, ex, **kwargs):
        self._reopen_target = self._reopen = None
        super().__init__(ex, **kwargs)

    def adopt_import(self, paths):
        paths = tuple(Path(path).resolve(strict=True) for path in paths)
        if any(not path.is_relative_to(self.ex.output.resolve()) for path in paths):
            raise ValueError("Scene inputs must belong to this demonstration")
        self._require_idle()
        specs = self.frames.get_timeline_media_source_specs()
        if (len(paths) != COUNT or tuple(Path(spec.path).resolve() for spec in specs) != paths
                or self.widget.get_frame_count() != COUNT):
            raise AssertionError("Capture did not import the exact thirteen ordered files")
        self._requested_path = paths[0]
        self._owned_binding = self._binding()
        self._owned_source_settings = self._settings_binding()

    def remember_saved_project(self, path, canonical, entry_digest, canonical_digest, manifest, frozen):
        if self.closed or self._reopen_target is not None:
            raise RuntimeError("Scene scope already has its one saved Open target")
        self._reopen_target = saved_target(self, path, canonical, entry_digest, canonical_digest, manifest, frozen)

    def prepare_project_open(self, button):
        if self.closed or self._reopen is not None or self._reopen_target is None:
            raise RuntimeError("Scene scope has no unused saved Open target")
        if self._binding() != self._owned_binding or self._settings_binding() != self._owned_source_settings:
            raise AssertionError("Capture changed before preparing Projects Open")
        self._reopen = ReopenOwnership(self, button, self._reopen_target)

    def confirm_project_open_capture(self):
        if self._reopen is None:
            raise AssertionError("Projects Open was not observed")
        first = self._reopen.accepted is None
        current = self._reopen.confirm()
        if first:
            # No yield/event processing between confirmation and the guard update.
            self._owned_binding = self._binding()
            self._owned_source_settings = self._settings_binding()
        return current

    def close(self):
        if self.closed:
            return
        try:
            if self._reopen is not None:
                if self._reopen.candidate is not None:
                    self.confirm_project_open_capture()
                else:
                    self._reopen.require_unchanged_initial()
                self._reopen.disconnect_observers()
            super().close()
        except Exception as error:
            self.ex.context.session_tainted = True
            if self._reopen is not None:
                self._reopen.reject(error)
            raise
        finally:
            if self._reopen is not None:
                self._reopen.disconnect_observers()
                self.ex.final_evidence["sequence_reopen_ownership"]["cleanup"] = "passed" if self.closed else "refused"


def import_source(nav):
    from screen_selector.capture.ui.media_source_picker import _MediaSourcePickerDialog
    ex, scope = nav.ex, nav.capture_scope
    panel = scope.capture.view.ui_manager.source_panel
    yield from ex.presentation.choose(panel.source_type_combo, "media_files")
    # A source-kind change is owned even if the later picker is cancelled.
    scope._requested_path = nav.paths[0]
    scope._owned_source_settings = scope._settings_binding()
    picker, outer = yield from nav.dialogs.open(panel.browse_btn, _MediaSourcePickerDialog, panel)
    chooser, inner = yield from nav.dialogs.open(picker.add_files_btn, QFileDialog, picker)
    yield from nav.dialogs.paths(chooser, nav.paths)
    yield from nav.dialogs.finish(chooser, QDialogButtonBox.StandardButton.Open, picker, inner)
    yield ex.wait(lambda: picker.button_box.button(QDialogButtonBox.StandardButton.Ok).isEnabled(),
                  "Проверены учебные изображения", 30)
    if tuple(Path(path).resolve() for path in picker.selected_paths()) != nav.paths:
        raise AssertionError("Capture picker reordered or replaced the input series")
    yield from ex.presentation.point(picker.summary_label)
    yield from nav.dialogs.finish(picker, QDialogButtonBox.StandardButton.Ok, ex.selector, outer)
    yield ex.wait(lambda: scope.widget.get_frame_count() == COUNT
                  and not scope.widget.has_pending_media_import() and not scope.source.is_media_update_pending,
                  "Capture импортировал полную серию", 30)
    scope.adopt_import(nav.paths)
    nav.frozen = scope.widget.temporal_source_service.freeze_range(0, COUNT - 1)
    if len(nav.frozen.entries) != COUNT:
        raise AssertionError("Capture did not freeze the full series")
    ex.timing, ex.panel_focus = ex.presentation.timing, ex.presentation.panel_focus
    framing = FullSourceFraming(ex, SIZE)
    framing.fit()
    framing.install()
    scope.set_framing(framing)
    for index in (0, 4, 9, 0):
        spin = scope.capture.view.ui_manager.capture_bar.findChild(QSpinBox, "timelineFrameNumber")
        if spin is None:
            raise RuntimeError("Capture has no native frame-number control")
        yield from enter_number(ex, spin, index + 1)
        yield ex.wait(lambda index=index: canvas_matches(nav, index), "Capture показал точный кадр серии", 10)
        yield from ex.presentation.point(ex.selector.active_canvas_view)
        yield ex.settle(ex.presentation.timing.result_hold)
    receipt = dict(frame_count=COUNT, timeline_id=nav.frozen.timeline_id,
                   timeline_revision=nav.frozen.timeline_revision,
                   frames=[entry.source_frame_ref.to_dict() for entry in nav.frozen.entries],
                   ground_truth=nav.truth, input_manifest=nav.manifest)
    ex.final_evidence["sequence_source"] = receipt
    return [receipt]


def canvas_matches(nav, index):
    source = nav.ex.selector.canvas_controller.image_source
    if source is None or nav.capture_scope.widget.get_current_frame_number() != index:
        return False
    selected = nav.capture_scope.widget.temporal_source_service.freeze_range(index, index).entries[0]
    if selected.source_frame_ref != nav.frozen.entries[index].source_frame_ref:
        raise AssertionError("Navigation changed the selected SourceFrameRef")
    actual = qimage_rgb_digest(source.image)
    return bool(source.source_ref and source.frame_ref
                and source.context.source_image_sha256 and actual == nav.manifest["frames"][index]["rgb_sha256"])
