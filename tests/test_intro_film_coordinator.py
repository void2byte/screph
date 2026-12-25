"""The opening and cold startup are independent gates; cancel revokes dispatch."""
import json
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QObject, Signal, QCoreApplication
from PySide6.QtWidgets import QWidget

from application_test_lab.intro_film.coordinator import FilmCoordinator


class Controller(QObject):
    catalog_received = Signal(object)
    process_finished = Signal(int)
    report_saved = Signal(object, str)
    event_received = Signal(object)
    cancel_requested = Signal()

    def __init__(self, root):
        super().__init__()
        self.session_root, self.runs, self.launches, self.shutdowns = root, [], 0, 0
        self.report = None
        self.shutdown_exit_code = None

    def launch(self):
        self.launches += 1

    def run(self, plan, *, report_path=None):
        if plan.scenario_ids == ("experimental.intro-film-language", "selector.canvas.contract"):
            self.launches += 1
        else:
            self.runs.append(plan)

    def shutdown(self):
        self.shutdowns += 1
        if self.shutdown_exit_code is not None:
            self.process_finished.emit(self.shutdown_exit_code)


class Opening(QObject):
    completed = Signal(object)
    failed = Signal(str, str)
    dialog = None

    def __init__(self, controller):
        super().__init__()
        self.controller, self.started, self.dismissed, self.cancelled = controller, False, False, False
        self.dismiss_calls = self.cancel_calls = 0

    def start(self):
        assert self.controller.launches == 1
        self.started = True

    def dismiss(self):
        self.dismiss_calls += 1
        self.dismissed = True

    def cancel(self):
        self.cancel_calls += 1
        self.cancelled = True
        self.failed.emit("Cancelled", '{"cancelled":true}')


class Panel(QWidget):
    def __init__(self):
        super().__init__()
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        return super().close()


@pytest.fixture
def film(qtbot, tmp_path):
    panel = Panel()
    qtbot.addWidget(panel)
    panel.controller = Controller(tmp_path)
    plan = NS(scenario_ids=("native",))
    plan.validated = lambda: plan
    opening = Opening(panel.controller)
    coordinator = FilmCoordinator(panel, plan, "unused", opening=opening)
    coordinator.start()
    return coordinator, panel.controller, opening


def prepared(coordinator, controller):
    controller.catalog_received.emit({"scenarios": [{"scenario_id": "native"}]})
    controller.report_saved.emit({"status": "passed", "results": [{
        "scenario_id": "experimental.intro-film-language", "evidence": {
            "language_after": "ru_RU", "interface_label": "Язык интерфейса:",
            "ui_choice_performed": True}}]}, str(coordinator.warmup_report))
    QCoreApplication.processEvents()


@pytest.mark.parametrize("intro_first", [True, False])
def test_dispatch_waits_for_both_gates_once(film, intro_first):
    coordinator, controller, opening = film
    intro = lambda: opening.completed.emit({"end_of_media": True})
    ready = lambda: prepared(coordinator, controller)
    first, second = (intro, ready) if intro_first else (ready, intro)
    first()
    assert controller.runs == [] and not opening.dismissed
    second()
    if not intro_first:
        assert controller.runs == [] and not opening.dismissed
    QCoreApplication.processEvents()
    assert len(controller.runs) == 1 and opening.dismissed
    first()
    second()
    assert len(controller.runs) == 1


def test_cancel_between_end_of_media_and_queued_transition_revokes_dispatch(film):
    coordinator, controller, opening = film
    prepared(coordinator, controller)
    opening.completed.emit({"end_of_media": True})
    assert not opening.dismissed and not controller.runs
    controller.cancel_requested.emit()
    QCoreApplication.processEvents()
    assert coordinator.cancelled and controller.shutdowns == 1
    assert not controller.runs


def test_cancel_after_intro_revokes_late_readiness(film):
    coordinator, controller, opening = film
    opening.completed.emit({"end_of_media": True})
    coordinator.cancel()
    controller.catalog_received.emit({"scenarios": [{"scenario_id": "native"}]})
    assert controller.shutdowns == 0 and not opening.dismissed
    QCoreApplication.processEvents()
    assert controller.runs == [] and controller.shutdowns == 1
    assert opening.dismissed


