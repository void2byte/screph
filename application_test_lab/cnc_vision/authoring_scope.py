"""Human-task scope for the next Industrial processing handoff authoring turn."""
from hashlib import sha256

HOST_ALLOW = (
    "ide_interaction/codegen/industrial_package.py",
    "ide_interaction/codegen/industrial_processing.py",
    "screen_selector/selector/application/industrial_program_service.py",
    "screen_selector/selector/application/industrial_processing_service.py",
    "screen_selector/selector/application/industrial_processing_exchange.py",
    "screen_selector/selector/ui/shell/menu_builder.py",
    "ide_interaction/codegen/runtime_target.py",
    "runtime/workbench/composition.py",
    "runtime/workbench/ui/close_owner.py",
    "docs/architecture/ADR_034_INDUSTRIAL_STANDALONE_PROGRAMS.md",
    "docs/implementation/INDUSTRIAL_PROGRAMS.md",
    "tests/test_industrial_*.py",
    "experiments/cnc_vision/PROCESSING_BRIDGE_DELIVERY.json",
)

# Previously authored Industrial admission remains part of qualification, but
# this new bridge task has no reason to edit those settings/mode contracts.
HOST_INVENTORY = (*HOST_ALLOW,
    "ide_interaction/settings_schema.py",
    "screen_selector/selector/application/mode_transition_service.py",
)


def host_inventory(root):
    paths = {path for pattern in HOST_INVENTORY for path in root.glob(pattern) if path.is_file()}
    return {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in paths}
