"""Focused checks for the standalone magnetic-lasso workbench."""

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QColor, QPainter
from PySide6.QtWidgets import QPushButton

from scripts.dev.lasso_lab.model import Options, compute, intelligent_scissors_available
from scripts.dev.lasso_lab.window import LassoLab, image_array, scene


def _parallel_lines() -> np.ndarray:
    image = QImage(120, 100, QImage.Format.Format_RGBA8888)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.fillRect(40, 0, 2, 100, QColor("black"))
    painter.fillRect(80, 0, 2, 100, QColor("#777777"))
    painter.end()
    return image_array(image)


@pytest.mark.parametrize("mode", ["baseline", "corridor", "ribbon", "opencv"])
def test_modes_return_paths_for_same_nearby_boundary(mode):
    if mode == "opencv" and not intelligent_scissors_available():
        pytest.skip("OpenCV IntelligentScissorsMB unavailable")
    trace = np.asarray([[45.0, y] for y in range(15, 86, 5)])
    result = compute(_parallel_lines(), trace, Options(mode=mode, radius=12))
    assert len(result.points) >= 2
    assert np.isfinite(result.points).all()
    assert result.points[:, 0].min() >= 0
    assert result.points[:, 0].max() < 120
    assert result.elapsed_ms >= 0


def test_corridor_stays_near_trace_despite_distant_stronger_boundary():
    trace = np.asarray([[45.0, y] for y in range(15, 86, 5)])
    result = compute(_parallel_lines(), trace, Options(mode="corridor", radius=12))
    assert np.max(np.abs(result.points[:, 0] - 45)) <= 12
    assert np.max(result.points[:, 0]) < 80


def test_far_edge_scene_exposes_different_capture_behavior():
    trace = np.stack((np.full(38, 305.0), np.linspace(70, 350, 38)), axis=1)
    image = image_array(scene("far"))
    baseline = compute(image, trace, Options(mode="baseline", radius=32))
    corridor = compute(image, trace, Options(mode="corridor", radius=32))
    assert np.median(baseline.points[:, 0]) > 330
    assert np.median(corridor.points[:, 0]) < 310


def test_window_example_trace_recomputes_and_switches_applicable_controls(qtbot):
    window = LassoLab()
    qtbot.addWidget(window)
    window.mode.setCurrentIndex(2)
    assert window.radius.isEnabled()
    assert not window.anchor_gap.isEnabled()
    qtbot.mouseClick(window.findChild(QPushButton, "lassoExampleTrace"),
                     Qt.MouseButton.LeftButton)
    assert len(window.canvas.trace) > 2
    assert len(window.canvas.path) > 2
    window.mode.setCurrentIndex(1)
    assert window.anchor_gap.isEnabled()
    assert not window.radius.isEnabled()
