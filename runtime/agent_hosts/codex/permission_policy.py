"""Immutable permissions for a new Screph Agent task or native coding job."""

from dataclasses import dataclass


PERMISSION_MODE_KEY = "codex_agent.permission_mode"
PERMISSION_MODE_DEFAULT = "full_access"
PERMISSION_MODES = ("full_access", "confirm")


@dataclass(frozen=True, slots=True)
class CapturedPermissionPolicy:
    mode: str
    sandbox: str
    approval_policy: str

    @property
    def full_access(self) -> bool:
        return self.mode == "full_access"

    @property
    def sandbox_type(self) -> str:
        return "dangerFullAccess" if self.full_access else "workspaceWrite"


def capture_permission_policy(settings) -> CapturedPermissionPolicy:
    if settings is None or not callable(getattr(settings, "get_setting", None)):
        raise TypeError("Screph permission capture requires a settings manager")
    value = settings.get_setting(PERMISSION_MODE_KEY, PERMISSION_MODE_DEFAULT)
    return permission_policy_for_mode(value)


def permission_policy_for_mode(value: str) -> CapturedPermissionPolicy:
    """Validate an owner-captured value without consulting history or model data."""
    if type(value) is not str or value not in PERMISSION_MODES:
        raise ValueError("Invalid Screph agent permission mode")
    return CapturedPermissionPolicy(value,
        "danger-full-access" if value == "full_access" else "workspace-write",
        "never" if value == "full_access" else "on-request")
