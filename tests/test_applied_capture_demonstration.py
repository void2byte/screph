"""Photo/source checks and cancellation order without opening a live GUI."""
from copy import deepcopy
from datetime import datetime,timedelta
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject,Qt

from tests.demo_photos import load_photo
from application_test_lab.applied_capture_demo.content import SCENES,TITLE,DESCRIPTION,INTRO_SPEECH
from application_test_lab.applied_capture_demo.evidence import verify_photo_frame,verify_series


@pytest.mark.parametrize("surface", ["capture.fps", "capture.timeline", "capture.sequences", "capture.result"])
def test_dependent_capture_scenes_keep_the_initial_failure(surface):
    from application_test_lab.applied_capture_demo.navigation import CaptureNavigation
    def check():
        raise RuntimeError("original selected window timeout")
    nav = CaptureNavigation.__new__(CaptureNavigation)
    nav.surface = surface
    nav.owner = SimpleNamespace(check=check)
    with pytest.raises(RuntimeError, match="original selected window timeout"):
        list(nav.present(surface))


@pytest.mark.parametrize("foreign_field", [None, "timeline_id", "timeline_revision", "source_frame_count"])
def test_sequence_scope_preparation_never_rebinds_a_foreign_timeline(foreign_field):
    from screen_selector.cv.sequences.contracts import SequenceScope
    from application_test_lab.applied_capture_demo.navigation import CaptureNavigation

    context = SimpleNamespace(timeline_id="owned", timeline_revision=7, source_frame_count=15,
                              scope=SequenceScope(0, 0, 0))
    original = SimpleNamespace(timeline_id="owned", timeline_revision=7)
    if foreign_field:
        setattr(context, foreign_field, "foreign" if foreign_field == "timeline_id" else 99)
    resets = []
    snapshot = SimpleNamespace(context=context, selected_provider_id="frame_pair")

    def reset():
        resets.append(True)
        context.scope = SequenceScope(0, 14, 0)
        return snapshot

    workspace = SimpleNamespace(snapshot=snapshot, command_snapshot=lambda: snapshot,
                                clear_timeline_range=reset)
    ex = SimpleNamespace(selector=SimpleNamespace(sequence_workspace=workspace,
                             sequence_tab_action=object(),
                             sequence_dock_tab_binder=SimpleNamespace(is_active=True)),
                         wait=lambda predicate, *_: predicate(), final_evidence={})
    nav = CaptureNavigation.__new__(CaptureNavigation)
    nav.ex, nav.count, nav.snapshot = ex, 15, original
    nav.owner = SimpleNamespace(check=lambda: None)
    nav._view_command = lambda _action: iter(())
    if foreign_field:
        with pytest.raises(AssertionError, match="не соответствует учебной записи"):
            list(nav._prepare_sequence_surface())
        assert not resets and context.scope.end_frame == 0
    else:
        list(nav._prepare_sequence_surface())
        assert resets == [True]
        assert ex.final_evidence["capture_sequence_scope"]["end_frame"] == 14


def metadata_and_target(width,height):
    hint = dict(title="Screph Capture Lesson owned",class_name="Qt",process_name="python")
    target = SimpleNamespace(reference=SimpleNamespace(provider="win32",source_id="owned-photo"),
                             hint=SimpleNamespace(to_dict=lambda:hint))
    rect = dict(x=10,y=20,w=width,h=height)
    metadata = dict(capture_provenance="native_capture_frame",capture_scope_mode="selected_window",
        device_pixel_ratio=1.0,capture_origin=dict(x=10,y=20),raw_size_px=dict(w=width,h=height),captured_at_ns=100,
        capture_target=dict(kind="window",coordinate_space="screen_physical_px",provider="win32",source_id="owned-photo",
                            window_hint=hint,rect=rect,geometry_revision=1,sequence=1,captured_at_ns=100))
    return metadata,target


