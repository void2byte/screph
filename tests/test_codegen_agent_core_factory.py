import pytest

from pathlib import Path

from ide_interaction.codegen.agent_core import (
    OpenHandsCodegenChatBackend,
    create_chat_backend,
    inspect_agent_runtime_selection,
)
from ide_interaction.codegen.agent_core.openhands_probe import (
    OpenHandsRuntimeProbe,
    VendoredOpenHandsLayout,
    discover_openhands_runtime_layout,
    discover_vendored_openhands_layout,
)

_SETTINGS_MANAGER = object()


def _build_probe(
    *,
    present: bool = True,
    runtime_ready: bool = False,
    missing: tuple[str, ...] = (),
    import_error: str = "",
) -> OpenHandsRuntimeProbe:
    return OpenHandsRuntimeProbe(
        layout=VendoredOpenHandsLayout(
            repo_root=Path("C:/tmp/openhands"),
            source_roots=(Path("C:/tmp/openhands/openhands-sdk"), Path("C:/tmp/openhands/openhands-tools")),
            present=present,
        ),
        missing_required_imports=tuple(missing),
        missing_optional_imports=(),
        import_error=import_error,
        runtime_ready=runtime_ready,
        reasons=("openhands_runtime_ready",) if runtime_ready else ("missing_dependencies",),
    )


def test_agent_runtime_factory_reports_missing_vendored_source(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.factory.probe_openhands_runtime",
        lambda try_import=True: _build_probe(present=False),
    )

    diagnostics = inspect_agent_runtime_selection(preferred_backend="openhands")

    assert diagnostics.selected_backend == "unavailable"
    assert diagnostics.requested_backend == "openhands"
    assert diagnostics.reasons == ("openhands_runtime_missing",)
    with pytest.raises(RuntimeError, match="required but unavailable"):
        create_chat_backend(
            project_json=None,
            output_dir=None,
            settings_manager=_SETTINGS_MANAGER,
            preferred_backend="openhands",
        )


def test_agent_runtime_factory_reports_missing_dependencies(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.factory.probe_openhands_runtime",
        lambda try_import=True: _build_probe(missing=("pythonjsonlogger", "deprecation")),
    )

    diagnostics = inspect_agent_runtime_selection(preferred_backend="openhands")

    assert diagnostics.selected_backend == "unavailable"
    assert diagnostics.requested_backend == "openhands"
    assert diagnostics.reasons == ("missing_dependencies",)
    assert diagnostics.missing_modules == ("pythonjsonlogger", "deprecation")
    with pytest.raises(RuntimeError, match="pythonjsonlogger, deprecation"):
        create_chat_backend(
            project_json=None,
            output_dir=None,
            settings_manager=_SETTINGS_MANAGER,
            preferred_backend="openhands",
        )


def test_agent_runtime_factory_selects_openhands_when_probe_is_ready(monkeypatch):
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.factory.probe_openhands_runtime",
        lambda try_import=True: _build_probe(runtime_ready=True),
    )

    diagnostics = inspect_agent_runtime_selection(preferred_backend="openhands")
    backend = create_chat_backend(
        project_json=None,
        output_dir=None,
        settings_manager=_SETTINGS_MANAGER,
        preferred_backend="openhands",
    )

    assert diagnostics.selected_backend == "openhands"
    assert diagnostics.requested_backend == "openhands"
    assert diagnostics.reasons == ("openhands_ready",)
    assert isinstance(backend, OpenHandsCodegenChatBackend)


def test_discover_vendored_openhands_layout_uses_codegen_vendor_dir(tmp_path):
    vendor_root = tmp_path / "vendor" / "OpenHands-sdk"
    (vendor_root / "openhands-sdk").mkdir(parents=True)
    (vendor_root / "openhands-tools").mkdir(parents=True)
    (vendor_root / "openhands-workspace").mkdir(parents=True)

    layout = discover_vendored_openhands_layout(repo_root=tmp_path)

    assert layout.repo_root == vendor_root
    assert layout.repo_root.relative_to(tmp_path) == Path("vendor/OpenHands-sdk")
    assert layout.present is True
    assert layout.source_roots == (
        vendor_root / "openhands-sdk",
        vendor_root / "openhands-tools",
        vendor_root / "openhands-workspace",
    )


def test_discover_openhands_runtime_layout_prefers_installed_packages(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_probe._installed_openhands_runtime_available",
        lambda: True,
    )

    layout = discover_openhands_runtime_layout(repo_root=tmp_path)

    assert layout.present is True
    assert layout.source == "installed"
    assert layout.source_roots == ()
