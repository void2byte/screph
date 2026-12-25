from __future__ import annotations

import pytest

from automation_runtime.windows_ui.contracts import UiSelector
from automation_runtime.windows_ui.reporting import analyze_recording
from screen_selector.capture.application.automation_redaction import (
    AutomationRedactionPolicy,
    AutomationRedactor,
)


def _evidence() -> dict:
    return {
        "status": "ok",
        "source_event_id": "evt-1",
        "ancestor_path_complete": True,
        "target": {
            "control_type": "ControlType.Button",
            "automation_id": "save",
            "name": "Save",
        },
        "ancestors": [{"control_type": "ControlType.Window", "name": "Fixture"}],
    }


def _context(evidence: dict) -> dict:
    return {
        "steps": [
            {
                "step_id": "step-1",
                "source_event_ids": ["evt-1"],
                "event": {"type": "mouse_button_down", "uia": evidence},
            }
        ]
    }


def test_readiness_rejects_explicit_truncation_metadata():
    evidence = _evidence()
    evidence["target"]["labels_truncated"] = True

    assessment, = analyze_recording(_context(evidence))

    assert assessment.can_check is False
    assert assessment.issues == ("truncated_selector",)


def test_readiness_rejects_legacy_utf16_capped_label_without_metadata():
    evidence = _evidence()
    # A pre-metadata helper could have returned this complete 256-code-unit
    # value.  Do not promote it to a locator merely because its flag is absent.
    evidence["target"]["name"] = "😀" * 128

    assessment, = analyze_recording(_context(evidence))

    assert assessment.can_check is False
    assert assessment.issues == ("truncated_selector",)


def test_selector_uses_utf16_limit_and_rejects_unpaired_surrogates():
    assert UiSelector("ControlType.Button", name="😀" * 127).name
    with pytest.raises(ValueError):
        UiSelector("ControlType.Button", name="😀" * 128)
    with pytest.raises(ValueError):
        UiSelector("ControlType.Button", name="\ud800")


def test_redacted_context_preserves_truncation_boolean():
    evidence = _evidence()
    evidence["target"]["labels_truncated"] = True
    result = AutomationRedactor(
        AutomationRedactionPolicy(enabled=True, profile="strict")
    ).redact_steps_for_agent(_context(evidence)["steps"])

    assert result.steps[0]["event"]["uia"]["target"]["labels_truncated"] is True
