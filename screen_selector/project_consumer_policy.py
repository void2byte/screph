"""Qt-free projection of project consumers; editor choice is a separate axis.

Known retained preferences are valid storage even when the current projection
cannot deliver them. Only new delivery uses the mode compatibility gate.
"""

from __future__ import annotations

from screen_selector.program_mode import ProgramMode, parse_program_mode


PROJECT_CONSUMER_POLICY_VERSION = "screph.project-consumer-policy.v2"
GUI_PROJECT_CONSUMERS = frozenset({"screph_automate", "pyautogui"})
PROJECT_CONSUMER_IDS = frozenset({"internal", "screph_cv", "ros2", *GUI_PROJECT_CONSUMERS})
GUI_PROJECT_AUTHORING_MODES = ("general", "gui_automation")


def project_consumers_for_mode(program_mode: ProgramMode | str) -> frozenset[str]:
    mode = parse_program_mode(program_mode)
    if mode is ProgramMode.GENERAL:
        return PROJECT_CONSUMER_IDS
    if mode is ProgramMode.GUI_AUTOMATION:
        return frozenset({"internal", *GUI_PROJECT_CONSUMERS})
    if mode in (ProgramMode.INDUSTRIAL, ProgramMode.UAV):
        return frozenset({"internal", "screph_cv", "ros2"})
    return frozenset({"internal", "screph_cv"})


def require_project_consumer(program_mode: ProgramMode | str, target_id: str) -> None:
    """Gate new delivery without changing a retained project preference."""
    mode = parse_program_mode(program_mode)
    if target_id not in project_consumers_for_mode(mode):
        raise ValueError(
            "Project consumer is unavailable for new delivery: "
            f"program_mode={mode.value} project_target={target_id!r}; "
            "select a compatible consumer explicitly or return to its authoring mode"
        )