def test_child_exit_during_intro_prevents_late_dispatch(film, qtbot):
    coordinator, controller, opening = film
    controller.process_finished.emit(7)
    opening.completed.emit({"end_of_media": True})
    controller.catalog_received.emit({"scenarios": [{"scenario_id": "native"}]})
    assert not controller.runs and coordinator.finished and not coordinator.cancelled
    assert coordinator.evidence["process_exit_code"] == 7
    qtbot.waitUntil(lambda: coordinator.panel.close_calls == 1)


def test_opening_close_cancels_child(film):
    coordinator, controller, opening = film
    opening.failed.emit("Cancelled", '{"cancelled":true}')
    assert coordinator.cancelled and controller.shutdowns == 0
    QCoreApplication.processEvents()
    assert coordinator.cancelled and controller.shutdowns == 1
    assert not controller.runs


def test_missing_catalog_does_not_run_other_scenarios(film):
    coordinator, controller, opening = film
    controller.catalog_received.emit({"scenarios": []})
    opening.completed.emit({"end_of_media": True})
    assert coordinator.evidence["error"] and not controller.runs
    QCoreApplication.processEvents()


def test_passed_warmup_without_language_evidence_blocks_recording(film):
    coordinator, controller, opening = film
    opening.completed.emit({"end_of_media": True})
    controller.report_saved.emit({"status": "passed"}, str(coordinator.warmup_report))
    QCoreApplication.processEvents()
    assert not controller.runs and controller.shutdowns == 1
    assert coordinator.evidence["error"] == "Film language UI evidence is missing"


def test_failed_native_report_cannot_mark_show_passed(film):
    coordinator, controller, opening = film
    prepared(coordinator, controller)
    opening.completed.emit({"end_of_media": True})
    QCoreApplication.processEvents()
    controller.report = {"status": "failed", "shutdown_status": "passed"}
    controller.report_saved.emit(controller.report, "report.json")
    QCoreApplication.processEvents()
    assert coordinator.evidence["native_report"] == "report.json"
    assert controller.shutdowns == 1
    controller.process_finished.emit(0)
    assert coordinator.evidence["status"] == "failed"


def test_ipc_cancel_while_preparing_revokes_dispatch(film):
    coordinator, controller, opening = film
    controller.cancel_requested.emit()
    opening.completed.emit({"end_of_media": True})
    prepared(coordinator, controller)
    assert coordinator.cancelled and not controller.runs and controller.shutdowns == 1


def test_native_cancellation_is_not_reported_as_failure(film):
    coordinator, controller, opening = film
    prepared(coordinator, controller)
    opening.completed.emit({"end_of_media": True})
    QCoreApplication.processEvents()
    controller.report = {"status": "cancelled", "shutdown_status": "passed"}
    controller.report_saved.emit(controller.report, "report.json")
    controller.process_finished.emit(0)
    assert coordinator.evidence["status"] == "cancelled"


@pytest.mark.parametrize("exit_timing", ["before_cleanup", "during_shutdown", "after_cleanup"])
def test_early_crash_report_defers_cleanup_and_finishes_once(film, qtbot, exit_timing):
    coordinator, controller, opening = film
    panel = coordinator.panel
    controller.report = {"status": "failed", "error": "Process crashed", "shutdown_status": "failed"}
    if exit_timing == "during_shutdown":
        controller.shutdown_exit_code = 7

    controller.report_saved.emit(controller.report, str(coordinator.warmup_report))
    persisted = json.loads(coordinator.output.read_text(encoding="utf-8"))
    assert persisted["status"] == "failed" and persisted["error"]
    assert persisted["events"][-1]["event"] == "warmup_failed"
    assert opening.cancel_calls == opening.dismiss_calls == controller.shutdowns == panel.close_calls == 0

    # Duplicate reports and late readiness/cancel must not overwrite the first
    # failure or restart presentation while cleanup is queued.
    controller.report_saved.emit(controller.report, str(coordinator.warmup_report))
    coordinator.cancel()
    opening.completed.emit({"end_of_media": True})
    controller.catalog_received.emit({"scenarios": [{"scenario_id": "native"}]})
    assert not coordinator.cancelled and not controller.runs
    if exit_timing == "before_cleanup":
        controller.process_finished.emit(7)
    elif exit_timing == "after_cleanup":
        qtbot.waitUntil(lambda: controller.shutdowns == 1)
        controller.process_finished.emit(7)
    qtbot.waitUntil(lambda: panel.close_calls == 1)

    controller.process_finished.emit(8)
    controller.report_saved.emit(controller.report, str(coordinator.warmup_report))
    QCoreApplication.processEvents()
    persisted = json.loads(coordinator.output.read_text(encoding="utf-8"))
    assert persisted["status"] == "failed" and persisted["process_exit_code"] == 7
    assert persisted["shutdown_status"] == "failed"
    assert [row["event"] for row in persisted["events"]].count("warmup_failed") == 1
    assert [row["event"] for row in persisted["events"]].count("screph_stopped") == 1
    assert opening.cancel_calls == opening.dismiss_calls == panel.close_calls == 1
    assert controller.shutdowns == (0 if exit_timing == "before_cleanup" else 1)


