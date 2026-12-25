from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen.navigation.contracts import ObjectCatalog, ObjectNode, ObjectRef
from project_core import ArtifactStore
from screen_selector.cv.pipeline.result_binding import (
    CompiledResultBinding,
    CompiledResultPayloadBinding,
    build_compiled_result_outcome,
)
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    CvRunOutputs,
    CvRunRecord,
    ResultManifest,
    SourceSelection,
)
from screen_selector.selector.application.code_navigation import (
    SelectorNavigationAdapter,
)
from screen_selector.selector.application.code_navigation_catalog import (
    load_project_catalog,
)
from screen_selector.selector.domain.canvas_presentation import CanvasPresentationSpec
from screen_selector.selector.persistence.artifact_refs import build_run_artifact_layout


PROJECT_ID = "00000000-0000-0000-0000-000000000321"


def _binding(*ports: str) -> CompiledResultBinding:
    return CompiledResultBinding(
        result_sink_id="result",
        terminal_operation_id="threshold",
        payloads=tuple(
            CompiledResultPayloadBinding(
                channel="result",
                sink_port=port,
                kind="mask",
                producer_id="threshold",
                producer_port="mask",
            )
            for port in ports
        ),
    )


def _write_project(tmp_path: Path, bindings: tuple[tuple[str, CompiledResultBinding], ...]):
    artifact_root = tmp_path / "project_artifacts"
    store = ArtifactStore(artifact_root)
    runs = []
    selections = []
    refs = {}
    for index, (run_id, binding) in enumerate(bindings, start=1):
        selection_id = f"selection-{index}"
        layout = build_run_artifact_layout(
            selection_id=selection_id,
            run_id=run_id,
            run_kind="linear_pipeline",
            method_key="Pipeline",
        )
        mask_record = store.write_bytes(
            layout.mask_ref,
            f"mask:{run_id}".encode("utf-8"),
            media_type="image/png",
            producer="test",
        )
        mask_asset = ArtifactEnvelope.from_record(
            mask_record,
            kind="mask",
            role="standard_output",
        )
        outcome = build_compiled_result_outcome(
            binding,
            values_by_sink_port={item.key: [1] for item in binding.payloads},
            overall_status="ok",
        )
        store.write_json(
            layout.metrics_ref,
            {
                "compiled_result_binding": binding.to_dict(),
                "compiled_result_outcome": outcome,
            },
            producer="test",
        )
        selections.append(SourceSelection(selection_id, "canvas"))
        runs.append(
            CvRunRecord(
                run_id,
                selection_id,
                "linear_pipeline",
                method_key="Pipeline",
                metrics_ref=layout.metrics_ref,
                outputs=CvRunOutputs(
                    assets=[mask_asset],
                    primary_output_kind="mask",
                ),
                status="completed",
            )
        )
        refs[run_id] = layout.mask_ref
    manifest_path = store.write_manifest(
        "result_manifest",
        ResultManifest(
            schema_version=3,
            selections=selections,
            cv_runs=runs,
        ).to_dict(),
        expected_current_digest=None,
    )
    project_path = tmp_path / "project.json"
    project_path.write_text(
        json.dumps(
            {
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {"project_id": PROJECT_ID, "name": "Outputs"},
                "artifact_root": artifact_root.name,
                "cv_result_manifest_path": manifest_path.relative_to(tmp_path).as_posix(),
                "gui_elements": [],
                "image_features": [],
                "edges": [],
            }
        ),
        encoding="utf-8",
    )
    return project_path, refs


def test_saved_standard_masks_use_compiled_output_key_and_exact_artifact_ref(
    tmp_path: Path,
):
    project_path, refs = _write_project(
        tmp_path,
        (("run-a", _binding("mask")), ("run-b", _binding("mask"))),
    )

    catalog = load_project_catalog(project_path)
    aliases = {alias: node for node in catalog.nodes for alias in node.aliases}

    first = aliases["output:run-a:result:mask"]
    second = aliases["output:run-b:result:mask"]
    assert json.loads(first.ref.object_id) == ["run-a", "result:mask"]
    assert json.loads(second.ref.object_id) == ["run-b", "result:mask"]
    assert first.detail == refs["run-a"]
    assert second.detail == refs["run-b"]
    assert first.parent_key == aliases["run:run-a"].key
    assert second.parent_key == aliases["run:run-b"].key


