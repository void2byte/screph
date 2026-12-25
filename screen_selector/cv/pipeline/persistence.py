from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional
import uuid
import json
from pathlib import Path

from ..utils import get_logger
from ..settings_access import cv_app_mode_for_panel
from .models import (
    PIPELINE_SCHEMA_VERSION,
    PipelineSpec,
    PipelineSpecDecodeError,
    deserialize_pipeline_spec,
    deserialize_pipeline_spec_with_report,
    serialize_pipeline_spec,
)
from .artifact_repository import (
    NamedPipelineRepository,
    named_pipeline_repository_for_panel,
)
from .builtin_specs import build_builtin_pipeline_presets
from .spec_migration import CVSpecMigrationReport, build_migration_report
from .settings_access import (
    load_pipeline_setting_for_panel,
    save_pipeline_setting_for_panel,
)

logger = get_logger(__name__)

PIPELINE_SETTINGS_KEY = "cv_panel.pipeline.last_spec"
PIPELINE_PRESETS_KEY = "cv_panel.pipeline.user_presets"
PIPELINE_LAST_PRESET_KEY = "cv_panel.pipeline.last_preset"
PIPELINE_PRESET_BUNDLE_SCHEMA_VERSION = "0.1.0"


class PipelineArtifactHealth(str, Enum):
    MISSING = "missing"
    CURRENT = "current"
    MIGRATED = "migrated"
    QUARANTINED = "quarantined"


class DraftPersistenceStatus(str, Enum):
    SAVED = "saved"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class DraftPersistenceOutcome:
    """Observable result of persisting one authored CV draft."""

    status: DraftPersistenceStatus
    failed_keys: tuple[str, ...] = ()

    @property
    def durable(self) -> bool:
        return self.status is DraftPersistenceStatus.SAVED

    @property
    def retryable(self) -> bool:
        return self.status is DraftPersistenceStatus.FAILED


@dataclass(frozen=True)
class PipelineArtifactState:
    spec: PipelineSpec | None
    migration_report: CVSpecMigrationReport | None
    artifact_health: PipelineArtifactHealth
    artifact_reason: str = ""
    raw_artifact: Any = None
    decode_error: str = ""

    @property
    def quarantined(self) -> bool:
        return self.artifact_health is PipelineArtifactHealth.QUARANTINED


def load_pipeline_spec(panel) -> PipelineSpec:
    state = load_pipeline_spec_with_report(panel)
    if state.spec is None:
        raise PipelineSpecDecodeError(
            "Saved pipeline spec is quarantined"
            + (
                f": {state.artifact_reason}"
                if state.artifact_reason
                else "."
            )
        )
    return state.spec


def load_pipeline_spec_with_report(
    panel,
) -> PipelineArtifactState:
    raw = load_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_SETTINGS_KEY,
        default=None,
        context="PipelinePersistence",
    )
    if raw is None:
        empty = PipelineSpec(
            cv_mode=cv_app_mode_for_panel(
                panel,
                context="PipelinePersistence",
            )
        )
        return PipelineArtifactState(
            spec=empty,
            migration_report=build_migration_report(
                spec_kind="linear_pipeline",
                schema_version_from=PIPELINE_SCHEMA_VERSION,
                schema_version_to=PIPELINE_SCHEMA_VERSION,
                metadata=empty.metadata,
            ),
            artifact_health=PipelineArtifactHealth.MISSING,
        )
    try:
        decoded = deserialize_pipeline_spec_with_report(raw)
        return PipelineArtifactState(
            spec=decoded.spec,
            migration_report=decoded.migration_report,
            artifact_health=(
                PipelineArtifactHealth.MIGRATED
                if decoded.migration_report.migrated
                else PipelineArtifactHealth.CURRENT
            ),
            raw_artifact=_copy_raw_artifact(raw),
        )
    except Exception as exc:
        logger.debug(
            "Pipeline persistence: quarantined saved pipeline spec",
            exc_info=exc,
        )
        return PipelineArtifactState(
            spec=None,
            migration_report=None,
            artifact_health=PipelineArtifactHealth.QUARANTINED,
            artifact_reason=_artifact_quarantine_reason(raw, exc),
            raw_artifact=_copy_raw_artifact(raw),
            decode_error=str(exc),
        )


def _copy_raw_artifact(value: Any) -> Any:
    try:
        return deepcopy(value)
    except Exception:
        return value


