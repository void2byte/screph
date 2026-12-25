"""Real desktop recording through the composed Selector and its record controls."""
from application_test_lab.selector_readiness import selector_ready

from time import monotonic

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .cv_workflow_base import LiveCVWorkflowExecution


class CaptureResponsivenessExecution(LiveCVWorkflowExecution):
    def __init__(self, context, parent=None):
        super().__init__(context, image_id="capture-responsiveness", parent=parent)
        self.heartbeat = QTimer(self)
        self.heartbeat.setInterval(20)
        self.heartbeat.timeout.connect(self._tick)
        self.gaps = []
        self.source_updates = 0
        self.captured_frames = 0
        self.capture = None
        self.original_settings = None
        self.original_backend = None
        self.original_factory = None
        self._signals_connected = False

    def _tick(self):
        now = monotonic()
        self.gaps.append((now - self.last_tick) * 1000)
        self.last_tick = now

    def _source_changed(self, _source):
        self.source_updates += 1

    def _frame_captured(self, _frame):
        self.captured_frames += 1
        self.last_captured_image = _frame.toImage()

    def _workflow(self):
        self.selector = self.context.ensure_selector()
        self.selector.show()

        yield self._wait(
            lambda: selector_ready(self.selector),
            "Selector startup did not finish", 45,
        )
        self.selector.ensure_capture_ui(show=True)
        self.capture = self.selector.screen_capture_widget.controller
        settings = self.capture.model.capture_settings
        self.original_settings = settings.get_settings_dict()
        settings.set_recording_strategy("timed")
        settings.set_fps(4)
        settings.update_source_settings(source_type="screen")
        settings.update_capture_scope_settings(mode="selected_region")
        settings.update_image_series_settings(png_compression_level=0)
        self.capture.recording_controller.set_capture_region(QApplication.primaryScreen().geometry())
        bar = self.capture.view.ui_manager.capture_bar
        transport = getattr(bar, "transport_bar", None)
        if transport is None:
            raise RuntimeError("Capture scenario requires the advanced timeline controls")
        self.selector.canvas_controller.source_image_changed.connect(self._source_changed)
        self.capture.frame_captured.connect(self._frame_captured)
        self._signals_connected = True
        yield self._settle(0.5)
        self.final_evidence["cycles"] = []
        for fps in (4, 4, 15):
            settings.set_fps(fps)
            yield from self._record_cycle(transport, fps)
            # Reproduce recording -> playback -> another recording on the same
            # composed Selector/processor, including the reported low FPS.
            QTest.mouseClick(transport.play_button, Qt.LeftButton)
            yield self._settle(0.25)
            QTest.mouseClick(transport.stop_button, Qt.LeftButton)
            yield self._wait(lambda: not self.capture.playback_controller.is_playing,
                             "Playback did not stop")

        # Inject one native failure in this managed scenario, then exercise the
        # real error dialog and real GDI capture through its alternative button.
        from screph_capture.contracts import CaptureBackendError

        processor = self.capture.recording_controller._current_processor
        desktop = processor._desktop_session
        self.original_backend = desktop.backend_id
        self.original_factory = desktop._backend_factory
        def unavailable(**_kwargs):
            raise CaptureBackendError("Test Lab: injected WGC startup failure")
        desktop._backend_factory = unavailable
        settings.set_fps(4)
        retained = self.capture.model.get_frame_count()
        with self.context.diagnostics.expectations.expect("logging.exception", "Desktop capture session failed"):
            QTest.mouseClick(transport.record_button, Qt.LeftButton)
            yield self._wait(lambda: self.capture._capture_recovery.dialog is not None,
                             "Capture error dialog did not appear", 15)
            dialog = self.capture._capture_recovery.dialog
            self.final_evidence["failed_start_preserved_frames"] = self.capture.model.get_frame_count() == retained
            if not self.final_evidence["failed_start_preserved_frames"]:
                raise AssertionError("Failed start destroyed the previous recording")
            dialog_path = self.output / "capture-recovery-dialog.png"
            if not dialog.grab().save(str(dialog_path)):
                raise AssertionError("Could not save the recovery dialog evidence")
            self.final_evidence["recovery_dialog"] = str(dialog_path)
            QTest.mouseClick(dialog.alternative_button, Qt.LeftButton)
        yield from self._record_cycle(transport, 4, already_starting=True)
        if processor.desktop_backend_id != "mss":
            raise AssertionError("The dialog did not select the reserve backend")
        self.final_evidence["reserve_selected_in_dialog"] = True

    def _record_cycle(self, transport, fps, *, already_starting=False):
        self.captured_frames = 0
        self.source_updates = 0
        self.gaps.clear()
        if not already_starting:
            QTest.mouseClick(transport.record_button, Qt.LeftButton)
        yield self._wait(lambda: self.capture.recording_controller.is_recording,
                         "Desktop recording did not start", 15)
        self.last_tick = monotonic()
        self.heartbeat.start()
        yield self._settle(4)
        self.heartbeat.stop()
        frames = self.capture.model.get_frame_count()
        storage_mode = self.capture.model.capture_settings.current_mode
        cycle = dict(
            frames=self.captured_frames, retained_frames=frames, source_updates=self.source_updates,
            heartbeat_count=len(self.gaps), max_gui_gap_ms=max(self.gaps, default=0),
            fps=fps, storage=storage_mode, png_compression_level=0,
            backend=self.capture.recording_controller.capture_backend_id,
        )
        self.final_evidence["cycles"].append(cycle)
        QTest.mouseClick(transport.record_stop_button, Qt.LeftButton)
        yield self._wait(lambda: not self.capture.is_recording(), "Recording did not stop")
        manager = self.capture.model.frame_manager
        yield self._wait(lambda: not manager.storage_pending, "Capture storage did not settle")
        retained_frames = manager.get_frame_count()
        cycle["retained_frames"] = retained_frames
        cycle["stored_frames"] = sum(
            manager.get_frame_storage_state(index)["state"] == "written"
            for index in range(retained_frames)
        )
        if cycle["storage"] != "automatic" or cycle["stored_frames"] != retained_frames:
            raise AssertionError("Automatic storage did not save every captured frame")
        preparer = self.selector.capture_bridge._preview_preparer
        yield self._wait(lambda: preparer is not None and preparer._running is None,
                         "Final Canvas preview did not finish")
        source = self.selector.canvas_controller.image_source
        frame = self.capture.model.get_current_frame()
        cycle["final_frame_matches"] = (
            source.image == frame.toImage().convertToFormat(source.image.format())
        )
        if self.captured_frames < 8 or self.source_updates < 2:
            raise AssertionError("Recording or Canvas preview did not progress")
        if not cycle["final_frame_matches"]:
            source.image.save(str(self.output / "mismatch-canvas.png"))
            frame.save(str(self.output / "mismatch-storage.png"))
            self.last_captured_image.save(str(self.output / "mismatch-acquired.png"))
            cycle["canvas_matches_acquired"] = source.image == self.last_captured_image.convertToFormat(source.image.format())
            cycle["storage_matches_acquired"] = frame.toImage() == self.last_captured_image.convertToFormat(frame.toImage().format())
            cycle["canvas_timeline_context"] = source.context.metadata.get("preview_timeline_context")
            cycle["current_index"] = self.capture.model.get_current_frame_number()
            raise AssertionError("Canvas did not publish the last captured frame")
        if max(self.gaps, default=0) > 350:
            raise AssertionError("Selector GUI stalled for more than 350 ms while recording")

    def _cleanup(self):
        self.flow.close()
        self.heartbeat.stop()
        if self.capture is not None:
            self.capture._capture_recovery.close()
            if self.capture.is_recording():
                self.capture.stop_recording()
            if self._signals_connected:
                self.selector.canvas_controller.source_image_changed.disconnect(self._source_changed)
                self.capture.frame_captured.disconnect(self._frame_captured)
            if self.original_factory is not None:
                desktop = self.capture.recording_controller._current_processor._desktop_session
                desktop.select_backend(self.original_backend)
                desktop._backend_factory = self.original_factory
            if self.original_settings is not None:
                self.capture.model.capture_settings.load_from_dict(self.original_settings)
