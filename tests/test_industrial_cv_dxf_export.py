from __future__ import annotations

import sys
import types
from unittest import mock

import numpy as np

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunnerConfig
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry


def _dxf_scene() -> np.ndarray:
    image = np.zeros((96, 96, 3), dtype=np.uint8)
    image[18:78, 24:72] = (255, 255, 255)
    return image


def _dxf_plan(
    plan_id: str,
    *,
    units: str = "mm",
    format_: str = "dxf",
) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id=plan_id,
        spatial=SpatialContract(mm_per_pixel=0.25),
        actions=(
            IndustrialAction(
                action_id=f"{plan_id}-action",
                action_type="terminal_test",
                source_ref="current",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 1},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 1.0},
                    ),
                    IndustrialActionStep(
                        id="export",
                        step_type="export_vector",
                        params={
                            "format": format_,
                            "units": units,
                            "artifact_key": "vector_export",
                        },
                    ),
                ),
            ),
        ),
    )


def test_export_vector_schema_and_registry_allow_dxf() -> None:
    defs = get_step_definitions_from_registry(cv_mode=AppMode.INDUSTRIAL)
    export_def = defs["export_vector"]
    format_param = next(param for param in export_def.params if param.name == "format")

    method = get_method_by_step_type("export_vector", cv_mode=AppMode.INDUSTRIAL)

    assert method is not None
    assert format_param.kind == "choice"
    assert {choice.value for choice in format_param.choices} == {"svg", "dxf"}


def test_export_vector_dxf_reports_missing_dependency_when_ezdxf_is_unavailable(
    monkeypatch,
) -> None:
    import screen_selector.cv.industrial.steps.terminal as terminal_module

    def missing_dependency(name: str):
        if name == "ezdxf":
            raise ModuleNotFoundError("No module named 'ezdxf'")
        return mock.DEFAULT

    monkeypatch.setattr(terminal_module, "import_module", missing_dependency)
    plan = _dxf_plan("vector-dxf-missing")

    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _dxf_scene()}),
    ).run

    assert run.status == "failed"
    assert run.diagnostics[0].code == "missing_dependency"


def test_export_vector_dxf_uses_fake_ezdxf_module(monkeypatch) -> None:
    fake_module = types.ModuleType("ezdxf")

    class FakeDrawing:
        def __init__(self) -> None:
            self.entities: list[tuple[str, tuple[tuple[float, float], ...]]] = []

        def modelspace(self) -> "FakeDrawing":
            return self

        def add_lwpolyline(self, points, format="xy", close=False):  # noqa: A002
            self.entities.append((str(format), tuple(tuple(map(float, point)) for point in points)))

        def saveas(self, path) -> None:
            from pathlib import Path

            Path(path).write_text(self.dumps(), encoding="utf-8")

        def write(self, stream) -> None:
            stream.write(self.dumps())

        def dumps(self) -> str:
            coords = ";".join(
                ",".join(f"{value:.3f}" for value in point)
                for _format, points in self.entities
                for point in points
            )
            return f"0\nSECTION\n2\nENTITIES\n999\nfake-output\n999\n{coords}\n0\nEOF\n"

    fake_doc = FakeDrawing()
    fake_module.new = lambda *args, **kwargs: fake_doc
    fake_module.const = types.SimpleNamespace()
    fake_module.options = types.SimpleNamespace()
    fake_module.units = types.SimpleNamespace()
    fake_module.entities = types.SimpleNamespace()
    fake_module.drawing = types.SimpleNamespace(Drawing=FakeDrawing)
    fake_module.read = lambda *args, **kwargs: fake_doc
    monkeypatch.setitem(sys.modules, "ezdxf", fake_module)
    monkeypatch.setitem(sys.modules, "ezdxf.options", fake_module.options)
    import screen_selector.cv.industrial.steps.terminal as terminal_module

    monkeypatch.setattr(
        terminal_module,
        "import_module",
        lambda name: fake_module if name == "ezdxf" else mock.DEFAULT,
    )

    plan = _dxf_plan("vector-dxf", units="mm", format_="dxf")
    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _dxf_scene()}),
    ).run

    artifact = run.outputs["vector-dxf-action"]["artifacts"]["vector_export"]

    assert run.status == "completed"
    assert artifact["format"] == "dxf"
    assert artifact["media_type"] == "image/vnd.dxf"
    assert artifact["units"] == "mm"
    assert artifact["transform_ref"] == "mm_per_pixel"
    assert artifact["content"]
    assert "SECTION" in artifact["content"]
    assert "fake-output" in artifact["content"]
