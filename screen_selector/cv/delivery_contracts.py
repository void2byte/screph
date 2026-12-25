"""Project-owned choice of CV material delivered to a generated program."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Mapping

CV_DELIVERY_PROJECT_FIELD = "cv_delivery"
CV_DELIVERY_PROFILE_VERSION = "screph.cv_delivery_profile.v1"
CV_DELIVERY_MODES = ("parameters", "code")


@dataclass(frozen=True)
class CVDeliveryProfile:
    mode: str = "parameters"
    revision: int = 0

    def __post_init__(self) -> None:
        if self.mode not in CV_DELIVERY_MODES:
            raise ValueError(f"Unsupported CV delivery mode: {self.mode!r}")
        if type(self.revision) is not int or self.revision < 0:
            raise ValueError("CV delivery revision must be a nonnegative integer")

    def to_dict(self) -> dict:
        return {
            "schema_version": CV_DELIVERY_PROFILE_VERSION,
            "mode": self.mode,
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, value: Mapping) -> "CVDeliveryProfile":
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version", "mode", "revision"
        }:
            raise ValueError("CV delivery profile has invalid fields")
        if value["schema_version"] != CV_DELIVERY_PROFILE_VERSION:
            raise ValueError("Unsupported CV delivery profile version")
        return cls(mode=value["mode"], revision=value["revision"])

    def with_mode(self, mode: str) -> "CVDeliveryProfile":
        return self if mode == self.mode else replace(
            self, mode=mode, revision=self.revision + 1
        )

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(
            self.to_dict(), sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()


def project_cv_delivery_profile(project: Mapping) -> CVDeliveryProfile:
    """Read the versioned extension; older projects had parameters only.

    Absence initializes the new module at its documented starting state. Once
    present, missing or invalid profile fields are errors, never repaired.
    Every current Selector writer persists the explicit profile on the next save.
    """
    if CV_DELIVERY_PROJECT_FIELD not in project:
        return CVDeliveryProfile()
    return CVDeliveryProfile.from_dict(project[CV_DELIVERY_PROJECT_FIELD])
