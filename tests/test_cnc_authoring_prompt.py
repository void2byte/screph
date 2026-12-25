"""The default request of the CNC authoring scenario must match the opened task."""
from pathlib import Path

from application_test_lab.cnc_vision.authoring import default_prompt

ROOT = Path(__file__).resolve().parents[1]


def test_host_integration_request_names_its_own_task_and_report():
    prompt = default_prompt(True)
    task = "experiments/cnc_vision/INDUSTRIAL_INTEGRATION.md"
    assert task in prompt and (ROOT / task).is_file()
    assert "experiments/cnc_vision/INDUSTRIAL_DELIVERY.json" in prompt
    # This route edits the Screph sources and has no TASK.md in its workspace.
    assert "TASK.md" not in prompt
    assert "Не меняй исходники Screph" not in prompt


def test_program_request_keeps_the_copied_task_and_protects_screph():
    prompt = default_prompt(False)
    assert "TASK.md" in prompt and "reference.jpg" in prompt
    assert "Не меняй исходники Screph" in prompt
