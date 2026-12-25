"""Lightweight identities shared by GUI control backend and Workbench provider."""

START_CAPABILITY = "gui.runtime.start_script"
STOP_CAPABILITY = "gui.runtime.stop"
READINESS_CAPABILITY = "gui.runtime.inspect_actuation_readiness"
LAUNCH_READINESS_CAPABILITY = "gui.runtime.inspect_launch_readiness"
CAPABILITY_VERSION = "0.1"
STATE_SCHEMA_VERSION = "gui.automation.manager.state/0.5"

WORKBENCH_PROVIDER_ID = "screph.gui_automation"
WORKBENCH_TARGET_ID = "screph.gui_automation.script"
WORKBENCH_TARGET_VERSION = "1.0"

__all__ = [
    "CAPABILITY_VERSION",
    "LAUNCH_READINESS_CAPABILITY",
    "READINESS_CAPABILITY",
    "START_CAPABILITY",
    "STATE_SCHEMA_VERSION",
    "STOP_CAPABILITY",
    "WORKBENCH_PROVIDER_ID",
    "WORKBENCH_TARGET_ID",
    "WORKBENCH_TARGET_VERSION",
]
