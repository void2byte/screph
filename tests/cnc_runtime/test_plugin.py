"""Optional integration consumes the public host and generic Industrial port."""
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget


def test_plugin_contributes_controls_and_opaque_package_requests(qtbot, monkeypatch):
    from cnc_runtime.plugin import plugin
    monkeypatch.setattr("i18n.translation_manager.get_translation_manager", lambda: SimpleNamespace(get_current_language=lambda: "ru_RU"))
    parent = QWidget(); qtbot.addWidget(parent)
    widgets = []; actions = []; requests = []
    port = SimpleNamespace(open=lambda **kwargs: requests.append(kwargs), configuration_blocker=lambda: None)
    target = SimpleNamespace(current=lambda: {"platform_id": "ncstudio"}, location=lambda: ("industrial", "cnc_planar"),
                             project_identity=lambda: "fixture:cnc")
    host = SimpleNamespace(
        parent=parent,
        add_widget=lambda widget, **kwargs: widgets.append((widget, kwargs)),
        add_action=lambda action, **kwargs: actions.append((action, kwargs)),
        service=lambda name: port if name == "industrial.program" else target,
        own_lifecycle=lambda handle: None,
    )
    spec = plugin()
    assert spec.key == ("industrial", "cnc_planar")
    assert spec.policy.allows("contours_detect")
    assert not spec.policy.allows("ocr") and not spec.policy.allow_temporal_structure
    handle = spec.install(host)
    workspace, widget_slot = widgets[0]
    action, action_slot = actions[0]
    assert widget_slot == {"slot": "cv.header"}
    assert action_slot == {"slot": "shell.file"}
    assert workspace.parent() is parent and action.parent() is parent
    qtbot.mouseClick(workspace.buttons["stock"], Qt.MouseButton.LeftButton)
    assert requests[-1]["payload"] == "stock"
    assert requests[-1]["hooks"].identity == "screph.cnc-runtime"
    action.trigger()
    assert requests[-1]["payload"] is None
    handle.refresh()
    assert handle.transition_blocker() is None


def test_package_target_is_captured_before_worker(tmp_path):
    from cnc_runtime.plugin import package_hooks
    from dataclasses import dataclass
    @dataclass
    class Spec:
        argv: tuple = ()
        environment: dict = None
    selection = {"platform_id": "custom", "custom_name": "My CNC"}
    hooks = package_hooks("ru_RU", selection)
    selection["custom_name"] = "Changed"
    configured = hooks.configure(Spec(environment={}), tmp_path)
    assert configured.argv[-4:] == ("--target-platform", "custom", "--target-name", "My CNC")


def test_standalone_export_excludes_host_adapters(tmp_path):
    import ast
    from cnc_runtime.distribution import export_package, HOST_INTEGRATION_FILES
    root = tmp_path / "standalone"
    export_package(root)
    assert not any((root / "cnc_runtime" / name).exists() for name in HOST_INTEGRATION_FILES)
    for path in (root / "cnc_runtime").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith(("screen_selector", "mode_plugins")), path
            elif isinstance(node, ast.Import):
                assert not any(alias.name.startswith(("screen_selector", "mode_plugins")) for alias in node.names), path