@pytest.mark.parametrize("exit_before_cleanup", [True, False])
def test_cancel_cleanup_and_process_exit_race_preserves_cancellation(film, qtbot, exit_before_cleanup):
    coordinator, controller, opening = film
    controller.report = {"status": "cancelled", "shutdown_status": "passed"}
    if not exit_before_cleanup:
        controller.shutdown_exit_code = 0
    coordinator.cancel()
    coordinator.cancel()
    coordinator._stop_failed("late_failure", "must not replace cancellation")
    assert controller.shutdowns == opening.cancel_calls == opening.dismiss_calls == 0
    assert json.loads(coordinator.output.read_text(encoding="utf-8"))["status"] == "cancelled"
    if exit_before_cleanup:
        controller.process_finished.emit(0)
    qtbot.waitUntil(lambda: coordinator.panel.close_calls == 1)
    controller.process_finished.emit(0)
    QCoreApplication.processEvents()
    assert coordinator.evidence["status"] == "cancelled"
    assert [row["event"] for row in coordinator.events].count("cancelled") == 1
    assert [row["event"] for row in coordinator.events].count("screph_stopped") == 1
    assert opening.cancel_calls == opening.dismiss_calls == coordinator.panel.close_calls == 1
    assert controller.shutdowns == (0 if exit_before_cleanup else 1)


def test_unexpected_exit_records_terminal_status_before_media_cleanup(film, qtbot):
    coordinator, controller, opening = film
    controller.process_finished.emit(7)
    assert coordinator.evidence["status"] == "failed"
    assert json.loads(coordinator.output.read_text(encoding="utf-8"))["process_exit_code"] == 7
    assert opening.cancel_calls == opening.dismiss_calls == coordinator.panel.close_calls == 0
    qtbot.waitUntil(lambda: coordinator.panel.close_calls == 1)
    assert opening.cancel_calls == opening.dismiss_calls == 1
    assert controller.shutdowns == 0 and not coordinator.cancelled


def test_failure_status_survives_late_shutdown_cancellation_report(film, qtbot):
    coordinator, controller, opening = film
    controller.report_saved.emit({"status": "failed"}, str(coordinator.warmup_report))
    controller.report = {"status": "cancelled", "shutdown_status": "passed"}
    controller.report_saved.emit(controller.report, str(coordinator.warmup_report))
    controller.process_finished.emit(0)
    qtbot.waitUntil(lambda: coordinator.panel.close_calls == 1)
    assert coordinator.evidence["status"] == "failed"
    assert coordinator.evidence["error"] == "Selector preparation did not pass"
    assert not coordinator.cancelled
    assert opening.cancel_calls == opening.dismiss_calls == 1


def test_experimental_speech_includes_disclosure_once(monkeypatch):
    monkeypatch.setenv("SCREPH_INTRO_FILM_EXPERIMENTS", "1")
    from experiments.intro_film.show_plan import build_plan
    from application_test_lab.intro_film.narration_assets import speech_texts
    plan = build_plan()
    texts = [text for identity in plan.scenario_ids for text in speech_texts(identity, plan.parameters[identity])]
    assert sum("Ответы агента для этого фильма записаны заранее" in text for text in texts) == 1
    assert "А сейчас попросим агента выделить бананы и не-бананы." in texts
    assert not any("Люди ведь не бананы" in text for text in texts)
    assert not any("Сохраним разметку в датасете" in text for text in texts)
