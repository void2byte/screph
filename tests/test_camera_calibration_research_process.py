"""Real child containment around public research and native PDF extraction."""
import base64
import hashlib
from pathlib import Path

import pytest
from PySide6.QtCore import QBuffer, QIODevice, QObject
from threading import Event
from PySide6.QtGui import QPainter, QPdfWriter
from shiboken6 import delete, isValid

from camera_calibration.application import jobs as jobs_module
from camera_calibration.assistant.research_jobs import CameraPublicResearchService
from runtime.process_host import ProcessTerminalState


def _child_script(tmp_path, body, monkeypatch):
    script = tmp_path / "research_fixture.py"
    repo = Path(__file__).resolve().parents[1]
    script.write_text("import sys\nsys.path.insert(0, " + repr(str(repo)) + ")\n" + body +
        "\nfrom camera_calibration.application.worker import run_request\nraise SystemExit(run_request(sys.argv[1]))\n", encoding="utf-8")
    monkeypatch.setattr(jobs_module, "worker_command", lambda path, **_: ("-u", str(script), str(path)))


def _start_until_blocked(qtbot, monkeypatch, limit_name, outcome, marker, start, is_idle):
    """Start a job and wait until its child is inside the blocked native call.

    The child imports Qt and OpenCV first, for an unknown time on a busy computer. So only the
    tested time limit is short, and it grows when it ended the child before the call.
    """
    for seconds in ((12., 45., 150.) if outcome == "timeout" else (300.,)):
        monkeypatch.setattr(jobs_module, limit_name, seconds)
        job, run = start()
        qtbot.waitUntil(lambda: marker.exists() or is_idle(), timeout=310000)
        if marker.exists():
            return job, run
    pytest.fail("The worker did not reach its blocked call")


def test_production_research_worker_reads_pdf_and_selected_source_in_process(
    qtbot, interface_font, tmp_path, monkeypatch,
):
    buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.ReadWrite)
    writer = QPdfWriter(buffer)
    painter = QPainter(writer); painter.drawText(100,300,"Camera pixel pitch 3.45 um"); painter.end()
    del writer
    pdf = bytes(buffer.data()); buffer.close()
    body = """import base64
from ai_agent.research.transport import PublicHttpsResearchTransport
pdf = base64.b64decode(%r)
def fixture_fetch(self, url, cancelled):
    if 'duckduckgo.com' in url:
        return url, 'text/html', b'<a href="https://manufacturer.example/manual.pdf">Manual</a>'
    return url, 'application/pdf', pdf
PublicHttpsResearchTransport._fetch = fixture_fetch
""" % base64.b64encode(pdf).decode("ascii")
    _child_script(tmp_path,body,monkeypatch)
    # The worker imports Qt and OpenCV first: a busy computer must not decide this result.
    monkeypatch.setattr(jobs_module, "RESEARCH_TIMEOUT_SECONDS", 120.)
    service = CameraPublicResearchService(revision_provider=lambda: "source")
    worker_errors = []  # The service keeps only a code; the message of the child tells the cause.
    service._process_jobs.failed.connect(lambda _job, error: worker_errors.append(error))
    search = service.start("search","body model")["job_id"]
    qtbot.waitUntil(lambda: service.status(search)["terminal"], timeout=125000)
    status = service.status(search)
    assert status["state"] == "completed", (status["error_code"], worker_errors)
    document_ref = status["output"]["results"][0]["document_ref"]
    read = service.start("read",document_ref)["job_id"]
    qtbot.waitUntil(lambda: service.status(read)["terminal"], timeout=125000)
    status = service.status(read)
    assert status["state"] == "completed", (status["error_code"], worker_errors)
    assert "3.45" in status["output"]["text"]
    assert status["output"]["sha256"] == hashlib.sha256(pdf).hexdigest()
    assert status["output"]["locator"] == "pdf:page:1" and not service.is_busy
    jobs, workspace = service._process_jobs, service._workspace
    delete(service)
    qtbot.waitUntil(lambda: not isValid(jobs), timeout=15000)
    assert not workspace.exists()


