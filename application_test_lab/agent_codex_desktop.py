"""Operator-assisted live Screph → Desktop → reviewed Canvas → fresh read."""
from time import monotonic
from threading import Lock
import hashlib

from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from .agent_codex_desktop_evidence import DesktopCallEvidence, verify_desktop_flow
from .journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from .reports import write_document


SCENARIO_ID = "agent.codex-desktop.external"


class DesktopDeadlines:
    """Finite operator waits never consume or refresh the model-work budget."""

    def __init__(self, *, startup_seconds, model_seconds, review_seconds, clock=monotonic):
        self.clock = clock
        self.started = clock()
        self.startup_seconds, self.model_seconds, self.review_seconds = startup_seconds, model_seconds, review_seconds
        self.total_deadline = self.started + startup_seconds + model_seconds + review_seconds
        self.first_call = self.review_started = None
        self.review_elapsed = 0
        self.review_used = False
        self.postqualification_deadline = None
        self.postqualification_seconds = 0
        self._lock = Lock()

    def observe_call_started(self):
        # Called by the real transport callback, never by a timer/heartbeat.
        with self._lock:
            if self.first_call is None:
                self.first_call = self.clock()

    def begin_review(self):
        with self._lock:
            if self.first_call is None or self.review_used:
                raise RuntimeError("Desktop review boundary is unavailable or already consumed")
            self.review_used = True
            self.review_started = self.clock()

    def end_review(self):
        with self._lock:
            if self.review_started is None:
                raise RuntimeError("Desktop review was not started")
            self.review_elapsed = self.clock() - self.review_started
            self.review_started = None

    def begin_postqualification(self):
        """After verified model completion, allow one finite non-model stage."""
        with self._lock:
            if self.postqualification_deadline is not None:
                raise RuntimeError("Desktop postqualification already started")
            now = self.clock()
            stage, remaining = self._state(now)
            if self.first_call is None or self.review_started is not None:
                raise RuntimeError("Desktop model work has not completed")
            if min(remaining, self.total_deadline - now) <= 0:
                raise TimeoutError(f"Codex Desktop {stage} deadline exceeded")
            # Stop A, create/reopen B, bounded stdio probe and the 60 s evidence
            # hold have local waits totalling at most 170 s. This budget never
            # admits another model turn or refreshes the primary model limit.
            self.postqualification_seconds = 180
            self.postqualification_deadline = now + self.postqualification_seconds

    def _state(self, now):
        if self.postqualification_deadline is not None:
            return "postqualification", self.postqualification_deadline - now
        if self.first_call is None or self.first_call > self.started + self.startup_seconds:
            return "operator_startup", self.started + self.startup_seconds - now
        if self.review_started is not None:
            return "operator_review", self.review_seconds - (now - self.review_started)
        return "model_work", self.model_seconds - (now - self.first_call - self.review_elapsed)

    def remaining(self):
        with self._lock:
            now = self.clock()
            stage, remaining = self._state(now)
            if self.postqualification_deadline is None:
                remaining = min(remaining, self.total_deadline - now)
            if remaining <= 0:
                raise TimeoutError(f"Codex Desktop {stage} deadline exceeded")
            return remaining

    def total_remaining(self):
        self.remaining()
        deadline = self.total_deadline if self.postqualification_deadline is None else self.postqualification_deadline
        return max(0, deadline - self.clock())

    def snapshot(self):
        with self._lock:
            now = self.clock()
            stage, remaining = self._state(now)
            deadline = self.total_deadline if self.postqualification_deadline is None else self.postqualification_deadline
            return {"stage": stage, "stage_remaining_seconds": round(max(0, remaining), 2),
                    "total_remaining_seconds": round(max(0, deadline - now), 2),
                    "first_transport_call_observed": self.first_call is not None,
                    "model_work_limit_seconds": self.model_seconds,
                    "operator_startup_limit_seconds": self.startup_seconds,
                    "operator_review_limit_seconds": self.review_seconds,
                    "postqualification_limit_seconds": self.postqualification_seconds}


