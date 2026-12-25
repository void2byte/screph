"""A new run must not draw matches on the screenshot of the previous run."""

from unittest.mock import MagicMock

import pytest

from automation_runtime.manager_gui.automation_manager.window import (
    AutomationManagerWindow,
)


@pytest.mark.parametrize("started", [True, False])
def test_only_an_accepted_start_forgets_the_last_screen(started):
    previous_screen = object()
    window = MagicMock()
    window._last_screen_image = previous_screen
    window._launch_readiness_params.return_value = {
        "recording_path": "",
        "actuation_mode": "disabled",
    }
    window._submit_control_command.return_value = started

    AutomationManagerWindow._on_start_clicked(window)

    window._submit_control_command.assert_called_once()
    expected = None if started else previous_screen
    assert window._last_screen_image is expected
