"""Controlled HTTP→CV→canonical Save→Code receipt→real safe program.

No provider or Desktop is launched. Only the Code native executor is a fixture;
the HTTP dispatcher, CV widgets/worker/publication, binding, save writer,
immutable handoff, Code mailbox and terminal receipt owner are production code.
"""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

from ai_agent.chat.contracts import AgentAttachmentContext
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import write_connection, remove_connection
from ai_agent.external.session import ExternalAgentSession, external_catalog
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
from tests.agent_observable_code_fixture import FixtureCodeReceiver
from tests.project_state_test_double import ProjectStateRecorder
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import remote, payload


def _cv_owner(commands, qtbot, tmp_path):
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.selector.domain.image_coordinates import CanvasImageContext
    from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import CanvasPixelSourceResolver
    from screen_selector.selector.application.canvas.presentations.controller import CanvasPresentationController
    from screen_selector.selector.application.canvas.presentations.roi_source_router import CanvasRoiSourceRouter
    from screen_selector.selector.application.deferred_cv_binding import DeferredCVBindingController
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.cv.panel.context_adapters import MainPanelInputPort
    from screen_selector.selector.ui.cv_panel import CVPanel
    from tests.test_selector_active_presentation_roi import _Workspace
    from screen_selector.selector.application.save_profile_service import get_default_save_profile

    canvas = commands.canvas
    settings = commands.settings
    settings.values.update({"ai_agent.context.allow_images": True,
        "ai_agent.context.default_payload_mode": "text_with_images",
        "cv.app_mode": "general", "general.simplified_mode": False,
        "codex_agent.use_desktop_ui": True})
    settings.get_all_settings = lambda: {"cv": {"app_mode": "general"}, "general": {"simplified_mode": False}}
    image = QImage(128, 96, QImage.Format.Format_RGBA8888)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillRect(16, 20, 48, 36, QColor("white"))
    painter.end()
    source_path = tmp_path / "fixture-source.png"
    assert image.save(str(source_path), "PNG")
    context = CanvasImageContext.from_image_size(width=128, height=96, capture_context={
        "source_image_ref": str(source_path), "source_image_hash": sha256(source_path.read_bytes()).hexdigest(),
        "raw_size_px": {"w": 128, "h": 96}, "capture_provenance": "controlled_external_fixture"})
    source = CanvasImageSource.from_qimage(image, context=context, source_ref=str(source_path))
    canvas.set_image_source(source)
    for element in canvas.elements_cache.values():
        element.properties["geometry_source_revision"] = canvas.geometry_source_revision_token()
        element.properties["geometry_source_size_px"] = {"w": 128, "h": 96}
    canvas.canvas_pixel_source_resolver = CanvasPixelSourceResolver(
        source_provider=lambda: canvas.image_source,
        revision_provider=lambda: (canvas.source_revision, canvas.source_revision))
    manager = DataManager(canvas)
    canvas.data_manager = manager
    manager.set_current_capture_context(context.to_capture_context())
    window = QWidget()
    qtbot.addWidget(window)
    window.settings_manager = settings
    window.canvas_controller = canvas
    window.canvas_view = canvas.canvas_view
    window.selection_manager = canvas.graph_manager
    window.data_manager = manager
    window.mark_clean = window.refresh_project_identity = lambda: None
    window.project_state = ProjectStateRecorder()
    window.mark_dirty = lambda: None
    window.update_status_bar = lambda *_: None
    window.translation_manager = SimpleNamespace(get_current_language=lambda: "en_US")
    window.action_handler = SimpleNamespace(main_window_ref=window, get_save_profile=get_default_save_profile,
        _current_program_mode=lambda: "general", _copy_guide=lambda directory, source, output_name:
            shutil.copyfile(source, Path(directory) / output_name))
    canvas.main_window_ref = window
    from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
    canvas.canvas_layer_controller = CanvasLayerController(canvas_view=canvas.canvas_view,
        canvas_controller=canvas, parent=window)
    canvas.canvas_layer_controller.project_state_changed.connect(canvas.mark_canvas_layer_state_changed)
    panel = CVPanel(window)
    qtbot.addWidget(panel)
    window.cv_panel_widget = panel
    panel.auto_recalculate_result_chk.setChecked(False)
    subject_id = next(iter(canvas.elements_cache))
    panel.current_selection_context_token = lambda: canvas.build_selection_context_token(subject_id)
    window.deferred_cv_binding = DeferredCVBindingController(window, panel)
    workspace = _Workspace()
    workspace.set_single_layout()
    presentations = CanvasPresentationController(canvas_controller=canvas, workspace=workspace)
    router = CanvasRoiSourceRouter(main_window=window, workspace=workspace, presentation_controller=presentations)
    panel.roi_source_router = router
    panel.context_ports.input = MainPanelInputPort(window, panel.execution_context)
    commands.runtime.attach("cv", panel)
    commands.runtime.settings = commands.runtime.settings_access.load()
    # Mount the panel extensions queued during construction before the first
    # HTTP call starts its deadline for dispatch on the GUI thread.
    QCoreApplication.processEvents()
    return SimpleNamespace(panel=panel, window=window, manager=manager,
        subject_id=subject_id, source_path=source_path, keep_alive=(workspace, presentations, router))


