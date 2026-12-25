"""Minimal Selector feedback must not load optional Code, account or Learning UI."""

import os
from pathlib import Path
import subprocess
import sys


def test_selector_feedback_installs_when_optional_owners_are_absent(tmp_path):
    script = r'''
import importlib.abc
import sys
from types import SimpleNamespace

class Forbidden(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == prefix or fullname.startswith(prefix + ".")
               for prefix in ("ide_interaction.codegen", "auth", "learning_workspace")):
            raise AssertionError("Optional owner was imported: " + fullname)

sys.meta_path.insert(0, Forbidden())
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget
from screen_selector.selector.integrations.feedback import install_selector_feedback
from screen_selector.selector.integrations.context_feedback.snapshot import owner_ref
from screen_selector.selector.domain.selection_subject import SelectionSubject

app = QApplication([])
window = QMainWindow()
window.canvas_view = QWidget(window)
window.setCentralWidget(window.canvas_view)
window.canvas_controller = SimpleNamespace(view=window.canvas_view,
    data_manager=SimpleNamespace(current_project_id="project-safe"))
window.settings_manager = SimpleNamespace(get_setting=lambda key, default=None, **kwargs: default)
workspace = install_selector_feedback(window)
assert workspace.picker.has_provider(window)
target = owner_ref(window.canvas_controller, SelectionSubject.element(1), SimpleNamespace(uuid_val="element-safe"))
assert target.key == '["project-safe","element","element-safe",""]'
assert not any(name == "auth" or name.startswith("auth.") for name in sys.modules)
assert "learning_workspace" not in sys.modules
workspace.cleanup()
window.close()
'''
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SCREPH_CONFIG_DIR=str(tmp_path), PYTHONUTF8="1")
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).parents[1],
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
