import json
from pathlib import Path

from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    set_current_algo_mode,
)
from utils.app_paths import get_install_root, get_runtime_file


_DEFAULT_PRESETS_RELATIVE = ("vision", "config", "cv_presets.json")
_USER_PRESETS_RELATIVE = ("vision", "config", "cv_presets_user.json")


def _default_presets_path() -> Path:
    return get_install_root().joinpath(*_DEFAULT_PRESETS_RELATIVE)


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
        panel.preset_box.addItem("None")
        for name in sorted(data.keys()):
            panel.preset_box.addItem(name)
    except Exception:
        pass


def apply_preset(panel, name: str):
    if not name or name == "None":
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
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
        else:
            data = {}
        data[name] = preset
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        panel._presets[name] = preset
        if panel.preset_box.findText(name) == -1:
            panel.preset_box.addItem(name)
        panel.preset_box.setCurrentText(name)
    except Exception:
        pass


def import_presets(panel, path: str):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k, v in data.items():
                panel._presets[k] = v
                if panel.preset_box.findText(k) == -1:
                    panel.preset_box.addItem(k)
    except Exception:
        pass


def export_presets(panel, path: str):
    try:
        Path(path).write_text(
            json.dumps(panel._presets, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
