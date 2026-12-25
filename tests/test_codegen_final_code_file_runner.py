from __future__ import annotations

import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject

from ide_interaction.codegen.file_runner import FinalCodeFileRunner
from ide_interaction.codegen.final_code_reporting import FinalCodeReportPublisher
from ide_interaction.codegen.runtime_launch import (
    build_python_final_code_launch_spec,
)
from project_core import ArtifactStore
from runtime.scenarios.store import RuntimeReportStore


def _system_python_builder(path, *, settings_manager, environment_source):
    return build_python_final_code_launch_spec(
        path,
        python_command=(sys.executable,),
        environment_source=environment_source,
    )


def test_codegen_has_no_unmanaged_python_runner_path():
    source = Path("ide_interaction/codegen/file_runner.py").read_text(
        encoding="utf-8"
    )

    assert "PythonFileRunner" not in source
    assert "run_python_file" not in source
    assert "subprocess.Popen" not in source
    assert "skip_preflight" not in source


def test_final_code_runner_streams_on_qt_thread_and_publishes_receipt(
    qtbot,
    tmp_path,
):
    script = tmp_path / "stream.py"
    script.write_text(
        "import sys\nprint('stdout-ready', flush=True)\n"
        "print('stderr-ready', file=sys.stderr, flush=True)\n",
        encoding="utf-8",
    )
    owner = QObject()
    main_thread = threading.get_ident()
    logs: list[tuple[int, str]] = []
    statuses: list[tuple[int, str, str]] = []
    summaries: list[tuple[int, dict[str, object]]] = []
    runner = FinalCodeFileRunner(
        parent=owner,
        append_runtime_log=lambda text: logs.append((threading.get_ident(), text)),
        set_status=lambda text, color: statuses.append(
            (threading.get_ident(), text, color)
        ),
        set_summary=lambda summary: summaries.append(
            (threading.get_ident(), summary)
        ),
        launch_spec_builder=_system_python_builder,
    )

    runner.launch(script)

    qtbot.waitUntil(lambda: not runner.is_running(), timeout=10_000)
    qtbot.waitUntil(
        lambda: any("stdout-ready" in text for _, text in logs)
        and any("stderr-ready" in text for _, text in logs)
        and bool(summaries),
        timeout=5_000,
    )

    history = runner.recent_history_entries()
    assert history[-1]["state"] == "completed"
    assert history[-1]["subject_digest"].startswith("sha256:")
    assert history[-1]["process_tree_cleanup"]
    assert summaries[-1][1]["state"] == "completed"
    assert all(thread_id == main_thread for thread_id, _ in logs)
    assert all(thread_id == main_thread for thread_id, _, _ in statuses)
    assert all(thread_id == main_thread for thread_id, _ in summaries)


def test_final_code_runner_projects_durable_preview_report(qtbot, tmp_path):
    script = tmp_path / "reported_preview.py"
    script.write_text("print('preview-report')\n", encoding="utf-8")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    report_store = RuntimeReportStore(artifacts)
    logs: list[str] = []
    summaries: list[dict[str, object]] = []
    runner = FinalCodeFileRunner(
        append_runtime_log=logs.append,
        set_summary=summaries.append,
        report_publisher=FinalCodeReportPublisher(report_store),
        launch_spec_builder=_system_python_builder,
    )

    runner.launch(script)
    qtbot.waitUntil(
        lambda: bool(runner.recent_history_entries()),
        timeout=10_000,
    )
    qtbot.waitUntil(lambda: bool(summaries), timeout=5_000)
    history = runner.recent_history_entries()[-1]

    assert history["state"] == "completed"
    assert history["report_status"] == "preview_only"
    assert history["report_digest"].startswith("sha256:")
    document = artifacts.load_json(history["report_artifact_id"])
    assert document["report_id"] == history["report_id"]
    assert document["status"] == "preview_only"
    assert summaries[-1]["metrics"]["report_status"] == "preview_only"
    assert any("status=preview_only" in entry for entry in logs)