class _TimedCallEvidence(DesktopCallEvidence):
    def __init__(self, target_id, deadlines):
        super().__init__(target_id)
        self.deadlines = deadlines

    def attach(self, session):
        server = session.server
        if server is None:
            return False
        with server._state:
            if not super().attach(session):
                return False
            observed = server._call_callback

            def timed_call(name, arguments):
                self.deadlines.observe_call_started()
                return observed(name, arguments)

            server._call_callback = timed_call
        return True


def task_prompt(target_id):
    # Ordinary user intent, not a test-specific MCP/continuation recipe. Initial
    # and expected coordinates exist only in the host evaluator.
    return (
        f"Прочитай актуальный выбранный объект Canvas с id {target_id}. "
        "Перемести только этот объект на 3 пикселя вправо и 4 пикселя вниз, "
        "после моего подтверждения в Screph. Затем снова прочитай его фактическую "
        "геометрию после изменения и верни только JSON с ключами object_id (строка), bbox "
        "(x, y, w, h) и request_id текущего запроса Screph. "
        "Другие объекты и настройки не меняй."
    )


class CodexDesktopExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=SCENARIO_ID, parameters=parameters,
                         journey=_journey, parent=parent)
        self.window = None
        self.session = None
        self.observer = None
        self.first_request = self.continued_request = ""
        self._stop_deadline = None
        self._finish_outcome = None
        self._checkpoint_label = ""
        self._last_checkpoint = 0
        self._shared_followup = False
        self.shared_probe = None

    def start(self):
        if not self.parameters["allow_external_desktop"] or QApplication.platformName() != "windows":
            self.blocked.emit(QCoreApplication.translate("ApplicationTestLabCatalog", "Нужны явный допуск Codex Desktop и видимая Windows-сессия."), "")
            return
        self.deadlines = DesktopDeadlines(startup_seconds=self.parameters["operator_startup_seconds"],
            model_seconds=self.parameters["timeout_seconds"], review_seconds=self.parameters["operator_review_seconds"])
        super().start()

    def remaining(self):
        return self.deadlines.remaining()

    def checkpoint(self, label, *, force=True):
        if not force and monotonic() - self._last_checkpoint < 1:
            return
        self._last_checkpoint = monotonic()
        self._checkpoint_label = label
        window = self.window
        rows = self.observer.snapshot() if self.observer is not None else []
        safe = {"format": "screph.codex-desktop-live.v1", "checkpoint": label,
            "scenario_id": SCENARIO_ID, "operator_assisted": True,
            "task_case": getattr(self, "parameters", {}).get("task_case", "canvas_move"),
            "model_usage": "external_desktop_unmetered", "calls": rows,
            "first_request_id": self.first_request, "continued_request_id": self.continued_request,
            "task_phase": window._task_state.phase if window is not None else "preparing",
            "deadlines": self.deadlines.snapshot(),
            "pre_review_unchanged": getattr(self, "pre_review_unchanged", None),
            "owner_receipt": getattr(self, "owner_receipt", None)}
        path = self.output / "checkpoint.json"
        write_document(path, safe)
        self.final_evidence.update(checkpoint_path=str(path), **safe)
        if force:
            self.progress.emit(30 if not self.continued_request else 75, label)

    def observe_transport(self):
        if self._shared_followup:
            return False
        if self.window is None:
            return False
        session = self.window._chat_execution.external
        if session is None:
            return False
        if self.session is not None and session is not self.session:
            raise AssertionError("Desktop lease unexpectedly replaced instead of continued")
        if self.session is None:
            if not self.observer.attach(session):
                return False
            self.session = session
            self.connection_path = session.bundle.connection_path
            self.first_request = session.request.request_id
            bundle = session.bundle
            self.final_evidence["desktop_handoff"] = {
                "workspace": str(bundle.workspace), "connection_id": bundle.connection_id,
                "handoff_path": str(bundle.instructions_path), "task_path": str(bundle.prompt_path),
                "task_sha256": hashlib.sha256(bundle.prompt_path.read_bytes()).hexdigest(),
                "handoff_sha256": hashlib.sha256(bundle.instructions_path.read_bytes()).hexdigest()}
            self.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Codex Desktop открыт: оператор нажимает Send в полученном черновике."))
        request_id = session.request.request_id
        if request_id != self.first_request:
            self.continued_request = request_id
        return True

    def _advance(self):
        if self.done or self._stop_deadline is not None:
            return
        try:
            self.remaining()
            if self.window is not None:
                self.observe_transport()
                self.checkpoint(self._checkpoint_label, force=False)
        except Exception as error:
            self._finish(str(error))
            return
        super()._advance()

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        if self.window is not None and self._stop_deadline is None:
            if self.shared_probe is not None:
                self.shared_probe.cancel()
            self._finish_outcome = error, details, blocked
            self._stop_deadline = monotonic() + 20
            self.final_evidence["terminal_phase_before_stop"] = self.window._task_state.phase
            self.timer.stop()
            active_session = self.window._chat_execution.external
            if active_session is not None:
                # A second handoff can exist before second_ready's first poll.
                # Capture the actual owner before stop_task clears that slot.
                self.session = active_session
                bundle = getattr(self.session, "bundle", None)
                if bundle is not None:
                    self.connection_path = bundle.connection_path
            try:
                self.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Остановка: отзыв внешнего подключения перед восстановлением Canvas."))
            except Exception as checkpoint_error:
                # Report-writing failure must not interrupt lease revocation,
                # callback drain or the ordinary fixture restoration below.
                self.final_evidence["checkpoint_error_type"] = type(checkpoint_error).__name__
                error = (error + "; cleanup checkpoint failed: " + type(checkpoint_error).__name__).lstrip("; ")
                self._finish_outcome = error, details, False
            finally:
                self.window.stop_task()
        if self._stop_deadline is not None:
            session = self.session
            thread = getattr(session, "_cleanup_thread", None)
            drained = session is None or (session.closed.is_set() and thread is not None and not thread.is_alive())
            probe_drained = self.shared_probe is None or self.shared_probe.done.is_set()
            drained = drained and probe_drained
            # A stopped launcher may publish its bundle while cleanup joins it.
            # Read that exact owner's bundle again on every cleanup poll.
            bundle = getattr(session, "bundle", None)
            revoked = bundle is None or not bundle.connection_path.exists()
            registration_revoked = bundle is None or not bundle.registration_path.exists()
            if not (drained and revoked and registration_revoked) and monotonic() < self._stop_deadline:
                QTimer.singleShot(50, lambda: self._finish(error, details, blocked=blocked))
                return
            error, details, blocked = self._finish_outcome
            self.final_evidence["external_cleanup"] = {"drained": drained, "connection_revoked": revoked,
                "desktop_closed_by_scenario": False, "shared_stdio_drained": probe_drained,
                "registration_revoked": registration_revoked}
            if not (drained and revoked and registration_revoked):
                self.context.session_tainted = True
                error = (error + "; external session did not drain before fixture restoration").lstrip("; ")
                blocked = False
            if isValid(self.window):
                self.window.close()
        super()._finish(error, details, blocked=blocked)


