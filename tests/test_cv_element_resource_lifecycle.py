import json

from PySide6.QtGui import QImage

from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    CvRunOutputs,
    CvRunRecord,
    ResultManifest,
    SourceSelection,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    ManifestIndex,
    purge_cv_resources_for_element,
)
from screen_selector.cv.results.cv_saver import (
    _write_pipeline_step_preview_assets,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
)
from screen_selector.selector.persistence.write_report import WriteReport


def _manifest_index(manifest):
    return ManifestIndex(
        manifest=manifest,
        selections_by_id={item.selection_id: item for item in manifest.selections},
        runs_by_id={item.run_id: item for item in manifest.cv_runs},
    )


def test_purge_element_cv_resources_removes_manifest_aggregate_and_future_files(
    tmp_path,
):
    artifact_root = tmp_path / "project_artifacts"
    store = ArtifactStore(artifact_root)
    owned_ref = "selections/sel_owned/runs/run_owned/outputs/cutout.png"
    kept_ref = "selections/sel_kept/runs/run_kept/outputs/cutout.png"
    store.write_bytes(owned_ref, b"owned")
    store.write_bytes(
        "selections/sel_owned/runs/run_owned/future/resource.bin",
        b"future",
    )
    store.write_bytes(kept_ref, b"kept")

    owned_selection = SourceSelection(
        selection_id="sel-owned",
        source_kind="element_view",
        element_id="element-1",
    )
    kept_selection = SourceSelection(
        selection_id="sel-kept",
        source_kind="element_view",
        element_id="element-2",
    )
    owned_run = CvRunRecord(
        run_id="run-owned",
        selection_id="sel-owned",
        run_kind="linear_pipeline",
        config_snapshot_ref=(
            "selections/sel_owned/runs/run_owned/config_snapshot.json"
        ),
        outputs=CvRunOutputs(
            assets=[
                ArtifactEnvelope(
                    kind="cutout",
                    role="standard_output",
                    artifact_ref=owned_ref,
                )
            ],
            primary_output_kind="cutout",
        ),
    )
    kept_run = CvRunRecord(
        run_id="run-kept",
        selection_id="sel-kept",
        run_kind="linear_pipeline",
        outputs=CvRunOutputs(
            assets=[
                ArtifactEnvelope(
                    kind="cutout",
                    role="standard_output",
                    artifact_ref=kept_ref,
                )
            ],
            primary_output_kind="cutout",
        ),
    )
    manifest = ResultManifest(
        selections=[owned_selection, kept_selection],
        cv_runs=[owned_run, kept_run],
    )
    store.write_manifest(
        "result_manifest",
        manifest.to_dict(),
        expected_current_digest=None,
    )

    updated, report = purge_cv_resources_for_element(
        project_dir=str(tmp_path),
        artifact_root_rel="project_artifacts",
        manifest_index=_manifest_index(manifest),
        element_id="element-1",
    )

    assert report.success is True
    assert report.run_ids == ("run-owned",)
    assert report.selection_ids == ("sel-owned",)
    assert not (artifact_root / "selections" / "sel_owned").exists()
    assert (artifact_root / "selections" / "sel_kept").exists()
    assert updated is not None
    assert set(updated.runs_by_id) == {"run-kept"}
    saved = json.loads(store.manifest_path("result_manifest").read_text("utf-8"))
    assert [item["run_id"] for item in saved["cv_runs"]] == ["run-kept"]


def test_pipeline_step_previews_are_written_as_run_resources(tmp_path):
    store = ArtifactStore(tmp_path / "artifacts")
    layout = build_run_artifact_layout(
        selection_id="sel-1",
        run_id="run-1",
        source_kind="element_view",
        element_id="element-1",
        run_kind="linear_pipeline",
    )
    image = QImage(20, 12, QImage.Format.Format_RGB888)
    image.fill(0x336699)
    panel = type(
        "Panel",
        (),
        {
            "_pipeline_step_previews": [
                {"idx": 3, "type": "canny", "family": "filter", "qimg": image}
            ]
        },
    )()
    report = WriteReport.create()

    assets = _write_pipeline_step_preview_assets(
        panel,
        artifact_store=store,
        layout=layout,
        source_image_ref=layout.source_image_ref,
        write_report=report,
    )

    assert len(assets) == 1
    assert assets[0].kind == "pipeline_step_preview"
    assert assets[0].role == "step_preview"
    assert assets[0].metadata["step_index"] == 3
    assert assets[0].metadata["resource_id"] == "pipeline_step_preview_000"
    assert assets[0].artifact_ref.endswith("/extra/steps/step_000.png")
    assert store.resolve_ref(assets[0].artifact_ref).exists()
