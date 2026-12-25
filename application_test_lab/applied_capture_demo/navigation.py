"""Reuse native screen-capture owner, catalog selection and Capture timeline."""
from copy import deepcopy
import os
import json
import subprocess
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSpinBox

from ..applied_cv_demo.assets import load_photo
from ..guided_tour.recording import image_digest
from ..guided_tour.screen_capture import ScreenCaptureChapter, MAX_FRAMES
from .content import SCENES
from .evidence import verify_photo_frame,verify_series
from .sequence_input import complete_pair


def compact_marker_point(strip, index, frame_count):
    snapshot = strip.compact_navigation_snapshot()
    if (not snapshot["collapsed"] or snapshot["frame_count"] != frame_count
            or not snapshot["individual"]
            or {marker["frame"] for marker in snapshot["markers"]} != set(range(frame_count))):
        raise AssertionError("Компактный таймлайн не показывает отдельные точки всех кадров серии")
    marker = next(marker for marker in snapshot["markers"] if marker["frame"] == index)
    return QPoint(round(marker["x"]),round(marker["y"]))


def verify_recorded_pair(snapshot, frozen_entries, recorded):
    from screen_selector.cv.sequences.contracts import SequenceFramePairRef
    context = snapshot.context
    active = snapshot.active_input
    if (context.timeline_id != recorded.timeline_id or context.timeline_revision != recorded.timeline_revision
            or context.source_frame_count != len(recorded.entries) or active is None or not active.complete
            or not isinstance(active.input_ref,SequenceFramePairRef)):
        raise AssertionError("Последовательности не показывают пару текущей записанной серии")
    pair = active.input_ref
    indices = [pair.reference.timeline_frame_index,pair.target.timeline_frame_index]
    if any(index < 0 or index >= len(recorded.entries) for index in indices):
        raise AssertionError("Пара выходит за границы текущей записи")
    refs = []
    for index,sample,entry in zip(indices,(pair.reference,pair.target),frozen_entries,strict=True):
        if (sample.timeline_id != context.timeline_id or sample.timeline_revision != context.timeline_revision
                or sample.context_digest != context.digest or entry.timeline_placement.timeline_frame_index != index
                or entry.source_frame_ref != recorded.entries[index].source_frame_ref):
            raise AssertionError("Пара ссылается на кадры другой записи")
        refs.append(entry.source_frame_ref.to_dict())
    return dict(indices=indices,source_frame_refs=refs,timeline_id=context.timeline_id,
                timeline_revision=context.timeline_revision,frame_count=context.source_frame_count,
                operation_started=False)


def verify_pair_material(frame,spec,source_ref,pixel_sha256,*,canonical_frame_ref=None):
    """Inspect real presentation material and its independent recorded identity."""
    from screen_selector.selector.application.presentation_processing_controller import _material_to_bgr
    from screen_selector.selector.domain.canvas_presentation import CanvasPresentationStatus
    if (frame is None or frame.status is not CanvasPresentationStatus.READY
            or frame.material_kind != "image" or frame.material_payload is None):
        issues = [issue.code for issue in frame.issues] if frame is not None else []
        raise AssertionError("Материал пары кадров не готов: " + ", ".join(issues))
    if canonical_frame_ref is None:
        if json.loads(spec.frame_ref) != source_ref.to_dict():
            raise AssertionError("Представление пары показывает другой SourceFrameRef")
    elif spec.frame_ref != canonical_frame_ref:
        raise AssertionError("Исходное представление показывает другой кадр")
    pixels = _material_to_bgr(frame.material_payload,frame.pixel_format,expected_geometry=frame.geometry)
    rgb = pixels[:,:,::-1].copy()
    image = QImage(rgb.data,rgb.shape[1],rgb.shape[0],rgb.strides[0],QImage.Format.Format_RGB888).copy()
    if image_digest(image) != pixel_sha256:
        raise AssertionError("Представление пары показывает пиксели другого кадра")