class _External:
    def __init__(self, commands, context, qtbot, tmp_path, text):
        self.commands, self.context, self.qtbot, self.text = commands, context, qtbot, text
        self.turn = 0
        self.receipts = []
        self.session = ExternalAgentSession(commands.runtime, status_provider=lambda: {"receipts": self.receipts})
        self.server = AuthenticatedLoopbackMcpServer(server_name="controlled_external_chain",
            catalog=external_catalog, call_tool=self.session.call)
        self.server.__enter__()
        self.connection = tmp_path / "private" / "connection.json"
        write_connection(self.connection, self.server.config)
        self.client = ScrephClient(self.connection)
        self.results = []
        self.session.result.connect(self.results.append)

    def call(self, kind, arguments, *, mutate=False):
        competence = self.commands.runtime.action_router.registry.get(kind).competence
        if not self.session.waiting:
            self.turn += 1
            frame = self.commands.runtime.capture_canvas_frame()
            request = replace(self.commands.request, request_id=f"external-chain-{self.turn}", text=self.text,
                invocation_context={"surface": "selector", "competence": self.context.competence}, transient_images=(frame,),
                attachment_context=AgentAttachmentContext(mode="text_with_images", allow_images=True,
                    artifact_consent_granted=True, image_refs=(frame.reference(),)))
            self.session.begin_turn(request, self.context)
            self.active = self.context.competence
        request = self.session.request
        if self.active != competence:
            switched = payload(remote(self.qtbot, lambda: self.client.call("agent.use_competence", {"competence": competence})))
            assert switched["status"] == "applied", switched
            self.active = competence
        output = payload(remote(self.qtbot, lambda: self.client.call(kind, arguments)))
        assert output["status"] == ("preview" if mutate else "applied"), (kind, output)
        if not mutate:
            return output["output"]
        self.qtbot.waitUntil(lambda: bool(self.results) and self.results[-1].request_id == request.request_id)
        proposal, = self.results[-1].proposed_actions
        candidate = ActionRequest(kind, proposal["input_payload"], self.context, confirmed=True,
            request_id=proposal["action_id"], preview_token=proposal["preview_token"])
        owned = self.commands.runtime.take_tool_preview(proposal["preview_token"], candidate,
            turn_id=request.request_id, task_id=request.request_id, context=self.context)
        assert owned is not None
        result = self.commands.runtime.apply_action(owned)
        assert result.status is ActionStatus.APPLIED, (kind, result.error_code, dict(result.output_payload))
        self.receipts.append({"kind": kind, "status": result.status.value, "output": dict(result.output_payload)})
        observed = payload(remote(self.qtbot, self.client.status))
        assert observed["request_id"] == request.request_id
        return observed["task"]["receipts"][-1]["output"]

    def close(self):
        self.session.cancel()
        self.qtbot.waitUntil(lambda: self.session._cleanup_thread is not None
            and not self.session._cleanup_thread.is_alive(), timeout=20000)
        self.server.__exit__()
        remove_connection(self.connection)


