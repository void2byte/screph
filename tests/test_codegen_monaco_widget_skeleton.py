from types import SimpleNamespace

import pytest

from ide_interaction.codegen.editor_host import monaco_widget
from ide_interaction.codegen.editor_host import (
    MonacoBuildMissingError,
    MonacoEditorWidget,
    inspect_monaco_widget_prerequisites,
    inspect_qtwebengine,
    monaco_assets_path,
    monaco_bundled_assets_path,
    monaco_index_path,
    monaco_runtime_assets_ready,
)


class _FakePage:
    def __init__(self) -> None:
        self.scripts = []

    def runJavaScript(self, script: str) -> None:
        self.scripts.append(script)


class _FakeView:
    def __init__(self) -> None:
        self.fake_page = _FakePage()

    def page(self) -> _FakePage:
        return self.fake_page


def test_qtwebengine_diagnostics_shape():
    diagnostics = inspect_qtwebengine()

    assert isinstance(diagnostics.available, bool)
    assert diagnostics.module_name == "PySide6.QtWebEngineWidgets"
    assert isinstance(diagnostics.error, str)


def test_monaco_widget_prerequisites_reference_assets():
    prerequisites = inspect_monaco_widget_prerequisites()

    assert prerequisites.assets_path == monaco_assets_path()
    assert prerequisites.index_path == monaco_index_path()
    assert prerequisites.served_index_url == ""
    assert prerequisites.assets_path.exists()
    assert monaco_bundled_assets_path() == prerequisites.assets_path / "assets"
    assert isinstance(prerequisites.ready_for_skeleton, bool)
    assert isinstance(prerequisites.ready_for_runtime, bool)
    assert prerequisites.runtime_assets_ready == monaco_runtime_assets_ready()
    if not prerequisites.runtime_assets_ready:
        pytest.skip("the editor is not built; see monaco_frontend/README.md")
    assert prerequisites.index_path.exists()


def test_missing_build_names_the_folder_and_both_commands(monkeypatch, tmp_path):
    frontend = tmp_path / "monaco_frontend"
    frontend.mkdir()
    monkeypatch.setattr(monaco_widget, "monaco_assets_path", lambda: tmp_path / "monaco_assets")
    monkeypatch.setattr(monaco_widget, "inspect_qtwebengine",
                        lambda **_kwargs: SimpleNamespace(available=True))

    with pytest.raises(MonacoBuildMissingError) as error:
        MonacoEditorWidget()
    assert str(frontend) in str(error.value)
    assert "npm ci\nnpm run build" in str(error.value)

    # An installed program has no sources to build: the advice would be wrong.
    frontend.rmdir()
    with pytest.raises(RuntimeError, match="prerequisites are not available") as error:
        MonacoEditorWidget()
    assert not isinstance(error.value, MonacoBuildMissingError)


def test_monaco_widget_dispatches_bridge_command_as_javascript():
    widget = MonacoEditorWidget.__new__(MonacoEditorWidget)
    widget.view = _FakeView()
    widget._page_loaded = True
    widget._frontend_ready = True
    widget._pending_commands = []

    widget.dispatch_command({"type": "requestSnapshot"})

    script = widget.view.fake_page.scripts[-1]
    assert "window.screphMonacoBridge.dispatchCommand" in script
    assert '"type": "requestSnapshot"' in script


def test_monaco_widget_queues_commands_until_page_load():
    widget = MonacoEditorWidget.__new__(MonacoEditorWidget)
    widget.view = _FakeView()
    widget._page_loaded = False
    widget._frontend_ready = False
    widget._pending_commands = []

    widget.dispatch_command({"type": "requestSnapshot"})

    assert widget._pending_commands == [{"type": "requestSnapshot"}]
    assert widget.view.fake_page.scripts == []

    widget._on_load_finished(True)

    assert widget._pending_commands == [{"type": "requestSnapshot"}]
    assert widget.view.fake_page.scripts == []

    widget._on_bridge_event(type("Event", (), {"kind": "ready"})())

    assert widget._pending_commands == []
    assert "requestSnapshot" in widget.view.fake_page.scripts[-1]
