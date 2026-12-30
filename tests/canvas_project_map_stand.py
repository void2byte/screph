"""Visual stand of the Canvas project map in the real Selector window.

Not collected by the ordinary run (no ``test_`` prefix). Run explicitly on the
Windows platform with a real font. No window of the stand opens on screen and
none takes the keyboard focus: every window is marked ``WA_DontShowOnScreen``
as it is shown (``_OffScreen``), the program's own ones included.

    $env:QT_QPA_PLATFORM = "windows"; $env:MAP_STAND_SCENARIO = "zoom"
    .\\.venv\\Scripts\\python.exe -m pytest -q -s -p no:faulthandler tests/canvas_project_map_stand.py

``-p no:faulthandler`` is required on the Windows platform, and ``-X
faulthandler`` must stay off: that dump walks every thread on a COM error
Windows itself handles (0x8001010d) and ends the process with an access
violation while a worker thread runs (exit code 0xC000041D).

Environment: ``MAP_STAND_SCENARIO`` = zoom | detail | clips | interact | perf | scroll | real | looks |
entry | again | popups | popups2 | texts | whole | motion | repeat | verify (default zoom;
real, looks, entry, again, whole, motion, repeat, verify and popups2 read the
project copy named by ``MAP_STAND_PROJECT``), ``MAP_STAND_N`` frames (8),
``MAP_STAND_W``/``MAP_STAND_H`` window size, ``MAP_STAND_OUT`` screenshot folder
(.tmp/map_stand/out), ``MAP_STAND_LANG`` a locale whose compiled catalogue is
installed over the window (en_US, zh_CN), ``MAP_STAND_ROBOT`` turns the companion
on. For ``whole``, ``MAP_STAND_CLIPS`` selects decks (default) or nodes. For
``motion``, ``MAP_STAND_MODES`` selects part,nodes,decks. In either scenario
``MAP_STAND_PROFILE=1`` saves cProfile data. ``QT_SCALE_FACTOR`` checks DPI. Screenshots are for human review;
measurements go to stdout. Set MAP_STAND_REPEATS for repeat (default 25 per case).
With motion, setting MAP_STAND_REPEATS appends that series and MAP_STAND_VERIFY=1
also exercises image entry on the same copy.
"""

import os
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QKeyEvent, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.selector.application.canvas.project_map.build import frame_key
from screen_selector.selector.application.canvas.project_map.model import Proposal, Ref
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.temporal_markup import TemporalTrack, TemporalTrackObservation
from screen_selector.selector.ui.canvas.project_map.presets import preset_view
from tests.canvas_map_part import part_of_map  # noqa: F401
from tests.test_image_edit_agent import _window

OUT = Path(os.environ.get("MAP_STAND_OUT", ".tmp/map_stand/out"))


def _shot(i):
    image = QImage(960, 540, QImage.Format.Format_RGB32)
    image.fill(QColor.fromHsv((i * 37) % 360, 60, 70))
    painter = QPainter(image)
    painter.fillRect(QRect(0, 0, 960, 48), QColor(30, 30, 40))
    painter.fillRect(QRect(40 + i * 60 % 600, 180, 200, 120), QColor.fromHsv((i * 37 + 180) % 360, 160, 220))
    painter.fillRect(QRect(700, 380 - i * 20 % 300, 160, 90), QColor(240, 200, 60))
    painter.setPen(QColor("white"))
    font = QFont()
    font.setPointSize(40)
    painter.setFont(font)
    painter.drawText(QRect(0, 60, 960, 100), Qt.AlignmentFlag.AlignCenter, f"Frame {i + 1}")
    painter.end()
    return QPixmap.fromImage(image)


def _save(window, name, qtbot, delay=400):
    qtbot.wait(delay)
    OUT.mkdir(parents=True, exist_ok=True)
    window.grab().save(str(OUT / f"{name}.png"))


