from PySide6.QtGui import QPixmap

from screen_selector.capture.ui.capture_preview_panel import _ScaledPreviewLabel


def test_hidden_preview_defers_and_coalesces_frame_and_overlay(qtbot, monkeypatch):
    label = _ScaledPreviewLabel()
    qtbot.addWidget(label)
    renders = []
    render = label._render_preview

    def record_render():
        renders.append(label._pixmap.cacheKey())
        render()

    monkeypatch.setattr(label, "_render_preview", record_render)
    frames = [QPixmap(640, 480), QPixmap(640, 480)]
    for frame in frames:
        frame.fill()
        label.set_preview(frame)
        label.set_action_cv_candidate_overlay(None)
    assert not renders
    label.show()
    qtbot.waitUntil(lambda: len(renders) == 1)
    assert renders == [frames[-1].cacheKey()]

    label.set_action_cv_candidate_overlay({"bbox": {"x": 1, "y": 1, "width": 8, "height": 8}})
    label.set_preview(frames[0])
    label.set_action_cv_candidate_overlay(None)
    qtbot.waitUntil(lambda: len(renders) == 2)
    assert renders[-1] == frames[0].cacheKey()
    label.set_action_cv_candidate_overlay(None)
    assert not label._display_dirty


def test_hidden_preview_pauses_loading_animation_and_resumes_on_show(qtbot):
    label = _ScaledPreviewLabel()
    qtbot.addWidget(label)
    label.set_loading("Loading")
    assert not label._loading_timer.isActive()
    label.show()
    assert label._loading_timer.isActive()
    label.hide()
    assert not label._loading_timer.isActive()
    label.show()
    assert label._loading_timer.isActive()
    frame = QPixmap(20, 20)
    frame.fill()
    label.set_preview(frame)
    assert not label._loading_timer.isActive()
