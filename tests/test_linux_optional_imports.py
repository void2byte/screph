"""Shared imports must also work when opposite-platform sources are absent."""

import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest


@pytest.mark.build_tooling
@pytest.mark.skipif(sys.platform not in {"win32", "linux"}, reason="native Windows/Linux build policy")
@pytest.mark.parametrize("mode", ["native", "opposite_project_sources"])
def test_shared_owners_import_without_excluded_platform_modules(tmp_path, mode):
    root = Path(__file__).resolve().parents[1]
    code = textwrap.dedent('''
        import importlib.abc
        import json
        from pathlib import Path
        import sys
        import types

        target = "windows" if sys.platform == "win32" else "linux"
        simulated = sys.argv[1] == "opposite_project_sources"
        if simulated:
            target = "linux" if target == "windows" else "windows"
        manifest = json.loads(Path("scripts/nuitka_build_manifest.json").read_text("utf-8-sig"))
        forbidden = manifest["platforms"][target]["exclude_modules"]
        if simulated:
            # The host's stdlib/Qt keep their real ABI. Only project routing is
            # simulated here; CI repeats the full absence check natively.
            forbidden = [name for name in forbidden if name.startswith((
                "screen_selector.", "automation_runtime.", "runtime.", "screph_process.", "ide_interaction.", "auth_core."
            ))]
            import screph_process.platform_support as policy
            policy.current_platform = lambda: target
            if target == "windows" and sys.platform != "win32":
                # The source profile deliberately omits this Windows-only
                # dependency. This case checks project-source routing, not
                # Windows hooks on a Linux ABI; no backend may be invoked.
                sys.modules["keyboard"] = types.ModuleType("keyboard")

        class OmittedSources(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if any(fullname == name or fullname.startswith(name + ".") for name in forbidden):
                    raise ModuleNotFoundError("Module omitted by native bundle: " + fullname, name=fullname)

        sys.meta_path.insert(0, OmittedSources())
        for name in (
            "screph_capture.window_target",
            "screph_capture.window_contracts",
            "screph_capture.window_provider_protocol",
            "screph_capture.window_capture_session",
            "screen_selector.capture.application.window_capture_registry",
            "screph_capture.window_provider_factory",
            "screph_capture.window_worker_protocol",
            "screph_capture.window_worker",
            "screph_capture.window_process_provider",
            "screen_selector.capture.ui.window_binding_dialog",
            "automation_runtime.manager_gui.gui_automation.window_binding",
            "screen_selector.capture.application.single_shot_capture",
            "screph_process.pipe_transport",
            "screen_selector.capture.application.live_process",
            "screen_selector.tray.hotkey_protocol",
            "screen_selector.tray.hotkey_session",
            "screen_selector.tray.hotkeys",
            "screen_selector.tray.app",
            "ui_common.application_shutdown",
            "screen_selector.capture.modes.native_capture_processor",
            "screen_selector.capture.ui.scope_picker",
            "screen_selector.capture.settings.capture_strategy_settings",
            "automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui.input_emulation_tab",
            "ide_interaction.codegen.terminal.session",
            "optional_features.pro_agent",
            "runtime.dependencies.codex",
            "runtime.dependencies.codex_discovery",
            "runtime.dependencies.codex_widget",
            "runtime.agent_hosts.codex.rpc",
            "runtime.agent_hosts.codex.service",
            "application_test_lab.guided_tour.fixture_presentation",
            "gui.main_window",
        ):
            __import__(name)
        assert not any(name in sys.modules for name in forbidden), "Excluded module was imported"
        print("platform import boundary passed:", target, "simulated sources" if simulated else "native")
    ''')
    result = subprocess.run(
        [sys.executable, "-c", code, mode], cwd=root, text=True, capture_output=True, timeout=90,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "SCREPH_CONFIG_DIR": str(tmp_path)},
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_linux_demo_hwnd_refused_before_win32_import(monkeypatch):
    from application_test_lab.guided_tour import fixture_presentation

    monkeypatch.setattr(fixture_presentation, "current_platform", lambda: "linux")
    with pytest.raises(RuntimeError, match="только в Windows"):
        fixture_presentation.present_fixture({}, True)
