from __future__ import annotations

from screen_selector.cv.pipeline.compatibility import analyze_pipeline_spec
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec


def _contract(*, inputs: tuple[str, ...], outputs: tuple[str, ...]) -> dict:
    return {
        "version": 1,
        "inputs": [
            {"key": kind, "kind": kind, "optional": False}
            for kind in inputs
        ],
        "outputs": [
            {"key": kind, "kind": kind, "optional": False}
            for kind in outputs
        ],
    }


def test_linear_compiler_resolves_custom_non_image_ports() -> None:
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="mask",
                type="canny",
                params={"threshold1": 10, "threshold2": 20},
            ),
            StepSpec(
                id="custom",
                type="python_code",
                params={
                    "contract": _contract(inputs=("mask",), outputs=("text",)),
                },
            ),
        ]
    )

    plan = compile_pipeline_spec(spec)

    assert plan.compatible is True
    custom = plan.operations[-1]
    assert custom.required_inputs == ("mask",)
    assert custom.outputs == ("text",)
    assert custom.io_signature == "mask -> text"
    assert set(custom.invalidated_after) == {
        "mask",
        "contours",
        "detections",
        "elements",
        "values",
        "preview",
    }
    bindings = {payload.key: payload for payload in plan.result_binding.payloads}
    assert bindings["result:text"].producer_id == "custom"
    assert "result:mask" not in bindings
    assert "result:contours" not in bindings
    assert "preview:preview" not in bindings


def test_custom_output_mismatch_breaks_downstream_linear_step() -> None:
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="mask",
                type="canny",
                params={"threshold1": 10, "threshold2": 20},
            ),
            StepSpec(
                id="custom",
                type="python_code",
                params={
                    "contract": _contract(inputs=("mask",), outputs=("text",)),
                },
            ),
            StepSpec(id="invert", type="invert_mask", params={}),
        ]
    )

    reports = analyze_pipeline_spec(spec)
    plan = compile_pipeline_spec(spec)

    assert reports["custom"].available_after == {"image", "text"}
    assert reports["invert"].compatible is False
    assert reports["invert"].issues == ["Missing inputs: mask"]
    assert plan.compatible is False
    assert plan.issue_code == "incompatible_step"
    assert plan.issue_step_ids == ("invert",)
    assert plan.operations == ()


def test_invalid_custom_instance_contract_is_reported_not_raised() -> None:
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="custom",
                type="python_code",
                params={
                    "contract": _contract(inputs=("image",), outputs=()),
                },
            )
        ]
    )

    reports = analyze_pipeline_spec(spec)
    plan = compile_pipeline_spec(spec)

    assert reports["custom"].compatible is False
    assert reports["custom"].unknown_step is False
    assert reports["custom"].issues
    assert reports["custom"].issues[0].startswith("Invalid step contract:")
    assert plan.compatible is False
    assert plan.issue_code == "incompatible_step"
    assert plan.issue_step_ids == ("custom",)


def test_inputless_python_operation_requires_graph_instead_of_an_implicit_frame():
    params = {"contract": _contract(inputs=(), outputs=("values",))}
    spec = PipelineSpec(steps=[StepSpec(id="custom", type="python_code", params=params)])

    report = analyze_pipeline_spec(spec)["custom"]

    assert not report.compatible
    assert "graph" in report.issues[0]
    assert not compile_pipeline_spec(spec).compatible


def test_rejecting_linear_settings_stops_custom_method_jobs(qtbot) -> None:
    from PySide6.QtWidgets import QWidget
    from screen_selector.cv.pipeline.ui.step_settings_dialog import StepSettingsDialog

    class Editor(QWidget):
        _panel = None

        def __init__(self):
            super().__init__()
            self.step = StepSpec(id="custom", type="python_code", params={})

        def get_spec(self):
            return PipelineSpec(steps=[self.step])

        def _get_step_by_id(self, _ident):
            return self.step

    editor = Editor()
    qtbot.addWidget(editor)
    dialog = StepSettingsDialog(editor, editor.step)
    qtbot.addWidget(dialog)
    widget = dialog._programmable_widget
    stopped = []
    widget.shutdown = lambda: stopped.append(True)
    dialog.show()

    dialog.reject()

    assert stopped == [True]
    assert dialog._programmable_widget is None
    assert not dialog.isVisible()
