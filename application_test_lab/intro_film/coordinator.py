"""Play the opening while the existing Test Lab starts its managed Screph."""
from time import monotonic
import json

from PySide6.QtCore import QObject, QTimer
from application_test_lab.reports import write_document
from .opening import OpeningExecution


class FilmCoordinator(QObject):
    def __init__(self, panel, plan, manifest, *, opening=None):
        super().__init__(panel)
        self.panel, self.controller, self.plan = panel, panel.controller, plan.validated()
        from .language import film_locale
        self.locale = film_locale(self.plan)
        self.started = self.dispatched = self.cancelled = self.opening_finished = self.ready = False
        self.finished = False
        self._closing = False
        self._cleanup_queued = self._cleanup_done = self._panel_close_queued = False
        self.started_at = None
        self.events = []
        self.evidence = {"format": "screph.intro-film.show.v1", "events": self.events,
                         "explorer_automation_performed": False, "annotation_dataset_imported": False}
        self.output = self.controller.session_root / "film-show.json"
        self.warmup_report = self.controller.session_root / "warmup-report.json"
        self.opening = opening or OpeningExecution(media_manifest=manifest,
            output_directory=self.controller.session_root / "opening", hold_last_frame=True, parent=panel)
        self.opening.completed.connect(self._opening_done)
        self.opening.failed.connect(self._opening_failed)
        self.controller.catalog_received.connect(self._catalog)
        self.controller.process_finished.connect(self._process_finished)
        self.controller.report_saved.connect(self._report_saved)
        self.controller.cancel_requested.connect(self._controller_cancel)

    def _record(self, event, **fields):
        self.events.append(dict(event=event, seconds=round(monotonic() - self.started_at, 3), **fields))
        write_document(self.output, self.evidence)

    def start(self):
        if self.started:
            return
        self.started, self.started_at = True, monotonic()
        self._record("plan_prepared", scenario_ids=list(self.plan.scenario_ids))
        try:
            # Starting the real application is the first action. No narration,
            # rendering or asset generation sits in front of its cold start.
            from application_test_lab.plans import RunPlan
            from .language import SCENARIO_ID
            self.controller.run(RunPlan((SCENARIO_ID, "selector.canvas.contract"),
                                parameters={SCENARIO_ID: {"narration_locale": self.locale}},
                                stop_on_failure=True),
                                report_path=self.warmup_report)
            if self.cancelled or self.finished or self._closing:
                return
            self._record("screph_launch_requested")
            self.opening.start()
            dialog = self.opening.dialog
            if dialog is not None:
                dialog.cancelled.connect(self.cancel)
                dialog.stop_button.clicked.connect(self.cancel)
            self._record("opening_started")
        except Exception as error:
            self._stop_failed("launch_failed", str(error))

    def _catalog(self, payload):
        if self.cancelled or self.finished or self.dispatched or self._closing:
            return
        available = {item.get("scenario_id") for item in payload.get("scenarios", ())}
        if set(self.plan.scenario_ids).difference(available):
            self._stop_failed("catalog_missing_scenarios", "Live film routes are unavailable")
            return
        self._record("screph_connected")

    def _opening_done(self, evidence):
        if self.cancelled or self.finished or self._closing:
            return
        self.evidence["opening"] = evidence
        self.opening_finished = True
        self._record("opening_completed", application_ready=self.ready)
        # EndOfMedia is emitted inside Qt multimedia delivery. Stopping or
        # detaching the player there can deadlock its native worker.
        QTimer.singleShot(0, self._dispatch)

    def _opening_failed(self, message, details):
        if self.finished or self._closing:
            return
        try:
            evidence = json.loads(details)
        except (ValueError, TypeError):
            evidence = {}
        self.evidence["opening"] = dict(evidence, error=message, status="failed")
        if self.cancelled or evidence.get("cancelled"):
            self.cancel()
            return
        from application_test_lab.demo_errors import DemonstrationErrorDialog
        self._record("opening_failed", error=message)
        self.notice = DemonstrationErrorDialog(self.tr("История проекта"), message, self.panel)
        self.notice.show()
        QTimer.singleShot(3000, self._skip_opening)

    def _skip_opening(self):
        self.notice.close()
        if not self.cancelled and not self.finished and not self._closing:
            self.opening_finished = True
            self._dispatch()

    def _dispatch(self):
        if self.cancelled or self.finished or self.dispatched or self._closing or not (self.ready and self.opening_finished):
            return
        self.dispatched = True
        self.opening.dismiss()
        try:
            self._record("native_plan_dispatched")
            self.controller.run(self.plan, report_path=self.controller.session_root / "native-report.json")
        except Exception as error:
            self._stop_failed("dispatch_failed", str(error))

    def _controller_cancel(self):
        if not self.dispatched and not self._closing:
            self.cancel()

    def _report_saved(self, report, path):
        if self.cancelled or self.finished or self._closing:
            return
        if str(path) == str(self.warmup_report):
            if self.ready or self.dispatched:
                return
            self.evidence["warmup_report"] = str(path)
            self.evidence["film_locale"] = self.locale
            self.evidence["language_preparation"] = next((row.get("evidence", {})
                for row in report.get("results", ())
                if row.get("scenario_id") == "experimental.intro-film-language"), {})
            if report.get("status") != "passed":
                if report.get("status") == "cancelled":
                    self.cancel()
                else:
                    self._stop_failed("warmup_failed", "Selector preparation did not pass")
                return
            language = self.evidence["language_preparation"]
            from .language import UI_LANGUAGES, LABELS
            requested = UI_LANGUAGES[self.locale]
            if (language.get("language_after") != requested
                    or language.get("interface_label") != LABELS[requested]
                    or language.get("ui_choice_performed") is not True):
                self._stop_failed("language_preparation_failed", "Film language UI evidence is missing")
                return
            self.ready = True
            self._record("screph_ready", selector_prepared=True)
            # Let _complete_report finish updating its controller state first.
            QTimer.singleShot(0, self._dispatch)
            return
        if not self.dispatched or self._closing:
            return
        self._closing = True
        self.evidence["native_report"] = str(path)
        self.evidence["native_status"] = report.get("status", "unknown")
        from .story_evidence import coverage
        try:
            self.evidence.update(coverage(report))
        except ValueError as error:
            self.evidence["error"] = str(error)
        self._record("native_plan_finished")
        QTimer.singleShot(0, self.controller.shutdown)

    def _stop_failed(self, event, error):
        if self._closing or self.finished:
            return
        self._closing = True
        self.evidence["error"] = error
        self.evidence["status"] = "failed"
        self._record(event, error=error)
        self._queue_cleanup()

    def cancel(self):
        if self.cancelled or self.finished or self._closing:
            return
        self.cancelled = True
        self._closing = True
        self.evidence["status"] = "cancelled"
        self._record("cancelled")
        self._queue_cleanup()

    def _queue_cleanup(self):
        if self._cleanup_done or self._cleanup_queued:
            return
        self._cleanup_queued = True
        # A failed report can be delivered inside QProcess.errorOccurred.
        # Return to Qt before stopping/detaching the multimedia player.
        QTimer.singleShot(0, self._cleanup)

    def _cleanup(self):
        if self._cleanup_done:
            return
        self._cleanup_queued = False
        self._cleanup_done = True
        self.opening.cancel()
        self.opening.dismiss()
        if not self.finished:
            self.controller.shutdown()
        # shutdown() may synchronously emit process_finished; both paths use
        # the same one-shot panel-close owner.
        if self.finished:
            self._queue_panel_close()

    def _queue_panel_close(self):
        if not self._panel_close_queued:
            self._panel_close_queued = True
            QTimer.singleShot(0, self.panel.close)

    def _process_finished(self, exit_code):
        if not self.started or self.finished:
            return
        self.finished = True
        cleanup_required = not self._closing or self._cleanup_queued
        self.evidence["process_exit_code"] = exit_code
        report = self.controller.report or {}
        self.evidence["shutdown_status"] = report.get("shutdown_status", "unknown")
        verified = (exit_code == 0 and report.get("status") == "passed"
                    and report.get("shutdown_status") == "passed"
                    and not self.evidence.get("error")
                    and not self.evidence.get("opening", {}).get("error"))
        cancelled = self.cancelled or (report.get("status") == "cancelled"
                                      and self.evidence.get("status") != "failed")
        self.evidence["status"] = "cancelled" if cancelled else "passed" if verified else "failed"
        self._record("screph_stopped", exit_code=exit_code)
        if cleanup_required:
            self._queue_cleanup()
        else:
            self._queue_panel_close()
