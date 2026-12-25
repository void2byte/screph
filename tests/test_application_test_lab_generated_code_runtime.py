"""Production Workbench controls execute literal generated-program arguments."""

from dataclasses import replace
import json
import sys

import pytest

from application_test_lab.journeys.generated_code_runtime import GeneratedCodeRuntimeSession
from ide_interaction.codegen.runtime_launch import build_python_final_code_launch_spec


def _session(tmp_path, code, arguments=(), timeout=5):
    script = tmp_path / "program.py"
    script.write_text(code, encoding="utf-8")
    spec = replace(build_python_final_code_launch_spec(script,
        python_command=(sys.executable, "-I"), script_arguments=arguments), timeout_seconds=timeout)
    return GeneratedCodeRuntimeSession(spec, project_id="project:test", project_revision="sha256:test")


def test_workbench_controls_execute_exact_program_argv_and_publish_receipt(qtbot, tmp_path):
    result = tmp_path / "output with spaces.json"
    args = ["--output", str(result), "$(literal); no shell"]
    session = _session(tmp_path,
        "import json, pathlib, sys\npathlib.Path(sys.argv[2]).write_text(json.dumps(sys.argv[1:]))\n", args)
    try:
        session.open()
        assert session.controller.state.active_descriptor.target_id == "screph.codegen.final_code"
        qtbot.waitUntil(session.window.start_button.isEnabled)
        session.start()
        qtbot.waitUntil(session.terminal, timeout=10_000)
        session.require_completed()
        qtbot.waitUntil(session.terminal_visible, timeout=5_000)
        assert json.loads(result.read_text()) == args
        assert session.evidence["state"]["argv"] == list(session.launch_spec.argv)
        assert session.evidence["state"]["project_id"] == "project:test"
        assert session.evidence["receipt"]["process_tree_cleanup"]
        assert session.evidence["receipt"]["launch_id"] == session.launch_spec.launch_id + ":run:1"
    finally:
        qtbot.waitUntil(session.cleanup_ready, timeout=35_000)
        session.close()
    assert session.controller.state.lifecycle.value == "closed"


def test_failed_program_retains_terminal_receipt_and_does_not_pass(qtbot, tmp_path):
    session = _session(tmp_path, "raise SystemExit(7)\n")
    try:
        session.open()
        qtbot.waitUntil(session.window.start_button.isEnabled)
        session.start()
        qtbot.waitUntil(session.terminal, timeout=10_000)
        assert session.evidence["receipt"]["exit_code"] == 7
        assert session.evidence["receipt"]["state"] == "failed"
        with pytest.raises(RuntimeError, match="Final Code failed"):
            session.require_completed()
    finally:
        qtbot.waitUntil(session.cleanup_ready, timeout=35_000)
        session.close()


def test_timeout_is_owned_and_drained_by_final_code(qtbot, tmp_path):
    session = _session(tmp_path, "import time\ntime.sleep(30)\n", timeout=.2)
    try:
        session.open()
        qtbot.waitUntil(session.window.start_button.isEnabled)
        session.start()
        qtbot.waitUntil(session.terminal, timeout=10_000)
        assert session.evidence["receipt"]["state"] == "timed_out"
        assert session.evidence["receipt"]["process_tree_cleanup"]
        with pytest.raises(RuntimeError, match="Final Code failed"):
            session.require_completed()
    finally:
        qtbot.waitUntil(session.cleanup_ready, timeout=35_000)
        session.close()


def test_close_cancels_owned_active_execution(qtbot, tmp_path):
    session = _session(tmp_path, "import time\nprint('owned', flush=True)\ntime.sleep(30)\n", timeout=60)
    session.open()
    qtbot.waitUntil(session.window.start_button.isEnabled)
    session.start()
    qtbot.waitUntil(lambda: session.controller.refresh_state().control_snapshot.state["state"] == "running", timeout=5_000)
    qtbot.waitUntil(session.cleanup_ready, timeout=35_000)
    session.close()
    assert session.closed
    assert session.controller.state.lifecycle.value == "closed"


def test_terminal_qualification_rejects_another_argv(qtbot, tmp_path):
    session = _session(tmp_path, "pass\n", ["--result-store", "store"])
    try:
        session.open()
        qtbot.waitUntil(session.window.start_button.isEnabled)
        session.start()
        qtbot.waitUntil(session.terminal, timeout=10_000)
        session.evidence["state"]["argv"][-1] = "another-store"
        with pytest.raises(RuntimeError, match="another launch"):
            session.require_completed()
    finally:
        qtbot.waitUntil(session.cleanup_ready, timeout=35_000)
        session.close()
