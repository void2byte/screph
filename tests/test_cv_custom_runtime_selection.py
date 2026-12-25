"""Registered operation names must transport the selected runtime to both entrypoints."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.async_ops.processing import FrozenSettingsSnapshot
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.processing import algorithms_runner as runner


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("name", ["PythonCode", "Edges", "AIRequest"])
def test_registered_operation_transports_cv_runtime(explicit, name, monkeypatch):
    method = get_method(name)
    received = []
    monkeypatch.setattr(method, "run_node", lambda frame, params, *, context:
                        received.append(context) or frame)
    settings = FrozenSettingsSnapshot({"runtime_dependencies": {"components": {
        "cv.runtime": {"enabled": True, "selected_source": "custom", "custom_path": sys.executable}}}})
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings), method_params_editor=None)
    if explicit:
        runner.run_explicit_mode_frame(mode=" " + name + " ", ui_mode="single",
            roi_img=np.zeros((3, 4, 3), np.uint8), runtime_panel=panel)
    else:
        monkeypatch.setattr(runner, "get_current_algo_mode_key", lambda _: name)
        monkeypatch.setattr(runner, "get_current_algo_ui_mode", lambda _: "single")
        runner.run_mode_frame(panel, np.zeros((3, 4, 3), np.uint8))
    assert len(received) == 1
    if name == "PythonCode":
        assert method.step_type == "python_code" and method.name == "PythonCode"
        assert Path(received[0].python_executable).resolve() == Path(sys.executable).resolve()
    else:
        assert received[0].python_executable is None
