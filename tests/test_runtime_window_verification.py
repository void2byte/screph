"""Check either process with a one-use assignment and no real window or device."""

from contextlib import ExitStack, closing
from dataclasses import asdict, replace
import json
from types import SimpleNamespace

import pytest

from runtime.host_execution import verification_node as node, window_device
from runtime.host_execution.ledger import Ledger
from runtime.host_execution.window_identity import Surface
from runtime.host_execution.protocol import Refused
from runtime.host_execution.verification import verification_plan
from runtime.host_execution.window_plan import RESOURCE, WindowOperation, WindowPlan
from runtime.program.placement import Placement


@pytest.fixture
def assigned(tmp_path, monkeypatch):
    old = WindowPlan("station", "assigned-window", 42, 100, "demo ", 480, 320, "a" * 64, None,
                     (WindowOperation.focus("assigned-window"),))
    (tmp_path / "window-plan.json").write_text(json.dumps(asdict(old)))
    image = str(tmp_path / "example.exe")
    surface = Surface(45, 42, 200, image, 2, "user", "demo operator", "example", 0, 0, 480, 320)
    monkeypatch.setattr(node, "_previous_gone", lambda _: True)
    monkeypatch.setattr(node, "inspect_surface", lambda *args: surface)
    monkeypatch.setattr(node, "time", lambda: 500)
    request = node.VerificationRequest("b" * 32, "c" * 32, old.release, "d" * 64)
    approval = node.prepare(tmp_path, tmp_path / "journal", request, hwnd=surface.hwnd,
                            instance="replacement", valid_for_s=400)
    assert not (tmp_path / "journal").exists()
    return old, approval, surface


def test_replacement_is_single_use_keeps_the_device_closed_and_never_renews_a_plan(tmp_path, monkeypatch, assigned):
    old, approval, surface = assigned
    root = tmp_path / "journal"
    plan = node.issue(tmp_path, root, approval)
    assert plan.verification.previous_instance == old.instance_id and plan.instance_id != old.instance_id
    assert not plan.operations and plan.backend is None and plan.release.startswith("verify.4.")
    with pytest.raises(Refused, match="approval_used"):
        node.issue(tmp_path, root, approval)
    with pytest.raises(Refused, match="invalid_verification"):
        replace(plan, capabilities=old.capabilities)
    assert node.approved_plan(tmp_path, root, plan.release) == (plan, surface.hwnd)
    assert node.approved_plan(tmp_path, root, old.release) == (old, None)
    with closing(Ledger(root, RESOURCE)), ExitStack() as owner, pytest.raises(Refused, match="resource_busy"):
        node.consume(owner, root, plan, surface.hwnd, "next")
    with ExitStack() as owner:
        node.consume(owner, root, plan, surface.hwnd, "next")
        with pytest.raises(Refused, match="resource_busy"):
            Ledger(root, RESOURCE)
    with ExitStack() as owner, pytest.raises(Refused, match="approval_used"):
        node.consume(owner, root, plan, surface.hwnd, "other")
    window = SimpleNamespace(title=surface.title, process_id=surface.pid, rect=surface,
                             reference=SimpleNamespace(native_id=surface.hwnd))
    lifetime = SimpleNamespace(alive=lambda: True, close=lambda: None)
    monkeypatch.setattr("screph_process.windows_window_lifetime.WindowsWindowLifetime", lambda identity: lifetime)
    monkeypatch.setattr(window_device, "_actuator", lambda *_: pytest.fail("No input in a verification"))
    with closing(window_device.WindowDevice(window, plan)) as device:
        device.check_frame()
        monkeypatch.setattr(node, "inspect_surface", lambda *_: replace(surface, left=1))
        with pytest.raises(Refused, match="target_changed"):
            device.check_frame()


def test_replacement_refuses_an_active_predecessor_foreign_surface_but_allows_unsettled_receipt(tmp_path, monkeypatch, assigned):
    old, approval, surface = assigned
    root = tmp_path / "journal"
    monkeypatch.setattr(node, "_previous_gone", lambda _: False)
    with pytest.raises(Refused, match="previous_active"):
        node.issue(tmp_path, root, approval)
    monkeypatch.setattr(node, "_previous_gone", lambda _: True)
    for invalid in (dict(title="demo other"), dict(width=640), dict(created_at=201),
                    dict(executable=str(tmp_path / "foreign.exe"))):
        monkeypatch.setattr(node, "inspect_surface", lambda *_, fields=invalid: replace(surface, **fields))
        with pytest.raises(Refused, match="wrong_target|geometry"):
            node.issue(tmp_path, root, approval)
    with pytest.raises(Refused, match="stale_approval"):
        node.issue(tmp_path, root, replace(approval, created_at=old.created_at))
    with closing(Ledger(root, RESOURCE)) as ledger:
        ledger.insert("prior", "hash", dict(id="open", status="unknown"), settled=False, origin={})
    monkeypatch.setattr(node, "inspect_surface", lambda *_: surface)
    assert node.issue(tmp_path, root, approval).verification.instance == "replacement"
    assert not Ledger.inspect(root, RESOURCE, "open")["settled"]