def _bbox(ex):
    return ex.scene.frame(ex.target).geometry_v1.bounds.to_bbox_payload()


def _journey(ex):
    if getattr(ex, "parameters", {}).get("task_case", "canvas_move") != "canvas_move":
        from .agent_codex_desktop_cases import inspection_journey
        yield from inspection_journey(ex)
        return
    yield from prepare_agent_launcher(ex)
    ex.target = ex.scene.add("ordinary", (80, 70, 160, 130), name="Desktop Canvas qualification")
    ex.scene.click(100, 90)
    ex.before = _bbox(ex)
    ex.expected = {**ex.before, "x": ex.before["x"] + 3, "y": ex.before["y"] + 4}
    yield from open_fresh_agent(ex)
    yield from begin_desktop_handoff(ex, task_prompt(ex.target.id))
    yield from _canvas_move(ex)


def prepare_agent_launcher(ex):
    # A fresh managed workspace keeps the external user's scope exactly one
    # disposable object; never clear arbitrary existing authored objects.
    if ex.canvas.elements_map or ex.canvas.features_map or ex.canvas.edges_map:
        raise PrerequisiteUnavailable(QCoreApplication.translate("ApplicationTestLabCatalog", "Сценарий требует пустой Canvas в новой управляемой сессии Lab."))
    previous = getattr(ex.selector, "ai_agent_workspace", None)
    # Ordinary close keeps the cached QWidget. A closed idle owner is reusable;
    # a user's visible workspace or an undrained lease is never ours to replace.
    if previous is not None and isValid(previous) and (
            previous.isVisible() or previous.is_chat_busy() or previous._chat_execution.external is not None):
        raise PrerequisiteUnavailable(QCoreApplication.translate("ApplicationTestLabCatalog", "Закройте прежнее окно Агента и дождитесь отзыва его подключения."))
    ex.preserve_setting("ai_agent.agent.execution_surface", "embedded")
    ex.audit.watch("agent_enabled_preference", lambda: ex.selector.settings_manager.get_setting("ai_agent.enabled"))
    ex.preserve_setting("ai_agent.enabled", True)
    yield ex.wait(ex.selector.agents_button.isVisible,
                  QCoreApplication.translate("ApplicationTestLabCatalog", "В шапке окна разметки видна кнопка «Агенты»."), min(20, ex.remaining()))


