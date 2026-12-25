"""Resulting CLI programs retain literal arguments in controlled execution."""

from dataclasses import replace
import json
from pathlib import Path
import sys
import time

import pytest

from ide_interaction.codegen.runtime_launch import (
    FinalCodeLaunchSpecError, build_python_final_code_launch_spec,
)
from ide_interaction.codegen.final_code_execution import FinalCodeExecutionService


def _build(script, arguments):
    return build_python_final_code_launch_spec(
        script, python_command=(sys.executable, "-I"),
        script_arguments=arguments, environment_source={},
    )


def test_exact_source_runs_with_frozen_literal_program_arguments(tmp_path):
    script = tmp_path / "cli.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv))\n", encoding="utf-8")
    arguments = ["--image", "C:/images/with spaces/图像.png", "", "-c", "$(literal); echo untouched"]
    expected = list(arguments)
    spec = replace(_build(script, arguments), timeout_seconds=5)
    arguments[:] = ["changed-after-preflight"]
    service = FinalCodeExecutionService(spec)
    try:
        service.start()
        deadline = time.monotonic() + 8
        while service.snapshot().receipt is None and time.monotonic() < deadline:
            time.sleep(.01)
        snapshot = service.snapshot()
        assert snapshot.receipt is not None
        assert snapshot.receipt.state.value == "completed"
        assert snapshot.receipt.exit_code == 0
        assert snapshot.receipt.subject_digest == spec.subject.digest
        assert snapshot.receipt.process_tree_cleanup
        assert json.loads(snapshot.stdout.tail) == [str(script.resolve()), *expected]
        assert spec.argv[-len(expected):] == tuple(expected)
    finally:
        service.close(timeout_seconds=5)


def test_program_arguments_change_launch_identity_but_not_source_identity(tmp_path):
    script = tmp_path / "cli.py"
    script.write_text("pass\n", encoding="utf-8")
    first, second = _build(script, ["--image", "one.png"]), _build(script, ["--image", "two.png"])
    assert first.subject == second.subject
    assert first.subject_payload == second.subject_payload
    assert first.launch_id != second.launch_id
    assert first.argv != second.argv


@pytest.mark.parametrize("arguments", [
    "--image one.png", b"--image", {"--image"}, [None], [1], ["bad\0argument"],
    ["x"] * 256, ["x" * 32768],
])
def test_ambiguous_or_unbounded_arguments_fail_before_execution(tmp_path, arguments):
    script = tmp_path / "cli.py"
    script.write_text("pass\n", encoding="utf-8")
    with pytest.raises(FinalCodeLaunchSpecError):
        _build(script, arguments)


def test_normal_runtime_selection_remains_authoritative(tmp_path, monkeypatch):
    from ide_interaction.codegen import runtime_launch
    script = tmp_path / "cli.py"
    script.write_text("pass\n", encoding="utf-8")
    calls = []
    def selected(path, *, settings_manager):
        calls.append((path, settings_manager))
        return (str(Path(sys.executable).resolve()), "-I")
    monkeypatch.setattr(runtime_launch, "resolve_python_command", selected)
    owner_settings = object()
    spec = build_python_final_code_launch_spec(script, settings_manager=owner_settings, script_arguments=["--output", "receipt.json"])
    assert calls == [(script.resolve(), owner_settings)]
    assert spec.argv[-2:] == ("--output", "receipt.json")