def test_current_passive_check_preserves_unresolved_input(tmp_path, monkeypatch, assigned):
    old, approval, surface = assigned
    before = replace(old, capabilities=())
    node.approve_observation(tmp_path, before.node, before)
    surface = replace(surface, created_at=old.created_at)
    monkeypatch.setattr(node, "inspect_surface", lambda *_: surface)
    approval = replace(approval, previous_release=before.release, instance="current",
                       created_at=old.created_at, stamp=surface.stamp)
    journal = tmp_path / "journal"
    with closing(Ledger(journal, RESOURCE)) as ledger:
        ledger.insert("prior", "hash", dict(id="open", status="unknown"), settled=False, origin={})
        with pytest.raises(Refused, match="resource_busy"):
            node.issue(tmp_path, journal, approval)
    pending = Ledger.inspect(journal, RESOURCE, "open")
    plan = node.issue(tmp_path, journal, approval)
    assert not plan.operations and plan.backend is None and plan.verification.instance == "current"
    with ExitStack() as owner:
        node.consume(owner, journal, plan, surface.hwnd, "inspect")
        with pytest.raises(Refused, match="resource_busy"):
            Ledger(journal, RESOURCE)
    with ExitStack() as owner, pytest.raises(Refused, match="approval_used"):
        node.consume(owner, journal, plan, surface.hwnd, "again")
    assert Ledger.inspect(journal, RESOURCE, "open") == pending and not pending["settled"]
    Ledger(journal, RESOURCE).close()
    other = node.issue(tmp_path, journal, replace(approval, previous_release=old.release))
    assert not other.operations and Ledger.inspect(journal, RESOURCE, "open") == pending


def test_host_requires_the_old_binding_and_current_observer_revision(tmp_path, monkeypatch, assigned):
    old, approval, surface = assigned
    plan = node.issue(tmp_path, tmp_path / "journal", approval)
    expected = replace(old, capabilities=(), revision=approval.revision)
    placement = Placement.from_document(dict(application=dict(placement="server", node="host"),
        capture=dict(node=plan.node, source=plan.slot), recognition=dict(mode="embedded")), local_node="host")
    placement = replace(placement, client_id=approval.client_id)
    path = tmp_path / "read.json"
    path.write_text(json.dumps(asdict(plan)))
    assert surface.title not in path.read_text() and "example.exe" not in path.read_text()
    assert verification_plan(path, expected, placement, instance="replacement") == plan
    with pytest.raises(Refused, match="verification_mismatch"):
        verification_plan(path, expected, placement, instance="current")
    for other in (old, replace(expected, pid=999), replace(expected, revision="f" * 64)):
        with pytest.raises(Refused, match="verification_mismatch"):
            verification_plan(path, other, placement, instance="replacement")
    with pytest.raises(Refused, match="verification_mismatch"):
        verification_plan(path, expected, replace(placement, client_id="e" * 32), instance="replacement")
    monkeypatch.setattr(node, "time", lambda: approval.expires_at)
    with pytest.raises(Refused, match="approval_expired"):
        node.check_surface(plan, surface.hwnd)


def test_checking_the_current_process_requires_its_original_birth_and_a_separate_lease(tmp_path, monkeypatch, assigned):
    old, approval, surface = assigned
    root = tmp_path / "journal"
    current = replace(approval, instance="current", pid=old.pid, created_at=old.created_at,
                      stamp=replace(surface, created_at=old.created_at).stamp)
    monkeypatch.setattr(node, "_previous_gone", lambda _: pytest.fail("No replacement was requested"))
    with pytest.raises(Refused, match="wrong_instance"):
        node.issue(tmp_path, root, replace(current, pid=current.pid + 1))
    with pytest.raises(Refused, match="wrong_instance"):
        node.issue(tmp_path, root, replace(current, created_at=current.created_at + 1))
    with pytest.raises(Refused, match="wrong_target"):
        node.issue(tmp_path, root, current)
    monkeypatch.setattr(node, "inspect_surface", lambda *_: replace(surface, created_at=old.created_at))
    plan = node.issue(tmp_path, root, current)
    assert plan.instance_id == old.instance_id and plan.verification.instance == "current"
    assert plan.release != old.release and not plan.operations and plan.backend is None
    with pytest.raises(Refused, match="invalid_verification"):
        replace(plan, verification=replace(plan.verification, instance="replacement"))
    expected = replace(old, revision=approval.revision, capabilities=())
    path = tmp_path / "current.json"
    path.write_text(json.dumps(asdict(plan)))
    placement = SimpleNamespace(client_id=approval.client_id, resource=None)
    assert verification_plan(path, expected, placement, instance="current") == plan
    with pytest.raises(Refused, match="verification_mismatch"):
        verification_plan(path, expected, placement, instance="replacement")
    with ExitStack() as owner:
        node.consume(owner, root, plan, surface.hwnd, "verification")
    with ExitStack() as owner, pytest.raises(Refused, match="approval_used"):
        node.consume(owner, root, plan, surface.hwnd, "attempt")


