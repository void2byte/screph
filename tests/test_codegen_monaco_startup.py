from ide_interaction.codegen.editor_host.qtwebengine import QtWebEngineDiagnostics
from ide_interaction.codegen.editor_host.startup import (
    preload_monaco_qtwebengine_if_requested,
)


def test_monaco_qtwebengine_preload_imports_unconditionally(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.startup.inspect_qtwebengine",
        lambda *, import_if_needed: QtWebEngineDiagnostics(available=import_if_needed),
    )

    result = preload_monaco_qtwebengine_if_requested()

    assert result.requested is True
    assert result.diagnostics.available is True


def test_monaco_qtwebengine_preload_reports_unavailable_runtime(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.startup.inspect_qtwebengine",
        lambda *, import_if_needed: QtWebEngineDiagnostics(
            available=False,
            error="QtWebEngine unavailable",
        ),
    )

    result = preload_monaco_qtwebengine_if_requested()

    assert result.requested is True
    assert result.diagnostics.available is False
