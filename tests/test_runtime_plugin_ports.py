"""One existing controller/client/CAS path; no process, device or model run."""
import pytest

from runtime.control import StaleStateRevisionError
from runtime.workbench import RunInspectionController, RuntimeCatalogContext, RuntimeTargetCatalog
from runtime.workbench.plugin_ports import build_plugin_services
from tests.test_runtime_workbench_foundation import _Provider


@pytest.fixture
def runtime(qapp):
    provider = _Provider()
    controller = RunInspectionController(RuntimeTargetCatalog((provider,)), RuntimeCatalogContext(program_mode="general"))
    controller.open_selected(configuration={"subject_id": "subject-1"})
    state = {"active": True}

    def guard():
        if not state["active"]:
            raise RuntimeError("inactive")

    port = build_plugin_services(controller)["runtime.workspace"](guard)
    yield controller, provider.last_backend, port, state
    controller.close()


def test_runtime_dispatch_uses_owner_ack_and_detached_capability_schema(runtime):
    controller, backend, port, _ = runtime
    snapshot = port.snapshot()
    assert snapshot["state"] == {"state": "idle"}
    actions = port.actions()
    assert actions["actions"][0]["action_id"] == "start"
    actions["actions"][0]["payload_schema"]["forged"] = "ignored"
    assert "forged" not in port.actions()["actions"][0]["payload_schema"]
    receipt = port.submit_action("start", {}, expected_revision=snapshot["revision"])
    assert receipt["status"] == "applied" and receipt["revision"] == 1
    assert backend.state == "running"
    assert port.snapshot()["state"] == {"state": "running"}
    assert controller.state.last_ack.command_id == receipt["command_id"]


def test_owner_rejects_backend_revision_change_after_plugin_snapshot(runtime):
    _, backend, port, _ = runtime
    revision = port.snapshot()["revision"]
    # No observer updates the controller cache: the controller's actual fresh
    # state read must reject, rather than silently upgrade this old intent.
    backend.revision += 1
    with pytest.raises(StaleStateRevisionError):
        port.submit_action("start", {}, expected_revision=revision)
    assert backend.state == "idle"
    assert backend.revision == 1


def test_scope_revocation_does_not_stop_unrelated_runtime(runtime):
    controller, backend, port, state = runtime
    revision = port.snapshot()["revision"]
    state["active"] = False
    with pytest.raises(RuntimeError, match="inactive"):
        port.submit_action("start", {}, expected_revision=revision)
    with pytest.raises(RuntimeError, match="inactive"):
        port.snapshot()
    assert not backend.closed and backend.state == "idle"
    assert controller.state.session is not None


def test_replaced_session_cannot_redirect_existing_port(runtime):
    controller, backend, port, _ = runtime
    port.snapshot()
    controller.close_active()
    with pytest.raises(RuntimeError, match="session_changed"):
        port.actions()
    assert backend.closed