class CaptureTourBridge(QObject):
    """Adapt the existing capture chapter's presentation protocol to scene execution."""
    def __init__(self,ex):
        super().__init__(ex)
        self.ex = ex
        self.metadata = ex.final_evidence
        self.timing = ex.presentation.timing

    def __getattr__(self,name):
        return getattr(self.ex,name)

    @property
    def pause_pending(self):
        # GuidedTour can queue a pause behind its gestures. ProgramOverview's
        # cooperative runtime has one pause owner, its ActiveClock.
        return self.ex.clock.paused

    def _wait(self,predicate,label,timeout=10):
        return self.ex.wait(predicate,label,timeout)

    def _settle(self,seconds):
        return self.ex.settle(seconds)

    def _choose_widget(self,widget,value):
        yield from self.ex.presentation.choose(widget,value)

    def _click_widget(self,widget,*,feedback=True):
        yield from self.ex.presentation.click(widget,feedback=feedback)

    def _point(self,widget):
        yield from self.ex.presentation.point(widget)

    def _add_evidence(self,**values):
        self.metadata.setdefault("capture_operations",[]).append(values)


class PhotoCaptureOwner(ScreenCaptureChapter):
    def __init__(self,ex,asset):
        self.bridge = CaptureTourBridge(ex)
        super().__init__(self.bridge)
        self.asset = asset

    def run(self,identity):
        if identity not in {"GT-301","GT-302"}:
            raise ValueError("Фотографический маршрут переиспользует только выбор источника и окна")
        return (yield from super().run(identity))

    def prepare(self):
        if os.name != "nt" or QApplication.platformName() != "windows":
            self.missing("нужен настоящий Windows desktop")
        if self.rec.recording_state != "stopped" or self.fm.get_frame_count():
            self.missing("нужен пустой управляемый Capture workspace")
        if self.c.playback_controller.is_playing or self.widget.has_pending_media_import():
            self.missing("Capture занят воспроизведением или импортом")
        self.t.selector.ensure_capture_ui(show=True)
        tabs = self.t.selector.capture_tabs
        page = next((tabs.widget(i) for i in range(tabs.count())
                     if tabs.widget(i) is self.widget or tabs.widget(i).isAncestorOf(self.widget)),None)
        if page is None:
            self.missing("не найдена Capture-вкладка")
        tabs.setCurrentWidget(page)
        self.source = self.need(self.ui,"source_panel")
        self.scope = self.need(self.source,"scope_picker")
        self.transport = self.need(self.need(self.ui,"capture_bar"),"transport_bar")
        self.original = deepcopy(self.s.get_settings_dict())
        self.original_window_selection = self.c.window_capture_session.snapshot()
        self.original_region = self.rec.capture_region_snapshot()
        if self.s.source_settings.source_type != "screen" or self.s.source_settings.auto_start_stream:
            self.missing("нужен неактивный screen-контекст")
        self.s.set_fps(8)
        self.s.update_buffer_settings(size_mb=128)
        self.s.update_image_series_settings(format="png",png_compression_level=1,grayscale=False,channel="none",strip_alpha=True)
        self.s.update_export_settings(auto_save=False)
        self.s.update_user_action_logging_settings(enabled=False,provider="disabled")
        self.s.update_action_cv_consumer_settings(delegate_labeling_llm=False,auto_run_on_recording_stop=False)
        self.root = self.t.output/"capture-fixture"
        self.root.mkdir(exist_ok=False)
        self.token = uuid4().hex
        from ..runtime_commands import helper_command
        self.log = (self.root/"process.log").open("wb")
        self.child = subprocess.Popen(helper_command("applied-capture-target",
            [str(self.root),self.token,str(os.getpid()),"coins"]),stdin=subprocess.DEVNULL,
            stdout=self.log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        yield self.t._wait(self._ready,"Учебное фотографическое окно появилось",12)
        if self.ready.get("source_sha256") != self.asset.provenance["sha256"]:
            raise AssertionError("Учебное окно открыло другую фотографию")
        self.rec.set_capture_region(QRect(*self.ready["logical_geometry"]))
        self.t.metadata["screen_capture"] = dict(fixture_control=self.fixture_target,
            source_file_sha256=self.asset.provenance["sha256"],fixture_dpr=self.ready["dpr"],
            source_content="static_photograph",max_recording_seconds=10,audio=False,
            pause_policy="stop-and-fail-active-recording")
        self.links.append(self.scope.window_catalogue.selection_changed.connect(self._window_selected))
        for signal,callback in ((self.rec.recording_stopped,self._stopped),
                (self.rec.frame_captured,self._frame),(self.rec.capture_failed,self._backend_error),
                (self.c.error_occurred,self._capture_error),
                (self.s.capture_scope_settings_changed,self._settings_guard),
                (self.s.source_settings_changed,self._settings_guard),(self.s.fps_changed,self._settings_guard)):
            self.links.append(signal.connect(callback))
        self.timer.start()
        yield self.t._settle(self.t.timing.feedback)

    def _frame(self,pixmap):
        try:
            self._selection()
            index = self.fm.get_frame_count()-1
            if index != len(self.rows) or index >= MAX_FRAMES:
                raise AssertionError("Пропущены кадры или превышен лимит серии")
            image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGB888)
            metadata = self.fm.get_frame_metadata(index)
            checks = verify_photo_frame(image,self.asset.image,metadata,self.target)
            stored = self.fm.get_frame(index).toImage().convertToFormat(QImage.Format.Format_RGB888)
            if stored != image:
                raise AssertionError("Сохранённый кадр отличается от полученного")
            backend = self.diagnostics()["backend"]
            if backend["state"] != "active" or backend["selected"] is not True or backend["acquisition"]["users"] != 1:
                raise AssertionError("Нет одной активной сессии выбранного окна")
            self.rows.append(dict(index=index,sha256=image_digest(image),
                stored_at=self.fm.get_frame_timestamp(index).isoformat(),observed_monotonic=monotonic(),
                native_sequence=metadata["capture_target"]["sequence"],source_metadata=metadata,
                timeline_id=self.fm.timeline_id,timeline_revision=self.fm.timeline_revision,
                independent_photo_checks=checks))
        except Exception as error:
            self._abort(str(error))

    def close(self):
        if self.closed:
            return
        # The inherited owner must stop acquisition, close only its child and
        # restore the live claim/settings before releasing the accepted series.
        super().close()
        if self.original is None:
            return
        count = self.fm.get_frame_count()
        if count:
            if self.target is None or any(
                    self.fm.get_frame_metadata(index).get("capture_target",{}).get("source_id")
                    != self.target.reference.source_id for index in range(count)):
                self.t.context.session_tainted = True
                raise RuntimeError("Нельзя очистить серию другого источника после учебного захвата")
        self.c.clear_frames()
        if self.fm.get_frame_count():
            self.t.context.session_tainted = True
            raise RuntimeError("Учебная серия Capture не была освобождена")
        self.t.metadata.setdefault("screen_capture",{})["owned_frames_cleared"] = count


