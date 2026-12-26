from ui_common import notifications

from copy import deepcopy
from types import SimpleNamespace
import inspect

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

import screen_selector.cv.pipeline.method_graph_ui.compiler as compiler_module
import screen_selector.cv.pipeline.method_graph_ui.graph_runtime as graph_runtime_module
from screen_selector.cv.methods.core.registry import (
    MethodRegistry,
    active_method_registry,
    configure_method_registry,
)
from screen_selector.cv.pipeline.method_graph_ui.adapters import graph_spec_to_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.conversion import (
    ConversionCategory,
    ConversionTarget,
)
from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts import (
    MethodFlowStateMethods,
    connection_tools,
    graph_edit_tools,
    inspector_tools,
    navigation_tools,
    recommendations,
    state_tools,
    view_tools,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphSpec,
    graph_spec_semantic_digest,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.mutation_service import (
    GraphMutationRejected,
)
from screen_selector.cv.pipeline.spec_identity import CVSpecRevision
from screen_selector.cv.pipeline.method_graph_ui.recovery import (
    apply_graph_repair,
)


_APP = QApplication.instance() or QApplication([])


def _install_host_analysis_counters(monkeypatch):
    calls = {
        "validation": 0,
        "compile": 0,
        "runtime": 0,
        "nested_compile": 0,
        "compiled_specs": [],
    }
    original_validation = view_tools.analyze_graph_spec
    original_compile = view_tools._compile_graph_spec_with_validation
    original_runtime = view_tools._analyze_method_flow_runtime_with_plan
    original_nested_compile = graph_runtime_module.compile_graph_spec

    def _counting_validation(spec):
        calls["validation"] += 1
        return original_validation(spec)

    def _counting_compile(spec, validation):
        calls["compile"] += 1
        calls["compiled_specs"].append(spec)
        return original_compile(spec, validation)

    def _counting_runtime(spec, plan, *, frame=None):
        calls["runtime"] += 1
        return original_runtime(spec, plan, frame=frame)

    def _counting_nested_compile(spec):
        calls["nested_compile"] += 1
        return original_nested_compile(spec)

    monkeypatch.setattr(view_tools, "analyze_graph_spec", _counting_validation)
    monkeypatch.setattr(compiler_module, "analyze_graph_spec", _counting_validation)
    monkeypatch.setattr(connection_tools, "analyze_graph_spec", _counting_validation)
    monkeypatch.setattr(inspector_tools, "analyze_graph_spec", _counting_validation)
    monkeypatch.setattr(navigation_tools, "analyze_graph_spec", _counting_validation)
    monkeypatch.setattr(recommendations, "analyze_graph_spec", _counting_validation)
    monkeypatch.setattr(
        view_tools,
        "_compile_graph_spec_with_validation",
        _counting_compile,
    )
    monkeypatch.setattr(
        view_tools,
        "_analyze_method_flow_runtime_with_plan",
        _counting_runtime,
    )
    monkeypatch.setattr(
        graph_runtime_module,
        "compile_graph_spec",
        _counting_nested_compile,
    )
    return calls


def test_host_state_methods_use_static_mro_without_dynamic_binding():
    assert MethodFlowStateMethods in AdvancedCVMethodFlowHost.__mro__
    assert (
        AdvancedCVMethodFlowHost._record_recent_node_type
        is MethodFlowStateMethods._record_recent_node_type
    )
    assert not hasattr(state_tools, "bind_state_methods")
    assert not hasattr(state_tools, "STATE_METHOD_NAMES")
    assert "setattr(" not in inspect.getsource(state_tools)

    host = AdvancedCVMethodFlowHost()
    try:
        assert isinstance(host, MethodFlowStateMethods)
        assert host._apply_node_layout_defaults_to_graph() is False
    finally:
        host.close()


def test_graph_editor_single_key_shortcuts_preserve_text_entry_and_tab_focus():
    if QApplication.platformName() != "offscreen":
        pytest.skip("replaces the system clipboard")
    host = AdvancedCVMethodFlowHost()
    try:
        shortcuts = {
            shortcut.key().toString(QKeySequence.SequenceFormat.PortableText): shortcut
            for shortcut in host._shortcuts
        }

        canvas_keys = [
            "A",
            "Ctrl+Space",
            "Ctrl+D",
            "F2",
            "Ctrl+0",
            QKeySequence(QKeySequence.StandardKey.Copy).toString(
                QKeySequence.SequenceFormat.PortableText
            ),
            QKeySequence(QKeySequence.StandardKey.Paste).toString(
                QKeySequence.SequenceFormat.PortableText
            ),
            QKeySequence(QKeySequence.StandardKey.Delete).toString(
                QKeySequence.SequenceFormat.PortableText
            ),
            QKeySequence(QKeySequence.StandardKey.Undo).toString(
                QKeySequence.SequenceFormat.PortableText
            ),
            QKeySequence(QKeySequence.StandardKey.Redo).toString(
                QKeySequence.SequenceFormat.PortableText
            ),
        ]

        assert "Tab" not in shortcuts
        assert all(shortcuts[key].parent() is host.graph_view.view for key in canvas_keys)
        assert all(
            shortcuts[key].context() == Qt.ShortcutContext.WidgetShortcut
            for key in canvas_keys
        )
        assert host.graph_view.minimap.focusPolicy() == Qt.FocusPolicy.NoFocus

        host.show()
        host.activateWindow()
        host.analysis_dock.show()
        _APP.processEvents()
        host.graph_search_input.setFocus(Qt.FocusReason.OtherFocusReason)
        _APP.processEvents()
        assert QApplication.focusWidget() is host.graph_search_input
        QTest.keyClicks(host.graph_search_input, "a b")
        assert host.graph_search_input.text() == "a b"

        host.graph_search_input.selectAll()
        QTest.keyClick(
            host.graph_search_input,
            Qt.Key.Key_C,
            Qt.KeyboardModifier.ControlModifier,
        )
        assert QApplication.clipboard().text() == "a b"

        QApplication.clipboard().setText("replacement")
        QTest.keyClick(
            host.graph_search_input,
            Qt.Key.Key_V,
            Qt.KeyboardModifier.ControlModifier,
        )
        assert host.graph_search_input.text() == "replacement"
        QTest.keyClick(
            host.graph_search_input,
            Qt.Key.Key_Z,
            Qt.KeyboardModifier.ControlModifier,
        )
        assert host.graph_search_input.text() == "a b"

        host.graph_search_input.selectAll()
        QTest.keyClick(host.graph_search_input, Qt.Key.Key_Delete)
        assert host.graph_search_input.text() == ""

        host.graph_search_input.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.keyClick(host.graph_search_input, Qt.Key.Key_Tab)
        assert QApplication.focusWidget() is not host.graph_search_input
        QTest.keyClick(
            QApplication.focusWidget(),
            Qt.Key.Key_Tab,
            Qt.KeyboardModifier.ShiftModifier,
        )
        assert QApplication.focusWidget() is host.graph_search_input

        canvas_activations = []
        shortcuts["A"].activated.connect(lambda: canvas_activations.append(True))
        host.graph_view.view.setFocus(Qt.FocusReason.OtherFocusReason)
        _APP.processEvents()
        QTest.keyClick(host.graph_view.view, Qt.Key.Key_A)
        assert canvas_activations == [True]

        space_activations = []
        shortcuts["Ctrl+Space"].activated.disconnect()
        shortcuts["Ctrl+Space"].activated.connect(lambda: space_activations.append(True))
        QTest.keyClick(host.graph_view.view, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
        assert space_activations == [True]
        QTest.keyClick(host.graph_view.view, Qt.Key.Key_Space)
        assert space_activations == [True]

        copy_key = QKeySequence(QKeySequence.StandardKey.Copy).toString(
            QKeySequence.SequenceFormat.PortableText
        )
        copy_activations = []
        shortcuts[copy_key].activated.connect(lambda: copy_activations.append(True))
        host.graph_view.select_node(host.get_graph_spec().nodes[0].id)
        QTest.keyClick(
            host.graph_view.view,
            Qt.Key.Key_C,
            Qt.KeyboardModifier.ControlModifier,
        )
        assert copy_activations == [True]
    finally:
        host.close()


def test_graph_editor_exposes_translated_accessibility_metadata_and_buddies():
    host = AdvancedCVMethodFlowHost()
    try:
        named_controls = (
            host,
            host.execution_family_box,
            host.state_label,
            host._actions_scroll,
            host.graph_view.view,
            host.graph_view.minimap,
            host._secondary_scroll,
            host.inspectors_tabs,
            host.runtime_step_scrubber,
            host.runtime_debug,
            host.runtime_diff,
            host.runtime_pinned_details,
            host.runtime_point_prompt_details,
            host.validation_focus_details,
            host.graph_search_input,
            host.graph_search_details,
            host.summary,
        )
        buddy_pairs = (
            (host.execution_family_title, host.execution_family_box),
            (host.selection_title, host.inspectors_tabs),
            (host.runtime_scrubber_title, host.runtime_step_scrubber),
            (host.runtime_title, host.runtime_debug),
            (host.runtime_diff_title, host.runtime_diff),
            (host.runtime_pinned_title, host.runtime_pinned_details),
            (host.runtime_point_prompt_title, host.runtime_point_prompt_details),
            (host.validation_focus_label, host.validation_focus_details),
            (host.graph_search_title, host.graph_search_input),
            (host.summary_title, host.summary),
        )

        assert all(control.accessibleName().strip() for control in named_controls)
        assert all(control.accessibleDescription().strip() for control in named_controls)
        assert all(label.buddy() is control for label, control in buddy_pairs)
        assert host.accessibleName() == host.tr("Processing graph editor")
        assert host.graph_view.view.accessibleName() == host.tr(
            "Processing graph canvas"
        )
        assert host.graph_search_input.accessibleName() == host.tr(
            "Search processing graph"
        )

        host.set_status_message("accessible status marker")

        assert "accessible status marker" in host.state_label.text()
        assert host.state_label.accessibleName() == host.state_label.text()

        host.retranslate_ui()

        assert all(control.accessibleName().strip() for control in named_controls)
        assert all(label.buddy() is control for label, control in buddy_pairs)
    finally:
        host.close()


def test_graph_editor_advanced_actions_are_transient_keyboard_disclosure():
    host = AdvancedCVMethodFlowHost()
    try:
        primary_actions = (host.quick_add_btn, host.connect_nodes_btn, host.zoom_fit_btn, host.undo_btn, host.redo_btn)
        advanced_actions = host._advanced_action_buttons
        assert advanced_actions == (
            host.snippets_btn, host.add_node_btn, host.add_group_btn, host.delete_node_btn, host.disconnect_edge_btn,
            host.workspace_settings_btn, host.auto_layout_btn, host.apply_to_linear_btn,
            host.resync_btn, host.repair_btn, host.exportability_btn,
        )
        assert all(button.isHidden() for button in advanced_actions) and all(not button.isHidden() for button in primary_actions)
        assert host._advanced_actions_btn.isCheckable() and not host._advanced_actions_btn.isChecked()
        assert host._advanced_actions_btn.accessibleDescription().strip()

        host.resize(1024, 768)
        host.show()
        host.controls_dock.show()
        _APP.processEvents()
        assert host._actions_scroll.isHidden()
        assert all(button.isVisibleTo(host) for button in primary_actions)

        host._advanced_actions_btn.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.keyClick(host._advanced_actions_btn, Qt.Key.Key_Space)
        _APP.processEvents()
        assert host._advanced_actions_btn.isChecked()
        assert all(button.isVisibleTo(host) for button in advanced_actions)
        assert host._actions_scroll.horizontalScrollBar().maximum() > 0
        action_focus_order = (primary_actions[:2] + (host.inspect_output_btn,) + primary_actions[2:]
                              + (host._advanced_actions_btn,) + advanced_actions)
        assert all(current.nextInFocusChain() is following for current, following in zip(action_focus_order, action_focus_order[1:]))

        resync_requests = []
        linear_requests = []
        host.resyncRequested.connect(lambda: resync_requests.append(True))
        host.applyLinearRequested.connect(lambda: linear_requests.append(True))
        host.resync_btn.click()
        host.apply_to_linear_btn.click()
        assert resync_requests == [True]
        assert linear_requests == [True]

        host.resync_btn.setFocus(Qt.FocusReason.OtherFocusReason)
        host._advanced_actions_btn.setChecked(False)
        _APP.processEvents()
        assert QApplication.focusWidget() is host._advanced_actions_btn
        assert all(button.isHidden() for button in advanced_actions)
        assert host._actions_scroll.isHidden()

        host.retranslate_ui()
        assert host._advanced_actions_btn.text() == host.tr("Дополнительные действия")
        assert host._advanced_actions_btn.accessibleName() == host._advanced_actions_btn.text()
    finally:
        host.close()


def test_graph_editor_large_font_layout_keeps_canvas_and_scrolls_dense_regions():
    original_font = QFont(_APP.font())
    large_font = QFont(original_font)
    large_font.setPointSizeF(max(14.0, original_font.pointSizeF() * 1.5))
    host = None
    try:
        _APP.setFont(large_font)
        host = AdvancedCVMethodFlowHost()
        host.resize(1024, 768)
        host.show()
        for _ in range(4):
            _APP.processEvents()

        assert host.width() == 1024
        assert host.height() >= 720
        assert host.minimumSizeHint().width() < 1024
        assert host.minimumSizeHint().height() < 768

        assert host._dock_host.centralWidget() is host.graph_view
        assert all(dock.isHidden() for dock in host._dock_panels)
        assert [action.text() for action in host.panel_toggle_actions()] == [
            host.tr("Управление"),
            host.tr("Инспекторы"),
            host.tr("Результаты"),
            host.tr("Трасса выполнения"),
            host.tr("Проверка и поиск"),
        ]
        assert host.graph_view.view.viewport().height() >= 100

        host.controls_dock.show()
        _APP.processEvents()
        actions_horizontal = host._actions_scroll.horizontalScrollBar()
        assert actions_horizontal.maximum() == 0
        assert host._actions_scroll.verticalScrollBar().maximum() == 0
        host._advanced_actions_btn.setChecked(True)
        for _ in range(4):
            _APP.processEvents()
        assert actions_horizontal.maximum() > 0
        assert host._actions_scroll.widget().rect().contains(
            host.exportability_btn.geometry()
        )
        host._actions_scroll.ensureWidgetVisible(host.exportability_btn)
        _APP.processEvents()
        assert actions_horizontal.value() > 0

        host.runtime_dock.show()
        host.analysis_dock.show()
        _APP.processEvents()
        runtime_horizontal = host._runtime_scroll.horizontalScrollBar()
        secondary_vertical = host._secondary_scroll.verticalScrollBar()
        assert runtime_horizontal.maximum() > 0
        assert secondary_vertical.maximum() > 0
        host._runtime_scroll.ensureWidgetVisible(host.runtime_step_full_btn)
        _APP.processEvents()
        assert runtime_horizontal.value() > 0
        host._secondary_scroll.ensureWidgetVisible(host.summary)
        _APP.processEvents()
        assert secondary_vertical.value() > 0
    finally:
        if host is not None:
            host.close()
        _APP.setFont(original_font)
        _APP.processEvents()


def test_empty_temporal_draft_is_editable_but_has_no_executable_stream():
    graph = GraphSpec(execution_family="temporal")
    plan = compile_graph_spec(graph)

    assert not plan.compatible
    assert any("exactly one Frame Stream Input" in issue for issue in plan.issues)
    assert graph.nodes == []
    graph.nodes.append(build_graph_node("source_frame_stream", node_id="source"))
    assert compile_graph_spec(graph).compatible


def test_temporal_graph_has_explicit_family_and_refuses_linear_export():
    graph = GraphSpec(
        nodes=[build_graph_node("source_frame_stream", node_id="source")],
        execution_family="temporal",
    )

    payload = serialize_graph_spec(graph)
    plan = compile_graph_spec(graph)
    conversion = graph_spec_to_pipeline_spec(graph)

    assert graph.execution_family == "temporal"
    assert payload["execution_family"] == "temporal"
    assert "execution_family" not in payload["metadata"]
    assert plan.compatible is True
    assert plan.linear_pipeline_exportable is False
    assert conversion.compatible is False
    assert conversion.spec is None
    assert conversion.category is ConversionCategory.UNSUPPORTED
    assert "cannot be exported" in conversion.issues[0]
    diagnostic = next(
        item
        for item in conversion.diagnostics
        if item.code == "graph_to_linear_execution_family_unsupported"
    )
    assert diagnostic.target is ConversionTarget.FIELD
    assert diagnostic.field_path == "execution_family"
    assert diagnostic.recommended_action


def test_legacy_graph_defaults_to_frame_family():
    assert GraphSpec().execution_family == "frame"


def test_temporal_graph_editor_banner_blocks_linear_apply():
    host = AdvancedCVMethodFlowHost()
    host.set_graph_spec(GraphSpec(execution_family="temporal"))

    assert "temporal/video" in host.execution_family_label.text()
    assert "линейный экспорт недоступен" in host.execution_family_label.text()
    assert host.apply_to_linear_btn.isEnabled() is False
    assert host.snippets_btn.isEnabled() is False
    assert "нельзя преобразовать" in host.apply_to_linear_btn.toolTip()
    assert [node.node_type for node in host.get_graph_spec().nodes] == ["source_frame_stream"]
    host.show_linear_export_status()
    report_text = host.summary.toPlainText()
    assert "категория: unsupported" in report_text
    assert "graph_to_linear_execution_family_unsupported" in report_text
    assert "действие:" in report_text


def test_temporal_graph_rejects_frame_snippet_insertion():
    host = AdvancedCVMethodFlowHost()
    host.set_graph_spec(GraphSpec(execution_family="temporal"))
    before = serialize_graph_spec(host.get_graph_spec())

    host._insert_snippet("preprocess_canny_contours")

    assert serialize_graph_spec(host.get_graph_spec()) == before


def test_graph_editor_switches_required_nodes_with_execution_family():
    host = AdvancedCVMethodFlowHost()
    assert {node.node_type for node in host.get_graph_spec().nodes} == {
        "source_image", "result_output",
    }

    host.execution_family_box.setCurrentIndex(
        host.execution_family_box.findData("temporal")
    )

    assert host.get_graph_spec().execution_family == "temporal"
    assert {node.node_type for node in host.get_graph_spec().nodes} == {
        "source_image",
        "result_output",
        "source_frame_stream",
    }
    plan = compile_graph_spec(host.get_graph_spec())
    assert "graph-source-image" not in plan.ordered_node_ids
    assert "graph-result-output" not in plan.ordered_node_ids

    host.execution_family_box.setCurrentIndex(
        host.execution_family_box.findData("frame")
    )

    assert host.get_graph_spec().execution_family == "frame"
    assert {node.node_type for node in host.get_graph_spec().nodes} == {
        "source_image",
        "result_output",
        "source_frame_stream",
    }
    plan = compile_graph_spec(host.get_graph_spec())
    assert "graph-source-frame-stream" not in plan.ordered_node_ids


def test_graph_editor_refresh_does_not_repair_authored_required_nodes():
    host = AdvancedCVMethodFlowHost()

    def _disable_result(spec):
        result_node = next(
            node
            for node in spec.nodes
            if node.node_type == "result_output"
        )
        result_node.enabled = False

    host.mutate_graph_spec(
        _disable_result,
        mutation_operation="test.disable_result",
    )
    authored_payload = serialize_graph_spec(host.get_graph_spec())

    host.refresh_view()

    assert serialize_graph_spec(host.get_graph_spec()) == authored_payload
    assert next(
        node
        for node in host.get_graph_spec().nodes
        if node.node_type == "result_output"
    ).enabled is False


def test_graph_editor_layout_refresh_reuses_single_semantic_analysis_snapshot(monkeypatch):
    host = AdvancedCVMethodFlowHost()
    calls = _install_host_analysis_counters(monkeypatch)

    def _move_node(spec):
        node = spec.nodes[0]
        node.position = (node.position[0] + 25.0, node.position[1] + 10.0)

    host.mutate_graph_spec(
        _move_node,
        mutation_operation="test.move_node",
    )

    assert calls == {
        "validation": 0,
        "compile": 0,
        "runtime": 0,
        "nested_compile": 0,
        "compiled_specs": [],
    }

    host.mutate_graph_spec(
        lambda spec: setattr(spec.nodes[0], "enabled", False),
        mutation_operation="test.disable_node",
    )

    assert (calls["validation"], calls["compile"], calls["runtime"]) == (1, 1, 1)
    assert calls["nested_compile"] == 0
    assert serialize_graph_spec(calls["compiled_specs"][0]) == serialize_graph_spec(
        host.get_graph_spec()
    )
    assert host._analysis_snapshot.plan.authoring_semantic_revision == 1

    selected_node = host.get_graph_spec().nodes[0]
    host.graph_view.select_node(selected_node.id)
    host._refresh_selected_node_details()
    host._pin_current_selection()
    host._refresh_pinned_inspector()

    assert host._pinned_selection == {"kind": "node", "id": selected_node.id}
    assert (calls["validation"], calls["compile"], calls["runtime"]) == (1, 1, 1)
    assert calls["nested_compile"] == 0

    host.mutate_graph_spec(
        lambda spec: setattr(spec.nodes[0], "enabled", True),
        mutation_operation="test.enable_node",
    )

    assert (calls["validation"], calls["compile"], calls["runtime"]) == (2, 2, 2)
    assert calls["nested_compile"] == 0


def test_graph_editor_semantic_cache_invalidates_on_registry_replacement(
    monkeypatch,
):
    host = AdvancedCVMethodFlowHost()
    calls = _install_host_analysis_counters(monkeypatch)
    original_registry = active_method_registry()
    try:
        host._connection_impact_cache = {("stale",): object()}
        configure_method_registry(MethodRegistry())
        host._retranslate_dynamic_texts()
        host.refresh_view()
    finally:
        configure_method_registry(original_registry)

    assert (calls["validation"], calls["compile"], calls["runtime"]) == (1, 1, 1)
    assert calls["nested_compile"] == 0
    assert host._connection_impact_cache == {}
    assert serialize_graph_spec(calls["compiled_specs"][0]) == serialize_graph_spec(
        host.get_graph_spec()
    )


def test_layout_lock_refreshes_and_revalidates_orphan_repair():
    host = AdvancedCVMethodFlowHost()
    graph = deepcopy(host.get_graph_spec())
    orphan = build_graph_node(
        "canny",
        node_id="orphan-canny",
    )
    graph.nodes.append(orphan)
    host.set_graph_spec(graph)

    suggestion = next(
        item
        for item in host._repair_suggestions
        if item.kind == "remove_orphan_nodes"
    )
    host.mutate_graph_spec(
        lambda spec: next(
            node
            for node in spec.nodes
            if node.id == "orphan-canny"
        ).metadata.__setitem__("locked", True),
        mutation_operation="test.lock_orphan",
    )

    assert all(
        item.kind != "remove_orphan_nodes"
        for item in host._repair_suggestions
    )
    stale_apply = apply_graph_repair(
        host.get_graph_spec(),
        suggestion,
    )
    assert stale_apply.ok is False
    assert any(
        node.id == "orphan-canny"
        for node in host.get_graph_spec().nodes
    )


def test_guarded_graph_transition_records_assistant_transaction():
    host = AdvancedCVMethodFlowHost()
    current = host.get_graph_spec()
    proposed = deepcopy(current)
    proposed.nodes[0].metadata["semantic_test_marker"] = "changed"

    host.apply_graph_spec_transition(
        proposed,
        expected_spec_id=current.spec_id,
        expected_revision=current.revision,
        expected_semantic_digest=graph_spec_semantic_digest(current),
        mutation_operation="cv.patch_graph_spec",
    )

    transaction = host._history.entries()[-1].transaction
    assert transaction.origin == "agent"
    assert transaction.operation == "cv.patch_graph_spec"
    assert transaction.change_kind == "semantic"
    assert transaction.base_revision.semantic == 0
    assert transaction.result_revision.semantic == 1
    assert host.get_graph_spec().revision.semantic == 1


def test_guarded_graph_transition_records_identity_replacement_and_revert():
    host = AdvancedCVMethodFlowHost()
    original = deepcopy(host.get_graph_spec())
    replacement = GraphSpec()

    host.apply_graph_spec_transition(
        replacement,
        expected_spec_id=original.spec_id,
        expected_revision=original.revision,
        expected_semantic_digest=graph_spec_semantic_digest(original),
        mutation_operation="cv.create_graph_draft",
    )

    applied = deepcopy(host.get_graph_spec())
    create_transaction = host._history.entries()[-1].transaction
    assert applied.spec_id == replacement.spec_id
    assert applied.revision.semantic == 0
    assert create_transaction.identity_changed is True
    assert create_transaction.operation == "cv.create_graph_draft"
    assert create_transaction.result_revision.semantic == 0

    host.apply_graph_spec_transition(
        original,
        expected_spec_id=applied.spec_id,
        expected_revision=applied.revision,
        expected_semantic_digest=graph_spec_semantic_digest(applied),
        mutation_operation="revert:cv.create_graph_draft",
    )

    revert_transaction = host._history.entries()[-1].transaction
    assert host.get_graph_spec().spec_id == original.spec_id
    assert host.get_graph_spec().revision == original.revision
    assert revert_transaction.identity_changed is True
    assert revert_transaction.operation == "revert:cv.create_graph_draft"


def test_graph_editor_getter_returns_detached_committed_snapshot():
    host = AdvancedCVMethodFlowHost()
    detached = host.get_graph_spec()
    detached.nodes.clear()
    detached.metadata["origin"] = "external-mutation"

    current = host.get_graph_spec()

    assert len(current.nodes) == 2
    assert "origin" not in current.metadata


def test_noop_candidate_does_not_rebind_view_or_emit_change(monkeypatch):
    host = AdvancedCVMethodFlowHost()
    current = host.get_graph_spec()
    candidate = deepcopy(current)
    candidate.revision = CVSpecRevision(semantic=99, layout=77)
    view_rebinds = []
    changed_revisions = []
    original_set_graph_spec = host.graph_view.set_graph_spec

    def _record_rebind(spec):
        view_rebinds.append(spec)
        return original_set_graph_spec(spec)

    monkeypatch.setattr(host.graph_view, "set_graph_spec", _record_rebind)
    host.changed.connect(
        lambda: changed_revisions.append(host.get_graph_spec().revision)
    )

    host.set_graph_spec(candidate, record_history=True)

    assert view_rebinds == []
    assert changed_revisions == []
    assert host.get_graph_spec().revision == current.revision


def test_commit_rejects_non_authoritative_base():
    host = AdvancedCVMethodFlowHost()
    stale_base = host.get_graph_spec()
    stale_base.nodes[0].enabled = False
    candidate = host.get_graph_spec()
    candidate.nodes[0].title = "Candidate"

    with pytest.raises(GraphMutationRejected) as exc_info:
        host._commit_graph_candidate(
            candidate,
            base_spec=stale_base,
            message="stale base",
        )

    assert exc_info.value.code == "non_authoritative_base"
    assert host.get_graph_spec().nodes[0].title != "Candidate"


def test_auto_layout_publishes_only_committed_layout_revision():
    host = AdvancedCVMethodFlowHost()
    host.mutate_graph_spec(
        lambda spec: setattr(spec.nodes[0], "position", (500.0, 400.0)),
        mutation_operation="test.prepare_auto_layout",
    )
    before_layout_revision = host.get_graph_spec().revision.layout
    published = []
    host.layoutChanged.connect(
        lambda: published.append(host.get_graph_spec().revision.layout)
    )

    host._on_auto_layout_clicked()

    assert published == [before_layout_revision + 1]
    assert host.get_graph_spec().revision.layout == before_layout_revision + 1


def test_assistant_patch_is_not_implicitly_normalized_by_live_ui_policy():
    host = AdvancedCVMethodFlowHost()
    current = host.get_graph_spec()
    proposed = deepcopy(current)
    result_node = next(
        node for node in proposed.nodes if node.node_type == "result_output"
    )
    result_node.enabled = False

    host.apply_graph_spec_transition(
        proposed,
        expected_spec_id=current.spec_id,
        expected_revision=current.revision,
        expected_semantic_digest=graph_spec_semantic_digest(current),
        mutation_operation="cv.patch_graph_spec",
        mutation_identity_policy="preserve",
    )

    applied_result = next(
        node
        for node in host.get_graph_spec().nodes
        if node.node_type == "result_output"
    )
    assert applied_result.enabled is False


def test_authority_generation_rejects_stale_guard_after_identity_aba():
    host = AdvancedCVMethodFlowHost()
    original = host.get_graph_spec()
    original_generation = host.get_graph_authority_generation()
    replacement = GraphSpec()

    host.apply_graph_spec_transition(
        replacement,
        expected_spec_id=original.spec_id,
        expected_revision=original.revision,
        expected_semantic_digest=graph_spec_semantic_digest(original),
        mutation_operation="cv.create_graph_draft",
        mutation_identity_policy="replace",
        expected_authority_generation=original_generation,
    )
    applied = host.get_graph_spec()
    host.apply_graph_spec_transition(
        original,
        expected_spec_id=applied.spec_id,
        expected_revision=applied.revision,
        expected_semantic_digest=graph_spec_semantic_digest(applied),
        mutation_operation="revert:cv.create_graph_draft",
        mutation_identity_policy="replace",
        expected_authority_generation=host.get_graph_authority_generation(),
    )

    stale_proposal = deepcopy(original)
    stale_proposal.nodes[0].enabled = False
    with pytest.raises(GraphMutationRejected) as exc_info:
        host.apply_graph_spec_transition(
            stale_proposal,
            expected_spec_id=original.spec_id,
            expected_revision=original.revision,
            expected_semantic_digest=graph_spec_semantic_digest(original),
            mutation_operation="cv.patch_graph_spec",
            mutation_identity_policy="preserve",
            expected_authority_generation=original_generation,
        )

    assert exc_info.value.code == "stale_authority_generation"


def test_noop_hydration_resets_graph_history_without_new_authority():
    host = AdvancedCVMethodFlowHost()
    host.mutate_graph_spec(
        lambda spec: setattr(spec.nodes[0], "title", "Edited"),
        mutation_operation="test.edit_before_hydration",
    )
    exact_snapshot = host.get_graph_spec()
    generation = host.get_graph_authority_generation()
    assert host._history.can_undo() is True

    host.hydrate_graph_spec(exact_snapshot)

    assert host.get_graph_authority_generation() == generation
    assert host._history.can_undo() is False
    assert host._history.can_redo() is False


def test_node_settings_dialog_rejects_interleaved_graph_commit(monkeypatch):
    host = AdvancedCVMethodFlowHost()
    node = host.get_graph_spec().nodes[0]
    warnings = []

    class _InterleavedSettingsDialog:
        DialogCode = QDialog.DialogCode

        def __init__(self, captured_node, _parent, value_fields=()):
            self._captured_node = captured_node
            self.previewRequested = SimpleNamespace(connect=lambda _callback: None)

        def exec(self):
            host.mutate_graph_spec(
                lambda spec: setattr(
                    spec.nodes[0],
                    "title",
                    "Concurrent title",
                ),
                mutation_operation="test.interleaved_modal_commit",
            )
            return self.DialogCode.Accepted

        def get_result(self):
            return (
                "Stale dialog title",
                bool(self._captured_node.enabled),
                dict(self._captured_node.params or {}),
            )

    monkeypatch.setattr(
        graph_edit_tools,
        "AdvancedMethodNodeSettingsDialog",
        _InterleavedSettingsDialog,
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda *_args, **_kwargs: warnings.append(True),
    )

    host._open_node_settings_dialog(node.id)

    assert host.get_graph_spec().nodes[0].title == "Concurrent title"
    assert host.get_graph_authority_generation() == 1
    assert warnings == [True]


def test_node_settings_apply_commits_without_closing_and_ok_does_not_duplicate(
    monkeypatch,
):
    host = AdvancedCVMethodFlowHost()
    node = host.get_graph_spec().nodes[0]

    class _ApplySignal:
        def __init__(self):
            self._callback = None

        def connect(self, callback):
            self._callback = callback

        def emit(self):
            assert self._callback is not None
            self._callback()

    class _ApplyingSettingsDialog:
        DialogCode = QDialog.DialogCode

        def __init__(self, captured_node, _parent, value_fields=()):
            self._captured_node = captured_node
            self.applyRequested = _ApplySignal()
            self.previewRequested = _ApplySignal()

        def exec(self):
            self.applyRequested.emit()
            assert host.get_graph_spec().nodes[0].title == "Applied title"
            return self.DialogCode.Accepted

        def get_result(self):
            return (
                "Applied title",
                bool(self._captured_node.enabled),
                dict(self._captured_node.params or {}),
            )

    monkeypatch.setattr(
        graph_edit_tools,
        "AdvancedMethodNodeSettingsDialog",
        _ApplyingSettingsDialog,
    )

    host._open_node_settings_dialog(node.id)

    assert host.get_graph_spec().nodes[0].title == "Applied title"
    assert host.get_graph_authority_generation() == 1
    assert host._history.can_undo() is True


def test_connection_confirmation_rejects_interleaved_graph_commit(
    monkeypatch,
):
    host = AdvancedCVMethodFlowHost()
    graph = host.get_graph_spec()
    source = next(
        node for node in graph.nodes if node.node_type == "source_image"
    )
    target = next(
        node for node in graph.nodes if node.node_type == "result_output"
    )
    warnings = []

    def _confirm(*_args, **_kwargs):
        host.mutate_graph_spec(
            lambda spec: setattr(
                spec.nodes[0],
                "title",
                "Concurrent title",
            ),
            mutation_operation="test.interleaved_connection_commit",
        )
        return True

    monkeypatch.setattr(host, "_confirm_connection_impact", _confirm)
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda *_args, **_kwargs: warnings.append(True),
    )

    host._on_graph_view_connection_requested(
        source.id,
        source.outputs[0].key,
        target.id,
        target.inputs[0].key,
    )

    committed = host.get_graph_spec()
    assert committed.edges == []
    assert committed.nodes[0].title == "Concurrent title"
    assert host.get_graph_authority_generation() == 1
    assert warnings == [True]
