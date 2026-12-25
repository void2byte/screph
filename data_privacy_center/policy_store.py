"""Explicit, atomic persistence for user retention-policy overrides."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from utils.app_paths import get_runtime_file

from .contracts import DATA_PRIVACY_SCHEMA_VERSION, RetentionPolicy


POLICY_DOCUMENT_ROLE = "screph_data_privacy_policies"


@dataclass(frozen=True, slots=True)
class PolicyStoreSnapshot:
    policies: tuple[RetentionPolicy, ...] = ()
    warnings: tuple[str, ...] = ()


class RetentionPolicyStore:
    """Does not create its file until save() is explicitly requested."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path)
            if path is not None
            else get_runtime_file(
                "runtime",
                "data_privacy_center",
                "policies.json",
            )
        )

    def load(self) -> PolicyStoreSnapshot:
        if not self.path.exists():
            return PolicyStoreSnapshot()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return PolicyStoreSnapshot(warnings=("policy_store_unreadable",))
        if not isinstance(payload, dict):
            return PolicyStoreSnapshot(warnings=("policy_store_not_object",))
        if payload.get("json_role") != POLICY_DOCUMENT_ROLE:
            return PolicyStoreSnapshot(warnings=("policy_store_wrong_role",))
        if payload.get("schema_version") != DATA_PRIVACY_SCHEMA_VERSION:
            return PolicyStoreSnapshot(warnings=("policy_store_unknown_version",))
        raw_policies = payload.get("policies")
        if not isinstance(raw_policies, list):
            return PolicyStoreSnapshot(warnings=("policy_store_invalid_policies",))
        policies: list[RetentionPolicy] = []
        warnings: list[str] = []
        for index, raw in enumerate(raw_policies):
            if not isinstance(raw, dict):
                warnings.append(f"policy_not_object:{index}")
                continue
            try:
                policies.append(RetentionPolicy.from_dict(raw))
            except Exception:
                warnings.append(f"policy_invalid:{index}")
        return PolicyStoreSnapshot(
            policies=tuple(policies),
            warnings=tuple(warnings),
        )

    def save(self, policies: tuple[RetentionPolicy, ...]) -> None:
        by_area: dict[str, RetentionPolicy] = {}
        for policy in policies:
            if policy.area_id in by_area:
                raise ValueError(
                    f"Duplicate policy override for area {policy.area_id!r}."
                )
            by_area[policy.area_id] = policy
        payload: dict[str, Any] = {
            "json_role": POLICY_DOCUMENT_ROLE,
            "schema_version": DATA_PRIVACY_SCHEMA_VERSION,
            "policies": [
                by_area[key].to_dict()
                for key in sorted(by_area)
            ],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = ""
        try:
            fd, temp_path = tempfile.mkstemp(
                prefix=f"{self.path.stem}_",
                suffix=self.path.suffix or ".json",
                dir=os.fspath(self.path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path and os.path.exists(temp_path):
                os.remove(temp_path)
