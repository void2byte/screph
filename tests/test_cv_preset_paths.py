import json
from types import SimpleNamespace

from PySide6.QtWidgets import QComboBox, QWidget

from screen_selector.cv.panel import presets as panel_presets
from screen_selector.cv.presets import manager
from utils import app_paths
from utils.packaged_layout import write_packaged_layout


def test_installed_default_presets_load_from_payload_and_user_presets_use_shared_data(
    monkeypatch, tmp_path, qtbot
):
    install = tmp_path / "install"
    payload = install / "app"
    payload.mkdir(parents=True)
    executable = payload / "screph.exe"
    executable.touch()
    write_packaged_layout(payload, layout="installed")
    monkeypatch.setattr(app_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_paths.sys, "executable", str(executable))
    monkeypatch.setattr(app_paths, "current_platform", lambda: "windows")
    monkeypatch.delenv("SCREPH_CONFIG_DIR", raising=False)
    defaults = payload / "vision/config/cv_presets.json"
    defaults.parent.mkdir(parents=True)
    defaults.write_text(json.dumps({"Bundled": {"mode": "gray"}}), encoding="utf-8")
    user = install / "ScrephData/vision/config/cv_presets_user.json"
    user.parent.mkdir(parents=True)
    user.write_text(json.dumps({"User": {"mode": "threshold"}}), encoding="utf-8")
    panel = SimpleNamespace(preset_box=QComboBox())
    qtbot.addWidget(panel.preset_box)

    manager.load_presets(panel)

    assert set(panel._presets) == {"Bundled", "User"}
    assert panel.preset_box.findText("Bundled") >= 0
    assert panel.preset_box.findText("User") >= 0
    assert manager._default_presets_path() == defaults
    assert manager._user_presets_path() == user


def _panel(qtbot):
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.preset_box = QComboBox(panel)
    panel._presets = {}
    return panel


def test_saving_a_preset_keeps_the_other_presets_of_the_user(monkeypatch, tmp_path, qtbot):
    user = tmp_path / "config/cv_presets_user.json"
    user.parent.mkdir()
    user.write_text(json.dumps({"User": {"mode": "threshold"}}), encoding="utf-8")
    monkeypatch.setattr(manager, "_user_presets_path", lambda: user)
    monkeypatch.setattr(manager, "get_current_algo_mode_key", lambda _panel: "canny")
    panel = _panel(qtbot)

    manager.save_current_preset(panel, "Новый")

    assert json.loads(user.read_text(encoding="utf-8")) == {
        "User": {"mode": "threshold"}, "Новый": {"mode": "canny", "params": {}}}
    assert panel.preset_box.currentText() == "Новый"
    assert [entry.name for entry in user.parent.iterdir()] == [user.name]


def test_a_preset_that_cannot_be_saved_is_reported_and_the_file_stays(monkeypatch, tmp_path, qtbot):
    user = tmp_path / "cv_presets_user.json"
    user.write_text('{"User": {"mode"', encoding="utf-8")
    monkeypatch.setattr(manager, "_user_presets_path", lambda: user)
    monkeypatch.setattr(manager, "get_current_algo_mode_key", lambda _panel: "canny")
    monkeypatch.setattr(panel_presets.QInputDialog, "getText", lambda *_args, **_kwargs: ("Новый", True))
    reported = []
    monkeypatch.setattr(panel_presets.notifications, "warning", lambda *args: reported.append(args))
    panel = _panel(qtbot)

    panel_presets.save_current_preset(panel)

    assert user.read_text(encoding="utf-8") == '{"User": {"mode"'
    assert panel._presets == {} and panel.preset_box.count() == 0
    assert len(reported) == 1 and reported[0][0] is panel
    assert str(user) in reported[0][2]


def test_a_file_without_presets_is_reported_on_import(monkeypatch, tmp_path, qtbot):
    chosen = tmp_path / "list.json"
    chosen.write_text("[1, 2]", encoding="utf-8")
    monkeypatch.setattr(panel_presets.QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(chosen), ""))
    reported = []
    monkeypatch.setattr(panel_presets.notifications, "warning", lambda *args: reported.append(args))
    panel = _panel(qtbot)

    panel_presets.import_preset(panel)

    assert panel._presets == {} and panel.preset_box.count() == 0
    assert len(reported) == 1 and str(chosen) in reported[0][2]
