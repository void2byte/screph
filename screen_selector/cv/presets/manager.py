import json
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    set_current_algo_mode,
)
from utils.app_paths import get_resource_root, get_runtime_file
from utils.file_publication import write_json_atomic


_DEFAULT_PRESETS_RELATIVE = ("vision", "config", "cv_presets.json")
_USER_PRESETS_RELATIVE = ("vision", "config", "cv_presets_user.json")


def _default_presets_path() -> Path:
    return get_resource_root().joinpath(*_DEFAULT_PRESETS_RELATIVE)


def _user_presets_path() -> Path:
    return get_runtime_file(*_USER_PRESETS_RELATIVE)


def _read_presets_file(path: Path) -> dict:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def load_presets(panel):
    try:
        data = _read_presets_file(_default_presets_path())
        data.update(_read_presets_file(_user_presets_path()))
        panel._presets = data
        panel.preset_box.clear()
        panel.preset_box.addItem(
            QCoreApplication.translate("CvPresetManager", "Нет")
        )
        for name in sorted(data.keys()):
            panel.preset_box.addItem(name)
    except Exception:
        pass


def retranslate_presets(panel):
    """Refresh the built-in item without applying or renaming a user preset."""
    combo = panel.preset_box
    if not combo.count():
        return
    blocked = combo.blockSignals(True)
    try:
        combo.setItemText(0, QCoreApplication.translate("CvPresetManager", "Нет"))
    finally:
        combo.blockSignals(blocked)


def apply_preset(panel, name: str):
    if not name or name == QCoreApplication.translate("CvPresetManager", "Нет"):
        return
    preset = panel._presets.get(name)
    if not preset:
        return
    mode = preset.get("mode")
    selected_mode = mode or get_current_algo_mode_key(panel)
    if mode:
        set_current_algo_mode(panel, str(mode))
    params = preset.get("params") or {}
    editor = getattr(panel, "method_params_editor", None)
    if not editor:
        return
    try:
        editor.set_mode(selected_mode)
        editor.apply_external_params(dict(params or {}))
    except Exception:
        return
    panel.apply()


def save_current_preset(panel, name: str):
    """Add the preset to the user's file. Raises when the file cannot be read or written."""
    preset = {"mode": get_current_algo_mode_key(panel), "params": {}}
    mode = preset["mode"]
    editor = getattr(panel, "method_params_editor", None)
    if editor:
        try:
            editor.set_mode(mode)
            preset["params"] = editor.get_params()
        except Exception:
            preset["params"] = {}
    p = _user_presets_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError as error:
        # The user chose no path here, so the message must name the file to repair.
        raise ValueError(f"{p}: {error}") from error
    data[name] = preset
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(p, data, overwrite=True)
    panel._presets[name] = preset
    if panel.preset_box.findText(name) == -1:
        panel.preset_box.addItem(name)
    panel.preset_box.setCurrentText(name)


def import_presets(panel, path: str):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: a JSON object with presets is expected")
    for k, v in data.items():
        panel._presets[k] = v
        if panel.preset_box.findText(k) == -1:
            panel.preset_box.addItem(k)


def export_presets(panel, path: str):
    write_json_atomic(Path(path), panel._presets, overwrite=True)
