"""RapidOCR execution settings: registry contract, typed reader, page widget."""
import sys
from types import SimpleNamespace

import pytest

from gui.cv_settings_view_model import CVSettingsViewModel
from gui.ocr_execution_settings import OCRExecutionSettings, PROBE_SOURCE
from screen_selector.cv.methods.text_ocr import settings_access
from settings_core.stores import get_nested, set_nested
from settings_modules.settings_registry import build_settings_registry
from vision.ocr_neural import DEVICES, NeuralOCRExecution


class _Settings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self.values, key, default)
        return expected_type(value) if expected_type is not None and value is not None else value

    def set_setting(self, key, value):
        set_nested(self.values, key, value)


def test_registry_owns_defaults_bounds_and_device_choices():
    registry = build_settings_registry()
    threads, device = registry.get("cv.ocr.neural.threads"), registry.get("cv.ocr.neural.device")
    assert threads.default == 2 and device.default == "auto"
    assert tuple(device.choices) == DEVICES  # The schema mirrors the worker contract.
    # A description is the change-history label: longer than 256 characters fails every save.
    assert all(0 < len(spec.description) <= 256 for spec in (threads, device))
    assert threads.validate(1) == 1 and threads.validate(64) == 64
    for spec, invalid in ((threads, 0), (threads, 65), (device, "gpu"), (device, "")):
        with pytest.raises(Exception, match="cv.ocr.neural"):
            spec.validate(invalid)


def test_runner_reads_the_selected_execution_on_every_call():
    settings = _Settings({"cv": {"ocr": {"neural": {"threads": 6, "device": "cuda"}}}})
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings))
    assert settings_access.neural_ocr_execution_for_panel(panel) == NeuralOCRExecution(6, "cuda")
    settings.set_setting("cv.ocr.neural.threads", 3)
    settings.set_setting("cv.ocr.neural.device", "cpu")
    assert settings_access.neural_ocr_execution_for_panel(panel) == NeuralOCRExecution(3, "cpu")
    widget_without_settings = SimpleNamespace(mw=SimpleNamespace(settings_manager=None))
    assert settings_access.neural_ocr_execution_for_panel(widget_without_settings) == NeuralOCRExecution()


def test_view_model_round_trips_execution_values():
    settings = _Settings({"cv": {"ocr": {"neural": {"threads": "8", "device": "directml"}}}})
    view_model = CVSettingsViewModel.load(settings)
    assert (view_model.ocr_neural_threads, view_model.ocr_neural_device) == (8, "directml")
    target = _Settings()
    view_model.persist(target)
    assert get_nested(target.values, "cv.ocr.neural") == {"threads": 8, "device": "directml"}
    assert CVSettingsViewModel().ocr_neural_threads == 2 and CVSettingsViewModel().ocr_neural_device == "auto"


def test_widget_commits_once_per_user_action_and_keeps_values(qtbot):
    widget = OCRExecutionSettings()
    qtbot.addWidget(widget)
    changes = []
    widget.changed.connect(lambda: changes.append((widget.threads(), widget.device())))
    widget.set_values(6, "cuda")
    assert (widget.threads(), widget.device()) == (6, "cuda") and changes == []
    widget.threads_spin.setValue(4)  # Typing/stepping alone is not a commit.
    assert changes == []
    widget.threads_spin.editingFinished.emit()
    widget.device_combo.setCurrentIndex(widget.device_combo.findData("directml"))
    widget.device_combo.activated.emit(widget.device_combo.currentIndex())
    assert changes == [(4, "cuda"), (4, "directml")]
    widget.set_values(2, "unknown-device")  # A stale stored value shows the first item.
    assert widget.device() == "auto"
    assert [widget.device_combo.itemData(i) for i in range(widget.device_combo.count())] == list(DEVICES)
    assert all(widget.device_combo.itemText(i) for i in range(widget.device_combo.count()))


def test_probe_reports_devices_of_the_selected_python(qtbot, tmp_path):
    fake = tmp_path / "onnxruntime.py"
    fake.write_text("__version__ = '9.9'\n"
                    "def get_available_providers():\n"
                    "    return ['CUDAExecutionProvider', 'CPUExecutionProvider']\n", encoding="utf-8")
    launcher = tmp_path / "probe_python.py"
    # Stand-in OCR Python: the same interpreter with a stub onnxruntime first on the path.
    launcher.write_text("import sys\n"
                        f"sys.path.insert(0, {str(tmp_path)!r})\n"
                        "assert sys.argv[1:4] == ['-I', '-B', '-c']\n"
                        "exec(sys.argv[4])\n", encoding="utf-8")
    widget = OCRExecutionSettings()
    qtbot.addWidget(widget)
    widget.set_command_provider(lambda: [sys.executable, str(launcher)])
    widget.set_values(2, "cuda")
    widget.probe()
    assert not widget.check_button.isEnabled()
    qtbot.waitUntil(lambda: widget._probe_state[0] == "done", timeout=20000)
    assert widget.check_button.isEnabled() and widget._process is None
    assert widget._probe_state[1] == {"providers": ["CUDAExecutionProvider", "CPUExecutionProvider"],
                                      "version": "9.9"}
    available = widget.status_label.text()
    assert "9.9" in available and "CUDA" in available and "DirectML" not in available
    widget.device_combo.setCurrentIndex(widget.device_combo.findData("directml"))
    widget._set_probe_state("done", widget._probe_state[1])
    assert widget.status_label.text() != available  # The verdict follows the selected device.
    explicit_missing = widget.status_label.text()
    widget.device_combo.setCurrentIndex(widget.device_combo.findData("auto"))
    widget._set_probe_state("done", widget._probe_state[1])
    assert widget.status_label.text() not in (available, explicit_missing)  # Auto names its candidate.
    assert "print(json.dumps" in PROBE_SOURCE


def test_probe_states_for_missing_environment_and_broken_python(qtbot, tmp_path):
    widget = OCRExecutionSettings()
    qtbot.addWidget(widget)

    def unavailable():
        raise RuntimeError("component is not installed")

    widget.set_command_provider(unavailable)
    widget.probe()
    assert widget._probe_state[0] == "unavailable" and "component is not installed" in widget.status_label.text()
    broken = tmp_path / "broken.py"
    broken.write_text("raise SystemExit(3)\n", encoding="utf-8")
    widget.set_command_provider(lambda: [sys.executable, str(broken)])
    widget.probe()
    qtbot.waitUntil(lambda: widget._probe_state[0] == "failed", timeout=20000)
    assert widget.check_button.isEnabled() and widget.status_label.text()
