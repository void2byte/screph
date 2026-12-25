from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

from ide_interaction.codegen.agent_ide import AgentIdeActionRequest
from ide_interaction.codegen.navigation.contracts import (
    NavigationOutcome,
    ObjectCatalog,
    ObjectRef,
)
from ide_interaction.codegen.navigation import session_transport
from ide_interaction.codegen.navigation.session_transport import (
    NavigationBindingError,
    NavigationSessionClient,
    bind_selector_session,
    request_open_object,
)
from optional_features.pro_agent import ProAgentCodegenBackend
from screen_selector.selector.application import code_tool_service
from ui_common.agents_button import AgentsPort, AgentsSummary, CodeAgent


@pytest.fixture(scope="module", autouse=True)
def _qt_application(qapp):
    yield qapp


@pytest.fixture
def session_paths(monkeypatch, tmp_path):
    session_dir = tmp_path / "session"
    paths = SimpleNamespace(
        session_dir=session_dir,
        action_requests_dir=session_dir / "action_requests",
    )
    monkeypatch.setattr(
        session_transport,
        "build_codegen_session_paths",
        lambda _session_id: paths,
    )
    return paths


class _Adapter:
    def __init__(self, project_id: str):
        self._catalog = ObjectCatalog(project_id, ())
        self.revealed = []

    def catalog(self):
        return self._catalog

    def reveal(self, ref):
        self.revealed.append(ref)
        return NavigationOutcome("revealed", "Selector focused the object.")


def _bound_pair(tmp_path, session_paths):
    project_id = "project-navigation-1"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    canonical = tmp_path / "project.json"
    canonical.write_text(
        json.dumps({"project_info": {"project_id": project_id}}),
        encoding="utf-8",
    )
    window = QObject()
    adapter = _Adapter(project_id)
    window.code_navigation_adapter = adapter
    binding = bind_selector_session(
        window,
        "session_1",
        workspace,
        canonical,
    )
    opened = []
    client = NavigationSessionClient(
        session_id="session_1",
        workspace=workspace,
        project_id=project_id,
        open_object_handler=lambda ref: opened.append(ref) or NavigationOutcome(
            "revealed", "Code opened the object."
        ),
    )
    return window, binding, client, adapter, opened


def test_navigation_target_is_typed_and_never_requires_confirmation():
    request = AgentIdeActionRequest.create(
        session_id="session_1",
        conversation_id="navigation_window_1",
        target="navigation",
        kind="action",
        title="Reveal",
        prompt="Reveal object.",
        action_kind="navigation.reveal",
        requires_confirmation=False,
    )

    assert request.target == "navigation"
    with pytest.raises(ValueError, match="cannot require user confirmation"):
        AgentIdeActionRequest.create(
            session_id="session_1",
            conversation_id="navigation_window_1",
            target="navigation",
            kind="action",
            title="Reveal",
            prompt="Reveal object.",
            action_kind="navigation.reveal",
        )


def test_bound_session_round_trips_reveal_and_open_object(tmp_path, session_paths):
    window, binding, client, adapter, opened = _bound_pair(tmp_path, session_paths)
    ref = ObjectRef(binding.project_id, "element", "element-7")

    reveal_id = client.request_reveal(ref)
    binding.poll()
    reveal_completions = client.poll()

    assert adapter.revealed == [ref]
    assert reveal_completions[0].request_id == reveal_id
    assert reveal_completions[0].outcome.succeeded

    open_id = request_open_object(window, ref)
    client.poll()
    open_completions = binding.poll()

    assert opened == [ref]
    assert open_completions[0].request_id == open_id
    assert open_completions[0].outcome.succeeded

    client.close()
    binding.close()


def test_the_agents_of_both_windows_are_told_and_a_click_reaches_the_other_one(tmp_path, session_paths, monkeypatch):
    # One process stands for two here, so each side gets its own place to meet.
    selector_port, code_port = AgentsPort(), AgentsPort()
    let_forward = []
    monkeypatch.setattr(session_transport, "_let_come_forward", let_forward.append)
    monkeypatch.setattr(session_transport, "agents_port", lambda: selector_port)
    window, binding, client, _adapter, opened = _bound_pair(tmp_path, session_paths)

    def turn(side, port):
        monkeypatch.setattr(session_transport, "agents_port", lambda: port)
        side._last_publish_at = 0.0
        return side.poll()

    code_port.tell_code("window", CodeAgent("question", "Какой порт?"))
    asked = []
    selector_port.publish(AgentsSummary("Работают: 2", "подробно"), lambda place: asked.append(place) or place)
    turn(binding, selector_port)
    turn(client, code_port)
    turn(binding, selector_port)
    assert code_port.summary == AgentsSummary("Работают: 2", "подробно")
    assert selector_port.code == {"session_1": CodeAgent("question", "Какой порт?")}

    assert code_port.opener(None) is not None
    turn(binding, selector_port)
    assert asked == [window] and len(let_forward) == 1

    selector_port.code["session_1"].show()
    turn(client, code_port)
    assert opened == [None] and len(let_forward) == 2

    # Screph Code open inside the program of the agents: their own summary stays on the button.
    own = AgentsPort()
    own.publish(AgentsSummary("Ждут вас: 1"), lambda place: place)
    turn(client, own)
    assert own.summary == AgentsSummary("Ждут вас: 1") and own.opener("here") == "here"

    monkeypatch.setattr(session_transport, "agents_port", lambda: code_port)
    client.close()
    assert code_port.summary is None and code_port.opener is None
    turn(binding, selector_port)
    assert selector_port.code == {}
    binding.close()


