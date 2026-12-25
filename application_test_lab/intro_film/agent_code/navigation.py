"""Use existing Monaco and Final Code owners, with exact source admission."""
from pathlib import Path

from application_test_lab.applied_code_demo.navigation import AppliedCodeNavigation
from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.local_tasks import worker
from .contracts import admit, assert_unchanged, digest_file, materialize
from .evidence import verify_outputs, verify_terminal


class FilmAgentCodeNavigation(AppliedCodeNavigation):
    def __init__(self, ex):
        super().__init__(ex)
        self.admission = None
        self.source_shown = False

    def admission_arguments(self):
        return tuple(self.ex.parameters[key] for key in
                     ("recording_directory", "reviewed_source_sha256", "native_run_report")) + (self.ex.parameters.get("revalidate_project", False),)

    def recover_scene(self, surface, error):
        self.ex.set_host(self.ex.selector)

    def source(self):
        ex = self.ex
        try:
            self.admission = yield from worker(ex, lambda: admit(*self.admission_arguments()),
                operation="intro-film.agent_code_admission", timeout_seconds=90)
        except (ValueError, OSError) as error:
            raise PrerequisiteUnavailable("Запись кода не допущена к исполнению: " + str(error)) from error
        self.package = yield from worker(ex, lambda: materialize(self.admission, ex.output / "code-workspace",
            should_stop=lambda: ex.cancel_requested),
            operation="intro-film.agent_code_workspace", timeout_seconds=90)
        ex.final_evidence["recorded_code_source"] = {
            **self.admission["reply"].evidence(), "review": self.admission["review"],
            "reviewed_source_sha256": ex.parameters["reviewed_source_sha256"],
            "native_context": self.admission["native_receipt"], "workspace": str(self.package["root"]),
            "fresh_generation": False, "model_requests": 0,
            "project_copy_proof": self.package["proof"]["project"]}
        yield from self.show_file(self.package["script"])
        assert_unchanged(self.package)
        self.source_shown = True
        return [{"script_path": str(self.package["script"]),
                 "script_sha256": self.package["script_sha256"], "editor": "Monaco", "exact_text": True}]

    def revalidate(self):
        fresh = admit(*self.admission_arguments())
        if (fresh["reply"].sha256 != self.admission["reply"].sha256
                or fresh["native_receipt"] != self.admission["native_receipt"]
                or fresh["source_receipt"] != self.admission["source_receipt"]):
            raise ValueError("Recording or native input authority changed since admission")
        return assert_unchanged(self.package)

    def runtime(self):
        from application_test_lab.journeys.explorer_items_runtime import prepare_cv_runtime
        from application_test_lab.journeys.generated_code_runtime import run_generated_code
        if not self.source_shown:
            raise PrerequisiteUnavailable("Сначала требуется точный допущенный исходник в Monaco")
        ex, package = self.ex, self.package
        snapshot = self.window.codegen_widget.editor_session_controller.host.snapshot()
        if snapshot is None or snapshot.current_text != package["script"].read_text(encoding="utf-8"):
            raise ValueError("Monaco source changed before execution")
        yield from prepare_cv_runtime(ex)
        yield from worker(ex, self.revalidate, operation="intro-film.agent_code_revalidate", timeout_seconds=90)
        # TourRecording's timer continues across Final Code's yielding preflight.
        # Rebind to a visible owned host before hiding the current editor.
        ex.set_host(ex.selector)
        self.window.hide()
        arguments = ("--project", str(package["project"]), "--subject", package["subject_id"],
                     "--input", str(package["images"]), "--output", str(package["output"]))

        def on_ready(session):
            session.window.showMaximized()
            ex.set_host(session.window)
            yield from ex.presentation.point(session.window.start_button)

        runtime = yield from run_generated_code(ex, package["script"],
            expected_digest=package["script_sha256"], script_arguments=arguments,
            project_id=self.admission["context"]["project_id"],
            project_revision=self.admission["context"]["project_sha256"],
            output=ex.output / "program-runtime", timeout_seconds=180,
            on_ready=on_ready, on_close=lambda _session: ex.set_host(ex.selector))
        # Retain actual terminal evidence even if an independent output check fails.
        ex.final_evidence["code_runtime"] = runtime
        ex.final_evidence["code_terminal"] = verify_terminal(runtime)
        self.outputs = yield from worker(ex, lambda: verify_outputs(package, self.admission["inputs"]),
            operation="intro-film.agent_code_outputs", timeout_seconds=90)
        immutable = yield from worker(ex, self.revalidate,
            operation="intro-film.agent_code_postflight", timeout_seconds=90)
        ex.final_evidence.update(code_outputs=self.outputs, source_project_immutability=immutable)
        return [runtime, self.outputs]

    def csv(self):
        if self.outputs is None:
            raise PrerequisiteUnavailable("Проверенный CSV ещё не получен")
        assert_unchanged(self.package)
        if digest_file(self.outputs["csv_path"]) != self.outputs["csv_sha256"]:
            raise ValueError("CSV changed after independent verification")
        return (yield from super().csv())

    def photo(self):
        if self.outputs is None:
            raise PrerequisiteUnavailable("Проверенный contact sheet ещё не получен")
        assert_unchanged(self.package)
        if digest_file(self.outputs["annotated_path"]) != self.outputs["annotated_sha256"]:
            raise ValueError("Contact sheet changed after independent verification")
        # The shared photo implementation hides Code before importing; move the
        # recorder first, including synchronous hide/close event callbacks.
        self.ex.set_host(self.ex.selector)
        # Inherited Capture owner imports the exact generated PNG, waits for
        # committed pixels and releases only this run's source on cleanup.
        return (yield from super().photo())