def _artifact_quarantine_reason(raw_spec: Any, error: Exception) -> str:
    if not isinstance(raw_spec, dict):
        return "payload_not_object"
    json_role = str(raw_spec.get("json_role") or "").strip()
    if json_role and json_role != "cv_linear_pipeline_spec":
        return "unexpected_json_role"
    message = str(error or "").lower()
    if "unsupported" in message and "schema" in message:
        return "unsupported_schema"
    if "producer" in message:
        return "unexpected_producer"
    if "spec kind" in message:
        return "unexpected_spec_kind"
    return "decode_error"


def save_pipeline_spec(
    panel,
    spec: PipelineSpec,
) -> DraftPersistenceOutcome:
    try:
        payload = serialize_pipeline_spec(spec)
    except Exception:
        logger.exception("Pipeline persistence: draft serialization failed")
        return DraftPersistenceOutcome(
            status=DraftPersistenceStatus.FAILED,
            failed_keys=(PIPELINE_SETTINGS_KEY,),
        )
    saved = save_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_SETTINGS_KEY,
        value=payload,
        context="PipelinePersistence",
    )
    return DraftPersistenceOutcome(
        status=(
            DraftPersistenceStatus.SAVED
            if saved
            else DraftPersistenceStatus.FAILED
        ),
        failed_keys=(() if saved else (PIPELINE_SETTINGS_KEY,)),
    )


def load_pipeline_spec_if_any(panel) -> Optional[PipelineSpec]:
    raw = load_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_SETTINGS_KEY,
        default=None,
        context="PipelinePersistence",
    )
    if raw is None:
        return None
    return deserialize_pipeline_spec(raw)


def get_builtin_pipeline_presets() -> Dict[str, PipelineSpec]:
    return build_builtin_pipeline_presets()


def load_user_pipeline_presets(panel) -> Dict[str, PipelineSpec]:
    repository = named_pipeline_repository_for_panel(panel)
    if repository is not None:
        _migrate_legacy_pipeline_presets(panel, repository)
        return {
            name: repository.load(name)
            for name in repository.list_names()
        }
    raw = load_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_PRESETS_KEY,
        default=None,
        expected_type=dict,
        context="PipelinePersistence",
    )
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, PipelineSpec] = {}
    for name, data in raw.items():
        if not isinstance(name, str) or not name.strip():
            continue
        out[name] = deserialize_pipeline_spec(data)
    return out


def save_user_pipeline_preset(panel, name: str, spec: PipelineSpec) -> None:
    preset_name = str(name or "").strip()
    if not preset_name:
        preset_name = f"Preset {uuid.uuid4()}"
    repository = named_pipeline_repository_for_panel(panel)
    if repository is not None:
        repository.save(preset_name, spec, overwrite=True)
        return
    raw = load_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_PRESETS_KEY,
        default={},
        expected_type=dict,
        context="PipelinePersistence",
    ) or {}
    if not isinstance(raw, dict):
        raw = {}
    raw[preset_name] = serialize_pipeline_spec(spec)
    save_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_PRESETS_KEY,
        value=raw,
        context="PipelinePersistence",
    )


def delete_user_pipeline_preset(panel, name: str) -> bool:
    preset_name = str(name or "").strip()
    if not preset_name:
        return False
    repository = named_pipeline_repository_for_panel(panel)
    if repository is not None:
        return repository.delete(preset_name)
    raw = load_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_PRESETS_KEY,
        default={},
        expected_type=dict,
        context="PipelinePersistence",
    ) or {}
    if not isinstance(raw, dict) or preset_name not in raw:
        return False
    raw.pop(preset_name, None)
    return save_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_PRESETS_KEY,
        value=raw,
        context="PipelinePersistence",
    )


def _migrate_legacy_pipeline_presets(panel, repository) -> None:
    raw = load_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_PRESETS_KEY,
        default=None,
        expected_type=dict,
        context="PipelineArtifactMigration",
    )
    if not isinstance(raw, dict) or not raw:
        return
    existing = {
        name.casefold(): serialize_pipeline_spec(repository.load(name))
        for name in repository.list_names()
    }
    prepared = []
    legacy_names = set()
    for name, data in raw.items():
        preset_name = " ".join(str(name or "").split()).strip()
        if not preset_name or len(preset_name) > 160:
            raise RuntimeError(
                "Legacy named pipeline migration found an invalid preset name."
            )
        name_key = preset_name.casefold()
        if name_key in legacy_names:
            raise RuntimeError(
                f"Legacy named pipeline migration contains duplicate name "
                f"{preset_name!r}."
            )
        legacy_names.add(name_key)
        spec = deserialize_pipeline_spec(data)
        canonical = serialize_pipeline_spec(spec)
        if name_key in existing:
            if existing[name_key] != canonical:
                raise RuntimeError(
                    f"Legacy named pipeline {preset_name!r} conflicts with "
                    "the current named library."
                )
            continue
        prepared.append((preset_name, spec))
    for preset_name, spec in prepared:
        repository.save(preset_name, spec, overwrite=False)
    if not save_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_PRESETS_KEY,
        value={},
        context="PipelineArtifactMigration",
    ):
        raise RuntimeError(
            "Named pipeline migration committed, but legacy settings could "
            "not be cleared."
        )


