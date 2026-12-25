import subprocess
import sys

import pytest

from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken, CVExecutionOwnerRequest, CVPanelExecutionContext,
)
from screen_selector.cv.panel.roles import CVExecutionResourceClass, CVPanelRole


def test_panel_contract_import_is_qt_free():
    script = (
        "import sys; "
        "from screen_selector.cv.panel.execution_context import CVPanelExecutionContext; "
        "assert not any(name.startswith('PySide6') for name in sys.modules)"
    )
    subprocess.run([sys.executable, "-c", script], check=True)


def test_role_context_roundtrip_and_immutable_snapshot():
    token = CVExecutionContextToken("presentation:a", 2, 3, 4, "a", 5)
    context = CVPanelExecutionContext.presentation_full_image(
        owner_id="presentation:a", context_token=token,
        settings_snapshot={"cv.threshold": 12, "nested": {"enabled": True}},
    )
    assert context.role is CVPanelRole.PRESENTATION_FULL_IMAGE
    assert context.input_policy.value == "presentation_material"
    assert CVPanelExecutionContext.from_dict(context.to_dict()).to_dict() == context.to_dict()
    with pytest.raises(TypeError):
        context.settings_snapshot["cv.threshold"] = 20


def test_scheduler_request_supersession_is_owner_and_revision_scoped():
    old = CVExecutionOwnerRequest(
        "job-1", "presentation:a", CVExecutionResourceClass.CPU,
        CVExecutionContextToken("presentation:a", 1, 1, 1, "a", 1),
    )
    new = CVExecutionOwnerRequest(
        "job-2", "presentation:a", CVExecutionResourceClass.CPU,
        CVExecutionContextToken("presentation:a", 1, 1, 2, "a", 1),
    )
    other = CVExecutionOwnerRequest(
        "job-3", "presentation:b", CVExecutionResourceClass.CPU,
        CVExecutionContextToken("presentation:b", 1, 1, 3, "b", 1),
    )
    assert new.supersedes(old)
    assert not other.supersedes(old)

