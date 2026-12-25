from __future__ import annotations

import json
import posixpath
from pathlib import Path
from typing import Any, Mapping


def stored_industrial_run_refs_from_payload(
    run_payload: Mapping[str, Any],
    run_ref: str,
) -> dict[str, Any]:
    return {
        "run_id": str(run_payload.get("run_id") or "").strip(),
        "plan_id": str(run_payload.get("plan_id") or "").strip(),
        "run_ref": run_ref,
        "plan_ref": normalize_stored_run_ref(
            str(run_payload.get("plan_ref") or ""),
            run_ref=run_ref,
        ),
        "trace_ref": _root_relative_industrial_run_artifact_ref(
            run_payload,
            run_ref=run_ref,
            key="trace",
        ),
        "report_ref": _root_relative_industrial_run_artifact_ref(
            run_payload,
            run_ref=run_ref,
            key="report",
        ),
        "diagnostics_ref": _root_relative_industrial_run_artifact_ref(
            run_payload,
            run_ref=run_ref,
            key="diagnostics",
        ),
        "markup_refs_ref": _root_relative_industrial_run_artifact_ref(
            run_payload,
            run_ref=run_ref,
            key="markup_refs",
        ),
    }


def _root_relative_industrial_run_artifact_ref(
    run_payload: Mapping[str, Any],
    *,
    run_ref: str,
    key: str,
) -> str:
    ref = str(dict(run_payload.get("artifact_refs", {}) or {}).get(key) or "").strip()
    return normalize_stored_run_ref(ref, run_ref=run_ref)


def normalize_stored_run_ref(ref: str, *, run_ref: str) -> str:
    normalized = str(ref or "").replace("\\", "/").strip()
    if not normalized:
        return ""
    if normalized.startswith("/") or Path(normalized).is_absolute():
        raise ValueError(
            f"Stored Industrial artifact ref must be relative: {normalized}"
        )
    run_dir = Path(str(run_ref).replace("\\", "/")).parent.as_posix()
    root_ref = posixpath.normpath(posixpath.join(run_dir, normalized))
    if root_ref == ".":
        return ""
    if root_ref == ".." or root_ref.startswith("../"):
        raise ValueError(
            f"Stored Industrial artifact ref escapes store root: {normalized}"
        )
    return root_ref


def read_industrial_markup_refs_for_stored_run(
    store_root: Path,
    stored_run: Mapping[str, Any],
    *,
    expected_run_id: str = "",
    expected_plan_id: str = "",
) -> dict[str, Any]:
    from screen_selector.cv.industrial.domain.markup import IndustrialMarkupRefPackage

    markup_refs_ref = str(stored_run.get("markup_refs_ref") or "").strip()
    if not markup_refs_ref:
        raise ValueError("Stored Industrial markup_refs artifact ref is missing.")
    markup_payload = read_industrial_json_object(store_root / markup_refs_ref)
    if str(markup_payload.get("type_catalog_id") or "industrial") != "industrial":
        raise ValueError("Stored Industrial markup_refs type_catalog_id is invalid.")
    package = IndustrialMarkupRefPackage.from_dict(markup_payload)
    expected = str(expected_run_id or stored_run.get("run_id") or "").strip()
    if expected:
        package_run_id = str(package.run_id or "").strip()
        ref_run_ids = sorted(
            {
                str(item.run_id or "").strip()
                for item in package.refs
                if str(item.run_id or "").strip()
            }
        )
        mismatched_ref_run_ids = [item for item in ref_run_ids if item != expected]
        if package_run_id != expected or mismatched_ref_run_ids:
            found: list[str] = [
                f"package={package_run_id or '<missing>'}",
                f"refs={ref_run_ids!r}" if ref_run_ids else "refs=[]",
            ]
            raise ValueError(
                "Industrial markup_refs run_id mismatch while loading latest run: "
                f"expected {expected!r}, got {'; '.join(found)}."
            )
    expected_plan = str(expected_plan_id or stored_run.get("plan_id") or "").strip()
    if expected_plan:
        package_plan_id = str(package.plan_id or "").strip()
        if package_plan_id != expected_plan:
            raise ValueError(
                "Industrial markup_refs plan_id mismatch while loading latest run: "
                f"expected {expected_plan!r}, got {package_plan_id or '<missing>'!r}."
            )
    return markup_payload


