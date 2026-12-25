"""Dependencies that keep Canvas geometry and shared authoring reusable."""

import ast
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SELECTOR = ROOT / "screen_selector/selector"


def imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_canvas_and_shared_authoring_do_not_depend_on_inspector_implementation():
    violations = []
    for directory in (SELECTOR / "ui/canvas", SELECTOR / "ui/authoring"):
        for path in directory.rglob("*.py"):
            for name in imports(path):
                if ".info_panel" in name:
                    violations.append((str(path.relative_to(ROOT)), name))
    assert not violations


def test_learning_frame_commands_use_application_policy_instead_of_canvas_ui():
    for path in (ROOT / "learning_workspace").glob("canvas_frame_batch*.py"):
        assert not any("selector.ui.canvas" in name for name in imports(path)), path


def test_durable_frame_geometry_and_context_work_without_qt_imports():
    # A fresh interpreter catches transitive dependencies as well as direct ones.
    result = subprocess.run(
        [sys.executable, "-c", '''
import importlib.abc
import sys
class NoQt(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(("PySide", "PyQt")):
            raise AssertionError("Qt leaked into durable geometry: " + fullname)
sys.meta_path.insert(0, NoQt())
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.feature_geometry import geometry_from_points
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.application.authoring.availability import frame_geometry
from screen_selector.selector.application.canvas.presentations.descriptor_policy import restore_descriptor
frame = ScreenElement(1, 2, 11, 22, id="frame")
assert frame_geometry(frame).bounds.width == 10
feature = geometry_from_points(((0, 0), (10, 0), (10, 10)))
assert feature.geometry_v1.bounds.height == 10
context = CanvasImageContext.from_image_size(width=50, height=40)
assert context.to_capture_context()["raw_size_px"] == {"w": 50, "h": 40}
'''],
        cwd=ROOT, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_frame_transaction_and_policy_have_no_widget_dependencies():
    for name in ("geometry_transaction.py", "availability.py", "frame_document.py"):
        path = SELECTOR / "application/authoring" / name
        assert not any(
            module.startswith(("PySide", "PyQt", "screen_selector.selector.ui"))
            for module in imports(path)
        ), path


def test_entity_controllers_cannot_reintroduce_separate_frame_picking_or_dragging():
    forbidden = {
        "_handle_move_press", "_handle_resize_press", "_handle_move_drag",
        "_handle_rect_resize_drag", "_elements_at_point", "_features_at_point",
        "_find_element_at_point", "_find_feature_at_point",
    }
    for directory in (SELECTOR / "ui/canvas/elements", SELECTOR / "ui/canvas/features"):
        for path in directory.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
            assert not names.intersection(forbidden), path
