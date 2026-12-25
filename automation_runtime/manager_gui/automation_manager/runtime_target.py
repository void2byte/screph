"""Run and inspect provider owned by the current GUI Automation backend.

Imports of ScriptRunner, OpenCV and Qt-heavy runner dependencies are delayed
until an exact ready target is opened. Catalog inspection remains lightweight.
"""

from __future__ import annotations

from pathlib import Path
from screen_selector.project_consumer_policy import GUI_PROJECT_AUTHORING_MODES

from runtime.inspection import RuntimeChannelKind
from runtime.sources import SourceKind
from runtime.workbench import (
    OwnedRuntimeTargetHandle,
    RuntimeCapabilityRef,
    RuntimeCatalogContext,
    RuntimeOpenRequest,
    RuntimeRiskClass,
    RunInspectionTargetDescriptor,
    WorkbenchContractError,
    WorkbenchTargetUnavailableError,
)

from .target_contract import (
    CAPABILITY_VERSION,
    LAUNCH_READINESS_CAPABILITY,
    READINESS_CAPABILITY,
    START_CAPABILITY,
    STOP_CAPABILITY,
    WORKBENCH_PROVIDER_ID,
    WORKBENCH_TARGET_ID,
    WORKBENCH_TARGET_VERSION,
)


class GuiAutomationRuntimeTargetProvider:
    """Open the existing GUI ScriptRunner behind public Workbench contracts."""

    def __init__(self, *, settings_manager=None, run_output_root: Path | None = None):
        self._settings_manager = settings_manager
        self._run_output_root = (
            None if run_output_root is None else Path(run_output_root)
        )

    @property
    def provider_id(self) -> str:
        return WORKBENCH_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        configuration = context.configuration_for(WORKBENCH_TARGET_ID)
        script_value = str(configuration.get("script_path") or "").strip()
        script_path = (
            Path(script_value).expanduser().resolve(strict=False)
            if script_value
            else None
        )
        mode_supported = context.program_mode in GUI_PROJECT_AUTHORING_MODES
        script_ready = bool(
            script_path is not None
            and script_path.is_file()
            and script_path.suffix.casefold() == ".py"
        )
        ready = mode_supported and script_ready
        if not mode_supported:
            blocking_reason = (
                "GUI Automation script authoring target is available in "
                "general or gui_automation mode; use Final Code for an "
                "existing autonomous program in another mode"
            )
        elif script_path is None:
            blocking_reason = "Select an exact Python script path"
        elif not script_ready:
            blocking_reason = f"Python script is unavailable: {script_path}"
        else:
            blocking_reason = None
        return (
            RunInspectionTargetDescriptor(
                target_id=WORKBENCH_TARGET_ID,
                provider_id=self.provider_id,
                target_version=WORKBENCH_TARGET_VERSION,
                display_name="GUI Automation script",
                description=(
                    "Controlled launch of one exact Screph GUI Automation script."
                ),
                mode_ids=GUI_PROJECT_AUTHORING_MODES,
                risk_class=RuntimeRiskClass.GUI_ACTUATION,
                source_kinds=(),
                channel_kinds=(),
                actions=(
                    RuntimeCapabilityRef(
                        "inspect_launch_readiness",
                        LAUNCH_READINESS_CAPABILITY,
                        CAPABILITY_VERSION,
                    ),
                    RuntimeCapabilityRef(
                        "inspect_actuation_readiness",
                        READINESS_CAPABILITY,
                        CAPABILITY_VERSION,
                    ),
                    RuntimeCapabilityRef(
                        "start",
                        START_CAPABILITY,
                        CAPABILITY_VERSION,
                    ),
                    RuntimeCapabilityRef(
                        "stop",
                        STOP_CAPABILITY,
                        CAPABILITY_VERSION,
                    ),
                ),
                configuration_schema_ref="screph.gui-automation-script-target.v1",
                configuration_schema={
                    "type": "object",
                    "properties": {
                        "script_path": {
                            "type": "string",
                            "format": "python-file",
                        },
                    },
                    "required": ("script_path",),
                    "additionalProperties": False,
                },
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=20,
                metadata={
                    "owner_scope": "gui_automation",
                    "inspection_status": "not_published",
                    "source_contract_status": "legacy_internal",
                    "script_path": "" if script_path is None else str(script_path),
                },
            ),
        )

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
    ) -> OwnedRuntimeTargetHandle:
        if request.target_id != WORKBENCH_TARGET_ID:
            raise WorkbenchContractError(
                f"GUI provider does not own target {request.target_id}"
            )
        if request.provider_id != self.provider_id:
            raise WorkbenchContractError("GUI provider identity mismatch")
        if request.target_version != WORKBENCH_TARGET_VERSION:
            raise WorkbenchContractError("GUI target version mismatch")
        if request.source is not None or request.subjects:
            raise WorkbenchContractError(
                "GUI target source/subject bridge is not implemented yet"
            )
        configured = dict(context.configuration_for(WORKBENCH_TARGET_ID))
        if configured != dict(request.configuration):
            raise WorkbenchContractError(
                "open request configuration differs from catalog context"
            )
        descriptor = self.descriptors(context)[0]
        if not descriptor.available or not descriptor.ready:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "GUI target is unavailable"
            )
        script_path = Path(str(request.configuration["script_path"])).resolve(
            strict=True
        )

        from runtime.control import InProcessRuntimeControlClient

        from .control_backend import GuiAutomationControlBackend
        from .runner import ScriptRunner

        runner = ScriptRunner(
            script_path,
            settings_manager=self._settings_manager,
            run_output_root=self._run_output_root,
        )
        backend = GuiAutomationControlBackend(runner)
        client = InProcessRuntimeControlClient(backend, close_backend=True)
        return OwnedRuntimeTargetHandle(
            descriptor=descriptor,
            control_client=client,
            inspection_port=None,
            close_callback=client.close,
        )


__all__ = ["GuiAutomationRuntimeTargetProvider"]
