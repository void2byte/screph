import pytest

from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.editor_host import (
    MonacoEditorHost,
    create_editor_host,
    inspect_editor_host_selection,
    monaco_editor_requested,
    monaco_editor_supported_by_widget,
)


class _FakeMonacoEditor:
    def dispatch_command(self, command):
        pass


def test_editor_host_factory_requires_monaco_when_runtime_not_ready(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.factory.MonacoEditorHost.is_ready",
        classmethod(lambda cls: False),
    )

    with pytest.raises(RuntimeError, match="monaco_not_ready"):
        create_editor_host(editor=_FakeMonacoEditor(), document_store=DocumentStore())

    assert monaco_editor_requested() is True
    diagnostics = inspect_editor_host_selection(editor=_FakeMonacoEditor())
    assert diagnostics.selected_host == "unavailable"
    assert diagnostics.reasons == ("monaco_not_ready",)


def test_editor_host_factory_requires_monaco_widget_support(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.factory.MonacoEditorHost.is_ready",
        classmethod(lambda cls: True),
    )

    with pytest.raises(RuntimeError, match="editor_widget_lacks_dispatch_command"):
        create_editor_host(editor=object(), document_store=DocumentStore())

    assert monaco_editor_supported_by_widget(object()) is False
    diagnostics = inspect_editor_host_selection(editor=object())
    assert diagnostics.selected_host == "unavailable"
    assert diagnostics.reasons == ("editor_widget_lacks_dispatch_command",)


def test_editor_host_factory_creates_monaco_for_ready_monaco_widget(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.factory.MonacoEditorHost.is_ready",
        classmethod(lambda cls: True),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.monaco_host.MonacoEditorHost.is_available",
        classmethod(lambda cls: True),
    )

    host = create_editor_host(
        editor=_FakeMonacoEditor(),
        document_store=DocumentStore(),
    )

    assert isinstance(host, MonacoEditorHost)
    assert monaco_editor_supported_by_widget(host.editor) is True


def test_monaco_host_ready_uses_runtime_prerequisites(monkeypatch):
    class _Prerequisites:
        ready_for_runtime = True

    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.monaco_host.inspect_monaco_widget_prerequisites",
        lambda **_kwargs: _Prerequisites(),
    )

    assert MonacoEditorHost.is_ready() is True
