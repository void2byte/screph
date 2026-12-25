"""Frozen operation documents projected through the existing CV artifact owner."""
from __future__ import annotations

import json

from ide_interaction.codegen.navigation.contracts import ObjectNode, OwnedSource


def operation_sources(config: dict):
    """Only the declared active representation, never arbitrary nested strings."""
    if config.get("json_role") != "cv_config_snapshot":
        raise ValueError("Expected a CV configuration snapshot")
    kind = config.get("run_kind")
    if kind == "single_method":
        rows = [("single", config.get("method_key"), config.get("single_method_params"), "")]
    elif kind == "linear_pipeline":
        rows = [(v.get("id"), v.get("type"), v.get("params"), "")
                for v in config.get("linear_pipeline_spec", {}).get("steps", ()) if isinstance(v, dict)]
    elif kind == "advanced_method_flow":
        rows = [(v.get("id"), v.get("node_type"), v.get("params"), v.get("title", ""))
                for v in config.get("advanced_method_flow_spec", {}).get("nodes", ()) if isinstance(v, dict)]
    else:
        return ()
    result, seen = [], set()
    for node_id, method, params, title in rows:
        if not isinstance(node_id, str) or not node_id or node_id in seen:
            raise ValueError("CV operation identity is missing or duplicated")
        seen.add(node_id)
        if method not in {"python_code", "ai_request"} or not isinstance(params, dict):
            continue
        if method == "python_code":
            from screen_selector.cv.programmable.contracts import validate_published_source
            text = validate_published_source(params)
            contract_digest = str(params.get("source_contract_digest") or "")
        else:
            text = str(params.get("instruction") or "")
            contract_digest = ""
        if text.strip():
            result.append((node_id, OwnedSource(method, str(title or method), text, contract_digest)))
    return tuple(result)


def add_owned_sources(builder, payload, canonical_path):
    from project_core import ArtifactStore
    from screen_selector.selector.persistence.project_location import safe_project_path
    from screen_selector.selector.persistence.project_cv_store import load_result_manifest

    manifest_ref = payload.get("cv_result_manifest_path")
    artifact_ref = payload.get("artifact_root")
    if not manifest_ref or not artifact_ref:
        return
    try:
        root = canonical_path.parent.resolve()
        artifacts_path = safe_project_path(root / artifact_ref)
        if not artifacts_path.is_relative_to(root) or artifacts_path == root:
            raise ValueError("CV artifacts must belong to this project")
        artifacts = ArtifactStore(artifacts_path)
        manifest = load_result_manifest(str(root), manifest_ref)
        if manifest is None:
            return
        for run in manifest.manifest.cv_runs:
            parent = builder.nodes.get(builder.ref("cv_run", run.run_id).key)
            if parent is None or not run.config_snapshot_ref:
                continue
            try:
                digest = artifacts.current_digest(run.config_snapshot_ref)
                config = artifacts.load_json(run.config_snapshot_ref)
                if not digest or artifacts.current_digest(run.config_snapshot_ref) != digest:
                    raise ValueError("CV configuration changed during navigation indexing")
                for node_id, source in operation_sources(config):
                    identity = json.dumps([run.run_id, node_id], ensure_ascii=False, separators=(",", ":"))
                    ref = builder.ref("operation", identity, digest)
                    builder.add(ObjectNode(ref, source.title, parent.key, detail=source.kind,
                                           related_keys=(parent.key,), owned_source=source))
            except (OSError, ValueError, TypeError, KeyError) as error:
                builder.issue(f"CV source {run.run_id}: {error}")
    except (OSError, ValueError, TypeError, KeyError) as error:
        builder.issue(f"CV operation sources: {error}")


def reveal_owned_source(adapter, ref):
    """Show the requested immutable source; no apply, execution or publication."""
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout
    from ide_interaction.codegen.navigation.contracts import NavigationOutcome

    node = next((node for node in adapter.catalog().nodes if node.ref == ref), None)
    if node is None or node.owned_source is None:
        return NavigationOutcome("stale", QCoreApplication.translate('SelectorCodeNavigation', "Сохранённый источник операции изменился или недоступен."))
    source = node.owned_source
    if source.kind == "python_code":
        from screen_selector.cv.programmable.editor_dialog import CodeMethodEditorDialog
        from ide_interaction.codegen.editor_host.configuration import MonacoEditorConfiguration
        dialog = CodeMethodEditorDialog(source.text, adapter.main_window)
        if dialog._host is None:
            dialog.deleteLater()
            return NavigationOutcome("unavailable", QCoreApplication.translate('SelectorCodeNavigation', "Редактор исходника операции недоступен."))
        dialog._host.configure_editor(MonacoEditorConfiguration(read_only=True))
        dialog._message.setText(QCoreApplication.translate('SelectorCodeNavigation', "Сохранённый код этого запуска. Просмотр не изменяет операцию.") + "\n" + ref.revision)
        dialog._buttons.setStandardButtons(QDialogButtonBox.StandardButton.Close)
    else:
        dialog = QDialog(adapter.main_window)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(QCoreApplication.translate('SelectorCodeNavigation', "Инструкция ИИ этого запуска. Просмотр не отправляет запрос модели."), dialog))
        editor = QPlainTextEdit(dialog)
        editor.setPlainText(source.text)
        editor.setReadOnly(True)
        layout.addWidget(editor)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(760, 520)
    dialog.setWindowTitle(QCoreApplication.translate('SelectorCodeNavigation', "Сохранённая операция") + " · " + node.label)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    adapter.main_window._code_navigation_source_dialog = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return NavigationOutcome("revealed")
