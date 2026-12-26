from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtWidgets import QWidget
from runtime.qt_jobs import JobStatus

from screen_selector.cv.programmable.ui import ProgrammableOperationSettingsWidget
from screen_selector.cv.programmable.voice_input import VoiceTranscriptController
from screen_selector.cv.programmable.ui_jobs import (
    CodeGenerationJob,
    GENERATION_SUPERVISOR_TIMEOUT_SECONDS,
)
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor


class _Panel(QWidget):
    mw = None


def test_code_method_draft_updates_contract_without_starting_generation(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    widget.instruction_edit.setPlainText("Make a grayscale image")
    widget.title_edit.setText("Gray")

    params = widget.get_params()

    assert params["instruction"] == "Make a grayscale image"
    assert params["title"] == "Gray"
    assert params["contract"]["outputs"] == [
        {"key": "image", "kind": "image", "optional": False}
    ]
    assert not widget._generation.is_running


def test_save_uses_edited_title_for_name_and_saved_params(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    saved = []
    widget.save_requested.connect(lambda name, params: saved.append((name, params)))
    widget.title_edit.setText("Edited reusable method")

    widget._request_save()

    assert saved == [("Edited reusable method", widget.get_params())]


def test_numeric_limit_change_emits_params_changed(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    changed = []
    widget.params_changed.connect(changed.append)

    widget.timeout_seconds.setValue(12.5)
    widget.memory_limit.setValue(512)

    assert changed[-1]["timeout_seconds"] == 12.5
    assert changed[-1]["memory_limit_mb"] == 512


def test_generation_supervisor_timeout_is_independent_of_execution_limit(monkeypatch):
    job = CodeGenerationJob()
    observed = {}
    monkeypatch.setattr(job, "start", lambda *_args, **kwargs: observed.update(kwargs) or "job")

    job.start_generation(
        instruction="generate", contract={"version": 1, "inputs": [], "outputs": []},
        source="", route=None, params={"timeout_seconds": 0.1},
    )

    assert observed["timeout_seconds"] == GENERATION_SUPERVISOR_TIMEOUT_SECONDS


def test_parent_deletion_cancels_widget_owned_voice_and_generation(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    cancelled = []
    widget._voice = SimpleNamespace(shutdown=lambda: cancelled.append("voice"))
    widget._generation = SimpleNamespace(shutdown=lambda: cancelled.append("generation"))

    widget.deleteLater()
    qtbot.waitUntil(lambda: len(cancelled) == 2)

    assert cancelled == ["voice", "generation"]


def test_manual_source_is_published_only_after_validation(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)

    assert widget._publish_source("def process(inputs):\n    return {'image': inputs['image']}\n")
    params = widget.get_params()

    assert params["source_digest"]
    assert params["source_contract_digest"]
    assert params["revision"] == 1


def test_published_python_controls_only_the_declared_port_matrix(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    widget.trusted_code.setChecked(True)
    source = """OUTPUTS = {"light": "mask", "dark": "mask"}
def process(inputs):
    channel = inputs["image"][:, :, 0]
    return {"light": channel, "dark": 255 - channel}"""
    assert widget._publish_source(source)
    params = widget.get_params()
    assert not params["trusted_code"]
    assert widget.input_ports.isEnabled()
    assert not widget.output_ports.isEnabled()
    assert [port["key"] for port in widget.output_ports.ports()] == ["light", "dark"]
    assert widget.output_ports.ports() == params["contract"]["outputs"]
    assert not widget._publish_source("OUTPUTS = {}\ndef process(inputs): return inputs")
    assert widget.get_params() == params
    assert widget._publish_source("INPUTS = {}\ndef process(inputs): return {}")
    assert not widget.input_ports.isEnabled()
    assert not widget.input_ports.ports()
    assert widget.output_ports.isEnabled()
    assert widget.get_params()["contract"]["outputs"] == params["contract"]["outputs"]


def test_code_can_be_authored_before_wiring_a_new_graph_card(qtbot):
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog

    dialog = AdvancedMethodNodeSettingsDialog(build_graph_node("python_code"), None)
    qtbot.addWidget(dialog)
    widget = dialog._programmable_widget
    assert widget.generate_button.isEnabled()
    assert widget._publish_source('INPUTS = {}\nOUTPUTS = {"score": "values"}\ndef process(inputs): return {"score": 0}')
    assert dialog.get_result()[2]["contract"]["inputs"] == []


def test_python_matrix_preserves_multi_input_across_saves(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    widget.input_ports.rows["image"][3].setChecked(True)
    assert widget.get_params()["contract"]["inputs"][0]["multi_input"]
    assert widget._publish_source('INPUTS = {"tiles": "image*"}\ndef process(inputs): return inputs')
    assert widget.input_ports.ports() == [
        {"key": "tiles", "kind": "image", "optional": True, "multi_input": True},
    ]


def test_ai_request_matrix_can_add_separately_named_images_and_texts(qtbot):
    from PySide6.QtWidgets import QToolButton
    from screen_selector.cv.programmable.contracts import resolve_contract

    widget = ProgrammableOperationSettingsWidget("ai_request", {})
    qtbot.addWidget(widget)
    widget.findChild(QToolButton, "cvProgrammableInputAdd_image").click()
    widget.findChild(QToolButton, "cvProgrammableOutputAdd_text").click()
    params = widget.get_params()
    contract = resolve_contract(params, "ai_request")
    assert [port.key for port in contract.inputs] == ["image", "image_2"]
    assert [port.key for port in contract.outputs] == ["text", "text_2"]
    assert not contract.supports_single_image
    widget.set_params(params)
    assert widget.input_ports.ports() == params["contract"]["inputs"]
    assert widget.output_ports.ports() == params["contract"]["outputs"]


def test_local_model_selection_and_shutdown_are_widget_owned(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget(
        "ai_request", {"profile_id": "local-profile", "model_id": "local-model"},
        panel=panel,
    )
    qtbot.addWidget(widget)

    assert widget.model_selector._local_selection == ("local-profile", "local-model")
    widget.set_params({"profile_id": "preset-profile", "model_id": "preset-model"})
    assert widget.model_selector._local_selection == ("preset-profile", "preset-model")
    widget.shutdown()
    assert widget._closed


def test_code_method_round_trips_nonimage_ports_and_multiple_outputs(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    inputs = widget.input_ports.rows
    outputs = widget.output_ports.rows
    inputs["image"][0].setChecked(False)
    inputs["mask"][0].setChecked(True)
    inputs["mask"][1].setText("source_mask")
    inputs["mask"][2].setChecked(True)
    outputs["image"][0].setChecked(False)
    outputs["mask"][0].setChecked(True)
    outputs["mask"][1].setText("result_mask")
    outputs["text"][0].setChecked(True)
    outputs["text"][1].setText("note")

    contract = widget.get_params()["contract"]
    assert contract["inputs"] == [{"key": "source_mask", "kind": "mask", "optional": True}]
    assert contract["outputs"] == [
        {"key": "result_mask", "kind": "mask", "optional": False},
        {"key": "note", "kind": "text", "optional": False},
    ]


def test_malformed_port_draft_is_retained_and_reported(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    widget.input_ports.rows["image"][1].setText("not a valid key!")

    assert widget._contract_error(widget.get_params())


def test_imported_invalid_contract_is_not_rewritten_until_ports_change(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    invalid = {"version": 2, "inputs": [{"key": "image", "kind": "image"}], "outputs": []}
    widget = ProgrammableOperationSettingsWidget("python_code", {"contract": invalid}, panel=panel)
    qtbot.addWidget(widget)
    widget.instruction_edit.setPlainText("keep contract")

    assert widget.get_params()["contract"] == invalid
    assert widget._contract_error(widget.get_params())


def test_unrelated_edit_preserves_imported_port_order(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    contract = {
        "version": 1,
        "inputs": [
            {"key": "caption", "kind": "text", "optional": False},
            {"key": "input_image", "kind": "image", "optional": True},
        ],
        "outputs": [
            {"key": "note", "kind": "text", "optional": False},
            {"key": "result", "kind": "image", "optional": False},
        ],
    }
    widget = ProgrammableOperationSettingsWidget("python_code", {"contract": contract}, panel=panel)
    qtbot.addWidget(widget)
    widget.title_edit.setText("Renamed")

    assert widget.get_params()["contract"] == contract


def test_voice_finish_inserts_only_matching_terminal_transcript(qtbot):
    class _Subscription:
        def cancel(self):
            return None

    class _Handle:
        session_id = "active"

        def subscribe(self, callback):
            self.callback = callback
            return _Subscription()

        def finish_input(self):
            return True

    handle = _Handle()
    runtime = SimpleNamespace(start_session=lambda **_kwargs: handle)
    controller = VoiceTranscriptController(runtime)
    received = []
    controller.transcript_ready.connect(received.append)

    assert controller.start()
    assert controller.finish()
    controller._on_event(SimpleNamespace(metadata=SimpleNamespace(session_id="stale"), final_text="ignore"))
    controller._on_event(SimpleNamespace(metadata=SimpleNamespace(session_id="active"), final_text="accepted"))

    assert received == ["accepted"]
    assert not controller.active


def test_changed_draft_drops_completed_generation_before_editor_opens(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    widget._generation_draft = widget._draft_digest(widget.get_params())
    opened = []
    widget._open_editor = lambda **kwargs: opened.append(kwargs)
    widget.instruction_edit.setPlainText("changed after request")

    widget._on_generation_finished(
        SimpleNamespace(
            status=JobStatus.SUCCEEDED,
            value={"source": "def process(inputs):\n    return {'image': inputs['image']}\n"},
        )
    )

    assert opened == []
    assert "изменились" in widget.status.text()


def test_code_method_layout_has_no_horizontal_clipping_at_650px(qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    widget = ProgrammableOperationSettingsWidget("python_code", {}, panel=panel)
    qtbot.addWidget(widget)
    widget.resize(650, widget.sizeHint().height())
    widget.show()
    qtbot.waitExposed(widget)

    assert all(
        child.geometry().right() < widget.width()
        for child in widget.findChildren(QWidget)
        if child.isVisible()
    )


def test_single_method_host_saves_shared_widget_request(qtbot, monkeypatch):
    panel = _Panel()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    qtbot.addWidget(editor)
    editor._mode = "PythonCode"
    editor._cv_mode = "general"
    received = []
    editor._programmable_widget = SimpleNamespace(
        _set_status=lambda _text: None,
        tr=lambda text: text,
        record_saved_preset=lambda title: received.append(title),
    )
    import screen_selector.cv.programmable.presets as presets
    monkeypatch.setattr(
        presets,
        "save_method_for_panel",
        lambda actual_panel, title, kind, params: received.append(
            (actual_panel, title, kind, params)
        ),
    )

    editor._save_programmable_method("Reusable", {"contract": {}})

    assert received == [(panel, "Reusable", "python_code", {"contract": {}}), "Reusable"]


def test_single_method_catalog_name_resolves_to_code_method_widget(qtbot, monkeypatch):
    panel = _Panel()
    qtbot.addWidget(panel)
    editor = MethodParamsEditor(panel, include_auto_tune=False)
    qtbot.addWidget(editor)
    panel.execution_context = SimpleNamespace(method_catalog_mode="general")

    editor.set_mode("PythonCode")

    assert isinstance(editor._programmable_widget, ProgrammableOperationSettingsWidget)
    assert editor._programmable_widget._operation_type == "python_code"

    import screen_selector.cv.methods.core.params_editor as params_editor_module
    monkeypatch.setattr(params_editor_module, "load_method_params", lambda *_args, **_kwargs: {})
    editor.set_mode("custom-method:python_code:aaaaaaaaaaaaaaaaaaaaaaaa")
    assert isinstance(editor._programmable_widget, ProgrammableOperationSettingsWidget)
    assert editor._programmable_widget._operation_type == "python_code"
