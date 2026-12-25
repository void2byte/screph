from __future__ import annotations

import os

import pytest

from learning_workspace.worker_environment import worker_process_environment


@pytest.mark.parametrize("packaged", [False, True])
def test_worker_imports_do_not_depend_on_workflow_or_current_directory(
    monkeypatch, tmp_path, packaged
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", "foreign-application")
    monkeypatch.setenv("PYTHONUNBUFFERED", "0")
    monkeypatch.setattr(
        "learning_workspace.worker_environment.is_packaged_runtime", lambda: packaged
    )

    application_root, environment = worker_process_environment()

    assert (application_root / "training_experiments" / "inference_worker.py").is_file()
    assert environment["PYTHONUNBUFFERED"] == "1"
    if packaged:
        assert "PYTHONPATH" not in environment
    else:
        assert environment["PYTHONPATH"] == str(application_root)
    assert os.environ["PYTHONPATH"] == "foreign-application"
    assert os.environ["PYTHONUNBUFFERED"] == "0"