def test_external_cv_save_code_terminal_and_actual_fixture_execution(commands, qtbot, tmp_path, monkeypatch):
    from screen_selector.selector.application import project_save_flow_service as save_flow, code_tool_service
    from screen_selector.cv.deferred_binding import element_binding
    from application_test_lab.journeys.code_candidate_receipt import resolve_code_candidate
    cv = _cv_owner(commands, qtbot, tmp_path)
    # Optional agent prose/result rendering is outside this transport chain;
    # canonical writing, CV delivery freshness/materials and Code handoff are real.
    monkeypatch.setattr(save_flow, "_build_agent_documents_after_save", lambda *_: None)
    monkeypatch.setattr(save_flow, "_rebuild_result_after_save", lambda *_: None)
    monkeypatch.setattr(save_flow, "_update_project_diagnostics_after_save", lambda *_args, **_kwargs: None)
    receiver = FixtureCodeReceiver(tmp_path, monkeypatch)
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda _, *, selection=None: receiver)
    root = tmp_path / "host-output"
    root.mkdir()
    context = replace(commands.context, metadata={"delegated_output_root": str(root)})
    task = "Сохрани все ограничения.\n" * 600 + "FINAL-CONSTRAINT: execute only the safe fixture program."
    external = _External(commands, context, qtbot, tmp_path, task)
    try:
        external.call("cv.create_pipeline_draft", {"steps": ["shape_analyze"]}, mutate=True)
        inspected = external.call("cv.inspect_workflow", {})
        external.call("cv.select_method", {"method_key": "pipeline_linear",
            "expected_revision": inspected["revision"]}, mutate=True)
        inspected = external.call("cv.inspect_workflow", {})
        external.call("cv.set_input_scope", {"scope": "full_image",
            "expected_revision": inspected["revision"]}, mutate=True)
        inspected = external.call("cv.inspect_workflow", {})
        run = external.call("cv.run_current", {"expected_revision": inspected["revision"]}, mutate=True)
        qtbot.waitUntil(lambda: not cv.panel.context_ports.jobs.is_running, timeout=20000)
        status = external.call("cv.run_status", {"job_id": run["job_id"]})
        assert status["state"] == "completed", status
        evidence = external.call("cv.read_run_result", {"job_id": run["job_id"]})
        assert evidence["elements"], evidence
        objects = external.call("canvas.inspect_objects", {})
        regions = external.call("cv.apply_result_regions", {"job_id": run["job_id"],
            "expected_canvas_revision": objects["revision"], "regions": [{"candidate_kind": "element",
                "candidate_index": 0, "name": "Actual CV region"}]}, mutate=True)
        assert len(regions["created_ids"]) == 1
        inspected = external.call("cv.inspect_workflow", {})
        objects = external.call("canvas.inspect_objects", {})
        external.call("cv.assign_current_workflow", {"subject_id": cv.subject_id,
            "expected_cv_revision": inspected["revision"], "expected_canvas_revision": objects["revision"]}, mutate=True)
        binding = element_binding(commands.canvas.elements_cache[cv.subject_id])
        assert binding["pipeline"]["steps"][0]["type"] == "shape_analyze"
        objects = external.call("canvas.inspect_objects", {})
        saved = external.call("project.save_current", {"name": "controlled_cv",
            "expected_revision": objects["revision"]}, mutate=True)
        receipt = saved["saved_receipt"]
        canonical = Path(commands.canvas.current_project_file_path)
        document = json.loads(canonical.read_text(encoding="utf-8"))
        assert any(row["properties"].get("cv_compute_binding") for row in document["gui_elements"])
        saved_subject = next(row for row in document["gui_elements"] if str(row["id"]) == str(cv.subject_id))
        from screen_selector.cv.deferred_binding import validate_binding
        saved_binding = validate_binding(saved_subject["properties"]["cv_compute_binding"])
        expected_binding_hash = sha256(json.dumps(saved_binding, sort_keys=True,
            separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
        assert save_flow._cv_delivery_matches_live_project(cv.window.action_handler, str(canonical))
        assert canonical.with_name("cv_delivery.json").is_file()
        objects = external.call("canvas.inspect_objects", {})
        handoff = external.call("project.handoff_to_code", {"saved_receipt": receipt,
            "objective": task, "expected_revision": objects["revision"]}, mutate=True)
        assert handoff["adapter_profile_id"] == "screph_code"
        # Save issues a canonical-only receipt; handoff publishes the generation and
        # returns the receipt that names it. Later status calls use that one.
        assert "generation_id" not in receipt
        receipt = handoff["saved_receipt"]
        assert receipt["generation_id"]
        waiting = external.call("project.handoff_status", {"saved_receipt": receipt,
            "delivery_id": handoff["delivery_id"]})
        assert waiting["result_observed"] is False
        full_task, = receiver.prepared.bundle.resource_paths("agent_task_full_text")
        assert full_task.read_text(encoding="utf-8") == task
        program = ("import json\nfrom automation_runtime import evaluate_project_cv\n"
            f"observation = evaluate_project_cv({str(canonical)!r}, {cv.subject_id!r}, {str(cv.source_path)!r})\n"
            "assert observation.status == 'ok', observation.to_dict()\n"
            "assert observation.source_regions, observation.to_dict()\n"
            "print(json.dumps({'status': observation.status, 'binding_sha256': observation.binding_sha256, "
            "'regions': len(observation.source_regions)}))\n")
        receiver.complete_fixture_program(program)
        terminal = external.call("project.handoff_status", {"saved_receipt": receipt,
            "delivery_id": handoff["delivery_id"]})
        assert terminal["observed_state"] == "terminal" and terminal["completion_status"] == "completed"
        assert terminal["result_observed"] is True and terminal["runnable_candidate"]
        candidate = resolve_code_candidate(SimpleNamespace(runtime=commands.runtime), saved_receipt=receipt,
            observation={"kind": "project.handoff_status", **terminal})
        completed = subprocess.run([sys.executable, "-c",
            "import runpy, sys; runpy.run_path(sys.argv[1], run_name='__main__')", candidate["path"]],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True, text=True, timeout=30, check=False)
        assert completed.returncode == 0, completed.stderr
        report = json.loads(completed.stdout)
        assert report["status"] == "ok" and report["regions"] > 0
        assert report["binding_sha256"] == expected_binding_hash
        assert commands.settings.get_setting("codex_agent.use_desktop_ui") is True
    finally:
        external.close()
        cv.panel.close()