def read_industrial_plan_for_stored_run(
    store_root: Path,
    stored_run: Mapping[str, Any],
    *,
    expected_plan_id: str,
) -> dict[str, Any]:
    from screen_selector.cv.industrial.domain.plans import (
        INDUSTRIAL_CV_PLAN_SCHEMA,
        IndustrialCvPlan,
    )

    plan_ref = str(stored_run.get("plan_ref") or "").strip()
    if not plan_ref:
        raise ValueError("Stored Industrial plan artifact ref is missing.")
    plan_payload = read_industrial_json_object(store_root / plan_ref)
    schema_version = str(plan_payload.get("schema_version") or "").strip()
    if schema_version != INDUSTRIAL_CV_PLAN_SCHEMA:
        raise ValueError(
            "Stored Industrial plan artifact has unsupported schema_version: "
            f"expected {INDUSTRIAL_CV_PLAN_SCHEMA!r}, got "
            f"{schema_version or '<missing>'!r}."
        )
    plan = IndustrialCvPlan.from_dict(plan_payload)
    plan_id = str(plan.plan_id or "").strip()
    expected = str(expected_plan_id or "").strip()
    if not plan_id:
        raise ValueError("Stored Industrial plan artifact is missing plan_id.")
    if expected and plan_id != expected:
        raise ValueError(
            "Industrial plan artifact mismatch while loading latest run: "
            f"expected plan_id {expected!r}, got {plan_id!r}."
        )
    if plan.cv_mode.value != "industrial":
        raise ValueError("Stored Industrial plan artifact cv_mode must be industrial.")
    return plan.to_dict()


def read_industrial_export_manifest_for_run(
    store: object,
    run_id: str,
) -> dict[str, Any]:
    export_path = store.layout.exports_dir / "export_manifest.json"
    if not export_path.exists():
        return {}
    export = store.read_export_manifest()
    if str(export.run_id or "") != run_id:
        raise ValueError(
            "Industrial export manifest run_id mismatch while loading latest run: "
            f"expected {run_id!r}, got {export.run_id!r}."
        )
    return export.to_dict()


def read_industrial_collection_manifest_for_run(
    store: object,
    run_id: str,
) -> dict[str, Any]:
    collection_path = store.layout.collection_dir / "collection_manifest.json"
    if not collection_path.exists():
        return {}
    collection = store.read_collection_manifest()
    payload = collection.to_dict()
    samples = [
        dict(item)
        for item in list(payload.get("samples") or [])
        if isinstance(item, Mapping)
    ]
    if not samples and isinstance(payload.get("sample"), Mapping):
        samples.append(dict(payload["sample"]))
    if samples and not any(str(item.get("run_id") or "") == run_id for item in samples):
        sample_run_ids = [
            str(item.get("run_id") or "")
            for item in samples
            if str(item.get("run_id") or "").strip()
        ]
        raise ValueError(
            "Industrial collection manifest run_id mismatch while loading latest run: "
            f"expected {run_id!r}, got {sample_run_ids!r}."
        )
    return payload


def read_industrial_json_object(path: object) -> dict[str, Any]:
    if path is None:
        raise ValueError("Industrial JSON artifact path is required.")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Industrial JSON artifact must be an object: {path}")
    return payload


def validate_industrial_run_artifact_payload(
    run_payload: Mapping[str, Any],
) -> None:
    from screen_selector.cv.industrial.domain.runs import INDUSTRIAL_CV_RUN_SCHEMA

    schema_version = str(run_payload.get("schema_version") or "").strip()
    if schema_version != INDUSTRIAL_CV_RUN_SCHEMA:
        raise ValueError(
            "Stored Industrial run artifact has unsupported schema_version: "
            f"expected {INDUSTRIAL_CV_RUN_SCHEMA!r}, got "
            f"{schema_version or '<missing>'!r}."
        )
    if not str(run_payload.get("status") or "").strip():
        raise ValueError("Stored Industrial run artifact is missing status.")
    from .measurement_values import validate_encoded_output_values
    validate_encoded_output_values(run_payload.get("outputs", {}))
