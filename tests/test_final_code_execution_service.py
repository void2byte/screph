from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from ide_interaction.codegen.final_code_execution import (
    FinalCodeExecutionEventKind,
    FinalCodeExecutionService,
)
from ide_interaction.codegen.runtime_launch import (
    build_python_final_code_launch_spec,
)


def _spec(path: Path):
    return build_python_final_code_launch_spec(
        path,
        python_command=(sys.executable, "-I"),
        environment_source={},
    )


def test_final_code_execution_service_owns_streams_receipt_and_repeat(tmp_path):
    script = tmp_path / "repeat.py"
    script.write_text(
        "import sys\nprint('shared-out', flush=True)\n"
        "print('shared-err', file=sys.stderr, flush=True)\n",
        encoding="utf-8",
    )
    service = FinalCodeExecutionService(_spec(script))
    events = []
    subscription = service.subscribe(events.append)

    service.start()
    first = service.wait_terminal(timeout=10)
    service.start()
    second = service.wait_terminal(timeout=10)

    assert first.state == "completed"
    assert second.state == "completed"
    assert second.run_generation == 2
    assert "shared-out" in second.stdout.tail
    assert "shared-err" in second.stderr.tail
    assert second.receipt is not None
    assert second.receipt.process_tree_cleanup
    assert any(event.kind is FinalCodeExecutionEventKind.OUTPUT for event in events)
    subscription.close()
    service.close()


def test_final_code_execution_uses_frozen_bytes_after_artifact_path_changes(tmp_path):
    script = tmp_path / "frozen.py"
    script.write_text("print('frozen-version', flush=True)\n", encoding="utf-8")
    spec = _spec(script)
    script.write_text("print('replacement-version', flush=True)\n", encoding="utf-8")
    service = FinalCodeExecutionService(spec)

    service.start()
    terminal = service.wait_terminal(timeout=10)

    assert terminal.state == "completed"
    assert "frozen-version" in terminal.stdout.tail
    assert "replacement-version" not in terminal.stdout.tail
    assert terminal.receipt is not None
    assert terminal.receipt.subject_digest == spec.subject.digest
    service.close()


def test_final_code_execution_service_stop_waits_for_cleanup(tmp_path):
    script = tmp_path / "stop.py"
    script.write_text(
        "import time\nprint('ready', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    service = FinalCodeExecutionService(_spec(script))
    service.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if "ready" in service.snapshot().stdout.tail:
            break
        time.sleep(0.01)
    else:
        raise AssertionError("Final Code process did not start")

    assert service.stop("test stop")
    terminal = service.wait_terminal(timeout=10)

    assert terminal.state == "cancelled"
    assert terminal.receipt is not None
    assert terminal.receipt.stop_reason == "test stop"
    assert terminal.receipt.process_tree_cleanup_error == ""
    service.close()


def test_final_code_execution_service_reports_process_creation_failure(tmp_path):
    script = tmp_path / "never_started.py"
    script.write_text("print('never')\n", encoding="utf-8")

    class BrokenHost:
        def start(self, *args, **kwargs):
            raise OSError("synthetic creation failure")

    service = FinalCodeExecutionService(_spec(script), process_host=BrokenHost())

    service.start()
    terminal = service.wait_terminal(timeout=5)

    assert terminal.state == "failed"
    assert terminal.receipt is None
    assert "synthetic creation failure" in terminal.error
    service.close()


def test_final_code_execution_service_import_is_qt_free():
    code = """
import sys
from ide_interaction.codegen.final_code_execution import FinalCodeExecutionService
loaded = sorted(name for name in sys.modules if name.startswith('PySide6'))
if loaded:
    raise SystemExit('unexpected Qt imports: ' + ', '.join(loaded))
"""

    completed = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr or completed.stdout


def test_final_code_adapters_cannot_own_process_lifecycle_directly():
    for relative_path in (
        "ide_interaction/codegen/file_runner.py",
        "ide_interaction/codegen/runtime_target.py",
    ):
        source = Path(relative_path).read_text(encoding="utf-8")
        assert "FinalCodeExecutionService(" in source
        assert "ControlledProcessSession" not in source
        assert "._host.start(" not in source
        assert "._process_host.start(" not in source
