import subprocess
import sys
from pathlib import Path
from textwrap import dedent

from voice_control import settings_access
from voice_control.settings_access import (
    clear_voice_settings_backend,
    get_voice_setting,
    get_voice_settings_backend,
    set_voice_setting,
    set_voice_settings_backend,
    update_voice_settings,
)


class _FakeSettingsBackend:
    def __init__(self):
        self.data = {
            "voice_recognition": {
                "streaming": {
                    "interim_results": "false",
                    "target_chunk_ms": "450",
                }
            }
        }
        self.calls = []

    def get_setting(self, key, default=None, expected_type=None):
        self.calls.append(("get_setting", key, default, expected_type))
        current = self.data
        for part in key.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current

    def set_setting(self, key, value):
        self.calls.append(("set_setting", key, value))
        _set_nested(self.data, key, value)
        return True

    def update_settings(self, payload):
        self.calls.append(("update_settings", payload))
        _deep_merge(self.data, payload)
        return True


def test_registered_voice_settings_backend_is_used_and_coerces_types():
    backend = _FakeSettingsBackend()
    set_voice_settings_backend(backend)

    try:
        assert (
            get_voice_setting(
                "voice_recognition.streaming.interim_results",
                True,
                expected_type=bool,
            )
            is False
        )
        assert (
            get_voice_setting(
                "voice_recognition.streaming.target_chunk_ms",
                400,
                expected_type=int,
            )
            == 450
        )

        assert set_voice_setting("voice_recognition.recognizer_type", "google") is True
        assert update_voice_settings(
            {"voice_recognition": {"streaming": {"target_chunk_ms": 300}}}
        )

        facade = get_voice_settings_backend()
        assert facade is not None
        assert facade.get("voice_recognition.recognizer_type") == "google"
        assert (
            facade.get_setting("voice_recognition.streaming.target_chunk_ms", 0)
            == 300
        )
        assert backend.calls[0] == (
            "get_setting",
            "voice_recognition.streaming.interim_results",
            True,
            bool,
        )
    finally:
        clear_voice_settings_backend()


def test_missing_voice_settings_backend_does_not_use_local_voice_config(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("VOICE_CONTROL_DATA_DIR", str(tmp_path))

    from voice_control.utils import config_helper

    config_helper._voice_control_config_helper = None
    clear_voice_settings_backend()

    try:
        assert get_voice_settings_backend() is None
        assert (
            get_voice_setting("voice_recognition.recognizer_type", "vosk")
            == "vosk"
        )
        assert not set_voice_setting(
            "voice_recognition.streaming.target_chunk_ms",
            500,
        )
        assert not update_voice_settings(
            {"voice_recognition": {"streaming": {"target_chunk_ms": 500}}}
        )

        config_path = Path(tmp_path) / "voice_control_config.json"
        assert not config_path.exists()
    finally:
        config_helper._voice_control_config_helper = None
        clear_voice_settings_backend()


def _assert_isolated_import(script):
    completed = subprocess.run(
        [sys.executable, "-c", dedent(script)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_voice_utils_package_keeps_heavy_helpers_lazy():
    _assert_isolated_import("""
        import sys
        import voice_control.utils as module
        assert 'voice_control.utils.openai_speech' not in sys.modules
        assert module.get_voice_control_config is not None
        assert 'voice_control.utils.openai_speech' not in sys.modules
    """)


def test_voice_core_package_import_does_not_load_controllers_or_provider_sdks():
    _assert_isolated_import("""
        import sys, threading
        before = set(sys.modules)
        workers = set(threading.enumerate())
        import voice_control.core as core
        assert core.__all__ == []
        assert set(sys.modules) - before == {'voice_control', 'voice_control.core'}
        assert set(threading.enumerate()) == workers
    """)


def test_voice_control_package_import_is_lazy_and_does_not_mutate_sys_path():
    _assert_isolated_import("""
        import sys
        original_path = list(sys.path)
        import voice_control as module
        assert sys.path == original_path
        assert 'voice_control.core' not in sys.modules
        assert module.__all__ == []
    """)


def test_core_voice_runtime_modules_do_not_import_screph_settings_manager():
    checked = [
        Path("voice_control/settings_access.py"),
        Path("voice_control/recognizers/google_backend_recognizer.py"),
        Path("voice_control/recognizers/google_streaming_recognizer.py"),
        Path("voice_control/runtime_settings.py"),
        Path("voice_control/voice_annotation_model.py"),
    ]

    for path in checked:
        source = path.read_text(encoding="utf-8")
        assert "settings_modules.settings_manager" not in source


def test_voice_reusable_entry_points_do_not_mutate_sys_path():
    checked = [
        Path("voice_control/__init__.py"),
        Path("voice_control/voice_annotation_widget.py"),
        Path("voice_control/ui/recognition_tab.py"),
        Path("voice_control/ui/speech_recognition_gui.py"),
        Path("voice_control/microphone/qt_mic_gui.py"),
    ]

    for path in checked:
        source = path.read_text(encoding="utf-8")
        assert "sys.path.insert(0, project_root)" not in source
        assert "sys.path.insert(0, _root)" not in source
        assert "_sys.path.insert(0, _proj_root)" not in source


def test_legacy_voice_direct_launchers_are_removed():
    assert not Path("voice_control/run_speech_recognition.py").exists()
    assert not Path("scripts/run_speech_recognition.py").exists()
    assert not Path("voice_control/recognizers/tests/verify_refactor.py").exists()
    assert not Path("voice_control/ui/settings_tabs/verify_ui.py").exists()


def test_embedded_voice_tests_do_not_patch_project_sys_path():
    checked = [
        Path("voice_control/recognizers/tests/test_vosk_streaming.py"),
        Path("voice_control/recognizers/tests/test_yandex_recognizer.py"),
        Path("voice_control/recognizers/tests/test_yandex_streaming.py"),
    ]

    for path in checked:
        source = path.read_text(encoding="utf-8")
        assert "sys.path.insert" not in source
        assert "sys.path.append" not in source


def test_screph_voice_window_lives_in_explicit_integration_namespace():
    assert not Path("voice_control/ui/main_window.py").exists()

    source = Path("voice_control/screph_integration/main_window.py").read_text(
        encoding="utf-8"
    )
    assert "settings_modules.tabs.main_settings_tab" in source
    assert "translation_manager" in source


def test_incomplete_voice_settings_backend_is_rejected():
    class _IncompleteBackend:
        def get_setting(self, key, default=None, expected_type=None):
            del key, expected_type
            return default

    set_voice_settings_backend(_IncompleteBackend())

    try:
        assert get_voice_settings_backend() is None
        assert get_voice_setting("voice_recognition.recognizer_type", "vosk") == "vosk"
        assert set_voice_setting("voice_recognition.recognizer_type", "google") is False
        assert update_voice_settings({"voice_recognition": {"recognizer_type": "google"}}) is False
    finally:
        clear_voice_settings_backend()


def _set_nested(data, key, value):
    current = data
    parts = key.split(".")
    for part in parts[:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = value


def _deep_merge(target, source):
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value