class CaptureNavigation:
    def __init__(self,ex):
        self.ex = ex
        self.asset = load_photo("coins")
        self.owner = PhotoCaptureOwner(ex,self.asset)
        self.framing = None
        self.prepared = False
        self.original_tabs = ex.selector.capture_tabs.currentIndex()
        self.original_capture_visible = ex.selector.capture_dock.isVisible()
        self.review_dock = ex.selector.action_cv_review_dock
        self.original_review_visible = self.review_dock.isVisible()
        self.original_review_geometry = self.review_dock.saveGeometry()
        self.original_review_floating = self.review_dock.isFloating()
        self.sequence_previous_provider = None
        ex.audit.watch("capture_action_review_visible",self.review_dock.isVisible)
        ex.defer(self.close)

    def prepare(self,surface):
        if surface not in {item.surface for item in SCENES}:
            raise ValueError("Неизвестная сцена Захвата")
        if not self.prepared:
            yield from self.owner.prepare()
            self.prepared = True
        if surface == "capture.sequences":
            yield from self._prepare_sequence_surface()
        self.surface = surface

    def present(self,surface):
        if surface != self.surface:
            raise RuntimeError("Сцена Захвата не подготовлена")
        self.owner.check()
        actions = dict(source=self.source,window=self.window,fps=self.fps,record=self.record,
                       stop=self.stop,timeline=self.timeline,result=self.result,sequences=self.sequences,actions=self.actions)
        return (yield from actions[surface.rsplit(".",1)[1]]())

    def recover_scene(self, error):
        self.owner.recover_scene(error)

    def source(self):
        owner,ex = self.owner,self.ex
        owner._present_fixture(True)
        try:
            yield from ex.presentation.point(owner.source.source_type_combo)
            yield ex.settle(ex.presentation.timing.result_hold)
        finally:
            owner._present_fixture(False)
        return [{"source_file_sha256":self.asset.provenance["sha256"],"source_content":"static_photograph"}]

    def window(self):
        yield from self.owner.run("GT-301")
        yield from self.owner.run("GT-302")
        return [{"selected_window":self.owner.target.to_dict(),"desktop_capture":False}]

    def fps(self):
        spin = self.owner.need(self.owner.ui,"fps_spinbox")
        p = self.ex.presentation
        yield from p.click(spin)
        yield from p.key(spin,Qt.Key.Key_A,modifiers=Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(spin,spin.textFromValue(4))
        yield from p.key(spin,Qt.Key.Key_Tab)
        yield self.ex.wait(lambda:self.owner.s.fps == 4,"Принята частота четыре кадра в секунду",5)
        self.owner._selection()
        if self.owner.rec._capture_timer.interval() != 250:
            raise AssertionError("FPS не изменил интервал владельца записи")
        return [{"fps":4,"interval_ms":250}]

    def record(self):
        owner = self.owner
        owner._selection()
        owner.armed = True
        yield from self.ex.presentation.click(owner.transport.record_button)
        yield self.ex.wait(owner._enough,"Получена короткая серия кадров учебного окна",10)
        yield from self.ex.presentation.click(owner.transport.record_stop_button)
        yield self.ex.wait(owner.owner_stopped,"Запись остановлена и окно больше не читается",5)
        owner.armed = False
        return [{"recorded_frames":len(owner.rows),"source":owner.target.to_dict()}]

    def stop(self):
        owner,ex = self.owner,self.ex
        yield ex.wait(owner.owner_stopped,"Запись остановлена и окно больше не читается",5)
        owner.armed = False
        yield ex.wait(lambda:not owner.fm.storage_pending,"Серия сохранена на диск",15)
        count = owner.fm.get_frame_count()
        yield ex.settle(ex.presentation.timing.result_hold)
        if count != owner.fm.get_frame_count() or count != len(owner.rows):
            raise AssertionError("После Stop поступили новые кадры")
        if any(owner.fm.get_frame_storage_state(index)["state"] != "written" for index in range(count)):
            raise AssertionError("Не все кадры серии сохранены")
        if owner.started is None or owner.stopped_at is None or owner.stopped_at-owner.started > 10:
            raise AssertionError("Запись превысила предел десять секунд")
        self.summary = verify_series(owner.rows)
        self.count,self.revision = count,owner.fm.timeline_revision
        self.snapshot = owner.widget.temporal_source_service.freeze_range(0,count-1)
        if self.snapshot.timeline_id != self.summary["timeline_id"] or self.snapshot.timeline_revision != self.revision:
            raise AssertionError("Замороженный диапазон не соответствует записанной серии")
        frame_refs = [entry.source_frame_ref.to_dict() for entry in self.snapshot.entries]
        path = ex.output/"recorded-last-frame.png"
        if not owner.fm.get_frame(count-1).save(str(path),"PNG"):
            raise OSError("Не удалось сохранить свидетельство последнего кадра")
        owner.finished = True
        ex.final_evidence["recorded_series"] = dict(**self.summary,frames_evidence=owner.rows,
            frame_refs=frame_refs,last_frame_evidence=str(path),user_export_exercised=False,
            acquisition_after_stop=owner.diagnostics()["backend"]["acquisition"])
        return [dict(**self.summary,new_frames_after_stop=False,owner_stopped=True)]

    def timeline(self):
        ex,owner = self.ex,self.owner
        timeline = owner.widget.get_timeline_presentation_host()
        if timeline is None:
            owner.missing("нет настоящего общего таймлайна Capture")
        strip = timeline.timeline_canvas
        spin = owner.ui.capture_bar.findChild(QSpinBox,"timelineFrameNumber")
        if spin is None:
            owner.missing("не найден настоящий timelineFrameNumber")
        evidence = []
        for index in (0,self.count//2,self.count-1):
            yield from self._collapse_timeline(timeline)
            snapshot = strip.compact_navigation_snapshot()
            if snapshot["visible_start"] != 0 or snapshot["visible_end"] != self.count-1:
                yield from ex.presentation.click(timeline.zoom_controls.fit_content_button)
                yield from self._collapse_timeline(timeline)
            yield from ex.presentation.click(strip,position=lambda index=index:compact_marker_point(strip,index,self.count))
            yield ex.wait(lambda index=index:owner.canvas_matches(index),"Canvas показал выбранный кадр",10)
            yield from self._fit_frame()
            if owner.fm.timeline_revision != self.revision or owner.fm.timeline_id != self.summary["timeline_id"]:
                raise AssertionError("Просмотр изменил состав или идентичность серии")
            row = owner.rows[index]
            entry = owner.widget.temporal_source_service.freeze_range(index,index).entries[0]
            if entry.source_frame_ref != self.snapshot.entries[index].source_frame_ref:
                raise AssertionError("Выбор таймлайна изменил SourceFrameRef кадра")
            if image_digest(ex.selector.canvas_controller.image_source.image.convertToFormat(QImage.Format.Format_RGB888)) != row["sha256"]:
                raise AssertionError("Canvas показывает пиксели другого кадра")
            from screen_selector.cv.timeline.frame_badge import FrameBadge
            badge = owner.ui.capture_bar.findChild(FrameBadge)
            expected_ms = round(index*1000/4)
            seconds,milliseconds = divmod(expected_ms,1000)
            expected_time = f"00:00:{seconds:02}.{milliseconds:03}"
            if badge is None or badge.timestamp_label.text() != expected_time or spin.value() != index+1:
                raise AssertionError("Номер или время на таймлайне не соответствует выбранному кадру")
            evidence.append(dict(index=index,ui_frame_number=spin.value(),stored_at=row["stored_at"],
                                 timeline_time=badge.timestamp_label.text(),source_frame_ref=entry.source_frame_ref.to_dict(),
                                 native_sequence=row["native_sequence"],timeline_id=row["timeline_id"],sha256=row["sha256"],
                                 navigation="compact_marker_click",compact_timeline=strip.compact_navigation_snapshot()))
            yield from ex.presentation.point(ex.selector.active_canvas_view)
            yield from self._fit_frame()
            yield ex.settle(ex.presentation.timing.result_hold)
        ex.final_evidence["timeline_selections"] = evidence
        return evidence

    def _collapse_timeline(self,timeline):
        from ..journeys.timeline_layout import _move_desktop_pointer
        strip = timeline.timeline_canvas
        if not strip.compact_navigation_snapshot()["collapsed"]:
            _move_desktop_pointer(strip,strip.rect().center())
        viewport = self.ex.selector.active_scroll_area.viewport()
        _move_desktop_pointer(viewport,viewport.rect().center())
        yield self.ex.wait(lambda:strip.compact_navigation_snapshot()["collapsed"],
                           "Курсор ушёл с таймлайна; показана компактная полоса кадров",5)

    def _prepare_sequence_surface(self):
        ex,selector = self.ex,self.ex.selector
        workspace = selector.sequence_workspace
        self.owner.check()
        yield from self._view_command(selector.sequence_tab_action)
        yield ex.wait(lambda:selector.sequence_dock_tab_binder.is_active and workspace.snapshot is not None,
                      "Открыты Последовательности кадров текущей записи",10)
        snapshot = workspace.command_snapshot()
        self.sequence_previous_provider = snapshot.selected_provider_id
        if (snapshot.context.timeline_id != self.snapshot.timeline_id
                or snapshot.context.timeline_revision != self.snapshot.timeline_revision
                or snapshot.context.source_frame_count != self.count):
            raise AssertionError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Контекст последовательности не соответствует учебной записи"))
        scope = snapshot.context.scope
        if scope is None or (scope.start_frame, scope.end_frame) != (0, self.count - 1):
            # The workspace can retain the narrowed scope of a previous source
            # while frames are recorded. Prepare this owned series through its
            # public range command before presenting the operation's input.
            snapshot = workspace.clear_timeline_range()
        scope = snapshot.context.scope
        if scope is None or (scope.start_frame, scope.end_frame) != (0, self.count - 1):
            raise AssertionError(QCoreApplication.translate(
                "ApplicationTestLabCatalog", "Последовательности не приняли полный диапазон учебной записи"))
        ex.final_evidence["capture_sequence_scope"] = {
            "timeline_id": snapshot.context.timeline_id,
            "timeline_revision": snapshot.context.timeline_revision,
            "start_frame": scope.start_frame, "end_frame": scope.end_frame,
            "preparation": "current_owner_range_command",
        }

    def sequences(self):
        ex,selector = self.ex,self.ex.selector
        workspace = selector.sequence_workspace
        snapshot = workspace.command_snapshot()
        active = snapshot.active_input
        from screen_selector.cv.sequences.contracts import SequenceInputPattern
        if active is None or active.input_pattern != SequenceInputPattern.FRAME_PAIR:
            method = next((method for method in snapshot.methods
                           if method.available and method.input_pattern == SequenceInputPattern.FRAME_PAIR),None)
            if method is None:
                raise RuntimeError("В текущем каталоге нет операции для пары кадров")
            row = next((workspace.method_list.item(i) for i in range(workspace.method_list.count())
                        if workspace.method_list.item(i).data(Qt.ItemDataRole.UserRole) == method.provider_id),None)
            if row is None:
                raise RuntimeError("Операция пары кадров отсутствует в настоящем списке")
            workspace.method_list.scrollToItem(row)
            yield from ex.presentation.click(workspace.method_list.viewport(),
                                             position=lambda:workspace.method_list.visualItemRect(row).center())
        snapshot = yield from complete_pair(ex, workspace, self.count)
        pair = snapshot.active_input.input_ref if snapshot.active_input is not None else None
        from screen_selector.cv.sequences.contracts import SequenceFramePairRef
        if not isinstance(pair,SequenceFramePairRef):
            raise AssertionError("Панель не опубликовала настоящий вход пары кадров")
        frozen = self.owner.widget.temporal_source_service.freeze_range(
            pair.reference.timeline_frame_index,pair.target.timeline_frame_index)
        # Pair spacing may exceed one frame. Compare its actual endpoints only.
        evidence = verify_recorded_pair(snapshot,(frozen.entries[0],frozen.entries[-1]),self.snapshot)
        yield from ex.presentation.point(workspace.scope_label)
        yield from ex.presentation.point(workspace.active_input_label)
        yield from ex.presentation.point(workspace.method_list)
        evidence["provider_id"] = snapshot.selected_provider_id
        evidence["run_enabled"] = workspace.run_button.isEnabled()
        from ..journeys.canvas_comparison import ComparisonScene
        from ..journeys.base import PrerequisiteUnavailable
        comparison = ComparisonScene(ex)
        context_id = "sequence-input-context-frame"
        if context_id in comparison.initial_specs:
            raise PrerequisiteUnavailable("Для показа пары нужен Canvas без прежнего сравнения последовательности.")
        comparison.presentation_id = context_id
        check = workspace.canvas_dual_view_check
        original_dual = check.isChecked()
        try:
            if not check.isEnabled():
                raise RuntimeError("Два кадра на Canvas недоступны для текущей пары")
            self.close_framing()
            if not original_dual:
                yield from ex.presentation.click(check)
            canvas_workspace = selector.canvas_workspace
            presentations = selector.canvas_presentation_controller
            yield ex.wait(lambda:check.isChecked() and len(canvas_workspace.panes()) == 2
                          and presentations.frame("sequence-input-context-frame") is not None,
                          "Canvas показывает два кадра настоящей пары",10)
            anchor = pair.anchor.timeline_frame_index
            spin = self.owner.ui.capture_bar.findChild(QSpinBox,"timelineFrameNumber")
            if spin is None or spin.value() != anchor + 1:
                raise AssertionError("Исходное окно Canvas не соответствует опорному кадру пары")
            other = next(index for index in evidence["indices"] if index != anchor)
            source_spec = presentations.spec("source")
            context_spec = presentations.spec("sequence-input-context-frame")
            if source_spec.frame_ref != selector.canvas_controller.image_source.frame_ref:
                raise AssertionError("Исходное представление потеряло идентичность кадра")
            verify_pair_material(presentations.frame("source"),source_spec,
                                 self.snapshot.entries[anchor].source_frame_ref,self.owner.rows[anchor]["sha256"],
                                 canonical_frame_ref=selector.canvas_controller.image_source.frame_ref)
            verify_pair_material(presentations.frame("sequence-input-context-frame"),context_spec,
                                 self.snapshot.entries[other].source_frame_ref,self.owner.rows[other]["sha256"])
            for splitter in canvas_workspace.splitters():
                sizes = splitter.sizes()
                if len(sizes) == 2:
                    total = sum(sizes)
                    splitter.setSizes([total//2,total-total//2])
            yield ex.settle(ex.presentation.timing.feedback)
            yield from ex.presentation.click(canvas_workspace.fit_all_button)
            for pane in canvas_workspace.panes():
                yield from ex.presentation.point(pane.scroll_area.viewport())
            yield ex.settle(ex.presentation.timing.result_hold)
            evidence["dual_view_screenshot"] = ex.screenshot("capture-sequence-pair")
            evidence["presentations"] = [presentations.assignment(pane.pane_id) for pane in canvas_workspace.panes()]
            ex.final_evidence["sequence_pair"] = evidence
            comparison.pane_id = next(pane.pane_id for pane in canvas_workspace.panes()
                                      if pane.pane_id != "primary")
            # The Canvas layout contract requires an explicit pane close before
            # reducing a two-pane workspace to one pane.
            yield from ex.presentation.click(canvas_workspace.pane(comparison.pane_id).close_button)
            yield ex.wait(lambda:len(canvas_workspace.panes()) == 1,
                          "Дополнительное окно пары закрыто",5)
            if check.isChecked() != original_dual:
                yield from ex.presentation.click(check)
            return [evidence]
        finally:
            if not comparison.pane_id:
                comparison.pane_id = next((pane.pane_id for pane in comparison.workspace.panes()
                                           if pane.pane_id != "primary"),"")
            comparison.close()
            if check.isChecked() != original_dual:
                check.click()

    def _view_command(self,action):
        from ..applied_workspace_demo.navigation import _MenuActionTarget
        ex,selector = self.ex,self.ex.selector
        menu,bar = selector._selector_view_menu,selector.menuBar()
        selector.raise_()
        selector.activateWindow()
        ex.set_host(selector)
        try:
            position = lambda:bar.actionGeometry(menu.menuAction()).center()
            yield from ex.presentation.point(bar,position=position)
            QTimer.singleShot(0,lambda:QTest.mouseClick(bar,Qt.MouseButton.LeftButton,pos=position())
                              if not ex.done and not ex.cancel_requested else None)
            yield ex.wait(menu.isVisible,"Открыто меню Вид",5)
            target = _MenuActionTarget(menu,action)
            duration = ex.presentation.cursor.point(lambda:target,
                round(ex.presentation.timing.pointer_move*1000),adaptive=True,
                reduced_motion=ex.parameters.get("reduced_motion",False))/1000
            yield ex.settle(duration)
            menu.setActiveAction(action)
            clicked = []
            def click():
                if not ex.done and not ex.cancel_requested and menu.isVisible():
                    QTest.mouseClick(menu,Qt.MouseButton.LeftButton,pos=menu.actionGeometry(action).center())
                clicked.append(True)
            QTimer.singleShot(0,click)
            yield ex.wait(lambda:bool(clicked),"Выполнена команда меню Вид",5)
        finally:
            menu.close()

    def actions(self):
        ex,dock = self.ex,self.review_dock
        if not dock.isVisible():
            yield from self._view_command(dock.toggleViewAction())
        yield ex.wait(dock.isVisible,"Открыта проверка разметки действий",5)
        panel = ex.selector.action_cv_review_widget
        try:
            dock.setFloating(True)
            available = ex.selector.screen().availableGeometry()
            dock.resize(min(760,available.width()-80),min(640,available.height()-80))
            dock.move(available.center()-dock.rect().center())
            dock.show()
            dock.raise_()
            dock.activateWindow()
            panel.setFocus(Qt.FocusReason.OtherFocusReason)
            ex.set_host(dock)
            yield ex.settle(ex.presentation.timing.feedback)
            yield from ex.presentation.point(panel.summary_label)
            yield from ex.presentation.point(panel.accept_button,allow_disabled=True)
            evidence = dict(actions=panel.actions_list.count(),accept_enabled=panel.accept_button.isEnabled(),
                            reject_enabled=panel.reject_button.isEnabled(),action_recording_started=False,
                            review_started=False,readiness_only=True)
            yield ex.settle(ex.presentation.timing.result_hold)
            evidence["screenshot"] = ex.screenshot("capture-action-review-readiness")
            evidence["floating_visible"] = dock.isFloating() and dock.isVisible()
            ex.final_evidence["action_review_readiness"] = evidence
            return [evidence]
        finally:
            ex.set_host(ex.selector)
            self._restore_review()

    def _restore_review(self):
        self.review_dock.setFloating(self.original_review_floating)
        self.review_dock.restoreGeometry(self.original_review_geometry)
        self.review_dock.setVisible(self.original_review_visible)

    def result(self):
        tabs = self.ex.selector.capture_tabs
        index = tabs.indexOf(self.owner.widget)
        if tabs.currentIndex() != index:
            yield from self.ex.presentation.click(tabs.tabBar(),position=lambda:tabs.tabBar().tabRect(index).center())
        yield from self.ex.presentation.point(self.owner.ui.capture_bar)
        yield from self._fit_frame()
        if not self.owner.owner_stopped() or self.owner.fm.get_frame_count() != self.count:
            raise AssertionError("Запись возобновилась после просмотра")
        return [{"recording_stopped":True,"series_available":True,"frames":self.count,
                 "full_frame_visible":self.framing.visible(),"frame_size":list(self.framing.source_size)}]

    def _fit_frame(self):
        from ..guided_tour.panel_focus import FullSourceFraming
        source = self.ex.scene.canvas.image_source
        size = (source.image.width(),source.image.height())
        if self.framing is None:
            self.ex.panel_focus = self.ex.presentation.panel_focus
            self.framing = FullSourceFraming(self.ex,size)
            self.framing.install()
        elif self.framing.source_size != size:
            raise AssertionError("Размер выбранного кадра изменился внутри записанной серии")
        self.framing.fit()
        yield self.ex.wait(self.framing.visible,"Выбранный кадр целиком виден в Canvas",10)

    def close_framing(self):
        if self.framing is not None:
            self.framing.close()
            self.framing = None

    def close(self):
        self.close_framing()
        workspace = self.ex.selector.sequence_workspace
        workspace.inline_settings.release()
        if (self.sequence_previous_provider and workspace.snapshot is not None
                and workspace.snapshot.selected_provider_id != self.sequence_previous_provider):
            workspace.select_method(self.sequence_previous_provider)
        self._restore_review()
        self.owner.close()
        self.ex.selector.capture_tabs.setCurrentIndex(self.original_tabs)
        self.ex.selector.capture_dock.setVisible(self.original_capture_visible)
