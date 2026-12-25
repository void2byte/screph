"""Build durable action_cv input artifacts from a recorded action session."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.manifests import ActionCvArtifactLayout, ActionCvSessionManifest
from ..domain.models import (
    ActionBundle,
    ActionCvDiagnostic,
    ActionLabelingJob,
)
from .action_bundle_reader import ActionBundleReader, ActionBundleReadResult
from .materializer import (
    FrameMaterializationRecord,
    FrameMaterializer,
    LiveFrameProvider,
)


@dataclass(frozen=True)
class ActionCvInputBuildResult:
    session_dir: Path
    layout: ActionCvArtifactLayout
    read_result: ActionBundleReadResult
    bundles: tuple[ActionBundle, ...]
    materializations: tuple[FrameMaterializationRecord, ...]
    diagnostics: tuple[ActionCvDiagnostic, ...]
    manifest: ActionCvSessionManifest
    dry_run: bool

    @property
    def has_errors(self) -> bool:
        return any(diagnostic.severity == "error" for diagnostic in self.diagnostics)

    @property
    def stats(self) -> dict[str, Any]:
        statuses: dict[str, int] = {}
        for record in self.materializations:
            statuses[record.status] = statuses.get(record.status, 0) + 1
        diagnostics_by_severity: dict[str, int] = {}
        for diagnostic in self.diagnostics:
            diagnostics_by_severity[diagnostic.severity] = (
                diagnostics_by_severity.get(diagnostic.severity, 0) + 1
            )
        return {
            "actions_total": len(self.bundles),
            "frame_refs_total": len(self.materializations),
            "durable_frames_total": sum(
                1 for record in self.materializations if record.is_materialized
            ),
            "materialization_statuses": statuses,
            "diagnostics_by_severity": diagnostics_by_severity,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_dir": str(self.session_dir),
            "action_cv_root": str(self.layout.root),
            "dry_run": self.dry_run,
            "has_errors": self.has_errors,
            "stats": self.stats,
            "source_paths": dict(self.read_result.source_paths),
            "materializations": [
                record.to_dict() for record in self.materializations
            ],
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
            "manifest": self.manifest.to_dict(),
        }


@dataclass(frozen=True)
class ActionCvInputBuilder:
    session_dir: Path
    layout: ActionCvArtifactLayout | None = None
    frame_provider: LiveFrameProvider | None = None
    overwrite: bool = False
    image_format: str = "PNG"
    allow_legacy_input: bool = False
    compat_diagnostics: tuple[ActionCvDiagnostic, ...] = ()

    def build(self, *, write_artifacts: bool = False) -> ActionCvInputBuildResult:
        session_dir = Path(self.session_dir)
        layout = self.layout or ActionCvArtifactLayout.for_recording(session_dir)
        dry_run = not write_artifacts
        if write_artifacts:
            layout.ensure()

        read_result = ActionBundleReader(
            session_dir,
            allow_legacy_automation_context=self.allow_legacy_input,
        ).read()
        materializer = FrameMaterializer(
            session_dir=session_dir,
            layout=layout,
            frame_provider=self.frame_provider,
            image_format=self.image_format,
            overwrite=self.overwrite,
            dry_run=dry_run,
        )

        bundles: list[ActionBundle] = []
        records: list[FrameMaterializationRecord] = []
        diagnostics: list[ActionCvDiagnostic] = [
            *tuple(self.compat_diagnostics or ()),
            *tuple(read_result.diagnostics),
        ]
        for bundle in read_result.bundles:
            materialized = materializer.materialize_bundle(bundle)
            bundles.append(materialized.bundle)
            records.extend(materialized.records)
            diagnostics.extend(materialized.bundle.diagnostics)

        manifest = self._manifest(
            session_dir,
            layout,
            read_result,
            bundles,
            records,
            diagnostics,
            dry_run=dry_run,
        )

        if write_artifacts:
            self._write_artifacts(layout, bundles, records, diagnostics, manifest)

        return ActionCvInputBuildResult(
            session_dir=session_dir,
            layout=layout,
            read_result=read_result,
            bundles=tuple(bundles),
            materializations=tuple(records),
            diagnostics=tuple(diagnostics),
            manifest=manifest,
            dry_run=dry_run,
        )

    def _manifest(
        self,
        session_dir: Path,
        layout: ActionCvArtifactLayout,
        read_result: ActionBundleReadResult,
        bundles: list[ActionBundle],
        records: list[FrameMaterializationRecord],
        diagnostics: list[ActionCvDiagnostic],
        *,
        dry_run: bool,
    ) -> ActionCvSessionManifest:
        result_proxy = _StatsProxy(records, diagnostics)
        return ActionCvSessionManifest(
            session_id=session_dir.name or "action_session",
            source_recording_dir=str(session_dir),
            settings={
                "stage": "input_build",
                "dry_run": dry_run,
                "image_format": self.image_format,
                "allow_legacy_input": self.allow_legacy_input,
            },
            artifacts={
                "source_paths": dict(read_result.source_paths),
                "input": "input/",
                "bundles": "bundles/",
                "jobs": "jobs/jobs_000001.jsonl",
                "diagnostics": "diagnostics/input_build.json",
            },
            stats={
                "actions_total": len(bundles),
                "frame_refs_total": len(records),
                "durable_frames_total": result_proxy.durable_frame_count,
                "diagnostics_errors": result_proxy.error_count,
                "diagnostics_warnings": result_proxy.warning_count,
            },
            diagnostics=tuple(diagnostics),
        )

    @staticmethod
    def _write_artifacts(
        layout: ActionCvArtifactLayout,
        bundles: list[ActionBundle],
        records: list[FrameMaterializationRecord],
        diagnostics: list[ActionCvDiagnostic],
        manifest: ActionCvSessionManifest,
    ) -> None:
        layout.ensure()
        bundle_refs: dict[str, str] = {}
        for bundle in bundles:
            bundle_path = layout.bundle_path(bundle.action_id)
            bundle_path.write_text(
                json.dumps(bundle.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            bundle_refs[bundle.action_id] = _relative_path(bundle_path, layout.root)

        jobs = [
            ActionLabelingJob(
                job_id=f"job_{index + 1:06d}",
                action_id=bundle.action_id,
                bundle_ref=bundle_refs.get(bundle.action_id, ""),
                status="pending",
            ).to_dict()
            for index, bundle in enumerate(bundles)
        ]
        _write_jsonl(layout.jobs_dir / "jobs_000001.jsonl", jobs)
        (layout.diagnostics_dir / "input_build.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "materializations": [
                        record.to_dict() for record in records
                    ],
                    "diagnostics": [
                        diagnostic.to_dict() for diagnostic in diagnostics
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        layout.manifest_path.write_text(
            json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


@dataclass(frozen=True)
class _StatsProxy:
    records: list[FrameMaterializationRecord]
    diagnostics: list[ActionCvDiagnostic]

    @property
    def durable_frame_count(self) -> int:
        return sum(1 for record in self.records if record.is_materialized)

    @property
    def error_count(self) -> int:
        return sum(1 for item in self.diagnostics if item.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for item in self.diagnostics if item.severity == "warning")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)