@pytest.mark.parametrize("outcome", ("cancel","stale","timeout","destroy"))
def test_blocked_native_dns_is_killed_and_workspace_drains(qtbot,tmp_path,monkeypatch,outcome):
    marker = tmp_path / "dns-started"
    body = """import socket, time
from pathlib import Path
def blocked_dns(*args, **kwargs):
    Path(%r).write_text('started')
    time.sleep(600)
socket.getaddrinfo = blocked_dns
""" % str(marker)
    _child_script(tmp_path,body,monkeypatch)
    revision = ["source"]
    service = CameraPublicResearchService(revision_provider=lambda: revision[0])
    jobs, workspace = service._process_jobs, service._workspace

    def start():
        job = service.start("search","body model")["job_id"]
        return job, jobs._run

    job, run = _start_until_blocked(qtbot, monkeypatch, "RESEARCH_TIMEOUT_SECONDS", outcome, marker,
                                    start, lambda: not service.is_busy)
    if outcome == "destroy":
        delete(service)
        qtbot.waitUntil(lambda: not isValid(jobs),timeout=15000)
        assert not workspace.exists()
    else:
        if outcome == "cancel":
            service.cancel(job)
            assert service.is_busy  # Logical cancellation retains the native lease.
        elif outcome == "stale":
            revision[0] = "other-source"
            assert service.status(job)["state"] == "stale"
            assert service.is_busy
        qtbot.waitUntil(lambda: not jobs.is_running,timeout=170000)
        status = service.status(job)
        assert status["state"] == ("stale" if outcome == "stale" else "cancelled" if outcome == "cancel" else "failed")
        if outcome == "timeout":
            assert status["error_code"] == "research.worker_timeout"
        assert not service.is_busy and not status.get("output")
        delete(service)
        qtbot.waitUntil(lambda: not isValid(jobs),timeout=15000)
        assert not workspace.exists()
    receipt = run.process.wait(timeout=0)
    assert receipt.state is (ProcessTerminalState.TIMED_OUT if outcome == "timeout" else ProcessTerminalState.CANCELLED)
    assert not receipt.process_tree_cleanup_error


@pytest.mark.parametrize("outcome", ("cancel", "timeout", "destroy"))
def test_equipment_photo_native_read_is_contained_until_drain(qtbot, tmp_path, monkeypatch, outcome):
    from camera_calibration.assistant.photo_jobs import CameraEquipmentPhotoService
    marker = tmp_path / "photo-read-started"
    body = """import time
from pathlib import Path
from camera_calibration.assistant import photo_jobs
def blocked_read(*args, **kwargs):
    Path(%r).write_text('started')
    time.sleep(600)
photo_jobs.decode_equipment_photo = blocked_read
""" % str(marker)
    _child_script(tmp_path, body, monkeypatch)
    owner = QObject()
    service = CameraEquipmentPhotoService(owner)
    jobs, workspace = service.jobs, service.workspace
    terminal = []
    service.finished.connect(terminal.append)

    def start():
        terminal.clear()
        job_id = service.start(str(tmp_path / "photo.png"), ("session", "1", "source"), "equipment", Event())
        return job_id, jobs._run

    job_id, run = _start_until_blocked(qtbot, monkeypatch, "PHOTO_TIMEOUT_SECONDS", outcome, marker,
                                       start, lambda: bool(terminal) and not jobs.is_running)
    if outcome == "destroy":
        delete(owner)
    elif outcome == "cancel":
        service.cancel()
    assert service._job_id and jobs.is_running
    qtbot.waitUntil(lambda: terminal == [job_id], timeout=170000)
    if outcome != "destroy":
        delete(owner)
    qtbot.waitUntil(lambda: not isValid(jobs), timeout=15000)
    assert not workspace.exists()
    receipt = run.process.wait(timeout=0)
    assert receipt.state is (ProcessTerminalState.TIMED_OUT if outcome == "timeout" else ProcessTerminalState.CANCELLED)
    assert not receipt.process_tree_cleanup_error
