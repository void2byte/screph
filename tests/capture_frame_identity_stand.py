"""Timed stand: first display of far timeline frames of a real project copy.

Not collected by the ordinary run (no ``test_`` prefix). Run on the Windows
platform, the window is never shown on screen; the project is a copy, never the
original (loading and autosave write beside it):

    $env:QT_QPA_PLATFORM = "windows"
    $env:FRAME_STAND_PROJECT = "<copy>\\autosave_session.json"
    .\\.venv\\Scripts\\python.exe -m pytest -q -s tests/capture_frame_identity_stand.py --basetemp=.tmp/pts

``FRAME_STAND_FRAMES`` comma-separated timeline indices (default: eight frames
spread over the timeline, none of them neighbours), ``FRAME_STAND_DWELL`` ms on
each frame (600, as a user glancing at it). Prints per frame the time from the
selection to the Canvas publication, the image identities computed meanwhile
(ADR-050: pixel hashes, tens of ms) and any PNG encodes with their caller; then
returns to the first frames and asks for one autosave. After ADR-050 navigation
and autosave identify frames without a single PNG encode.
"""

import os
import statistics
import sys
import threading
from time import perf_counter

from tests.test_image_edit_agent import _window


def encode_log(monkeypatch):
    """Record identities and PNG encodes: (start, duration ms, kind, thread).

    ``kind`` is ``identity/<module>`` for :func:`image_identity` as Capture
    preview and DataManager look it up, ``png/<caller module>`` for every
    ``qimage_to_png_bytes`` call, wherever it was imported.
    """
    from screen_selector.selector.application import capture_preview
    from screen_selector.selector.persistence import data_manager, project_cv_store

    log = _Log()

    def timed(original, kind_of):
        def call(*args, **kwargs):
            kind = kind_of()
            started = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                log.add((started, (perf_counter() - started) * 1000, kind,
                         threading.current_thread().name))
        return call

    for module in (capture_preview, data_manager):
        kind = "identity/" + module.__name__.rsplit(".", 1)[-1]
        monkeypatch.setattr(module, "image_identity",
                            timed(module.image_identity, lambda kind=kind: kind))
    original_png = project_cv_store.qimage_to_png_bytes
    png = timed(original_png, lambda: "png/" + str(sys._getframe(2).f_globals.get("__name__")))
    for module in list(sys.modules.values()):
        if getattr(module, "__dict__", {}).get("qimage_to_png_bytes") is original_png:
            monkeypatch.setattr(module, "qimage_to_png_bytes", png)
    return log


def _describe(rows, *, thread=False):
    identities = [row for row in rows if row[2].startswith("identity/")]
    encodes = [row for row in rows if row[2].startswith("png/")]
    return (f"identities {len(identities)} ({sum(row[1] for row in identities):.0f} ms), "
            f"png encodes {len(encodes)} "
            + " ".join(f"{d:.0f}ms/{kind}" + (f"/{th}" if thread else "")
                       for _t, d, kind, th in encodes))


def _substitute_frame(project_path, index):
    """Replace a timeline frame file under its name with other pixels (one pixel changed)."""
    from PySide6.QtGui import QColor, QImage

    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state

    clip = next(c for c in read_project_timeline_state(project_path).clips
                if int(c["start_frame"]) <= index <= int(c["end_frame"]))
    image = QImage(clip["source_path"])
    color = image.pixelColor(0, 0)
    image.setPixelColor(0, 0, QColor((color.red() + 1) % 256, color.green(), color.blue(), color.alpha()))
    assert image.save(clip["source_path"])
    print(f"FRAME substituted file {clip['source_path']}")


def _frame_index(canvas):
    source = canvas.image_source
    context = getattr(getattr(source, "context", None), "metadata", {}) or {}
    return context.get("preview_timeline_context", {}).get("frame_index")