def test_final_code_runner_stop_waits_for_terminal_cleanup_receipt(qtbot, tmp_path):
    script = tmp_path / "long_running.py"
    script.write_text(
        "import time\nprint('started', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    owner = QObject()
    runner = FinalCodeFileRunner(
        parent=owner,
        launch_spec_builder=_system_python_builder,
    )

    runner.launch(script)
    qtbot.waitUntil(
        lambda: "started" in runner.last_log_tail(max_chars=1000),
        timeout=10_000,
    )
    assert runner.stop()
    assert runner.is_running()

    qtbot.waitUntil(lambda: not runner.is_running(), timeout=15_000)

    receipt = runner.recent_history_entries()[-1]
    assert receipt["state"] == "cancelled"
    assert receipt["stop_requested"] is True
    assert receipt["process_tree_cleanup"]
    assert receipt["process_tree_cleanup_error"] == ""


def test_final_code_runner_close_joins_terminal_cleanup_receipt(tmp_path):
    script = tmp_path / "close.py"
    script.write_text(
        "import time\nprint('ready', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    runner = FinalCodeFileRunner(
        launch_spec_builder=_system_python_builder,
    )

    runner.launch(script)
    pause = threading.Event()
    for _ in range(200):
        if "ready" in runner.last_log_tail(max_chars=1000):
            break
        pause.wait(0.01)

    assert "ready" in runner.last_log_tail(max_chars=1000)
    assert runner.close(timeout_seconds=10)
    assert not runner.is_running()
    receipt = runner.recent_history_entries()[-1]
    assert receipt["state"] == "cancelled"
    assert receipt["process_tree_cleanup"]


def test_final_code_runner_restart_rebuilds_exact_subject(qtbot, tmp_path):
    script = tmp_path / "restart.py"
    script.write_text("print('revision-one', flush=True)\n", encoding="utf-8")
    owner = QObject()
    runner = FinalCodeFileRunner(
        parent=owner,
        launch_spec_builder=_system_python_builder,
    )

    runner.launch(script)
    qtbot.waitUntil(
        lambda: len(runner.recent_history_entries()) == 1,
        timeout=10_000,
    )
    first_digest = runner.recent_history_entries()[0]["subject_digest"]
    script.write_text("print('revision-two', flush=True)\n", encoding="utf-8")

    assert runner.restart()
    qtbot.waitUntil(
        lambda: len(runner.recent_history_entries()) == 2,
        timeout=10_000,
    )

    history = runner.recent_history_entries()
    assert history[-1]["state"] == "completed"
    assert history[-1]["subject_digest"] != first_digest
    assert "revision-two" in runner.last_log_tail(max_chars=1000)


def test_final_code_runner_can_cancel_background_preflight_before_process_start(
    qtbot,
    tmp_path,
):
    script = tmp_path / "blocked.py"
    script.write_text("print('must-not-run')\n", encoding="utf-8")
    entered = threading.Event()
    release = threading.Event()
    builder_threads: list[int] = []

    def blocking_builder(path, *, settings_manager, environment_source):
        builder_threads.append(threading.get_ident())
        entered.set()
        assert release.wait(timeout=5)
        return _system_python_builder(
            path,
            settings_manager=settings_manager,
            environment_source=environment_source,
        )

    class FailingHost:
        def start(self, *args, **kwargs):
            raise AssertionError("cancelled preflight must not create a process")

    owner = QObject()
    runner = FinalCodeFileRunner(
        parent=owner,
        process_host=FailingHost(),
        launch_spec_builder=blocking_builder,
    )
    caller_thread = threading.get_ident()

    runner.launch(script)
    assert entered.wait(timeout=2)
    assert len(builder_threads) == 1
    assert builder_threads[0] != caller_thread
    runner.replace(script)
    assert runner.stop()
    release.set()

    qtbot.waitUntil(lambda: not runner.is_running(), timeout=5_000)
    assert runner.recent_history_entries()[-1]["state"] == "cancelled"
    assert len(builder_threads) == 1


def test_final_code_runner_projects_process_creation_failure(qtbot, tmp_path):
    script = tmp_path / "creation_failure.py"
    script.write_text("print('never')\n", encoding="utf-8")
    summaries: list[dict[str, object]] = []

    class BrokenHost:
        def start(self, *args, **kwargs):
            raise OSError("synthetic creation failure")

    owner = QObject()
    runner = FinalCodeFileRunner(
        parent=owner,
        process_host=BrokenHost(),
        set_summary=summaries.append,
        launch_spec_builder=_system_python_builder,
    )

    runner.launch(script)
    qtbot.waitUntil(lambda: not runner.is_running(), timeout=5_000)
    qtbot.waitUntil(lambda: bool(summaries), timeout=5_000)

    history = runner.recent_history_entries()
    assert history[-1]["state"] == "failed"
    assert "synthetic creation failure" in history[-1]["error"]
    assert summaries[-1]["state"] == "failed"
    assert summaries[-1]["error_count"] == 1