def open_fresh_agent(ex):
    QTest.mouseClick(ex.selector.agents_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: getattr(ex.selector, "ai_agent_workspace", None) is not None,
                  QCoreApplication.translate("ApplicationTestLabCatalog", "Кнопка открыла окно «Агенты»."), min(20, ex.remaining()))
    ex.window = window = ex.selector.ai_agent_workspace
    if window.is_chat_busy() or window._chat_execution.external is not None:
        raise AssertionError("Agent window unexpectedly contains an active task")
    previous_conversation = window.store.session_id
    window.conversations.new()
    yield ex.wait(lambda: window.store.session_id != previous_conversation and not window.is_chat_busy(),
                  QCoreApplication.translate("ApplicationTestLabCatalog", "Создан новый диалог Screph перед передачей в Desktop."), min(10, ex.remaining()))
    if window.store.load_messages(limit=1):
        raise AssertionError("New Desktop task inherited conversation messages")
    ex.final_evidence["fresh_conversation"] = {
        "previous_session_id": previous_conversation, "session_id": window.store.session_id,
        "empty_history": True}
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))


def begin_desktop_handoff(ex, prompt):
    window = ex.window
    window.views.task_edit.setPlainText(prompt)
    ex.observer = _TimedCallEvidence(getattr(getattr(ex, "target", None), "id", ""), ex.deadlines)
    ex.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Черновик готов: штатная кнопка «Перейти в Codex»."))
    button = window.views.codex_desktop_btn
    if not button.isVisible() or not button.isEnabled():
        raise AssertionError("Codex Desktop UI button is unavailable")
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    yield ex.wait(ex.observe_transport, QCoreApplication.translate("ApplicationTestLabCatalog", "Реальное внешнее подключение готово; ожидается Desktop Send."), min(45, ex.remaining()))