def test_stand(qtbot, monkeypatch, tmp_path):
    from PySide6.QtCore import Qt

    log = encode_log(monkeypatch)
    window = _window(qtbot, monkeypatch, tmp_path)
    canvas, capture = window.canvas_controller, window.screen_capture_widget
    window.resize(1500, 960)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.show()
    try:
        substitute = os.environ.get("FRAME_STAND_SUBSTITUTE", "")
        if substitute:
            _substitute_frame(os.environ["FRAME_STAND_PROJECT"], int(substitute))
        started = perf_counter()
        assert canvas.load_project(os.environ["FRAME_STAND_PROJECT"])
        qtbot.waitUntil(lambda: not capture.is_media_import_pending(), timeout=120000)
        qtbot.waitUntil(lambda: canvas.image_source is not None and _frame_index(canvas) is not None,
                        timeout=60000)
        count = capture.controller.model.frame_manager.get_frame_count()
        print(f"FRAME load {perf_counter() - started:.1f} s, frames {count}, shown {_frame_index(canvas)}")
        qtbot.wait(int(os.environ.get("FRAME_STAND_SETTLE", "3000")))
        default = [round(count * (k + 0.5) / 8) for k in range(8)]
        frames = [int(v) for v in os.environ.get("FRAME_STAND_FRAMES", "").split(",") if v.strip()] or default
        dwell = int(os.environ.get("FRAME_STAND_DWELL", "600"))
        firsts, returns, navigation_png = [], [], []

        def visit(index, bucket, tag):
            log.clear()
            selected = perf_counter()
            capture.go_to_frame(index)
            qtbot.waitUntil(lambda: _frame_index(canvas) == index, timeout=60000)
            shown = perf_counter()
            elapsed = (shown - selected) * 1000
            # Work that finished while this frame was awaited.
            waited = [row for row in log.rows() if selected <= row[0] + row[1] / 1000 <= shown]
            bucket.append(elapsed)
            navigation_png.extend(row for row in waited if row[2].startswith("png/"))
            print(f"FRAME {tag} {index}: shown in {elapsed:.0f} ms, {_describe(waited)}")
            qtbot.wait(dwell)

        for index in frames:
            visit(index, firsts, "first")
        for index in frames[:3]:
            visit(index, returns, "return")
        print(f"FRAME summary first median {statistics.median(firsts):.0f} ms max {max(firsts):.0f} ms; "
              f"return median {statistics.median(returns):.0f} ms")

        log.clear()
        saved = perf_counter()
        canvas.data_manager.trigger_auto_save()
        qtbot.waitUntil(lambda: not canvas.data_manager.autosave_in_progress, timeout=120000)
        qtbot.wait(500)
        rows = log.rows()
        print(f"FRAME autosave {(perf_counter() - saved) * 1000:.0f} ms, {_describe(rows, thread=True)}")
        print(f"FRAME png encodes: navigation {len(navigation_png)}, "
              f"autosave {sum(row[2].startswith('png/') for row in rows)}")
        if substitute:
            index = int(substitute)
            capture.go_to_frame(index)
            qtbot.waitUntil(lambda: _frame_index(canvas) == index, timeout=60000)
            shown = canvas.image_source.context.source_image_sha256
            frame_ref = canvas.image_source.frame_ref
            bound = {str(item.properties.get("geometry_source_sha256") or "").removeprefix("sha256:")
                     for item in canvas.elements_cache.values()
                     if (item.properties or {}).get("geometry_source_frame_ref") == frame_ref}
            print(f"FRAME substituted {index}: shown identity {shown[:12]}, bound identities "
                  f"{sorted(value[:12] for value in bound)}, equal {shown in bound}")
        if os.environ.get("FRAME_STAND_SAVE"):
            import json

            target = tmp_path / "saved" / "saved_project.json"
            target.parent.mkdir()
            saved_at = perf_counter()
            ok = canvas.data_manager.save_annotations(str(target), "saved_project")
            payload = json.loads(target.read_text(encoding="utf-8")) if ok else {}
            validation = (payload.get("metadata", {}).get("artifact_validation_report") or {})
            print(f"FRAME save ok={ok} in {(perf_counter() - saved_at):.1f} s, "
                  f"artifact_validation={validation.get('status')}, "
                  f"scheme={payload.get('image_identity_scheme')}, "
                  f"diagnostics={canvas.data_manager.current_save_diagnostics.get('status')}")
    finally:
        qtbot.waitUntil(lambda: not capture.is_media_import_pending(), timeout=10000)
        window._closing_for_update = True
        window.close()


class _Log:
    def __init__(self):
        self._rows, self._lock = [], threading.Lock()

    def add(self, row):
        with self._lock:
            self._rows.append(row)

    def rows(self):
        with self._lock:
            return list(self._rows)

    def clear(self):
        with self._lock:
            self._rows.clear()