def test_agent_can_prepare_only_an_explicit_handle_and_owner_must_recheck_the_draft(
        tmp_path, monkeypatch, capsys, assigned):
    old, approval, surface = assigned
    root = tmp_path / "journal"
    monkeypatch.setattr(node, "__file__", str(tmp_path / "runtime/host_execution/verification_node.py"))
    monkeypatch.setattr(node, "journal_directory", lambda: root)
    request, private, output = (tmp_path / name for name in ("request.json", "owner.json", "check.json"))
    fields = dict(client_id=approval.client_id, previous_run=approval.previous_run,
                  previous_release=old.release, revision=approval.revision)
    draft = ["prepare", "--request", str(request), "--output", str(private), "--hwnd", "0x2d",
             "--instance", "replacement", "--valid-for-s", "400"]
    grant = ["approve", "--draft", str(private), "--output", str(output)]

    def invoke(args, result):
        assert node.main(args) == result
        reply = capsys.readouterr().out
        assert all(text not in reply for text in ("demo operator", "example.exe", "hwnd", "pid", "created_at"))
        return json.loads(reply)

    request.write_text(json.dumps(dict(fields, hwnd=1)))
    assert invoke(draft, 2)["reason"] == "window.invalid_request"
    assert not private.exists()
    request.write_text(json.dumps(fields))
    assert not invoke(draft, 0)["authorized"] and not root.exists()
    original = private.read_bytes()
    assert json.loads(original) == asdict(approval)
    assert invoke(draft, 2)["reason"] == "window.plan_exists"
    assert private.read_bytes() == original
    monkeypatch.setattr(node, "inspect_surface", lambda *_: replace(surface, left=3))
    assert invoke(grant, 2)["reason"] == "window.target_changed" and not output.exists()
    monkeypatch.setattr(node, "inspect_surface", lambda *_: surface)
    issued = invoke(grant, 0)
    assert issued["authorized"] and not issued["operations"]
    plan = WindowPlan.from_document(json.loads(output.read_bytes()))
    assert issued["release"] == plan.release and plan.verification.expires_at == 900
    assert b"example.exe" not in output.read_bytes() and b"demo operator" not in output.read_bytes()
    assert node.approved_plan(tmp_path, root, plan.release) == (plan, surface.hwnd)
    assert invoke(grant[:-1] + [str(tmp_path / "other.json")], 2)["reason"] == "window.approval_used"


def test_verification_console_pins_the_limit_before_reading_and_shares_the_capture_error(tmp_path, monkeypatch, assigned):
    from runtime.host_capture import window as capture
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_execution import window_console

    _, approval, surface = assigned
    root = tmp_path / "journal"
    plan = node.issue(tmp_path, root, approval)
    monkeypatch.setattr(window_console, "journal_directory", lambda: root)
    window = SimpleNamespace(title=surface.title, process_id=surface.pid, rect=surface,
                             reference=SimpleNamespace(native_id=surface.hwnd))
    lifetime = SimpleNamespace(alive=lambda: True, close=lambda: None)
    monkeypatch.setattr("screph_process.windows_window_lifetime.WindowsWindowLifetime", lambda identity: lifetime)

    def source(pid, *, hwnd, read_limit):
        assert pid == plan.pid and hwnd == surface.hwnd and read_limit == 1
        return SimpleNamespace(native_window=window)

    def serve(stack, assignment, prepare, **kwargs):
        selected, bind = prepare(stack)
        with closing(bind(selected.native_window)):
            selected.check_frame()
            monkeypatch.setattr(node, "time", lambda: approval.expires_at)
            with pytest.raises(CaptureError, match="capture.window.approval_expired"):
                selected.check_frame()

    monkeypatch.setattr(capture, "WindowSource", source)
    monkeypatch.setattr(window_console.bridge, "serve", serve)
    with ExitStack() as stack:
        window_console._start(stack, dict(node=plan.node, release=plan.release, run="example", encoding="raw"))