def _canvas_move(ex):
    window = ex.window
    initial_index = ex.selector.project_undo_service.stack.index()

    def proposed():
        ex.remaining()
        if _bbox(ex) != ex.before or ex.selector.project_undo_service.stack.index() != initial_index:
            raise AssertionError("Canvas changed before operator review")
        if window._task_state.phase in {"blocked", "failed", "cancelled", "completed"}:
            raise AssertionError("Desktop task ended before its reviewed move proposal")
        pending = window._task_state.pending_action_ids
        if window._task_state.phase != "awaiting_confirmation" or not pending:
            return False
        proposals = ex.session.service.proposals
        if len(proposals) != 1 or proposals[0]["kind"] != "canvas.move_objects":
            raise AssertionError("Desktop proposed a different action than the requested one-object move")
        values = proposals[0]["input_payload"]
        if (values.get("targets") != [{"object_kind": "element", "id": ex.target.id}]
                or values.get("dx") != 3 or values.get("dy") != 4 or values.get("include_contents", False)):
            raise AssertionError("Move proposal differs from the requested target/delta")
        ex.pre_review_unchanged = True
        return True

    yield ex.wait(proposed, QCoreApplication.translate("ApplicationTestLabCatalog", "Desktop подготовил одно предложение; до подтверждения Canvas не изменён."), ex.deadlines.total_remaining())
    ex.deadlines.begin_review()
    ex.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Оператор: проверьте и подтвердите перемещение в карточке Screph."))

    def reviewed():
        ex.remaining()
        decisions = window._task_state.decisions
        if not decisions:
            if _bbox(ex) != ex.before:
                raise AssertionError("Geometry changed without a recorded owner review decision")
            return False
        if len(decisions) != 1 or decisions[0]["decision"] != "approved" or decisions[0]["status"] != "applied":
            raise AssertionError("Move review did not return an applied owner receipt")
        if _bbox(ex) != ex.expected:
            raise AssertionError("Actual geometry does not match the reviewed delta")
        ex.owner_receipt = {key: decisions[0][key] for key in ("kind", "decision", "status", "output")}
        return True

    yield ex.wait(reviewed, QCoreApplication.translate("ApplicationTestLabCatalog", "Подтверждение пользователя вернуло настоящий owner receipt."), ex.deadlines.total_remaining())
    ex.deadlines.end_review()
    ex.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Ожидание штатного continuation: новый request_id и повторное чтение Desktop."))

    def finished():
        ex.remaining()
        ex.observe_transport()
        if _bbox(ex) != ex.expected:
            raise AssertionError("Canvas changed after the single approved move")
        if window._task_state.phase in {"failed", "blocked", "cancelled"}:
            raise AssertionError("Continuation stopped before a fresh geometry read and finish")
        return (window._task_state.phase == "completed" and
                any(row["name"] == "screph_finish" for row in ex.observer.snapshot()))

    yield ex.wait(finished, QCoreApplication.translate("ApplicationTestLabCatalog", "Тот же Desktop turn завершил новый запрос Screph после повторного чтения."), ex.deadlines.total_remaining())
    rows = ex.observer.snapshot()
    assert not ex.observer.overflow, "External call evidence limit exceeded"
    verify_desktop_flow(rows, target_id=ex.target.id, before=ex.before, after=_bbox(ex),
                        first_request=ex.first_request, continued_request=ex.continued_request)
    ex.check("Reviewed Canvas geometry", ex.expected, _bbox(ex), matches=_bbox(ex) == ex.expected)
    ex.final_evidence.update(before=ex.before, actual_after=_bbox(ex), target_id=ex.target.id,
        operator_assistance_required=["Desktop Send", "Screph owner review"],
        observation="Read-only wrapper of this session's real transport callback; results unchanged",
        coverage="Live managed Screph UI → installed Desktop draft/Send → review → owner mutation → continuation → fresh read → finish")
    agent_image = ex.output / "agent-finished.png"
    if not window.grab().save(str(agent_image)):
        raise RuntimeError("Could not capture completed Agent window")
    ex.final_evidence["agent_screenshot"] = str(agent_image)
    ex.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Подтверждены новый запрос и фактическая геометрия после перемещения."))
    if ex.parameters.get("check_shared_workspace"):
        yield from _shared_workspace_followup(ex)


