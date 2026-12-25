import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = (
    Path(__file__).resolve().parents[1]
    / "ide_interaction"
    / "codegen"
    / "editor_host"
    / "monaco_frontend"
)


def test_monaco_frontend_package_declares_monaco_and_vite():
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))

    assert package["private"] is True
    assert "build" in package["scripts"]
    assert "clean" in package["scripts"]
    assert "monaco-editor" in package["dependencies"]
    assert "dompurify" in package["overrides"]
    assert "vite" in package["devDependencies"]


def test_monaco_frontend_vite_outputs_to_monaco_assets():
    config = (ROOT / "vite.config.mjs").read_text(encoding="utf-8")

    assert 'outDir: "../monaco_assets"' in config
    assert 'base: "./"' in config


def test_monaco_frontend_main_defines_bridge_contract():
    main = (ROOT / "src" / "main.js").read_text(encoding="utf-8")

    assert "import * as monaco from \"monaco-editor\"" in main
    assert "window.screphMonacoBridge" in main
    assert "window.QWebChannel" in main
    assert "openDocument" in main
    assert "requestSnapshot" in main
    assert "selectionChanged" in main
    assert "documentChanged" in main
    assert "clean: !record.dirty" in main
    assert "dirty: record.dirty" in main
    assert "documents: new Map()" in main
    assert "closeDocument" in main
    assert 'type === "configureEditor"' in main
    assert "EDITOR_CONTRACT_VERSION = 7" in main
    assert "configurationApplied" in main
    assert "configurationRejected" in main
    assert "languageServices: []" in main
    assert 'type === "revealRange"' in main
    assert "rangeRevealed" in main
    assert "documentVersion" in main
    assert 'type === "configureNavigation"' in main
    assert "navigationLabels" in main
    assert "showLinkedObjects" in main
    assert 'label: "Show linked objects"' not in main
    assert "domainNavigationRequested" in main
    assert 'type === "setNavigationLinks"' in main
    assert "registerCodeLensProvider" in main
    assert "inline: true" in main


def test_monaco_frontend_applies_typed_editor_and_model_options():
    main = (ROOT / "src" / "main.js").read_text(encoding="utf-8")

    assert "validateEditorConfiguration" in main
    assert "monaco.editor.setTheme(configuration.theme)" in main
    assert "state.editor.updateOptions(editorOptions())" in main
    assert "state.diffEditor.updateOptions" in main
    assert "record.model.updateOptions(modelOptions())" in main
    assert "tabSize: state.configuration.tabSize" in main
    assert "insertSpaces: state.configuration.insertSpaces" in main
    assert "minimap: { enabled: configuration.minimapEnabled }" in main
    assert "renderWhitespace: configuration.renderWhitespace" in main
    assert "readOnly: configuration.readOnly ||" in main
    assert 'requireBoolean(configuration.readOnly, "readOnly")' in main


def test_monaco_configuration_preserves_explicit_read_only_mode():
    from ide_interaction.codegen.editor_host import MonacoEditorConfiguration

    assert MonacoEditorConfiguration(read_only=True).to_payload()["readOnly"] is True


def test_monaco_frontend_defines_read_only_diff_surface():
    main = (ROOT / "src" / "main.js").read_text(encoding="utf-8")

    assert "monaco.editor.createDiffEditor" in main
    assert 'type === "showDiff"' in main
    assert 'type === "closeDiff"' in main
    assert "readOnly: true" in main
    assert "originalEditable: false" in main


def test_monaco_frontend_applies_diagnostics_as_markers():
    main = (ROOT / "src" / "main.js").read_text(encoding="utf-8")

    assert "applyDiagnostics(command)" in main
    assert "monaco.editor.setModelMarkers" in main
    assert "screph-codegen" in main


def test_monaco_frontend_registers_external_lsp_features_over_qt_bridge():
    main = (ROOT / "src" / "main.js").read_text(encoding="utf-8")

    assert "installExternalLanguageServices" in main
    assert "registerCompletionItemProvider" in main
    assert "registerHoverProvider" in main
    assert "registerDefinitionProvider" in main
    assert "registerDocumentFormattingEditProvider" in main
    assert "registerSignatureHelpProvider" in main
    assert 'type: "languageServiceRequest"' in main
    assert 'type === "languageServiceResponse"' in main
    assert "command.owner" in main


def test_monaco_frontend_dynamically_loads_qt_webchannel_script():
    main = (ROOT / "src" / "main.js").read_text(encoding="utf-8")

    assert "loadQtWebChannelScript" in main
    assert "qrc:///qtwebchannel/qwebchannel.js" in main


def test_monaco_completion_preserves_lsp_edits_and_trigger_kinds():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the completion bridge contract")
    script = Path(__file__).with_name("js") / "monaco_completion.cjs"
    result = subprocess.run([node, str(script)], capture_output=True, text=True,
                            encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
