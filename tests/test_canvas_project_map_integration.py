"""Exercise the actual Selector composition, source navigation, history and reload."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QHelpEvent, QImage, QPixmap
from PySide6.QtWidgets import QToolTip

from ai_agent.ui.selector_integration import ensure_selector_agent_runtime
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.selector.application.canvas.project_map.build import frame_key
from screen_selector.selector.application.canvas.project_map.model import LINK_KINDS, Ref
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.temporal_markup import TemporalTrack, TemporalTrackObservation
from tests.canvas_map_part import part_of_map  # noqa: F401
from tests.test_image_edit_agent import _window


def _wait_index(qtbot, owner):
    qtbot.waitUntil(lambda: "index_pending" not in owner.scene().issues, timeout=10000)
    assert owner.index_state == "ready", owner.scene().issues


def test_zoom_navigation_association_undo_and_reopen(qtbot, monkeypatch, tmp_path):
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget
        owner, layer = canvas.project_map, window.canvas_map_layer
        runtime = ensure_selector_agent_runtime(window)
        assert runtime.action_router.adapters["canvas_project_map"].owner is owner
        inspector = window.info_panel_controller.view.element_graph
        frames, subjects = [], []
        for color in ("#ffbb77", "#bbff77"):
            previous = owner.current
            shot = QImage(640, 360, QImage.Format.Format_RGB32)
            shot.fill(QColor(color))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
            qtbot.waitUntil(lambda: owner.current is not None and owner.current != previous, timeout=10000)
            frames.append(owner.current)
            item = ScreenElement(30, 50, 180, 90, name=color, properties={
                **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
            canvas.create_element(item)
            subjects.append(Ref("element", item.id))

        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        qtbot.waitUntil(lambda: frames[0] in layer._rows, timeout=10000)
        window.fit_zoom()
        # The earlier frame is already available in a stack while editing.
        qtbot.waitUntil(lambda: layer.stacks["before"].isVisible() and not layer.isVisible())
        assert frames[0] in owner.viewport
        # Zooming out reveals the neighbourhood without an explicit expand command.
        canvas.primary_view.set_scale_factor(0.15)
        qtbot.waitUntil(lambda: layer.isVisible() and frames[0] in layer.drawing.cards)
        assert not layer.stacks["before"].isVisible() and not layer._free
        assert window.info_panel_controller.view.element_graph is inspector
        assert owner.placements(frames[0], owner.revision).indices == (0,)
        assert owner.placements(frames[1], owner.revision).indices == (1,)
        assert set(frames) <= owner.viewport
        timeline = capture.get_timeline_presentation_host()
        (clip_color_value,) = layer._clip_colors.values()
        spans = ((0, 1, clip_color_value.name()),)
        qtbot.waitUntil(lambda: timeline.timeline_canvas._clip_spans == spans)
        timeline.set_media_clip_lane_visible(False)
        assert not timeline.timeline_canvas._clip_spans
        timeline.set_media_clip_lane_visible(True)
        assert timeline.timeline_canvas._clip_spans == spans
        assert set(layer._link_titles) == LINK_KINDS
        menu = layer.button.menu()
        menu.aboutToShow.emit()
        next(action for action in menu.actions() if action.text() == "Только кадры").trigger()
        qtbot.waitUntil(lambda: owner.viewport == frozenset(frames))
        assert {n.node.ref.kind for n in owner.scene().nodes} == {"frame"}
        menu.aboutToShow.emit()
        next(action for action in menu.actions() if action.text() == "Все объекты и связи").trigger()
        qtbot.waitUntil(lambda: owner.viewport is not None and subjects[0] in owner.viewport)
        history = window.project_undo_service
        before = history.stack.count()
        revision = owner.revision
        edge = owner.connect_elements(*subjects, revision)
        assert edge and history.stack.count() == before + 1
        with pytest.raises(ValueError, match="stale_map"):
            owner.connect_elements(*subjects, revision)
        _wait_index(qtbot, owner)
        assert any(link.kind == "cross_frame" and link.evidence == edge.id for link in owner.scene().links)
        assert history.undo().ok
        _wait_index(qtbot, owner)
        assert not any(link.kind == "cross_frame" for link in owner.scene().links)
        assert history.redo().ok
        assert edge.id in canvas.edges_map
        qtbot.waitUntil(lambda: layer._revision == owner.revision)
        # The association is drawn between the two elements, inside their frames.
        hints = []
        monkeypatch.setattr(QToolTip, "showText", lambda pos, text, widget: hints.append(text))
        # The map stays on screen while the index is rebuilt and its nodes glide to their new
        # places: a card must not pass under the point that is about to be hovered.
        qtbot.waitUntil(lambda: not layer._moving(), timeout=10000)
        for kind, title in (("association", "Ассоциации"), ("next_frame", "Соседние кадры")):
            qtbot.waitUntil(lambda: any(link.kind == kind for _, _, link in layer.drawing.groups))
            path, _, link = next(row for row in layer.drawing.groups if row[2].kind == kind)
            # A card answers for itself, a link where it runs between the cards.
            open_part = [point for point in (path.pointAtPercent(n / 50) for n in range(51))
                         if layer._node_at(point) is None]
            point = open_part[len(open_part) // 2].toPoint()
            layer.event(QHelpEvent(QEvent.Type.ToolTip, point, layer.mapToGlobal(point)))
            assert title in hints[-1]
        assert not any(link.kind == "cross_frame" for _, _, link in layer.drawing.groups)
        qtbot.mouseClick(layer, Qt.MouseButton.LeftButton, pos=layer.drawing.cards[frames[0]].center().toPoint())
        qtbot.waitUntil(lambda: owner.current == frames[0], timeout=10000)
        _wait_index(qtbot, owner)
        owner.navigate(subjects[1], owner.revision)
        qtbot.waitUntil(lambda: owner.current == frames[1] and canvas.selection_subject.id == subjects[1].id,
                        timeout=10000)
        assert history.stack.count() == before + 1
        path = tmp_path / "saved" / "project.json"
        path.parent.mkdir()
        assert canvas.data_manager.save_annotations(str(path)), canvas.data_manager.current_save_diagnostics
        _wait_index(qtbot, owner)
        owner.present(replace(owner.view, focus=subjects[0]), owner.revision, origin="task")
        outdated = owner.revision
        assert canvas.load_project(str(path))
        qtbot.waitUntil(lambda: not capture.is_media_import_pending(), timeout=10000)
        assert owner.view.focus is None and owner.revision != outdated
        loaded = canvas.edges_map[edge.id]
        _wait_index(qtbot, owner)
        assert [loaded.source.id, loaded.target.id] == [ref.id for ref in subjects]
        assert any(link.kind == "cross_frame" and link.evidence == edge.id for link in owner.scene().links)
        service = window.temporal_markup_service_provider()
        mapping = owner.frames.timeline_mapping_service()
        observations = tuple(TemporalTrackObservation(mapping.resolve_placement(i).source_frame_ref,
                                                       (30, 50, 150, 40)) for i in range(2))
        service.apply_track(TemporalTrack("pair", "Pair", observations), expected_revision=0)
        for subject in subjects:
            _wait_index(qtbot, owner)
            source = canvas.elements_cache[subject.id].properties["geometry_source_frame_ref"]
            ref = next(row.node.ref for row in owner.scene().nodes
                       if row.node.observation and frame_key(row.node.observation.source).id == source)
            owner.set_membership(ref, subject, owner.revision)
        _wait_index(qtbot, owner)
        assert any(e.kind == "same_track" for e in owner.scene().links)
        assert canvas.data_manager.save_annotations(str(path)), canvas.data_manager.current_save_diagnostics
        assert canvas.load_project(str(path))
        qtbot.waitUntil(lambda: not capture.is_media_import_pending(), timeout=10000)
        _wait_index(qtbot, owner)
        assert sum(e.kind == "confirmed_member" for e in owner.scene().links) == 2
        assert any(e.kind == "same_track" for e in owner.scene().links)
        hidden = frozenset({"confirmed_member", "association", "next_frame", "in_clip"})
        filtered = owner.preview(replace(owner.view, hidden_links=hidden), owner.revision)
        assert not any(e.kind in {"confirmed_member", "same_track"} for e in filtered.links)
        window.fit_zoom()
        qtbot.waitUntil(lambda: not layer.isVisible() and owner.viewport == layer._stacked_refs())
        owner.present(replace(owner.view, display="show"), owner.revision, origin="task")
        qtbot.waitUntil(lambda: layer.isVisible() and bool(owner.viewport))
        menu.aboutToShow.emit()
        next(action for action in menu.actions() if action.text() == "Завершить показ агента").trigger()
        assert not owner.presenting and owner.view.display == "auto"
        qtbot.waitUntil(lambda: not layer.isVisible())
    finally:
        qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()


def test_clip_section_entry_and_reorder_use_capture_revision(qtbot, monkeypatch, tmp_path):
    from screen_selector.cv.timeline.clip_colors import clip_color

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget.controller
        owner = canvas.project_map
        paths = []
        for i in range(3):
            image = QImage(192, 120, QImage.Format.Format_RGB32)
            image.fill(QColor(80 * i, 60, 120))
            path = tmp_path / f"clip-{i}.png"
            assert image.save(str(path))
            paths.append(str(path))
        source = CaptureTemporalSourceService(owner.frames).revision_snapshot
        capture.append_image_files(paths, expected_source=source())
        mapping = owner.frames.timeline_mapping_service()
        refs = [frame_key(mapping.resolve_placement(i).source_frame_ref) for i in range(3)]
        qtbot.waitUntil(lambda: owner.current == refs[0], timeout=10000)
        element = ScreenElement(4, 8, 24, 24, name="branch", properties=source_properties(canvas))
        canvas.create_element(element)
        clips = [row["clip_id"] for row in owner.frames.get_timeline_media_clips()]
        group = dict(group_id="s", label="S", branch_element_id=element.id,
                     member_clip_ids=clips[1:], entry_clip_id=clips[2], entry_frame_offset=0)
        capture.set_clip_groups([group], expected_source=source(), arrange=False)
        section = Ref("clip_group", "s")
        _wait_index(qtbot, owner)
        assert any(edge.kind == "branch" and edge.source == section for edge in owner.scene().links)
        owner.navigate(section, owner.revision)
        qtbot.waitUntil(lambda: owner.current == refs[2], timeout=10000)
        layer = window.canvas_map_layer
        layer._set_strategy("strata")
        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        window.view_transform.apply_zoom_at_viewport_center(0.3)
        qtbot.waitUntil(lambda: layer.isVisible() and all(ref in layer._memory for ref in refs), timeout=10000)
        assert layer._clip_colors == {Ref("clip", key): QColor(clip_color(i)) for i, key in enumerate(clips)}
        assert [owner.clip_cover(Ref("clip", key), owner.revision) for key in clips] == refs
        assert [layer._memory[ref][0] for ref in refs] == sorted(layer._memory[ref][0] for ref in refs)
        prior = owner.revision
        capture.reorder_clips(clips[::-1], expected_source=source())
        qtbot.waitUntil(lambda: window.capture_bridge.pending_frame_publication() is None, timeout=10000)
        with pytest.raises(ValueError, match="stale_map"):
            owner.navigate(section, prior)
        _wait_index(qtbot, owner)
        assert owner.placements(refs[0], owner.revision).indices == (2,)
        assert next(row.node.entry for row in owner.scene().nodes if row.node.ref == section) == 0
        qtbot.waitUntil(lambda: layer._revision == owner.revision and all(ref in layer._target for ref in refs)
                        and not layer._physics.isActive() and layer._jobs._running is None, timeout=10000)
        assert layer._target[refs[2]][0] < layer._target[refs[1]][0] < layer._target[refs[0]][0]
        assert layer._indices[refs[2]] == (0,)
        assert layer._clip_colors == {Ref("clip", key): QColor(clip_color(i)) for i, key in enumerate(reversed(clips))}
        assert [owner.clip_cover(Ref("clip", key), owner.revision) for key in clips] == refs
        owner.navigate(Ref("clip", clips[1]), owner.revision)
        qtbot.waitUntil(lambda: owner.current == refs[1], timeout=10000)
    finally:
        qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()


def _wheel(target, position, delta, modifiers=Qt.KeyboardModifier.NoModifier):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    point = QPointF(position)
    event = QWheelEvent(point, QPointF(target.mapToGlobal(point.toPoint())), QPoint(0, 0), QPoint(0, delta),
                        Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(target, event)
    return event.isAccepted()


def test_auto_map_follows_fitted_size_after_switching_between_real_clips(qtbot, monkeypatch, tmp_path):
    from PySide6.QtCore import QPointF

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        capture = window.screen_capture_widget
        canvas, layer = window.canvas_controller, window.canvas_map_layer
        owner, view = canvas.project_map, canvas.primary_view
        paths = []
        sizes = [(1920, 1032), (265, 160), (50, 42), (105, 480)]
        for i, size in enumerate(sizes):
            image = QImage(*size, QImage.Format.Format_RGB32)
            image.fill(QColor(60 * i, 80, 120))
            path = tmp_path / f"clip-{i}.png"
            assert image.save(str(path))
            paths.append(str(path))
        capture.controller.append_image_files(
            paths, expected_source=CaptureTemporalSourceService(owner.frames).revision_snapshot())
        mapping = owner.frames.timeline_mapping_service()
        for index, (width, height) in enumerate(sizes):
            current = frame_key(mapping.resolve_placement(index).source_frame_ref)
            if index:
                capture.go_to_frame(index)
            qtbot.waitUntil(lambda: owner.current == current and layer._revision == owner.revision
                            and current in layer._target, timeout=10000)
            window.fit_zoom()
            qtbot.waitUntil(lambda: not layer.isVisible() and not layer._free)
            fitted = view.scale_factor
            assert view.base_image.size().toTuple() == (width, height)
            assert owner.view.display == "auto"
            for step in (1, 2):
                assert _wheel(view, QPointF(view.width() / 2, view.height() / 2), -120)
                qtbot.waitUntil(lambda: not window.view_transform.smooth_wheel.running)
                assert layer.isVisible() and layer.hud.isVisible()
                assert layer._free == (step == 2)
            assert view.scale_factor == pytest.approx(fitted / 4)
            card = layer._screen_rect(current)
            assert max(card.width() / layer.width(), card.height() / layer.height()) == pytest.approx(.25, abs=.005)
            assert _wheel(layer, card.center(), 120)
            qtbot.waitUntil(lambda: not layer._free)
            assert view.scale_factor == pytest.approx(fitted / 2, rel=.02)
        # A burst over the empty margin also ends in overview, unless explicitly disabled.
        window.fit_zoom()
        viewport = view.parentWidget()
        assert _wheel(viewport, QPointF(12, 12), -240)
        qtbot.waitUntil(lambda: layer._free)
        # Click from the portrait frame to a much smaller one. Fitting the
        # previous image would leave the new one at overview size.
        strip = capture.get_timeline_presentation_host().timeline_canvas
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=strip.frame_marker_rect(2).center().toPoint())
        qtbot.waitUntil(lambda: owner.current == frame_key(mapping.resolve_placement(2).source_frame_ref),
                        timeout=10000)
        qtbot.waitUntil(lambda: not layer.covers_image and not layer.isVisible(), timeout=5000)
        assert layer._share() == pytest.approx(1.0, abs=0.02)
        layer.toggle.click()
        window.fit_zoom()
        _wheel(viewport, QPointF(12, 12), -240)
        qtbot.waitUntil(lambda: not window.view_transform.smooth_wheel.running)
        assert not layer.isVisible() and not layer._free
    finally:
        qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()


def test_free_camera_continues_canvas_zoom_and_hands_the_image_back(qtbot, monkeypatch, tmp_path):
    from PySide6.QtCore import QPointF

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget
        owner, layer, view = canvas.project_map, window.canvas_map_layer, canvas.primary_view
        frames = []
        for color in ("#ffbb77", "#bbff77", "#77bbff"):
            previous = owner.current
            shot = QImage(640, 360, QImage.Format.Format_RGB32)
            shot.fill(QColor(color))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
            qtbot.waitUntil(lambda: owner.current is not None and owner.current != previous, timeout=10000)
            frames.append(owner.current)
        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        qtbot.waitUntil(lambda: frames[0] in layer._rows, timeout=10000)
        window.fit_zoom()
        qtbot.waitUntil(lambda: layer.stacks["before"].isVisible(), timeout=10000)
        fitted = view.scale_factor
        window.view_transform.apply_zoom_at_viewport_center(fitted / 4)
        qtbot.waitUntil(lambda: layer.isVisible() and bool(layer.drawing.cards), timeout=10000)
        assert not layer._free and layer.hud.isVisible() and not layer.stacks["before"].isVisible()
        # A non-wheel zoom can already be at the boundary. Continue in the map.
        before = layer._screen_rect(owner.current)
        assert abs(before.left() - view.geometry().left()) < 1.5
        _wheel(view, before.center(), -120, Qt.KeyboardModifier.ControlModifier)
        assert not layer._free
        assert _wheel(view, QPointF(view.width() / 2, view.height() / 2), -120)
        assert layer._free and owner.view.display == "auto" and layer.minimap.isVisible()
        qtbot.waitUntil(lambda: not layer._free_wheel.running)
        qtbot.waitUntil(lambda: bool(owner.viewport))
        assert owner.current in owner.viewport
        # Zooming back into the current frame gives the camera back with the image on its card.
        rect = layer._screen_rect(owner.current)
        assert _wheel(layer, rect.center(), 120)  # one notch: an eased zoom level, as on web maps
        qtbot.waitUntil(lambda: not layer._free, timeout=3000)
        assert view.scale_factor >= fitted / 4 * 0.99
        assert view.scale_factor == pytest.approx(CANVAS_ZOOM.wheel_factor * rect.width() / view.base_image.width(),
                                                  abs=2 / view.base_image.width())
        card = layer._screen_rect(owner.current)
        assert abs(card.left() - view.geometry().left()) < 2 and abs(card.top() - view.geometry().top()) < 2
        # Centre history: a new centre can be taken back.
        layer._centre_on(frames[0])
        assert owner.view.focus == frames[0] and layer.hud.back_button.isEnabled()
        layer.go_back()
        assert owner.view.focus is None
        # Opening another frame from the free map lands the Canvas on that card.
        _wheel(view, QPointF(view.width() / 2, view.height() / 2), -120)
        qtbot.waitUntil(lambda: layer._free and not layer._free_wheel.running)
        # Commands carry the revision of the scene the user saw.
        qtbot.waitUntil(lambda: layer._revision == owner.revision and frames[0] in layer.drawing.cards)
        layer._open(frames[0], edit=False)
        qtbot.waitUntil(lambda: owner.current == frames[0] and not layer._free, timeout=10000)
        # An explicit full map is the free camera too; ending it hides the map at a large zoom.
        window.fit_zoom()
        qtbot.waitUntil(lambda: not layer.isVisible())
        owner.present(replace(owner.view, display="show"), owner.revision)
        qtbot.waitUntil(lambda: layer.isVisible() and layer._free)
        owner.present(replace(owner.view, display="auto"), owner.revision)
        qtbot.waitUntil(lambda: not layer.isVisible() and not layer._free and owner.viewport == layer._stacked_refs())
        assert layer.stacks["after"].isVisible()  # an open branch is a stack again at a large zoom
    finally:
        qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()


def test_map_frames_reuse_timeline_previews_without_the_filmstrip(qtbot, monkeypatch, tmp_path):
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget
        owner, layer = canvas.project_map, window.canvas_map_layer
        host = capture.get_timeline_presentation_host()
        host.set_filmstrip_enabled(False)
        frames = []
        for color in ("#ff0000", "#00ff00", "#0000ff"):
            previous = owner.current
            shot = QImage(640, 360, QImage.Format.Format_RGB32)
            shot.fill(QColor(color))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
            qtbot.waitUntil(lambda: owner.current is not None and owner.current != previous, timeout=10000)
            frames.append(owner.current)
        assert not host.has_timeline_filmstrip_enabled()
        thumbs = layer._thumbs
        thumbs.clear()  # forget what Canvas showed: pictures must come from the timeline
        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        canvas.primary_view.set_scale_factor(0.12)
        others = [ref for ref in frames if ref != owner.current]
        qtbot.waitUntil(lambda: all(ref in thumbs._timeline for ref in others), timeout=10000)
        assert thumbs.image(frames[0]).pixelColor(10, 10).red() > 200
        assert thumbs.image(frames[1]).pixelColor(10, 10).green() > 200
    finally:
        qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()


def test_branches_start_as_preview_stacks_that_fan_out_and_expand(qtbot, monkeypatch, tmp_path):
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        canvas, capture = window.canvas_controller, window.screen_capture_widget
        owner, layer = canvas.project_map, window.canvas_map_layer
        frames = []
        for color in ("#ff0000", "#00ff00", "#0000ff", "#ffff00"):
            previous = owner.current
            shot = QImage(640, 360, QImage.Format.Format_RGB32)
            shot.fill(QColor(color))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
            qtbot.waitUntil(lambda: owner.current is not None and owner.current != previous, timeout=10000)
            frames.append(owner.current)
            qtbot.wait(700)   # viewed, not passing: stacks order by the last view
        window.resize(1500, 960)
        window.show()
        qtbot.waitExposed(window)
        _wait_index(qtbot, owner)
        owner.navigate(frames[1], owner.revision)
        qtbot.waitUntil(lambda: owner.current == frames[1], timeout=10000)
        window.fit_zoom()
        before, after = layer.stacks["before"], layer.stacks["after"]
        # Shown at once, at the editing zoom, small and beside the image.
        qtbot.waitUntil(lambda: before.isVisible() and after.isVisible(), timeout=10000)
        assert [ref for ref, _ in before.entries] == [frames[0]]
        # On top the frame viewed last (frame 3 was captured, so shown, after frame 2).
        assert [ref for ref, _ in after.entries] == [frames[3], frames[2]]
        assert not layer.isVisible() and set(frames) - {frames[1]} <= owner.viewport
        image = canvas.primary_view.geometry()
        assert after.width() <= 90 and after.height() <= 60
        assert not after.geometry().intersects(image) or after.geometry().right() >= image.right() - 1
        folded = after.geometry()
        # Hover fans the stack out into readable previews and the expand tile.
        after.fan()
        assert after.fanned and after.width() > folded.width() * 2
        rect, target = next(cell for cell in after._cells if cell[1] == frames[2])
        qtbot.mouseClick(after, Qt.MouseButton.LeftButton, pos=rect.center().toPoint())
        qtbot.waitUntil(lambda: owner.current == frames[2], timeout=10000)
        _wait_index(qtbot, owner)
        qtbot.waitUntil(lambda: before.isVisible() and frames[1] in [ref for ref, _ in before.entries])
        before.fan()
        tile, side = before._cells[-1]
        assert side == "before"
        qtbot.mouseClick(before, Qt.MouseButton.LeftButton, pos=tile.center().toPoint())
        # The branch is open on the map; Canvas zoomed out so it can be seen.
        qtbot.waitUntil(lambda: layer.isVisible() and frames[1] in layer.drawing.cards, timeout=10000)
        assert "before" in layer._expanded and not before.isVisible() and after.isVisible()
        assert frames[3] not in layer.drawing.cards  # the other branch stays folded
        layer.collapse()
        qtbot.waitUntil(lambda: not layer.isVisible() and before.isVisible())
        assert owner.viewport == layer._stacked_refs()
        # A manual collapse survives a refresh, then a new zoom cycle opens the neighbourhood again.
        layer.refresh()
        assert before.isVisible() and not layer.isVisible()
        window.fit_zoom()
        window.view_transform.apply_zoom_at_viewport_center(0.13)
        qtbot.waitUntil(lambda: layer.isVisible() and not before.isVisible() and not after.isVisible())
        layer.collapse()
        # One switch above Canvas returns the plain one-image view, and is remembered.
        from screen_selector.local_state_service import SelectorLocalStateService
        assert layer.toggle.isChecked()
        layer.toggle.click()
        qtbot.waitUntil(lambda: not before.isVisible() and not after.isVisible() and owner.viewport == frozenset())
        assert not layer.button.isVisible() and SelectorLocalStateService().load_project_map_enabled() is False
        layer.toggle.click()
        qtbot.waitUntil(lambda: before.isVisible())
        assert SelectorLocalStateService().load_project_map_enabled() is True
    finally:
        qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()


def test_companion_switch_brings_the_robot_and_remembers_it(qtbot, monkeypatch, tmp_path):
    from screen_selector.local_state_service import SelectorLocalStateService

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        companion = window.canvas_companion
        assert companion.button.objectName() == "canvasCompanionToggle" and not companion.button.isChecked()
        assert not companion.button.icon().isNull()
        window.resize(1200, 800)
        window.show()
        qtbot.waitExposed(window)
        companion.button.click()
        assert companion.actor is not None and companion.actor.isVisible()
        assert companion.actor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert SelectorLocalStateService().load_companion_enabled() is True
        qtbot.wait(300)
        companion.button.click()
        assert companion.actor is None and SelectorLocalStateService().load_companion_enabled() is False
    finally:
        window._closing_for_update = True
        window.close()