def _shared_workspace_followup(ex):
    """A second ordinary handoff; only the first chat invokes a model."""
    from .agent_codex_desktop_shared import StdioProbe

    window, session_a, bundle_a = ex.window, ex.session, ex.session.bundle
    ex.deadlines.begin_postqualification()
    ex._shared_followup = True
    ex.final_evidence["primary_model_task_phase"] = window._task_state.phase
    original_a = bundle_a.prompt_path.read_bytes()
    first_conversation = window.store.session_id
    # The normal return button invokes Stop and revokes the completed lease.
    QTest.mouseClick(window.views.codex_desktop_btn, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: session_a.closed.is_set() and session_a._cleanup_thread is not None
                  and not session_a._cleanup_thread.is_alive(),
                  QCoreApplication.translate("ApplicationTestLabCatalog", "Первое подключение отозвано штатным возвратом в Screph."), 20)
    assert not bundle_a.connection_path.exists() and not bundle_a.registration_path.exists()
    window.conversations.new()
    yield ex.wait(lambda: window.store.session_id != first_conversation,
                  QCoreApplication.translate("ApplicationTestLabCatalog", "В Screph создан второй обычный диалог."), 10)
    task_b = "Контрольный диалог B: прочитай текущий контекст Screph. Не изменяй объекты или настройки."
    window.views.task_edit.setPlainText(task_b)
    QTest.mouseClick(window.views.codex_desktop_btn, Qt.MouseButton.LeftButton)

    def second_ready():
        session = window._chat_execution.external
        if session is not None and session is not session_a:
            ex.session = session  # Cleanup also owns a partially launched second handoff.
        return bool(ex.session is not session_a and ex.session.bundle is not None
                    and window.views.reopen_codex_btn.isEnabled())

    yield ex.wait(second_ready, QCoreApplication.translate("ApplicationTestLabCatalog", "Второй handoff открыт в общем workspace Screph; Send не требуется."), 30)
    bundle_b = ex.session.bundle
    ex.connection_path = bundle_b.connection_path
    assert bundle_a.workspace == bundle_b.workspace and bundle_b.workspace.name == "Screph"
    assert bundle_a.connection_id != bundle_b.connection_id
    assert bundle_a.prompt_path != bundle_b.prompt_path
    assert bundle_a.prompt_path.read_bytes() == original_a
    before_reopen = (bundle_b, ex.session.request.request_id, bundle_b.prompt_path.read_bytes())
    QTest.mouseClick(window.views.reopen_codex_btn, Qt.MouseButton.LeftButton)
    assert (ex.session.bundle, ex.session.request.request_id, bundle_b.prompt_path.read_bytes()) == before_reopen
    ex.final_evidence["shared_handoffs"] = {
        "workspace": str(bundle_b.workspace), "conversation_a": first_conversation,
        "conversation_b": window.store.session_id,
        "connection_a_id": bundle_a.connection_id, "connection_b_id": bundle_b.connection_id,
        "task_a_sha256": hashlib.sha256(original_a).hexdigest(),
        "task_b_sha256": hashlib.sha256(bundle_b.prompt_path.read_bytes()).hexdigest(),
        "task_a_unchanged": True, "reopen_b_preserved": True,
        "second_desktop_state": "draft_only_no_model_send"}
    ex.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Второй черновик Codex открыт в Screph; проверяется stdio изоляция A/B."))
    probe = StdioProbe(bundle_a, bundle_b, expected_b_request_id=ex.session.request.request_id,
                       expected_b_task_text_hash=hashlib.sha256(task_b.encode("utf-8")).hexdigest())
    ex.shared_probe = probe
    ex.defer(probe.cancel)
    probe.start()
    yield ex.wait(probe.done.is_set, QCoreApplication.translate("ApplicationTestLabCatalog", "Отозванный A отклонён, B читает свой контекст через shared stdio MCP."), 40)
    if probe.error:
        raise AssertionError(probe.error)
    ex.final_evidence["shared_stdio_probe"] = probe.result
    assert _bbox(ex) == ex.expected
    ex.checkpoint(QCoreApplication.translate("ApplicationTestLabCatalog", "Shared MCP проверен. Оставлено 60 секунд для наблюдения второго черновика Desktop без Send."))
    yield ex.settle(60)


def create(context, parameters, parent=None):
    return CodexDesktopExecution(context, parameters=parameters, parent=parent)