def test_ambiguous_compiled_mask_binding_is_not_catalogued(tmp_path: Path):
    project_path, _refs = _write_project(
        tmp_path,
        (("run-ambiguous", _binding("mask", "secondary_mask")),),
    )

    catalog = load_project_catalog(project_path)
    aliases = {alias for node in catalog.nodes for alias in node.aliases}

    assert not any(alias.startswith("output:run-ambiguous:") for alias in aliases)
    assert any("multiple compiled result keys claim 'mask'" in issue for issue in catalog.issues)


class _PresentationController:
    def __init__(self, specs):
        self._specs = tuple(specs)

    def specs(self):
        return self._specs


def _presentation(presentation_id: str, run_id: str, artifact_ref: str):
    return CanvasPresentationSpec(
        presentation_id,
        "mask_overlay",
        presentation_id,
        run_ref=f"run:{run_id}",
        artifact_ref=f"runtime:{presentation_id}",
        provenance={"durable_artifact_ref": artifact_ref},
    )


def test_output_presentation_match_is_run_scoped_and_rejects_ambiguity():
    run_a = _presentation("presentation-a", "run-a", "runs/a/mask.png")
    run_b = _presentation("presentation-b", "run-b", "runs/b/mask.png")
    adapter = SelectorNavigationAdapter.__new__(SelectorNavigationAdapter)
    adapter.main_window = SimpleNamespace(
        canvas_presentation_controller=_PresentationController((run_a, run_b))
    )

    assert (
        adapter._presentation_for_output(
            "run-a", "result:mask", artifact_ref="runs/a/mask.png"
        )
        is run_a
    )
    assert (
        adapter._presentation_for_output(
            "run-a", "result:mask", artifact_ref="runs/b/mask.png"
        )
        is None
    )

    duplicate = _presentation("presentation-a-copy", "run-a", "runs/a/mask.png")
    adapter.main_window.canvas_presentation_controller = _PresentationController(
        (run_a, duplicate, run_b)
    )
    assert (
        adapter._presentation_for_output(
            "run-a", "result:mask", artifact_ref="runs/a/mask.png"
        )
        is None
    )


def test_step_ref_alone_does_not_claim_an_output():
    spec = CanvasPresentationSpec(
        "presentation-step",
        "mask_overlay",
        "step only",
        run_ref="run:run-a",
        step_ref="result:mask",
    )
    adapter = SelectorNavigationAdapter.__new__(SelectorNavigationAdapter)
    adapter.main_window = SimpleNamespace(
        canvas_presentation_controller=_PresentationController((spec,))
    )

    assert adapter._presentation_for_output("run-a", "result:mask") is None


def test_reveal_rejects_output_absent_from_owner_catalog():
    known_ref = ObjectRef(
        PROJECT_ID,
        "cv_output",
        json.dumps(["run-a", "result:mask"], separators=(",", ":")),
    )
    node = ObjectNode(known_ref, "mask", detail="runs/a/mask.png")
    adapter = SelectorNavigationAdapter.__new__(SelectorNavigationAdapter)
    adapter.main_window = SimpleNamespace(canvas_presentation_controller=None)
    adapter.catalog = lambda: ObjectCatalog(PROJECT_ID, (node,))
    unknown_ref = ObjectRef(
        PROJECT_ID,
        "cv_output",
        json.dumps(["run-b", "result:mask"], separators=(",", ":")),
    )

    outcome = adapter._reveal_cv_output(unknown_ref)

    assert outcome.status == "not_found"


def test_element_reveal_reports_canvas_selection_noop():
    element = SimpleNamespace(id="target", uuid_val="target-uuid")
    canvas = SimpleNamespace(
        selection_subject=SimpleNamespace(id="previous"),
        update_view_for_selection=lambda _element_id: None,
    )
    panel_calls = []
    adapter = SelectorNavigationAdapter.__new__(SelectorNavigationAdapter)
    adapter.main_window = SimpleNamespace(
        canvas_controller=canvas,
        info_panel_controller=SimpleNamespace(
            update_for_new_selection=panel_calls.append
        ),
    )
    adapter._element_by_uuid = lambda _uuid: element
    adapter._ensure_object_source = lambda _element: None

    outcome = adapter._reveal_element(
        ObjectRef(PROJECT_ID, "element", "target-uuid")
    )

    assert outcome.status == "unavailable"
    assert panel_calls == []
