"""Host-only practice launch. No remote process, window, input backend or code from a request."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from runtime.host_capture.ssh import WindowsSshTarget
from runtime.host_capture.channels import ZenohChannel
from runtime.host_capture.protocol import MAX_BODY

from . import recipe
from .lanes import open_lanes
from .protocol import require


@dataclass(frozen=True, slots=True)
class PracticeTarget(WindowsSshTarget):
    def channel(self, name, *, response_limit=MAX_BODY):
        return ZenohChannel(self.lane(name), endpoint=self.endpoint(name), response_limit=response_limit)

    def lane(self, name):
        require(name in ("frames", "commands", "control"), "practice.invalid_lane")
        return self._command(f"runtime.host_execution.console relay {name}")


def read_profile(path):
    profile = json.loads(Path(path).read_bytes())
    require(isinstance(profile, dict) and set(profile) == {"profile", "config", "root", "python", "driver", "zenoh"}
            and all(isinstance(value, str) and value for name, value in profile.items() if name != "zenoh"), "practice.invalid_profile")
    config = Path(profile["config"])
    require(config.is_absolute() and config.is_file(), "practice.invalid_profile")
    target = PracticeTarget(**dict(profile, config=config))
    target.endpoint("control")
    target.lane("frames")  # Validate even before the launcher uses the profile as a local lock name.
    return target


def open_practice(target, run_id, *, permission):
    require(permission in recipe.PERMISSIONS, "practice.invalid_permission")

    def validate(binding, grant):
        accepted = [()] if permission == recipe.STOP_ONLY else [(recipe.DRAG,)]
        if permission == recipe.ACTIVATE_TRANSFER:
            accepted.append((recipe.ACTIVATE, recipe.DRAG))
        require(grant.resource == recipe.RESOURCE and grant.operations in accepted
                and (binding.width, binding.height) == recipe.SIZE, "practice.binding")

    return open_lanes(target, run_id, slot=recipe.SLOT, release=recipe.RELEASE + "." + permission,
                      approval=dict(release=recipe.RELEASE, permission=permission), validate=validate)