def test_wrong_workspace_and_closed_owner_reject_without_discovery(
    tmp_path, session_paths
):
    _window, binding, client, _adapter, _opened = _bound_pair(tmp_path, session_paths)
    ref = ObjectRef(binding.project_id, "feature", "feature-3")
    wrong = NavigationSessionClient(
        session_id="session_1",
        workspace=tmp_path / "another-workspace",
        project_id=binding.project_id,
    )

    with pytest.raises(NavigationBindingError, match="identity mismatch"):
        wrong.request_reveal(ref)

    binding.close()
    with pytest.raises(NavigationBindingError, match="unavailable"):
        client.request_reveal(ref)

    wrong.close()
    client.close()


def test_open_object_requires_handler_outcome_and_unbound_helper_is_optional(
    tmp_path, session_paths
):
    window, binding, client, _adapter, _opened = _bound_pair(tmp_path, session_paths)
    ref = ObjectRef(binding.project_id, "element", "element-8")
    client.set_open_object_handler(lambda _ref: None)

    request_id = binding.request_open_object(ref)
    client.poll()
    completions = binding.poll()

    assert completions[0].request_id == request_id
    assert completions[0].outcome.status == "unsupported"
    assert request_open_object(QObject(), ref) is None

    client.close()
    binding.close()


def test_pending_request_times_out_even_while_peer_lease_is_live(
    tmp_path, session_paths, monkeypatch
):
    _window, binding, client, _adapter, _opened = _bound_pair(tmp_path, session_paths)
    ref = ObjectRef(binding.project_id, "element", "element-timeout")
    monkeypatch.setattr(binding._scanner, "pending", lambda: ())

    request_id = client.request_reveal(ref)
    client._pending_reveal[request_id] = 0.0
    completions = client.poll()

    assert completions[0].request_id == request_id
    assert completions[0].outcome.status == "timeout"

    client.close()
    binding.close()


def test_live_same_session_owners_are_not_silently_replaced(
    tmp_path, session_paths
):
    _window, binding, client, adapter, _opened = _bound_pair(tmp_path, session_paths)
    other_window = QObject()
    other_window.code_navigation_adapter = adapter

    with pytest.raises(NavigationBindingError, match="another live Selector"):
        bind_selector_session(
            other_window,
            binding.session_id,
            binding.workspace,
            binding.canonical_project_path,
        )

    other_client = NavigationSessionClient(
        session_id=binding.session_id,
        workspace=binding.workspace,
        project_id=binding.project_id,
    )
    with pytest.raises(NavigationBindingError, match="another live Code window"):
        other_client.request_reveal(
            ObjectRef(binding.project_id, "element", "element-collision")
        )

    other_client.close()
    client.close()
    binding.close()


def test_selector_poll_contains_lease_io_failure(tmp_path, session_paths, monkeypatch):
    _window, binding, client, _adapter, _opened = _bound_pair(tmp_path, session_paths)
    monkeypatch.setattr(binding, "_publish", lambda **_kwargs: (_ for _ in ()).throw(OSError("disk")))

    assert binding.poll() == ()

    client.close()
    binding.close()


def test_project_transition_revokes_and_abort_rebinds_selector_lease(
    tmp_path, session_paths
):
    window, binding, client, _adapter, _opened = _bound_pair(tmp_path, session_paths)
    handler = SimpleNamespace(main_window_ref=window)

    code_tool_service.suspend_code_tool_handoff_for_project_transition(handler)

    assert binding._closed is True
    assert window._code_navigation_session_binding is None

    code_tool_service.resume_code_tool_handoff_after_project_transition_abort(handler)

    rebound = window._code_navigation_session_binding
    assert rebound is not binding
    assert rebound._closed is False
    assert rebound.session_id == binding.session_id

    client.close()
    rebound.close()


def test_pro_agent_backend_exposes_only_its_exact_navigation_session():
    backend = ProAgentCodegenBackend()
    assert backend.navigation_session_id == ""

    backend._session_id = "session_exact"

    assert backend.navigation_session_id == "session_exact"
