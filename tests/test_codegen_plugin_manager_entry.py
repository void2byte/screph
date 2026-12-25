"""The "Extensions…" command of Screph Code opens the shared plugin manager."""
from test_codegen_initial_workspace import workspace_windows


def test_code_extensions_command_opens_plugin_manager(workspace_windows, monkeypatch, tmp_path):
    from application_plugins import launcher

    monkeypatch.setattr("application_plugins.catalog.load_contributions", lambda kind: ())
    opened = []
    monkeypatch.setattr(launcher, "open_plugin_manager",
                        lambda parent=None, *, settings_manager=None: opened.append((parent, settings_manager)))
    root = tmp_path / "code"
    root.mkdir()
    widget = workspace_windows.create(output_dir=root, workspace_only=True).codegen_widget
    action = next(item for item in widget.workspace_extensions_menu.actions()
                  if item.objectName() == "codegenPluginManager")
    action.trigger()
    assert opened == [(widget.window(), widget.settings_manager)]