def load_last_preset_name(panel) -> Optional[str]:
    name = load_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_LAST_PRESET_KEY,
        default=None,
        expected_type=str,
        context="PipelinePersistence",
    )
    if not isinstance(name, str) or not name.strip():
        return None
    return name.strip()


def save_last_preset_name(panel, name: Optional[str]) -> None:
    from .authoring_scope import active_trial_scope
    if active_trial_scope(panel) is not None:
        return
    save_pipeline_setting_for_panel(
        panel,
        key=PIPELINE_LAST_PRESET_KEY,
        value=(name or "").strip(),
        context="PipelinePersistence",
    )


def export_pipeline_presets(panel, path: str, include_builtin: bool = False) -> None:
    presets: Dict[str, Any] = {}
    if include_builtin:
        for name, spec in get_builtin_pipeline_presets().items():
            presets[name] = serialize_pipeline_spec(spec)
    for name, spec in load_user_pipeline_presets(panel).items():
        presets[name] = serialize_pipeline_spec(spec)
    out = {
        "json_role": "cv_pipeline_preset_bundle",
        "schema_version": 1,
        "schema_version_semver": PIPELINE_PRESET_BUNDLE_SCHEMA_VERSION,
        "producer": "Screph",
        "presets": presets,
    }
    Path(path).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


def import_pipeline_presets(panel, path: str, overwrite: bool = False) -> Dict[str, int]:
    raw_text = Path(path).read_text(encoding="utf-8")
    data = json.loads(raw_text)
    if isinstance(data, dict) and "presets" in data and isinstance(data["presets"], dict):
        data = data["presets"]
    if not isinstance(data, dict):
        raise ValueError("Pipeline preset bundle must be an object.")

    existing = load_user_pipeline_presets(panel)
    imported = 0
    skipped = 0
    overwritten_count = 0
    existing_names = {NamedPipelineRepository.normalize_name(name).casefold(): name for name in existing}
    builtin_names = {NamedPipelineRepository.normalize_name(name).casefold() for name in get_builtin_pipeline_presets()}
    prepared = {}
    seen_names = set()

    for name, spec_data in data.items():
        preset_name = NamedPipelineRepository.normalize_name(name)
        name_key = preset_name.casefold()
        if name_key in seen_names:
            raise ValueError(f"Duplicate pipeline preset name: {preset_name!r}.")
        seen_names.add(name_key)
        if name_key in builtin_names:
            skipped += 1
            continue
        if name_key in existing_names and not overwrite:
            skipped += 1
            continue
        spec = deserialize_pipeline_spec(spec_data)
        if not spec.steps:
            skipped += 1
            continue
        # Serialization can reject a decoded but no longer registered method.
        # Complete this preflight before publishing any imported preset.
        serialize_pipeline_spec(spec)
        if name_key in existing_names and overwrite:
            overwritten_count += 1
        prepared[preset_name] = spec
        imported += 1

    if prepared:
        repository = named_pipeline_repository_for_panel(panel)
        if repository is not None:
            repository.save_many(prepared, overwrite=overwrite)
        else:
            merged = dict(existing)
            for name, spec in prepared.items():
                old_name = existing_names.get(name.casefold())
                if old_name is not None:
                    merged.pop(old_name, None)
                merged[name] = spec
            saved = save_pipeline_setting_for_panel(
                panel,
                key=PIPELINE_PRESETS_KEY,
                value={name: serialize_pipeline_spec(spec) for name, spec in merged.items()},
                context="PipelinePersistence",
            )
            if not saved:
                raise RuntimeError("Failed to save imported pipeline presets.")

    return {"imported": imported, "skipped": skipped, "overwritten": overwritten_count}
