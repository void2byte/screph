import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.program_mode import (
    ProgramMode,
    parse_program_mode,
    program_mode_profile,
    program_mode_profiles,
)
from screen_selector.selector.application.selector_mode import SelectorMode


def test_program_mode_catalog_binds_all_cv_and_selector_modes_explicitly():
    profiles = program_mode_profiles()

    assert tuple(profile.mode for profile in profiles) == tuple(ProgramMode)
    assert {
        profile.mode: (profile.cv_mode, profile.selector_mode)
        for profile in profiles
    } == {
        ProgramMode.GENERAL: (AppMode.GENERAL, SelectorMode.GENERAL),
        ProgramMode.GUI_AUTOMATION: (
            AppMode.GUI_AUTOMATION,
            SelectorMode.GUI_AUTOMATION,
        ),
        ProgramMode.INDUSTRIAL: (
            AppMode.INDUSTRIAL,
            SelectorMode.INDUSTRIAL,
        ),
        ProgramMode.UAV: (AppMode.UAV, SelectorMode.UAV),
        ProgramMode.GROUND_ROBOTICS: (
            AppMode.GROUND_ROBOTICS,
            SelectorMode.GROUND_ROBOTICS,
        ),
    }


def test_industrial_program_mode_is_selectable_foundation_but_not_workflow_ready():
    profile = program_mode_profile(ProgramMode.INDUSTRIAL)

    assert profile.selectable is True
    assert profile.maturity == "foundation"
    assert profile.workflow_ready is False
    assert profile.availability_reason == ""
    assert [item["source"] for item in profile.blocking_reasons] == [
        "cv_mode",
        "selector_mode",
    ]
    assert {item["code"] for item in profile.blocking_reasons} == {
        "industrial_core_workflow_not_ready"
    }
    assert profile.to_dict()["workflow_ready"] is False


def test_ground_robotics_program_mode_is_unavailable_in_shared_catalog():
    profile = program_mode_profile(ProgramMode.GROUND_ROBOTICS)

    assert profile.selectable is False
    assert profile.maturity == "deferred"
    assert profile.workflow_ready is False
    assert profile.availability_reason == (
        "Ground robotics selector mode is deferred and will be implemented later."
    )
    assert [(reason["source"], reason["code"]) for reason in profile.blocking_reasons] == [
        ("cv_mode", "ground_robotics_mode_deferred"),
        ("selector_mode", "ground_robotics_mode_deferred"),
    ]


def test_parse_program_mode_rejects_unknown_value_without_fallback():
    with pytest.raises(ValueError, match="Unknown program mode"):
        parse_program_mode("unsupported")