def _wheel(target, position, delta):
    point = QPointF(position)
    QApplication.sendEvent(target, QWheelEvent(
        point, QPointF(target.mapToGlobal(point.toPoint())), QPoint(0, 0), QPoint(0, delta),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


def _zoom(window, scale):
    window.fit_zoom()
    window.view_transform.apply_zoom_at_viewport_center(scale)


def _project(qtbot, monkeypatch, tmp_path, count):
    """Frames with two elements each, a chain of associations, a track with confirmations."""
    window = _window(qtbot, monkeypatch, tmp_path)
    canvas, capture = window.canvas_controller, window.screen_capture_widget
    owner = canvas.project_map
    frames, elements = [], []
    for i in range(count):
        previous = owner.current
        assert capture.add_captured_frame(_shot(i))
        qtbot.waitUntil(lambda: owner.current is not None and owner.current != previous, timeout=10000)
        frames.append(owner.current)
        row = []
        for name, box in (("hero", (40 + i * 60 % 600, 180, 240 + i * 60 % 600, 300)),
                          ("coin", (700, 380 - i * 20 % 300, 860, 470 - i * 20 % 300))):
            item = ScreenElement(*box, name=f"{name} {i + 1}", properties={
                **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
            canvas.create_element(item)
            row.append(Ref("element", item.id))
        elements.append(row)
    window.resize(int(os.environ.get("MAP_STAND_W", "1500")), int(os.environ.get("MAP_STAND_H", "960")))
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.show()
    for i in range(min(count - 1, 40)):
        canvas.create_subject_relation(SelectionSubject.element(elements[i][0].id),
                                       SelectionSubject.element(elements[i + 1][0].id))
    path = tmp_path / "saved" / "project.json"
    path.parent.mkdir()
    assert canvas.data_manager.save_annotations(str(path))
    assert canvas.load_project(str(path))
    qtbot.waitUntil(lambda: not capture.is_media_import_pending(), timeout=10000)
    _ready(qtbot, owner)
    mapping = owner.frames.timeline_mapping_service()
    observations = tuple(TemporalTrackObservation(mapping.resolve_placement(i).source_frame_ref, (700, 380, 160, 90))
                         for i in range(min(count, 6)))
    window.temporal_markup_service_provider().apply_track(TemporalTrack("coins", "Coin", observations),
                                                          expected_revision=0)
    for i in range(min(count, 3)):
        _ready(qtbot, owner)
        source = canvas.elements_cache[elements[i][1].id].properties["geometry_source_frame_ref"]
        ref = next(row.node.ref for row in owner.scene().nodes
                   if row.node.observation and frame_key(row.node.observation.source).id == source)
        owner.set_membership(ref, elements[i][1], owner.revision)
    _ready(qtbot, owner)
    owner.navigate(frames[count // 2], owner.revision)
    qtbot.waitUntil(lambda: owner.current == frames[count // 2], timeout=10000)
    _ready(qtbot, owner)
    return window, owner, frames, elements


def _ready(qtbot, owner):
    qtbot.waitUntil(lambda: "index_pending" not in owner.scene().issues, timeout=10000)


def _clip_project(qtbot, monkeypatch, tmp_path):
    """Several clips of the same source kind, with independent colours and titles."""
    window = _window(qtbot, monkeypatch, tmp_path)
    owner = window.canvas_controller.project_map
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(1600, 1050)
    window.show()
    paths = []
    for i, label in enumerate(("Подъезд", "Поворот", "Контроль линии разметки", "Мост", "Остановка")):
        path = tmp_path / f"{label}.png"
        assert _shot(i).save(str(path))
        paths.append(str(path))
    source = CaptureTemporalSourceService(owner.frames).revision_snapshot()
    window.screen_capture_widget.controller.append_image_files(paths, expected_source=source)
    qtbot.waitUntil(lambda: owner.current is not None, timeout=10000)
    _ready(qtbot, owner)
    return window, owner, [], []


def _clips_scenario(window, owner, qtbot, **_):
    layer = window.canvas_map_layer
    host = window.screen_capture_widget.get_timeline_presentation_host()
    owner.present(replace(owner.user_view, display="show", hops=8), owner.revision)
    qtbot.waitUntil(lambda: len(layer._clip_colors) == 5 and not layer._moving(), timeout=10000)
    _save(window, "compact", qtbot)
    host.set_hover_expanded(True)
    qtbot.wait(500)
    layer.fit_all()
    _save(window, "clips", qtbot, 900)
    layer.zoom_free(0.01, QPointF(layer.rect().center()))
    _save(window, "overview", qtbot)


def _zoom_scenario(window, owner, qtbot, **_):
    layer = window.canvas_map_layer
    window.fit_zoom()
    _save(window, "stacks_fit", qtbot)
    for side in ("after", "before"):
        layer.stacks[side].fan()
        _save(window, f"stacks_fan_{side}", qtbot, 200)
        layer.stacks[side].fold()
    for scale in (0.45, 0.25, 0.12, 0.05):
        _zoom(window, scale)
        _save(window, f"zoom_{scale:.2f}", qtbot)
    _zoom(window, 0.2)
    layer.collapse()
    qtbot.wait(400)
    layer.expand("after")
    for delay in (60, 160, 700):  # the branch blooms out of its stack
        _save(window, f"bloom_{delay}ms", qtbot, delay if delay == 60 else delay - 60)
    layer.expand_all()
    for scale in (0.25, 0.12, 0.05):
        _zoom(window, scale)
        _save(window, f"expanded_{scale:.2f}", qtbot, 900)
    window.canvas_companion.button.click()  # Screph
    _zoom(window, 0.25)
    _save(window, "companion", qtbot, 1500)
    owner.present(replace(owner.user_view, display="show"), owner.revision)
    _save(window, "show", qtbot, 700)


def _detail_scenario(window, owner, qtbot, **_):
    """Track a real wheel gesture from picture clouds to the distant title view."""
    layer = window.canvas_map_layer
    owner.present(replace(owner.user_view, display="show"), owner.revision)
    qtbot.waitUntil(lambda: layer._free and layer._revision == owner.revision
                    and bool(layer._chip_images) and not layer._moving(), timeout=10000)
    layer._scale = 105.0
    layer._redraw()
    _save(window, "near", qtbot)
    anchor = QPointF(layer.rect().center())
    _wheel(layer, anchor, -360)
    qtbot.waitUntil(lambda: any(0.1 < value < 0.9 for value in layer.drawing.picture_alpha.values()), timeout=3000)
    _save(window, "fading", qtbot, 0)
    qtbot.waitUntil(lambda: not layer._moving(), timeout=3000)
    _save(window, "far", qtbot, 50)
    layer._minimap_jump(QPointF(1e4, -1e4))
    _save(window, "limit", qtbot)


def _interact_scenario(window, owner, qtbot, frames, elements):
    layer, view = window.canvas_map_layer, window.canvas_controller.primary_view
    _zoom(window, 0.05)
    qtbot.wait(300)
    _wheel(view, QPointF(view.width() / 2, view.height() / 2), -120)
    _save(window, "free_enter", qtbot)
    for _ in range(3):
        _wheel(layer, QPointF(layer.width() / 2, layer.height() / 2), -120)
    _save(window, "free_far", qtbot)
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Space):
        QApplication.sendEvent(layer, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
    _save(window, "free_centre", qtbot, 700)
    _zoom(window, 0.12)
    qtbot.wait(300)
    owner.present(replace(owner.user_view, focus=elements[2][0], hops=3), owner.revision, origin="stand")
    _ready(qtbot, owner)
    observation = next((row.node.ref for row in owner.scene().nodes
                        if row.node.ref.kind == "observation" and row.node.observation.element_id), None)
    if observation is not None:
        owner.propose("stand", Proposal("membership", observation, None, owner.revision))
    _save(window, "agent", qtbot)
    owner.release("stand")
    for name in ("tracking", "frames", "all"):
        owner.present(preset_view(owner.user_view, name), owner.revision)
        _save(window, f"preset_{name}", qtbot)
    owner.present(replace(owner.user_view, display="show", focus=frames[1], hops=4), owner.revision)
    qtbot.wait(600)
    for mode in ("perspective", "scale", "flat"):
        layer._set_depth_mode(mode)
        _save(window, f"depth_{mode}", qtbot, 200)


def _perf_scenario(window, owner, qtbot, **_):
    layer = window.canvas_map_layer
    owner.present(replace(owner.user_view, hops=8, limit=256), owner.revision)
    qtbot.wait(800)
    layer.expand_all()
    qtbot.wait(800)

    def measure(tag):
        full, blit = [], []
        for _ in range(9):
            layer._cache = None
            layer.repaint()
            full.append(layer.render_ms)
            layer._centre += QPointF(0.0, 0.0)
            layer.repaint()  # same content, same camera: the cached picture
            blit.append(layer.paint_ms)
        full.sort()
        blit.sort()
        print(f"MAP {tag}: moving {layer._physics.isActive()} nodes {len(layer._rows)} links {len(layer._links)} "
              f"cards {len(layer.drawing.cards)} full median {full[4]:.1f} ms max {full[-1]:.1f} ms, "
              f"cached {blit[4]:.2f} ms, layout {layer.layout_ms:.1f} ms")

    if os.environ.get("MAP_STAND_DEBUG"):
        from time import perf_counter
        qtbot.wait(1500)
        p = layer._p
        worst = []
        for i, goal in enumerate(layer._target_list):
            if goal is None or p[i] is None or layer._node_host[i] >= 0:
                continue
            target = layer._goal_of(i, p)
            worst.append((abs(target[0] - p[i][0]) + abs(target[1] - p[i][1]), i, layer._wake[i] - perf_counter(),
                          layer._hub_of.get(i, -1)))
        worst.sort(reverse=True)
        print("MAP debug nodes", worst[:5])
        positions = layer._positions()
        lags = []
        for r, row in enumerate(layer._link_rows):
            a, b = positions[row[5]], positions[row[6]]
            if a is None or b is None or layer._spos[r] is None:
                continue
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            lags.append((abs(mid[0] - layer._spos[r][0]) + abs(mid[1] - layer._spos[r][1]), r))
        lags.sort(reverse=True)
        print("MAP debug edges", lags[:5], "active", layer._physics.isActive())
        counts = {"refresh": 0, "ready": 0, "start": 0, "steps": 0}
        for name, attr in (("refresh", "refresh"), ("ready", "_layout_ready"), ("start", "_start_physics"),
                           ("steps", "_simulate")):
            original = getattr(layer, attr)

            def wrapper(*a, _o=original, _n=name, **k):
                counts[_n] += 1
                return _o(*a, **k)
            setattr(layer, attr, wrapper)
        layer._physics.timeout.disconnect()
        layer._physics.timeout.connect(layer._simulate)
        layer._jobs.ready.disconnect()
        layer._jobs.ready.connect(layer._layout_ready)
        layer._timer.timeout.disconnect()
        layer._timer.timeout.connect(layer.refresh)
        _zoom(window, 0.08)
        qtbot.wait(1500)
        print("MAP debug after zoom", counts, "active", layer._physics.isActive())
    if os.environ.get("MAP_STAND_DEBUG"):
        frame(lambda: bar.setValue(bar.value() + 12))
        cached = layer._cache[0] if layer._cache else None
        now = layer._content_key()
        print("MAP debug key", None if cached is None else [(n, a, b) for n, (a, b) in enumerate(zip(cached, now)) if a != b],
              "paths", None if layer.drawing.overlay_paths is None else len(layer.drawing.overlay_paths))
    if os.environ.get("MAP_STAND_PROFILE"):
        import cProfile
        import io
        import pstats
        _zoom(window, 0.08)
        qtbot.wait(1500)
        profile = cProfile.Profile()
        profile.enable()
        for _ in range(20):
            layer.repaint()
        profile.disable()
        out = io.StringIO()
        pstats.Stats(profile, stream=out).sort_stats("tottime").print_stats(14)
        print("MAP profile", out.getvalue())
    for scale in (0.25, 0.08, 0.05):
        _zoom(window, scale)
        qtbot.wait(400)
        measure(f"bound {scale}")
    layer._enter_free()
    for _ in range(3):
        layer.zoom_free(0.5, QPointF(layer.width() / 2, layer.height() / 2))
        qtbot.wait(200)
        measure(f"free {layer._scale:.0f} px per frame")
    layer.fit_all()
    qtbot.wait(600)
    measure("whole scene")
    _save(window, "perf_fit", qtbot, 100)


def _scroll_scenario(window, owner, qtbot, **_):
    """Frame cost while the Canvas pans and wheel-zooms under the map: the jank measure."""
    from time import perf_counter

    layer = window.canvas_map_layer
    view = window.canvas_controller.primary_view
    area = view.parentWidget().parentWidget()
    viewport = area.viewport()
    owner.present(replace(owner.user_view, hops=8, limit=256), owner.revision)
    qtbot.wait(800)
    layer.expand_all()
    _zoom(window, 0.3)
    qtbot.wait(800)
    qtbot.waitUntil(lambda: not layer._physics.isActive(), timeout=10000)  # nodes at rest
    qtbot.wait(300)

    canvas_paints = [0]
    original_paint = view.paintEvent

    def counting_paint(event):
        canvas_paints[0] += 1
        original_paint(event)
    view.paintEvent = counting_paint

    def frame(step):
        """One step and Qt's own flush of what it invalidated (no forced full repaint)."""
        started = perf_counter()
        renders = getattr(layer, "renders", 0)
        step()
        QApplication.processEvents()
        QApplication.processEvents()
        return (perf_counter() - started) * 1000, getattr(layer, "renders", 0) - renders

    def report(tag, rows):
        times = sorted(t for t, _ in rows)
        print(f"MAP {tag}: canvas paints {canvas_paints[0]} map paints {getattr(layer, 'paints', -1)}")
        canvas_paints[0] = 0
        layer.paints = 0
        print(f"MAP {tag}: frames {len(rows)} median {times[len(times) // 2]:.1f} ms "
              f"p90 {times[int(len(times) * 0.9)]:.1f} ms max {times[-1]:.1f} ms "
              f"full map redraws {sum(r for _, r in rows)}")

    bar = area.horizontalScrollBar()
    smooth = window.view_transform.smooth_wheel
    if os.environ.get("MAP_STAND_DEBUG"):
        frame(lambda: bar.setValue(bar.value() + 12))
        cached = layer._cache[0] if layer._cache else None
        now = layer._content_key()
        print("MAP debug key", None if cached is None else [(n, a, b) for n, (a, b) in enumerate(zip(cached, now)) if a != b],
              "paths", None if layer.drawing.overlay_paths is None else len(layer.drawing.overlay_paths))
    if os.environ.get("MAP_STAND_PROFILE"):
        import cProfile
        import io
        import pstats
        profile = cProfile.Profile()
        profile.enable()
        for k in range(20):
            frame(lambda k=k: bar.setValue(bar.value() + (12 if k < 10 else -12)))
        profile.disable()
        out = io.StringIO()
        pstats.Stats(profile, stream=out).sort_stats("tottime").print_stats(16)
        print("MAP profile", out.getvalue())
    for label in ("map on", "map off"):
        rows = [frame(lambda k=k: bar.setValue(bar.value() + (12 if k < 20 else -12))) for k in range(40)]
        report(f"{label} pan", rows)
        qtbot.wait(400)
        for direction, tag in ((120, "zoom in"), (-120, "zoom out")):
            window.view_transform.smooth_wheel_zoom_at(QPointF(view.width() / 2, view.height() / 2), direction)
            smooth._animation.stop()
            rows = [frame(lambda value=k / 14: smooth._step(value)) for k in range(1, 15)]
            report(f"{label} {tag}", rows)
            qtbot.wait(400)
        layer.toggle.setChecked(False)  # the plain Canvas: what the map adds is the difference
        qtbot.wait(400)


def _real_project(qtbot, monkeypatch, tmp_path):
    """A copy of a real project (MAP_STAND_PROJECT): never the original, loading writes beside it."""
    from time import perf_counter

    window = _window(qtbot, monkeypatch, tmp_path)
    canvas, owner = window.canvas_controller, window.canvas_controller.project_map
    window.resize(int(os.environ.get("MAP_STAND_W", "1500")), int(os.environ.get("MAP_STAND_H", "960")))
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.show()
    started = perf_counter()
    assert canvas.load_project(os.environ["MAP_STAND_PROJECT"])
    qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=120000)
    loaded = perf_counter()
    qtbot.waitUntil(lambda: owner.current is not None, timeout=60000)
    owner.scene()
    qtbot.waitUntil(lambda: owner.index_state in ("ready", "failed"), timeout=120000)
    print(f"MAP real: load {loaded - started:.1f} s, index {perf_counter() - loaded:.1f} s, "
          f"state {owner.index_state}, nodes {len(owner.scene().nodes)}, links {len(owner.scene().links)}, "
          f"issues {owner.scene().issues}")
    return window, owner, [], []


def _real_scenario(window, owner, qtbot, **_):
    """Key states of the map on a real project, for review by eye."""
    layer = window.canvas_map_layer
    view = window.canvas_controller.primary_view
    window.fit_zoom()
    fit = view.scale_factor
    _save(window, "r1_fit", qtbot, 2500)
    for side in ("after", "before", "other"):
        stack = layer.stacks[side]
        if stack.isVisible():
            stack.fan()
            _save(window, f"r2_fan_{side}", qtbot, 700)
            stack.fold()
    for share in (0.55, 0.35, 0.2):
        window.view_transform.apply_zoom_at_viewport_center(fit * share)
        _save(window, f"r3_zoom_{int(share * 100)}", qtbot, 2500)
        print(f"MAP real zoom {share}: visible {layer.isVisible()} cards {len(layer.drawing.cards)} "
              f"render {layer.render_ms:.1f} ms layout {layer.layout_ms:.1f} ms")
    layer.expand_all()
    _save(window, "r4_expanded", qtbot, 2500)
    layer._enter_free()
    layer.fit_all()
    _save(window, "r5_overview_all", qtbot, 3000)
    print(f"MAP real overview: cards {len(layer.drawing.cards)} render {layer.render_ms:.1f} ms")
    centre = QPointF(layer.width() / 2, layer.height() / 2)

    def apply(scale, anchor):
        layer.zoom_free(scale / layer._scale, anchor)

    for direction in (120, -120):
        layer._free_wheel._animation.setDuration(60000)  # stays running; frames are stepped by hand
        layer._free_wheel.turn(layer._scale, direction, centre, apply, clamp=layer._clamp_free)
        frames = []
        profile = None
        if os.environ.get("MAP_STAND_PROFILE") and direction > 0:
            import cProfile
            profile = cProfile.Profile()
            profile.enable()
        for k in range(1, 13):
            layer._free_wheel._step(k / 12)
            layer.repaint()
            frames.append(layer.paint_ms)  # what the frame cost: a stretch or a redraw
        if profile is not None:
            import io
            import pstats
            profile.disable()
            out = io.StringIO()
            pstats.Stats(profile, stream=out).sort_stats("tottime").print_stats(18)
            print("MAP profile", out.getvalue())
        layer._free_wheel.stop()
        layer._free_wheel._animation.setDuration(220)
        frames.sort()
        print(f"MAP real overview zoom {direction}: frame render median {frames[6]:.1f} ms max {frames[-1]:.1f} ms")
        qtbot.wait(600)
    for factor in (2.5, 2.5):
        layer.zoom_free(factor, QPointF(layer.width() / 2, layer.height() / 2))
        _save(window, f"r6_overview_x{factor}", qtbot, 1500)
    window.canvas_companion.button.click()
    window.fit_zoom()
    _save(window, "r7_companion_fit", qtbot, 2000)


def _whole_scenario(window, owner, qtbot, **_):
    """Measure the full project, including folded decks, through the real Selector viewport."""
    import cProfile
    from collections import Counter
    from statistics import median
    from time import perf_counter

    from PySide6.QtGui import QMouseEvent

    layer = window.canvas_map_layer
    clips = os.environ.get("MAP_STAND_CLIPS", "decks")
    layer.set_appearance(replace(layer.appearance, extent="whole", clips=clips))
    qtbot.waitUntil(lambda: layer._whole and layer._decks.active == (clips == "decks") and bool(layer._target)
                    and layer._jobs._running is None, timeout=60000)
    layer._enter_free()
    layer.fit_all()
    qtbot.waitUntil(lambda: layer._free and not layer._moving(), timeout=60000)
    _save(window, "whole", qtbot, 2000)
    print("MAP whole", layer.size(), "scale", round(layer._scale, 2), "bounds", layer._scene_bounds(), "nodes",
          Counter(ref.kind for ref in layer._refs), "links", Counter(row[1].kind for row in layer._link_rows),
          "drawn", Counter(link.kind for _, _, link in layer.drawing.groups), flush=True)

    def report(label, step, count):
        times = []
        renders = layer.renders
        for k in range(count):
            start = perf_counter()
            step(k)
            times.append((perf_counter() - start) * 1000)
        print(f"MAP {label}: {count} steps, {layer.renders - renders} redraws, "
              f"median {median(times):.2f} ms, p95 {sorted(times)[int(0.95 * count - 0.01)]:.2f} ms, "
              f"max {max(times):.2f} ms", flush=True)
        if os.environ.get("MAP_STAND_PROFILE"):
            profile = cProfile.Profile()
            profile.enable()
            for k in range(min(count, 10)):
                step(k)
            profile.disable()
            profile.dump_stats(str(OUT / f"{label}.prof"))

    def draw(_):
        layer._cache = None
        layer.repaint()

    def move(k):
        point = QPointF(layer.width() * (0.3 + k / 100), layer.height() * 0.5)
        QApplication.sendEvent(layer, QMouseEvent(
            QEvent.Type.MouseMove, point, layer.mapToGlobal(point), Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        QApplication.processEvents()

    def pan(k):
        layer._centre += QPointF((4 if k % 2 else -4) / layer._scale, 0)
        layer._repaint()
        QApplication.processEvents()

    report("cold_pan", pan, 30)
    qtbot.waitUntil(lambda: not layer._thumbs._wanted and not layer._arrivals.isActive()
                    and layer._jobs._running is None, timeout=180000)
    layer.fit_all()
    qtbot.waitUntil(lambda: not layer._moving(), timeout=30000)
    _save(window, "loaded", qtbot)
    print("MAP ready", layer._scale, layer._scene_bounds(), len(layer.drawing.groups), flush=True)
    report("redraw", draw, 10)
    report("pan", pan, 30)
    report("hover", move, 40)
    report("cached", lambda _: layer.repaint(), 30)

    def zoom(k):
        layer._scale_free(first * (1 + k / 10), QPointF(layer.rect().center()))
        layer.repaint()

    first = layer._scale
    report("zoom", zoom, 10)

    def sharp():
        return (not layer._moving() and layer._cache is not None
                and abs(layer._cache[1] - layer._scale) < 1e-6)

    qtbot.waitUntil(sharp, timeout=10000)
    layer.fit_all()
    qtbot.waitUntil(sharp, timeout=30000)
    for n in range(3):
        centre = QPointF(layer.rect().center())
        start, paints, renders = perf_counter(), layer.paints, layer.renders
        _wheel(layer, centre, 120)
        qtbot.waitUntil(sharp, timeout=15000)
        print(f"MAP wheel {n}: {(perf_counter() - start) * 1000:.1f} ms, "
              f"{layer.paints - paints} paints, {layer.renders - renders} redraws", flush=True)
        _save(window, f"near{n}", qtbot)
    report("near", draw, 10)
    report("near_pan", pan, 30)
    if os.environ.get("MAP_STAND_PROFILE"):
        # A new zoom level also has to decide where every title will go.
        profile = cProfile.Profile()
        layer._scale *= 1.1
        profile.runcall(layer.repaint)
        profile.dump_stats(str(OUT / "new_scale.prof"))
    assert not layer._paint_errors


def _verify_scenario(window, owner, qtbot, **_):
    """Use a project copy with single-frame clips and a dense graph."""
    import cProfile
    from time import perf_counter

    from PySide6.QtGui import QMouseEvent

    layer = window.canvas_map_layer
    strip = window.screen_capture_widget.get_timeline_presentation_host().timeline_canvas
    count = owner.frames.get_frame_count()
    assert count > 1

    def show_map():
        layer.set_appearance(replace(layer.appearance, extent="whole", clips="nodes"))
        layer._enter_free()
        layer.expand_all()
        qtbot.waitUntil(lambda: layer._whole and not layer._decks.active
                        and layer._free and bool(layer._target) and layer._jobs._running is None
                        and not layer._moving(), timeout=90000)
        layer.fit_all(remember=False)
        qtbot.waitUntil(lambda: not layer._moving() and not layer._thumbs._wanted
                        and not layer._arrivals.isActive(), timeout=180000)

    def check(tag, frame, index=None):
        qtbot.waitUntil(lambda: owner.current == frame and not layer.covers_image and not layer._opening()
                        and (index is None or owner.at_placement(index)), timeout=60000)
        assert layer.view.isVisible() and not layer.view.base_image.isNull()
        assert not layer.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        assert not layer._paint_errors
        print(f"MAP verified {tag} at {owner.frames.current_frame}, editor scale {layer.view.scale_factor:.3f}",
              flush=True)

    def timeline(tag, index):
        show_map()
        strip.set_visible_range(max(0, index - 5), min(count - 1, index + 5))
        point = strip.frame_marker_rect(index).center().toPoint()
        frame = owner.timeline_frame(index)
        assert strip.frame_at_position(QPointF(point)) == index
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=point)
        check(tag, frame, index)

    def approach(cover):
        show_map()
        targets = layer._clip_covers if cover else {
            ref: ref for ref in layer._target if ref.kind == "frame"}
        print(f"MAP approach cover={cover} candidates={len(targets)}", flush=True)
        for ref, frame in targets.items():
            if frame == owner.current or ref not in layer._target or not layer._shown_node[layer._ix[ref]]:
                continue
            layer._scale = layer.width() * (0.88 if cover else 0.34)
            layer._centre = QPointF(*layer._target[ref])
            layer._redraw()
            layer.repaint()
            drawing = layer.drawing
            if cover:
                _, cells = drawing.chip_cells.get(layer._ix[ref], (None, ()))
                cards = [box for box, key, _, alpha in cells if alpha > 0.5 and key == ref]
            else:
                cards = [drawing.cards[ref]] if ref in drawing.cards else []
            if not cards:
                continue
            pos = layer._on_screen(cards[0]).center()
            if not QRectF(layer.rect()).contains(pos):
                continue
            target, card, chip = layer._frame_under(pos)
            if target == frame and (chip == (ref, ref) if cover else chip is None):
                break
        else:
            raise AssertionError("The copy needs an exposed clip cover and a separate frame")
        index = layer._picture_index(chip)
        print(f"MAP approaching {card.size()}, represented as frame {frame in layer._ix}", flush=True)
        _wheel(layer, pos, 120)
        qtbot.waitUntil(lambda: not layer._free_wheel.running, timeout=10000)
        QApplication.sendEvent(layer, QWheelEvent(
            pos, layer.mapToGlobal(pos), QPoint(), QPoint(), Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollEnd, False))
        check("clip cover" if cover else "frame", frame, index)

    def dense():
        show_map()
        layer.repaint()
        for i in sorted(layer._incident, key=lambda n: -len(layer._incident[n])):
            ref = layer._refs[i]
            card = layer.drawing.cards.get(ref)
            if card is None:
                continue
            pos = layer._on_screen(layer.drawing.title_hits.get(ref, card)).center()
            if layer._node_at(pos) == ref:
                break
        else:
            raise AssertionError("No accessible node")
        start = perf_counter()
        QApplication.sendEvent(layer, QMouseEvent(
            QEvent.Type.MouseMove, pos, layer.mapToGlobal(pos),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        layer.repaint()
        initial = perf_counter()
        qtbot.waitUntil(lambda: layer._accent_links is not None and layer._accent_links.steps is None, timeout=15000)
        entry = layer._accent_links
        key = entry.image.cacheKey()
        ready = perf_counter()
        profile = cProfile.Profile()
        profile.enable()
        for _ in range(20):
            layer.repaint()
        profile.disable()
        end = perf_counter()
        profile.dump_stats(str(OUT / "hover-repaint.prof"))
        assert entry.hits and layer._accent_links is entry and entry.image.cacheKey() == key
        print(f"MAP verified hover {len(entry.hits)} paths, first {(initial - start) * 1000:.1f} ms, "
              f"complete {(ready - start) * 1000:.1f} ms, "
              f"20 cached paints {(end - ready) * 1000:.1f} ms", flush=True)
        QApplication.sendEvent(layer, QEvent(QEvent.Type.Leave))

    timeline("current", owner.frames.current_frame)
    timeline("other", (owner.frames.current_frame + 1) % count)
    timeline("same again", owner.frames.current_frame)
    approach(False)
    approach(True)
    dense()


def _repeat_scenario(window, owner, qtbot, **_):
    """Time to the first completely sharp paint, including the final blend."""
    from math import ceil
    from statistics import median
    from time import perf_counter, thread_time

    from pytest import MonkeyPatch

    layer = window.canvas_map_layer
    layer.set_appearance(replace(layer.appearance, extent="whole", clips="nodes"))
    qtbot.waitUntil(lambda: layer._whole and not layer._decks.active and bool(layer._target)
                    and layer._jobs._running is None, timeout=60000)
    layer._enter_free()
    layer.expand_all()
    layer.fit_all(remember=False)
    qtbot.waitUntil(lambda: not layer._moving() and not layer._thumbs._wanted
                    and not layer._arrivals.isActive(), timeout=180000)
    anchor = QPointF(layer.rect().center())
    scale, centre = layer._scale, QPointF(layer._centre)
    saved = list(layer._p)
    roots = [i for i, pos in enumerate(saved) if pos is not None and layer._node_host[i] < 0]
    roots.sort(key=lambda i: (QPointF(*saved[i]) - centre).manhattanLength())
    count = int(os.environ.get("MAP_STAND_REPEATS", "25"))
    print(f"MAP repeat from {scale:.4f}, {len(roots)} movable nodes", flush=True)
    timings = {"warm": [], "move": [], "layout": []}
    stopped, painted = [], []
    paint = layer._paint_map

    def stop(*_):
        stopped.append((perf_counter(), thread_time()))

    def observe(*args):
        paint(*args)
        if (stopped and not painted and layer._cache is not None and layer._previous_sheet is None
                and layer._cache[:2] == (layer._content_key(), layer._scale) and not layer._moving()):
            painted.append((perf_counter(), thread_time()))

    def sample(tag, indices, offset):
        layer._scale, layer._centre = scale, QPointF(centre)
        if indices:
            for i in indices:
                x, y = saved[i]
                pos = x + (i % 7 - 3) * 0.35 * offset, y + (i % 5 - 2) * 0.6 * offset
                layer._target[layer._refs[i]] = layer._target_list[i] = layer._p[i] = pos
            layer._geometry_epoch += 1
        layer._redraw()
        layer.repaint()
        if not indices:
            levels = layer._neighbours.levels
            qtbot.waitUntil(lambda: 2 * scale in levels and levels[2 * scale].ready, timeout=15000)
        stopped.clear()
        painted.clear()
        _wheel(layer, anchor, 120)
        qtbot.waitUntil(lambda: bool(painted), timeout=20000)
        assert layer._free and not layer._paint_errors and layer._scale == 2 * scale
        wall, cpu = [round(1000 * (end - start), 2) for start, end in zip(stopped[-1], painted[0])]
        print(f"MAP repeat {tag} wall {wall} cpu {cpu}", flush=True)
        timings[tag].append(wall)

    with MonkeyPatch.context() as patch:
        patch.setattr(layer, "_paint_map", observe)
        connection = layer._free_wheel.turn_finished.connect(stop)
        try:
            for k in range(count):
                # Alternate between the original project and a displaced
                # layout. The first eight roots always move before the rest.
                sample("warm", (), 0)
                offset = 1 - k % 2
                sample("move", roots[:8], offset)
                sample("layout", roots[8:], offset)
        finally:
            QObject.disconnect(connection)
            for i in roots:
                layer._target[layer._refs[i]] = layer._target_list[i] = layer._p[i] = saved[i]
            layer._geometry_epoch += 1
            layer._redraw()
    for tag, values in timings.items():
        print(f"MAP summary {tag} n {len(values)} median {median(values):.1f} "
              f"p95 {sorted(values)[ceil(len(values) * .95) - 1]} max {max(values)} ms")


def _motion_scenario(window, owner, qtbot, **_):
    """Measure GUI stalls, including the last wheel frame and crossing the cached margin."""
    import cProfile
    import gc
    from statistics import median
    from time import perf_counter, thread_time

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QMouseEvent

    layer = window.canvas_map_layer
    middle = Qt.MouseButton.MiddleButton
    timer = QTimer(layer)
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    beats = []
    timer.timeout.connect(lambda: beats.append(perf_counter()))
    costs = {}
    slices = []
    stopped = []
    published = []
    stopped_cpu = []
    published_cpu = []
    gc_started = 0.0

    def wheel_finished(*_):
        stopped.append(perf_counter())
        stopped_cpu.append(thread_time())

    def observe_gc(phase, info):
        nonlocal gc_started
        if phase == "start":
            gc_started = perf_counter()
        elif gc_started:
            key = f"gc{info['generation']}"
            costs[key] = max(costs.get(key, 0), round((perf_counter() - gc_started) * 1000, 1))
            gc_started = 0.0

    def track(name, original):
        def measured(*args, **kwargs):
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                end = perf_counter()
                label = f"window {args[0].type().name}" if name == "window event" else name
                costs[label] = max(costs.get(label, 0), round((end - start) * 1000, 1))
                if name == "slice":
                    slices.append((start, end))
                elif name == "_publish_viewport":
                    published.append(end)
                    published_cpu.append(thread_time())
        return measured

    def mouse(kind, point):
        move = kind == QEvent.Type.MouseMove
        QApplication.sendEvent(layer, QMouseEvent(
            kind, point, layer.mapToGlobal(point), Qt.MouseButton.NoButton if move else middle,
            Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else middle,
            Qt.KeyboardModifier.NoModifier))

    def drag():
        for sign in (1, 1, -1, -1):
            start = anchor - QPointF(sign * layer.width() * 0.42, 0)
            mouse(QEvent.Type.MouseButtonPress, start)
            for k in range(1, 19):
                point = start + QPointF(sign * layer.width() * 0.84 * k / 18, 0)
                mouse(QEvent.Type.MouseMove, point)
                qtbot.wait(16)
            mouse(QEvent.Type.MouseButtonRelease, point)

    def burst():
        for delta in (120, 120, -120, -120):
            _wheel(layer, anchor, delta)
            qtbot.wait(65)

    def reversals():
        for _ in range(3):
            for delta in (120, 120, -120, 120, -120, -120):
                _wheel(layer, anchor, delta)
                qtbot.wait(48)

    def cross_cards():
        for k in range(37):
            point = anchor + QPointF((k - 18) * layer.width() / 40, 0)
            QApplication.sendEvent(layer, QMouseEvent(
                QEvent.Type.MouseMove, point, layer.mapToGlobal(point),
                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            qtbot.wait(16)

    def ready():
        return (not layer._moving() and not layer._zoom_rest.isActive() and not layer._rerender.isActive()
                and layer._cache is not None and abs(layer._cache[1] - layer._scale) < 1e-6)

    def measure(tag, action):
        paints, renders = layer.paints, layer.renders
        costs.clear()
        slices.clear()
        stopped.clear()
        published.clear()
        stopped_cpu.clear()
        published_cpu.clear()
        beats[:] = [perf_counter()]
        gc.callbacks.append(observe_gc)
        timer.start(5)
        try:
            action()
            qtbot.wait(30)
            qtbot.waitUntil(ready, timeout=15000)
        finally:
            timer.stop()
            gc.callbacks.remove(observe_gc)
        beats.append(perf_counter())
        gaps = sorted((b - a) * 1000 for a, b in zip(beats, beats[1:]))
        if stopped and published:
            stop = stopped[-1]
            work = sum(b - a for a, b in slices)
            slow = [(round((a - beats[0]) * 1000), round((b - a) * 1000))
                    for a, b in zip(beats, beats[1:]) if b - a > 0.045]
            print(f"MAP {mode} {tag} timing: wheel {(stop - beats[0]) * 1000:.1f} ms, "
                  f"after wheel to raster {(published[-1] - stop) * 1000:.1f} ms, "
                  f"settled {(beats[-1] - stop) * 1000:.1f} ms, "
                  f"{len(slices)} slices occupied {work * 1000:.1f} ms, "
                  f"scale {layer._scale:.3f}, long gaps at {slow}")
            print(f"MAP {mode} {tag} GUI thread CPU after wheel to raster "
                  f"{(published_cpu[-1] - stopped_cpu[-1]) * 1000:.1f} ms")
        print(f"MAP {mode} {tag}: {(beats[-1] - beats[0]) * 1000:.1f} ms, "
              f"{layer.paints - paints} paints, {layer.renders - renders} redraws, "
              f"timer median {median(gaps):.1f} p95 {gaps[int(.95 * (len(gaps) - 1))]:.1f} "
              f"max {max(gaps):.1f} ms, gaps >50 ms {sum(t > 50 for t in gaps)}, "
              f"long calls { {key: ms for key, ms in costs.items() if ms >= 15} }", flush=True)
        assert layer._free and not layer._paint_errors

    def edge_preview():
        # Jump farther than the cache. Capture both pictures without disturbing
        # the measured gesture or forcing the renderer to finish synchronously.
        _, scale, origin, _, sheet = layer._cache
        points = [card.center() for i, card in enumerate(layer.drawing.geometry_cache[1][0])
                  if card is not None and layer._node_kind[i] == "frame" and i not in layer._decks.deck_of]
        targets = [point for point in points if not sheet.contains(point)]
        if not targets:
            return

        def population(point):
            pane = QRectF(layer.rect())
            pane.moveCenter(point)
            return sum(pane.contains(p) for p in points)

        # Prefer a populated area over a solitary frame in the outermost corner.
        layer._minimap_jump((max(targets, key=population) - origin) / scale)
        layer.repaint()
        layer.grab().save(str(OUT / f"{mode}-preview.png"))
        qtbot.waitUntil(ready, timeout=15000)
        layer.grab().save(str(OUT / f"{mode}-sharp.png"))
        assert not layer._paint_errors

    anchor = QPointF()

    def run():
        nonlocal anchor
        layer.set_appearance(replace(layer.appearance, extent="part" if mode == "part" else "whole",
                                     clips="decks" if mode == "decks" else "nodes"))
        qtbot.waitUntil(lambda: layer._whole == (mode != "part") and layer._decks.active == (mode == "decks")
                        and bool(layer._target) and layer._jobs._running is None, timeout=60000)
        layer._enter_free()
        layer.expand_all()
        layer.fit_all(remember=False)
        qtbot.waitUntil(lambda: ready() and not layer._thumbs._wanted and not layer._arrivals.isActive(),
                        timeout=180000)
        _save(window, f"{mode}-start", qtbot)
        # Grabbing the whole window queues a repaint of the application
        # chrome. Measure the gesture after Qt has serviced that repaint.
        qtbot.wait(250)
        anchor = QPointF(layer.rect().center())
        print(f"MAP {mode}: {len(layer._refs)} nodes, {len(layer._link_rows)} links, "
              f"scale {layer._scale:.2f}, pane {layer.size()}", flush=True)
        start_scale, start_centre = layer._scale, QPointF(layer._centre)
        notch = track("send wheel", lambda: _wheel(layer, anchor, 120))
        measure("notch", notch)
        measure("burst", burst)
        layer._scale = max(160.0, layer._scale)
        layer._centre = layer._scene_bounds().center()
        layer._repaint()
        qtbot.wait(200)
        qtbot.waitUntil(ready, timeout=15000)
        measure("drag", drag)
        if mode == "part":
            measure("hover", cross_cards)
            QApplication.sendEvent(layer, QEvent(QEvent.Type.Leave))
            qtbot.wait(250)
        _save(window, f"{mode}-end", qtbot)
        if os.environ.get("MAP_STAND_PROFILE"):
            qtbot.wait(250)
            profiler = cProfile.Profile()
            profiler.runcall(measure, "profile", drag)
            profiler.dump_stats(str(OUT / f"{mode}-drag.prof"))
        edge_preview()
        # Repeat the same notch from the same place, independently of the
        # preceding pan. Keep cProfile overhead out of all three timings.
        def reset_camera():
            layer._scale, layer._centre = start_scale, start_centre
            layer._redraw()
            qtbot.wait(200)
            qtbot.waitUntil(ready, timeout=15000)

        for number in (2, 3):
            reset_camera()
            measure(f"notch-{number}", notch)
        if mode == "nodes":
            # Return directly over the same set of nodes and try the same
            # level at another pivot. Neither turn waits for an idle cache.
            measure("reverse", lambda: _wheel(layer, anchor, -120))
            pivot = QPointF(layer.width() * 0.34, layer.height() * 0.31)
            measure("off-centre", lambda: _wheel(layer, pivot, 120))
            # Invalidate while returning to the same camera. Measure the
            # first paint too, so preparing a zoom cannot hide time there.
            def changed(tag):
                layer._scale, layer._centre = start_scale, start_centre
                layer._geometry_epoch += 1
                begin = perf_counter()
                layer._redraw()
                layer.repaint()
                print(f"MAP {mode} {tag} first paint {(perf_counter() - begin) * 1000:.1f} ms")
                measure(tag, notch)
                assert layer._cache[0] == layer._content_key() and published

            changed("cold")
            # Move actual nodes as well as changing the generation. Exercise
            # both a local edit and a completely different projected layout.
            saved = list(layer._p)
            roots = [i for i, pos in enumerate(saved) if pos is not None and layer._node_host[i] < 0]
            roots.sort(key=lambda i: (QPointF(*saved[i]) - start_centre).manhattanLength())
            try:
                for tag, indices in (("move", roots[:8]), ("layout", roots)):
                    for i in indices:
                        x, y = saved[i]
                        pos = (x + (i % 7 - 3) * 0.35, y + (i % 5 - 2) * 0.6)
                        layer._target[layer._refs[i]] = layer._target_list[i] = layer._p[i] = pos
                    changed(tag)
                measure("reversals", reversals)
            finally:
                for i in roots:
                    layer._target[layer._refs[i]] = layer._target_list[i] = layer._p[i] = saved[i]
                layer._geometry_epoch += 1
                layer._redraw()
        if os.environ.get("MAP_STAND_PROFILE"):
            layer._geometry_epoch += 1
            reset_camera()
            profiler = cProfile.Profile()
            profiler.runcall(measure, "zoom-profile", notch)
            profiler.dump_stats(str(OUT / f"{mode}-zoom.prof"))

    from pytest import MonkeyPatch
    with MonkeyPatch.context() as patch:
        patch.setattr(window, "event", track("window event", window.event))
        for name in ("_draw_sheet", "_paint_sheet", "_paint_signals", "_wheel_free", "_geometry", "_publish_viewport",
                     "_finish_approach", "_repaint", "_paint_accents", "_show_pictures", "_widen_at_limit",
                     "_start_sheet", "_cancel_sheet"):
            patch.setattr(layer, name, track(name, getattr(layer, name)))
        from screen_selector.selector.ui.canvas.project_map.sheets import SheetJob
        patch.setattr(SheetJob, "advance", track("slice", SheetJob.advance))
        connection = layer._free_wheel.turn_finished.connect(wheel_finished)
        try:
            for mode in os.environ.get("MAP_STAND_MODES", "part,nodes,decks").split(","):
                run()
        finally:
            QObject.disconnect(connection)


def _looks_scenario(window, owner, qtbot, **_):
    """The gear: its panel and the map in each look, on the same overview."""
    from dataclasses import replace

    layer = window.canvas_map_layer
    window.fit_zoom()
    qtbot.wait(1500)
    layer.show_settings()
    qtbot.wait(400)
    OUT.mkdir(parents=True, exist_ok=True)
    layer.settings.grab().save(str(OUT / "g0_panel.png"))
    _save(window, "g0_header", qtbot, 100)
    layer.settings.hide()
    layer._enter_free()
    layer.fit_all()
    _save(window, "g1_default", qtbot, 3000)
    base = layer.appearance
    for name, changes in (
        ("g2_straight", {"link_shape": "straight"}),
        ("g3_flat_arcs", {"curvature": 0.4}),
        ("g4_strata", {"strategy": "strata"}),
        ("g5_radial", {"strategy": "radial"}),
        ("g6_force", {"strategy": "force"}),
        ("g7_spread", {"spread": 1.6}),
        ("g8_titles_hover", {"titles": "none", "halos": False}),
        ("g9_big_thumbs", {"thumb_scale": 1.5, "link_width": 1.6}),
    ):
        layer.set_appearance(replace(base, **changes))
        layer.fit_all()
        _save(window, name, qtbot, 3000)
        print(f"MAP looks {name}: cards {len(layer.drawing.cards)} render {layer.render_ms:.1f} ms")
    layer.set_appearance(base)


def _entry_scenario(window, owner, qtbot, **_):
    """Wheel from the map onto a neighbour frame of a real project, with a timed trace."""
    import traceback
    from time import perf_counter

    layer = window.canvas_map_layer
    view = window.canvas_controller.primary_view
    start = perf_counter()

    def stamp():
        return f"{(perf_counter() - start) * 1000:8.0f} ms"

    def image_rect():
        top_left = view.mapTo(layer.parentWidget(), QPoint(0, 0))
        image = view.base_image
        width = image.width() * view.scale_factor if image is not None else 0
        return f"scale {view.scale_factor:.3f} at ({top_left.x()},{top_left.y()}) w {width:.0f} visible {view.isVisible()}"

    def trace(name, show_stack=False):
        original = getattr(layer, name)

        def wrapped(*args, **kwargs):
            extra = ""
            if name == "_hand_back" and args:
                r = args[0]
                extra = f" rect ({r.left():.0f},{r.top():.0f}) w {r.width():.0f}"
            print(f"MAP trace {stamp()} {name}{extra} free={layer._free} entering={layer._entering is not None} "
                  f"current={owner.current.id[-6:] if owner.current else None} | {image_rect()}")
            if show_stack:
                for line in traceback.format_stack(limit=9)[:-1]:
                    print("MAP stack   " + line.strip().splitlines()[0])
            return original(*args, **kwargs)

        setattr(layer, name, wrapped)

    slow = float(os.environ.get("MAP_STAND_SLOW_IDENTITY", "0"))
    if slow:
        # A frame that takes seconds to prepare, as the PNG identity of a real
        # screenshot (4.5 s) did before ADR-050: delay the preparer's identity.
        import time

        from screen_selector.selector.application import capture_preview

        digest = capture_preview.image_identity

        def delayed(image):
            time.sleep(slow)
            return digest(image)

        capture_preview.image_identity = delayed
    window.fit_zoom()
    qtbot.wait(1500)
    for _ in range(12):
        if layer._free:
            break
        _wheel(view, QPointF(view.rect().center()), -120)
        qtbot.waitUntil(lambda: not layer._view_transform.smooth_wheel.running, timeout=3000)
        qtbot.wait(200)
    assert layer._free, "no overview"
    qtbot.wait(1500)
    current = owner.current
    rects = layer._geometry()[0]
    centre = QPointF(layer.width() / 2, layer.height() / 2)
    candidates = [(abs((rects[i].center() - centre).manhattanLength()), ref) for i, ref in enumerate(layer._refs)
                  if ref.kind == "frame" and ref != current and rects[i] is not None]
    target = min(candidates)[1]
    print(f"MAP entry target {target.id[-6:]} from {current.id[-6:]} depth_mode {layer.depth_mode}")
    for name in ("_open", "_image_changed", "_arrive", "_hand_back", "_enter_free"):
        trace(name)
    trace("_leave_free", show_stack=True)
    view.view_state_changed.connect(lambda *_: print(f"MAP trace {stamp()} view_state_changed free={layer._free} | {image_rect()}"))
    window.canvas_controller.source_image_changed.connect(lambda *_: print(f"MAP trace {stamp()} source_image_changed"))
    for notch in range(14):
        if owner.current == target:
            break
        card = layer._geometry()[0][layer._ix[target]]
        print(f"MAP trace {stamp()} wheel {notch} card ({card.left():.0f},{card.top():.0f}) w {card.width():.0f}")
        _save(window, f"e{notch:02d}_before_notch", qtbot, 10)
        _wheel(layer, card.center(), 120)
        qtbot.waitUntil(lambda: not layer._free_wheel.running, timeout=3000)
        qtbot.wait(40)
    qtbot.waitUntil(lambda: owner.current == target, timeout=30000)
    print(f"MAP trace {stamp()} frame arrived")
    for delay in (0, 60, 150, 300, 600, 1200, 2500):
        _save(window, f"e9_after_{delay:04d}", qtbot, delay and 1)
        qtbot.wait(delay)
        print(f"MAP trace {stamp()} after +{delay} ms free={layer._free} current={owner.current.id[-6:]} | {image_rect()}")


def _again_scenario(window, owner, qtbot, **_):
    """Two wheel transitions in a row, then a click: why a frame does not open, what the scene is."""
    from time import perf_counter

    layer = window.canvas_map_layer
    view = window.canvas_controller.primary_view
    start = perf_counter()

    def stamp():
        return f"{(perf_counter() - start) * 1000:7.0f} ms"

    def scene(tag):
        bounds = layer._scene_bounds()
        v = owner.view
        print(f"MAP again {stamp()} {tag}: current {owner.current.id[-6:]} free {layer._free} nodes "
              f"{len(owner.scene().nodes)} truncated {owner.scene().truncated} view focus "
              f"{v.focus.id[-6:] if v.focus else None} hops {v.hops} limit {v.limit} display {v.display} "
              f"bounds {bounds.width():.1f}x{bounds.height():.1f} scale {layer._scale:.1f} "
              f"min {layer._min_free_scale():.1f} expanded {layer._expanded} status '{layer.hud.status.text()}'")

    original_status = layer._status
    layer._status = lambda text, *a: (print(f"MAP again {stamp()} STATUS {text}"), original_status(text, *a))
    original_zoomed = layer._open_zoomed_frame

    def zoomed(anchor):
        target, card, _ = layer._frame_under(anchor)
        print(f"MAP again {stamp()} open_zoomed anchor ({anchor.x():.0f},{anchor.y():.0f}) available "
              f"{layer._available()} under {target.id[-6:] if target else None} card "
              f"{card.width() if card else 0:.0f} need {0.42 * layer.width():.0f} current "
              f"{owner.current.id[-6:]} opening {layer._opening()}")
        return original_zoomed(anchor)

    layer._open_zoomed_frame = zoomed

    def out_to_map(tag):
        for _ in range(14):
            if layer._free:
                break
            _wheel(view, QPointF(view.rect().center()), -120)
            qtbot.waitUntil(lambda: not layer._view_transform.smooth_wheel.running, timeout=3000)
            qtbot.wait(250)
        qtbot.wait(1500)
        scene(tag)

    def nearest_frame(exclude):
        rects = layer._geometry()[0]
        centre = QPointF(layer.width() / 2, layer.height() / 2)
        found = [((rects[i].center() - centre).manhattanLength(), ref) for i, ref in enumerate(layer._refs)
                 if ref.kind == "frame" and ref not in exclude and rects[i] is not None]
        return min(found)[1] if found else None

    def wheel_in(target, tag):
        for notch in range(14):
            if owner.current == target and not layer._free:
                print(f"MAP again {stamp()} {tag}: opened after {notch} notches")
                return True
            rects = layer._geometry()[0]
            card = rects[layer._ix[target]] if target in layer._ix else None
            if card is None:
                print(f"MAP again {stamp()} {tag}: target no longer drawn")
                return False
            _wheel(layer, card.center(), 120)
            qtbot.waitUntil(lambda: not layer._free_wheel.running, timeout=3000)
            qtbot.wait(120)
        qtbot.waitUntil(lambda: owner.current == target, timeout=15000) if layer._entering else None
        ok = owner.current == target and not layer._free
        print(f"MAP again {stamp()} {tag}: opened {ok} free {layer._free} current {owner.current.id[-6:]}")
        return ok

    window.fit_zoom()
    qtbot.wait(1500)
    out_to_map("start overview")
    _save(window, "a1_overview", qtbot, 100)
    origin = owner.current
    first = nearest_frame({owner.current})
    wheel_in(first, "first")
    qtbot.wait(1500)
    _save(window, "a2_first_open", qtbot, 100)
    out_to_map("after first, zoomed out")
    _save(window, "a3_overview_again", qtbot, 100)
    second = nearest_frame({owner.current, first, origin})
    print(f"MAP again second target {second.id[-6:] if second else None}")
    opened = wheel_in(second, "second") if second else False
    _save(window, "a4_second", qtbot, 1500)
    if not opened and second is not None and layer._free:
        layer._click(second)
        qtbot.wait(3000)
        scene("after click")
        _save(window, "a5_after_click", qtbot, 100)
    out_to_map("after second, zoomed out")
    # A picture in the cloud of a non-frame node looks like a frame: what does the wheel do there?
    layer._geometry()
    pane = QRectF(layer.rect()).adjusted(60, 60, -60, -60)
    cells = [(hub, k, cell) for hub, (spread, cloud) in layer.drawing.chip_cells.items()
             for k, cell in enumerate(cloud) if cell[1].kind == "frame" and cell[1] != owner.current
             and pane.contains(cell[0].center()) and layer._frame_under(cell[0].center())[0] == cell[1]]
    print(f"MAP again {stamp()} cloud pictures of frames on screen: {len(cells)}")
    if cells:
        hub, k, cell = cells[0]
        picture = cell[1]
        print(f"MAP again {stamp()} chip picture of hub {layer._refs[hub].kind}:{layer._refs[hub].id[-6:]} "
              f"shows frame {picture.id[-6:]} card {cell[0].width():.0f}")
        before = owner.current
        handed = []
        original_hand = layer._hand_back
        layer._hand_back = lambda rect: (handed.append(QRectF(rect)), original_hand(rect))
        last = None
        for notch in range(12):
            cloud = layer.drawing.chip_cells.get(hub)
            if cloud is None or owner.current != before or not layer._free or k >= len(cloud[1]):
                break
            last = QRectF(cloud[1][k][0])
            before_scale = layer._scale
            _wheel(layer, last.center(), 120)
            qtbot.waitUntil(lambda: not layer._free_wheel.running, timeout=3000)
            qtbot.wait(120)
            print(f"MAP again {stamp()} notch {notch}: scale {before_scale:.1f} -> {layer._scale:.1f} clamp max "
                  f"{layer._clamp_free(1e9):.1f} width {layer.width()} picture {last.width():.0f} free {layer._free} "
                  f"wheel running {layer._free_wheel.running}")
            layer._geometry()
            cloud = layer.drawing.chip_cells.get(hub)
            if cloud is not None and k < len(cloud[1]):
                last = QRectF(cloud[1][k][0])
        qtbot.waitUntil(lambda: owner.current != before, timeout=15000)
        qtbot.wait(1500)
        layer._hand_back = original_hand
        print(f"MAP again {stamp()} chip picture: opened {owner.current == picture} free {layer._free} "
              f"handed {[(round(r.left()), round(r.top()), round(r.width())) for r in handed]} last picture "
              f"{(round(last.left()), round(last.top()), round(last.width())) if last else None}")
        _save(window, "a6b_chip_picture", qtbot, 100)
        out_to_map("after chip picture, zoomed out")
    _save(window, "a6_overview_third", qtbot, 100)
    for k in range(14):
        _wheel(layer, QPointF(layer.width() / 2, layer.height() / 2), -120)
        qtbot.waitUntil(lambda: not layer._free_wheel.running, timeout=3000)
        qtbot.wait(150)
        if k % 3 == 2:
            qtbot.wait(1500)
            scene(f"zooming out, notch {k + 1}")
    qtbot.wait(2500)
    scene("after 14 more notches out")
    _save(window, "a7_max_out", qtbot, 100)


def _texts_scenario(window, owner, qtbot, **_):
    """Every label of the map in the chosen language (MAP_STAND_LANG): the gear, the menus, the place bar.

    Popups are drawn without being shown: on the window platform (real fonts) nothing
    appears on the user's screen and nothing takes the pointer or the keyboard.
    """
    from screen_selector.selector.ui.canvas.project_map.settings_panel import MapSettingsPanel

    layer = window.canvas_map_layer
    OUT.mkdir(parents=True, exist_ok=True)
    window.fit_zoom()
    qtbot.wait(800)
    for _ in range(3):
        _wheel(window.canvas_controller.primary_view, QPointF(window.canvas_controller.primary_view.rect().center()), -120)
        qtbot.wait(350)
    _save(window, "t1_neighbourhood", qtbot, 600)
    popup_under, MapSettingsPanel.popup_under = MapSettingsPanel.popup_under, lambda self, anchor: None
    try:
        layer.show_settings()
    finally:
        MapSettingsPanel.popup_under = popup_under
    layer.settings.adjustSize()
    layer.settings.grab().save(str(OUT / "t2_gear.png"))
    for name, button in (("t3_views", layer.hud.view_button), ("t4_map_menu", layer.button)):
        menu = button.menu()
        menu.aboutToShow.emit()
        menu.adjustSize()
        menu.grab().save(str(OUT / f"{name}.png"))
    layer._toggle_overview(True)
    qtbot.waitUntil(lambda: layer._free and not layer._moving(), timeout=10000)
    _save(window, "t5_overview", qtbot, 900)


def _popups_scenario(window, owner, qtbot, **_):
    """Close the gear's panel, at once open the views list: a native crash seen in the demo."""
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest

    layer = window.canvas_map_layer
    window.fit_zoom()
    qtbot.wait(1000)
    rounds = int(os.environ.get("MAP_STAND_ROUNDS", "60"))
    for n in range(rounds):
        QTest.mouseClick(layer.settings_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: layer.settings is not None and layer.settings.isVisible(), timeout=3000)
        panel = layer.settings
        buttons = (panel.hops.buttons, panel.limit.buttons, panel.titles.buttons, panel.depth.buttons)[n % 4]
        QTest.mouseClick(buttons[n % len(buttons)], Qt.MouseButton.LeftButton)
        qtbot.wait(n % 3 * 40)
        if n % 2:
            QTest.keyClick(panel, Qt.Key.Key_Escape)
        else:
            panel.close()
        menu = layer.hud.view_button.menu()
        QTimer.singleShot(60 + n % 5 * 30, menu.close)
        QTest.mouseClick(layer.hud.view_button, Qt.MouseButton.LeftButton)
        qtbot.wait(30 + n % 4 * 50)
        print(f"MAP popups round {n} ok")


def _popups2_scenario(window, owner, qtbot, **_):
    """The demo's own order: change the gear, hide it, pop the views list up, take a view."""
    from PySide6.QtTest import QTest

    layer = window.canvas_map_layer
    window.fit_zoom()
    qtbot.wait(1500)
    rounds = int(os.environ.get("MAP_STAND_ROUNDS", "40"))
    views = [layer._preset_titles[name] for name in ("all", "markup", "frames")]
    for n in range(rounds):
        QTest.mouseClick(layer.settings_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: layer.settings is not None and layer.settings.isVisible(), timeout=3000)
        panel = layer.settings
        panel.thumbs.slider.setValue(100 + (n % 5) * 10)
        for row, value in (("titles", "near"), ("titles", "auto"), ("depth", "flat"), ("depth", "perspective"),
                           ("hops", (1, 8)[n % 2]), ("limit", (80, 256)[n % 2])):
            choice = getattr(panel, row)
            QTest.mouseClick(choice.buttons[choice.values.index(value)], Qt.MouseButton.LeftButton)
            qtbot.wait(20)
        panel.hide()
        qtbot.wait(100)
        menu = layer.hud.view_button.menu()
        menu.popup(layer.hud.view_button.mapToGlobal(QPoint(0, layer.hud.view_button.height())))
        qtbot.waitUntil(menu.isVisible, timeout=3000)
        title = views[n % len(views)]
        action = next(item for item in menu.actions() if item.text().replace("&", "") == title)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        qtbot.waitUntil(lambda: not menu.isVisible(), timeout=3000)
        qtbot.wait(50 + n % 4 * 80)
        print(f"MAP popups2 round {n} ok")


class _OffScreen(QObject):
    """Every window the stand opens stays off the user's screen.

    The Selector window is marked by hand, but the program opens windows of its
    own on the way: the detached magnifier, a floating dock, a menu. Qt sends
    the show event before it opens the native window, so the mark is in time.
    """

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            watched.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        return False


def test_stand(qtbot, monkeypatch, tmp_path):
    name = os.environ.get("MAP_STAND_SCENARIO", "zoom")
    language, translator = os.environ.get("MAP_STAND_LANG"), None
    off_screen = _OffScreen(QApplication.instance())
    QApplication.instance().installEventFilter(off_screen)
    if name == "clips":
        window, owner, frames, elements = _clip_project(qtbot, monkeypatch, tmp_path)
    elif name in {"real", "looks", "entry", "again", "popups2", "whole", "motion", "repeat", "verify"}:
        window, owner, frames, elements = _real_project(qtbot, monkeypatch, tmp_path)
    else:
        window, owner, frames, elements = _project(qtbot, monkeypatch, tmp_path, int(os.environ.get("MAP_STAND_N", "8")))
    if language:
        # The compiled catalogue of that language, installed over the window that already
        # exists: the last translator wins, and every widget retranslates itself as it does
        # when the user switches the language.
        from PySide6.QtCore import QTranslator

        translator = QTranslator()
        assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{language}_auto.qm"))
        QApplication.instance().installTranslator(translator)
        qtbot.wait(300)
    if os.environ.get("MAP_STAND_ROBOT"):
        # Скреп beside the pointer: his inventory of the window listens to every event of the application.
        window.canvas_companion.set_enabled(True)
    try:
        scenario = {"zoom": _zoom_scenario, "detail": _detail_scenario, "clips": _clips_scenario,
                    "interact": _interact_scenario, "perf": _perf_scenario, "scroll": _scroll_scenario,
                    "real": _real_scenario, "looks": _looks_scenario, "entry": _entry_scenario,
                    "again": _again_scenario, "popups": _popups_scenario,
                    "popups2": _popups2_scenario, "texts": _texts_scenario, "whole": _whole_scenario,
                    "motion": _motion_scenario, "repeat": _repeat_scenario, "verify": _verify_scenario}[name]
        scenario(window, owner, qtbot, frames=frames, elements=elements)
        if name == "motion":
            if os.environ.get("MAP_STAND_REPEATS"):
                _repeat_scenario(window, owner, qtbot)
            if os.environ.get("MAP_STAND_VERIFY"):
                _verify_scenario(window, owner, qtbot)
    finally:
        qtbot.waitUntil(lambda: not window.screen_capture_widget.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()
        if translator is not None:
            QApplication.instance().removeTranslator(translator)
        QApplication.instance().removeEventFilter(off_screen)