def test_actual_photo_pixels_and_native_source_are_both_required():
    photo = load_photo("coins").image
    frame = photo.scaled(720,480,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
    metadata,target = metadata_and_target(720,480)
    assert verify_photo_frame(frame,photo,metadata,target)["matching_pixels_fraction"] == 1
    wrong = load_photo("color").image.scaled(frame.size())
    with pytest.raises(AssertionError,match="Пиксели кадра"):
        verify_photo_frame(wrong,photo,metadata,target)
    metadata["capture_target"]["source_id"] = "another-window"
    with pytest.raises(AssertionError,match="не подтверждённый кадр"):
        verify_photo_frame(frame,photo,metadata,target)


def rows():
    start = datetime(2026,10,5,12)
    return [dict(index=i,timeline_id="owned-series",timeline_revision=i+1,native_sequence=i+1,
                 observed_monotonic=100+i/4,stored_at=(start+timedelta(seconds=i/4)).isoformat(),sha256="same-photo-pixels")
            for i in range(8)]


def test_static_photograph_series_requires_distinct_frame_identity():
    original = rows()
    assert verify_series(original)["different_pixel_frames"] == 1
    for field in ("index","native_sequence","timeline_revision","observed_monotonic","stored_at"):
        changed = deepcopy(original)
        changed[3][field] = changed[2][field]
        with pytest.raises(AssertionError,match="идентичность"):
            verify_series(changed)
    changed = deepcopy(original)
    changed[3]["timeline_id"] = "other-series"
    with pytest.raises(AssertionError,match="идентичность"):
        verify_series(changed)


def test_capture_has_paired_authored_source_record_and_timeline_actions():
    assert TITLE and DESCRIPTION and INTRO_SPEECH
    assert [item.surface for item in SCENES] == ["capture."+key for key in ("source","window","fps","record","stop","timeline","sequences","actions","result")]
    assert all(item.narration and item.speech_text for item in SCENES)
    assert "неподвижным" in SCENES[0].speech_text


def test_photographic_source_has_finite_registered_helper():
    from application_test_lab.runtime_commands import HELPERS,helper_command
    assert "applied-capture-target" in HELPERS
    command = helper_command("applied-capture-target",["owned-directory","0"*32,"123","coins"])
    assert "applied-capture-target" in command
    assert command[-1] == "coins"


def test_capture_bridge_observes_overview_clock_pause_without_guided_tour_field():
    from application_test_lab.applied_capture_demo.navigation import CaptureTourBridge
    from application_test_lab.guided_tour.clock import ActiveClock
    ex = QObject()
    ex.clock = ActiveClock()
    ex.final_evidence = {}
    ex.presentation = SimpleNamespace(timing=object())
    ex.cancel_requested = False
    bridge = CaptureTourBridge(ex)
    assert bridge.pause_pending is False
    ex.clock.pause()
    assert bridge.pause_pending is True
    ex.clock.resume()
    assert bridge.pause_pending is False
    ex.cancel_requested = True
    assert bridge.cancel_requested is True


def test_compact_marker_click_uses_current_read_only_geometry_and_exact_frame():
    from application_test_lab.applied_capture_demo.navigation import compact_marker_point
    state = dict(collapsed=True,frame_count=13,individual=True,
                 markers=[dict(frame=i,x=12+i*30,y=7) for i in range(13)])
    strip = SimpleNamespace(compact_navigation_snapshot=lambda:deepcopy(state))
    for index in (0,6,12):
        point = compact_marker_point(strip,index,13)
        assert (point.x(),point.y()) == (12+index*30,7)
    state["markers"][6]["x"] = 222
    assert compact_marker_point(strip,6,13).x() == 222
    for field,invalid in (("collapsed",False),("individual",False),("frame_count",14)):
        original = state[field]
        state[field] = invalid
        with pytest.raises(AssertionError,match="отдельные точки"):
            compact_marker_point(strip,6,13)
        state[field] = original
    state["markers"].pop(6)
    with pytest.raises(AssertionError,match="отдельные точки"):
        compact_marker_point(strip,6,13)


def test_sequence_pair_is_bound_to_recorded_native_source_frame_refs():
    from dataclasses import replace
    from application_test_lab.applied_capture_demo.navigation import verify_recorded_pair
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef,TimelinePlacement
    from screen_selector.capture.application.temporal_reader import TemporalInputEntry,TemporalInputSnapshot
    from screen_selector.cv.sequences.contracts import SequenceTimelineSampleRef,SequenceFramePairRef,SequenceInputAnchorRole
    entries = tuple(TemporalInputEntry(i,SourceFrameRef("asset","revision",source_frame_ordinal=i),
                  TimelinePlacement("timeline",14,"clip",i,SourceFrameRef("asset","revision",source_frame_ordinal=i)))
                    for i in range(14))
    recorded = TemporalInputSnapshot("snapshot",entries,"timeline",14)
    pair = SequenceFramePairRef(SequenceTimelineSampleRef("digest","timeline",14,5),
             SequenceTimelineSampleRef("digest","timeline",14,6),SequenceInputAnchorRole.TARGET)
    snapshot = SimpleNamespace(context=SimpleNamespace(timeline_id="timeline",timeline_revision=14,
        source_frame_count=14,digest="digest"),active_input=SimpleNamespace(complete=True,input_ref=pair))
    endpoints = (entries[5],entries[6])
    evidence = verify_recorded_pair(snapshot,endpoints,recorded)
    assert evidence["indices"] == [5,6]
    assert evidence["source_frame_refs"] == [entry.source_frame_ref.to_dict() for entry in endpoints]
    assert evidence["operation_started"] is False
    foreign_ref = SourceFrameRef("other-asset","revision",source_frame_ordinal=6)
    foreign = replace(entries[6],source_frame_ref=foreign_ref,
                      timeline_placement=replace(entries[6].timeline_placement,source_frame_ref=foreign_ref))
    with pytest.raises(AssertionError,match="другой записи"):
        verify_recorded_pair(snapshot,(entries[5],foreign),recorded)
    snapshot.context.timeline_revision = 15
    with pytest.raises(AssertionError,match="текущей записанной"):
        verify_recorded_pair(snapshot,endpoints,recorded)


@pytest.mark.parametrize("anchor_role,anchor,expected_direction", [("target", 0, "next"),
                                                                  ("reference", 11, "previous")])
def test_sequence_pair_navigates_from_either_incomplete_scope_boundary(anchor_role, anchor, expected_direction):
    from dataclasses import replace
    from application_test_lab.applied_capture_demo.sequence_input import complete_pair
    from screen_selector.cv.sequences.contracts import (
        SequenceContext, SequenceScope, SequenceInputPolicy, SequenceInputPattern, SequenceInputAnchorRole,
    )
    from screen_selector.cv.sequences.input_focus import resolve_sequence_active_input

    context = SequenceContext("project", 1, "owned", 7, 12, SequenceScope(0, 11, anchor))
    policy = SequenceInputPolicy(input_pattern=SequenceInputPattern.FRAME_PAIR, minimum_samples=2,
                                 pair_delta=1, anchor_role=SequenceInputAnchorRole(anchor_role))
    snapshot = SimpleNamespace(context=context, selected_provider_id="pair", active_input=None)

    def refresh():
        snapshot.active_input = resolve_sequence_active_input(snapshot.context, policy)
        return snapshot

    previous = SimpleNamespace(isEnabled=lambda: snapshot.active_input.previous_anchor_frame is not None)
    following = SimpleNamespace(isEnabled=lambda: snapshot.active_input.next_anchor_frame is not None)
    clicks = []

    def click(button):
        active = snapshot.active_input
        direction = "previous" if button is previous else "next"
        next_anchor = active.previous_anchor_frame if button is previous else active.next_anchor_frame
        clicks.append(direction)
        snapshot.context = replace(snapshot.context, scope=SequenceScope(0, 11, next_anchor))
        refresh()
        yield True

    workspace = SimpleNamespace(command_snapshot=refresh, input_previous_button=previous, input_next_button=following)
    ex = SimpleNamespace(presentation=SimpleNamespace(click=click))
    iterator = complete_pair(ex, workspace, 12)
    assert next(iterator) is True
    with pytest.raises(StopIteration) as finished:
        next(iterator)
    assert finished.value.value.active_input.complete
    assert clicks == [expected_direction]
    assert snapshot.context.timeline_id == "owned" and snapshot.context.timeline_revision == 7


def test_native_capture_stops_before_restoring_workspace(monkeypatch):
    from application_test_lab.applied_capture_demo import execution as module
    events = []
    capture_timer = SimpleNamespace(isActive=lambda:False)
    rec = SimpleNamespace(recording_state="recording",_capture_timer=capture_timer,
                          stop_recording=lambda:events.append("stop"))
    owner = SimpleNamespace(closed=False,rec=rec,started=100,target=object(),c=SimpleNamespace(window_capture_session=object()),diagnostics=lambda:{})
    def close():
        events.append("owner-close")
        owner.closed = True
    owner.close = close
    ex = module.AppliedCaptureExecution.__new__(module.AppliedCaptureExecution)
    QObject.__init__(ex)
    ex.done = False
    ex.navigation = SimpleNamespace(owner=owner,close_framing=lambda:events.append("framing-close"))
    ex.timer = SimpleNamespace(stop=lambda:events.append("timer-stop"))
    ex.context = SimpleNamespace(session_tainted=False)
    ex._capture_finish = ex._capture_deadline = None
    monkeypatch.setattr(module,"monotonic",lambda:100)
    monkeypatch.setattr(module,"acquisition_stopped",lambda *args:rec.recording_state == "stopped")
    monkeypatch.setattr(module.QTimer,"singleShot",lambda *args:events.append("wait"))
    monkeypatch.setattr(module.ProgramOverviewExecution,"_finish",lambda self,*args,**kwargs:events.append("workspace-restore"))
    ex._finish("cancelled")
    assert events == ["timer-stop","stop","wait"]
    rec.recording_state = "stopped"
    ex._finish()
    assert events[-3:] == ["framing-close","owner-close","workspace-restore"]
    assert not ex.context.session_tainted


@pytest.mark.parametrize("source_id",("owned-photo","other-source"))
def test_capture_cleanup_releases_only_owned_frames_after_native_cleanup(monkeypatch,source_id):
    from application_test_lab.applied_capture_demo.navigation import PhotoCaptureOwner,ScreenCaptureChapter
    events = []
    current = [{"capture_target":{"source_id":source_id}}]
    owner = PhotoCaptureOwner.__new__(PhotoCaptureOwner)
    owner.closed = False
    owner.original = {"source_type":"screen"}
    owner.target = SimpleNamespace(reference=SimpleNamespace(source_id="owned-photo"))
    owner.fm = SimpleNamespace(get_frame_count=lambda:len(current),get_frame_metadata=lambda index:current[index])
    owner.t = SimpleNamespace(context=SimpleNamespace(session_tainted=False),metadata={})
    def native_close(instance):
        events.append("native-cleanup")
        instance.closed = True
    def clear():
        events.append("clear-owned-frames")
        current.clear()
    owner.c = SimpleNamespace(clear_frames=clear)
    monkeypatch.setattr(ScreenCaptureChapter,"close",native_close)
    if source_id == "owned-photo":
        owner.close()
        assert not current
        assert events == ["native-cleanup","clear-owned-frames"]
        owner.close()
        assert len(events) == 2
    else:
        with pytest.raises(RuntimeError,match="другого источника"):
            owner.close()
        assert len(current) == 1
        assert events == ["native-cleanup"]
        assert owner.t.context.session_tainted


def test_pair_material_rejects_foreign_identity_and_pixels():
    import json
    from PySide6.QtGui import QImage
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef
    from application_test_lab.applied_capture_demo.navigation import verify_pair_material
    from application_test_lab.guided_tour.recording import image_digest
    from screen_selector.selector.domain.canvas_presentation import CanvasPresentationStatus
    image = load_photo("coins").image.convertToFormat(QImage.Format.Format_RGB888)
    ref = SourceFrameRef("owned-asset","revision",source_frame_ordinal=5)
    frame = SimpleNamespace(material_payload=image,pixel_format="rgb8",geometry=(image.width(),image.height()),
                            material_kind="image",status=CanvasPresentationStatus.READY,issues=())
    spec = SimpleNamespace(frame_ref=json.dumps(ref.to_dict()))
    verify_pair_material(frame,spec,ref,image_digest(image))
    foreign = SourceFrameRef("foreign-asset","revision",source_frame_ordinal=5)
    with pytest.raises(AssertionError,match="SourceFrameRef"):
        verify_pair_material(frame,spec,foreign,image_digest(image))
    with pytest.raises(AssertionError,match="пиксели"):
        verify_pair_material(frame,spec,ref,"wrong-digest")
    frame.status = CanvasPresentationStatus.UNAVAILABLE
    with pytest.raises(AssertionError,match="не готов"):
        verify_pair_material(frame,spec,ref,image_digest(image))


def test_review_restore_restores_floating_geometry_and_visibility():
    from application_test_lab.applied_capture_demo.navigation import CaptureNavigation
    events = []
    nav = CaptureNavigation.__new__(CaptureNavigation)
    nav.original_review_floating = False
    nav.original_review_geometry = b"original"
    nav.original_review_visible = False
    nav.review_dock = SimpleNamespace(setFloating=lambda value:events.append(("floating",value)),
        restoreGeometry=lambda value:events.append(("geometry",value)),
        setVisible=lambda value:events.append(("visible",value)))
    nav._restore_review()
    assert events == [("floating",False),("geometry",b"original"),("visible",False)]
