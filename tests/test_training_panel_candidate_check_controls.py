"""The candidate check must let the user set the values it sends to the runtime."""

from types import SimpleNamespace

from learning_workspace.training_panel import ImageTrainingPanel


def test_candidate_check_controls_do_not_require_a_released_model(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    controls = (panel.model_runtime_device_combo, panel.inference_threshold_spin)
    assert not any(control.isEnabled() for control in controls)

    panel.set_candidate(
        SimpleNamespace(run_id="run:unreleased", version_diff_summary=())
    )

    assert panel.candidate_runtime_button.isEnabled()
    assert not panel.model_runtime_button.isEnabled()
    assert all(control.isEnabled() for control in controls)

    panel.set_inference_busy("Checking the model")
    assert not any(control.isEnabled() for control in controls)

    panel.set_candidate(None)
    assert not any(control.isEnabled() for control in controls)
