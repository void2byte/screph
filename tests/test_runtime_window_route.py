"""Qualify role assignments without opening a socket or importing a device."""

from dataclasses import asdict
from types import SimpleNamespace

import pytest

from runtime.host_execution.protocol import Refused
from runtime.host_execution.window_plan import CLICK, RESOURCE, WindowAllowance, WindowOperation, WindowPlan
from runtime.host_execution.window_resource import WindowResource
from runtime.host_execution.window_route import open_window, window_route
from runtime.program.placement import Placement


def _remote(tmp_path, node):
    from runtime.host_execution.window_access import Binding, pair, prepare

    binding = Binding(node, "warp", "192.0.2.2", "192.0.2.1", 57002, 57003, 57001)
    caller, owner = tmp_path / "program", tmp_path / "client"
    prepare(owner, binding, owner=True)
    prepare(caller, binding, owner=False)
    pair(caller, owner / "public.json")
    return dict(access=str(caller / "access.bin"))


def profile(label, node, recognition):
    return dict(application=dict(placement=label, node="computer"),
                capture=dict(node=node, source="assigned-window"), recognition=recognition,
                executor=dict(node=node, resource=RESOURCE))


@pytest.mark.parametrize("label", ["server", "client"])
@pytest.mark.parametrize(("cv", "link"), [
    (dict(mode="embedded"), "direct"),
    (dict(mode="service", node="computer", service="cv"), "loopback"),
    (dict(mode="service", node="other", service="cv"), "network"),
])
def test_window_transport_is_independent_of_label_and_recognition(tmp_path, monkeypatch, label, cv, link):
    module = tmp_path / "runtime/host_execution/window_console.py"
    module.parent.mkdir(parents=True)
    for path in (module, tmp_path / "window-node.json", tmp_path / "python.exe"):
        path.touch()
    (tmp_path / "window-node.json").write_text('{"schema":"screph.window.windows.17"}')
    ipc = dict(driver="warp", python=str(tmp_path / "python.exe"), root=str(tmp_path))
    paired = _remote(tmp_path, "vm")
    local, vm = (Placement.from_document(profile(label, node, cv), local_node="computer")
                 for node in ("computer", "vm"))
    assert local.recognition_scope == vm.recognition_scope == link
    assert local.describe()["capture"]["link"] == vm.describe()["executor"]["link"] == "zenoh"
    here, there = window_route(local, ipc), window_route(vm, paired)
    assert here.lane("commands")[0] == ipc["python"] and here.cwd == ipc["root"]
    assert there.access.binding.commands == 57002 and not hasattr(there, "lane")
    with pytest.raises(Refused, match="invalid_pairing"):
        window_route(vm, dict(paired, config="ssh-config"))
    monkeypatch.setattr("runtime.host_execution.window_route.open_lanes", lambda *a, **k: k)
    for route, encoding in ((here, "raw"), (there, "zstd")):
        plan = WindowPlan(route.profile, "assigned-window", 1, 2, "demo", 640, 480, "a" * 64,
                          "hid", (WindowOperation("panel", CLICK, "approved"),))
        lanes = open_window(route, "run", plan)
        assert lanes["encoding"] == lanes["approval"]["encoding"] == encoding
        assert lanes["image_pool_bytes"] == (64 * 1024**2 if route is here else None)
        for w, h, mib in ((3840, 2160, 256), (2560, 1440, 128), (1920, 1080, 64)):
            resource = WindowResource(route.profile, "left", "a" * 64, w, h, (CLICK,), "b" * 64)
            lanes = open_window(route, "run", resource.select("input"))
            assert lanes["image_pool_bytes"] == (mib * 1024**2 if route is here else None)
            assert lanes["approval"] == {"release": resource.select("input").release, "encoding": encoding}
        passive = WindowPlan(route.profile, plan.slot, 1, 2, "demo", 640, 480, plan.revision, None, ())
        with pytest.raises(Refused, match="invalid_route"):
            open_window(route, "run", passive)
    for placement, invalid in ((local, paired), (vm, ipc)):
        with pytest.raises(Refused):
            window_route(placement, invalid)
    if link == "direct":
        assert local.resolve_service({}) is None
    else:
        address = "127.0.0.1" if link == "loopback" else "192.0.2.1"
        assert vm.resolve_service({"cv": dict(node=cv["node"], host=address)}) == dict(host=address)
        wrong = "192.0.2.1" if link == "loopback" else "127.0.0.1"
        with pytest.raises(ValueError, match="wrong_address"):
            vm.resolve_service({"cv": dict(node=cv["node"], host=wrong)})


def test_host_window_warning_options_are_device_free():
    import subprocess
    import sys
    from pathlib import Path

    check = """
import sys
sys.path.insert(0, sys.argv[1])
from runtime.host_execution import application, window_tool
from runtime.host_execution.window_route import warning_options
assert warning_options(False, 1550) == {"input_warning_timer": False, "input_warning_ms": 1550}
assert "screph_input" not in sys.modules
"""
    subprocess.run([sys.executable, "-B", "-I", "-c", check, str(Path(__file__).resolve().parents[1])],
                   check=True, timeout=60)


def test_input_warning_is_scoped_to_the_owner_and_one_opening(tmp_path, monkeypatch):
    from dataclasses import replace
    from runtime.host_execution.window_route import with_input_warning
    from runtime.host_execution.window_console import _assignment
    from runtime.host_execution import bridge

    vm = Placement.from_document(profile("server", "vm", dict(mode="embedded")), local_node="computer")
    paired = _remote(tmp_path, "vm")
    first = window_route(vm, dict(paired, input_warning_timer=False, input_warning_ms=750))
    separate = window_route(vm, paired)
    plan = WindowPlan("vm", vm.source, 1, 2, "demo", 640, 480, "a" * 64, "hid",
                      (WindowOperation("panel", CLICK, "approved"),))
    monkeypatch.setattr("runtime.host_execution.window_route.open_lanes", lambda *a, **k: k["approval"])
    monkeypatch.setattr(bridge, "validate_routes", lambda data: data)
    once = with_input_warning(first, input_warning_timer=True)
    data = open_window(once, "a" * 32, plan)
    assert data == dict(release=plan.release, encoding="zstd", input_warning_ms=750, input_warning_timer=True)
    row = dict(data, driver="warp", node=vm.capture_node, run="a" * 32, commands={}, control={})
    assert _assignment(row) == row
    for extra in (dict(input_warning_ms=False), dict(input_warning_timer=0), dict(input_warning_ms=0),
                  dict(input_warning_ms=60001), dict(input_warning_ms=None), dict(unapproved=True)):
        with pytest.raises(Refused):
            _assignment(dict(row, **extra))
    assert open_window(first, "b" * 32, plan)["input_warning_timer"] is False
    assert open_window(separate, "c" * 32, plan) == dict(release=plan.release, encoding="zstd")
    passive = replace(plan, capabilities=(), backend=None)
    assert open_window(replace(first, resource=None), "d" * 32, passive) == dict(release=passive.release,
                                                                              encoding="zstd")


def test_wrong_program_mixed_nodes_and_observation_cannot_acquire_a_window():
    doc = profile("server", "guest", dict(mode="embedded"))
    with pytest.raises(ValueError, match="wrong_program"):
        Placement.from_document(doc, local_node="guest")
    doc["executor"]["node"] = "computer"
    with pytest.raises(ValueError, match="unpaired"):
        Placement.from_document(doc, local_node="computer")
    del doc["executor"]
    observed = Placement.from_document(doc, local_node="computer")
    assert observed.resource is None
    with pytest.raises(Refused, match="observation_only"):
        WindowPlan("guest", "assigned-window", 1, 2, "demo", 640, 480, "a" * 64, "hid", ())
    plan = WindowPlan("guest", "assigned-window", 1, 2, "demo", 640, 480, "a" * 64, None, ())
    assert plan.release.startswith("observe.4.") and plan.resource != RESOURCE and not plan.operations
    with pytest.raises(Refused, match="invalid_pair"):
        window_route(Placement.from_document(profile("server", "guest", dict(mode="embedded"))
                                             | {"executor": dict(node="guest", resource="raw")},
                                             local_node="computer"), {})


def test_capabilities_limit_repetition_and_preserve_required_order():
    panel = WindowOperation("panel", CLICK, "approved", order=1)
    with pytest.raises(Refused, match="window.element"):
        panel.placement({"element": "another"}, None)
    plan = WindowPlan("guest", "assigned-window", 1, 2, "demo", 640, 480, "a" * 64, "hid",
                      (panel, WindowOperation("next", CLICK, "n", max_uses=None, order=2),
                       WindowOperation("close", CLICK, "c", order=3)))
    assert WindowPlan.from_document(asdict(plan)).release == plan.release
    owner = WindowAllowance(plan)
    owner.consume("panel")
    with pytest.raises(Refused, match="limit"):
        owner.consume("panel")
    for _ in range(35):
        owner.consume("next")
    owner.consume("close")
    with pytest.raises(Refused, match="order"):
        owner.consume("next")
    with pytest.raises(Refused, match="denied"):
        owner.consume("raw.key")


def test_focus_plan_is_exclusive_and_pins_the_window_slot():
    from dataclasses import replace
    from runtime.host_execution.window_plan import FOCUS

    op = WindowOperation.focus("assigned-window")
    plan = WindowPlan("guest", op.element, 1, 2, "demo", 640, 480, "a" * 64, None, (op,))
    assert plan.conditions == plan.operations == (FOCUS,)
    assert plan.resource == RESOURCE and op.placement({"element": plan.slot}, None) == ()
    for change in (dict(backend="hid"), dict(capabilities=(replace(op, max_uses=None),)),
                   dict(backend="hid", capabilities=(replace(op, action=CLICK),)),
                   dict(capabilities=(replace(op, element="another"),)),
                   dict(capabilities=(op, WindowOperation("click", CLICK, "canvas")))):
        with pytest.raises(Refused, match="invalid_focus_plan"):
            replace(plan, **change)
    with pytest.raises(Refused):
        op.placement({"element": plan.slot, "hwnd": 123}, None)


def test_native_focus_adapter_checks_owner_activity_and_refuses_a_second_request(monkeypatch):
    from contextlib import nullcontext
    import sys
    from runtime.host_capture.protocol import Binding
    from runtime.host_execution import window_device
    from runtime.host_execution.window_plan import FOCUS
    from screph_input.input_devices import desktop
    from screph_capture.contracts import PhysicalRect

    state = SimpleNamespace(current=(8, 2, 1), activity=12, title="demo 1", idle=7, alive=True)
    identity = (3, 1, 1)
    events = []
    monitor = SimpleNamespace(alive=lambda: state.alive, close=lambda: events.append("closed"))
    monkeypatch.setattr("screph_process.windows_window_lifetime.WindowsWindowLifetime", lambda identity: monitor)
    monkeypatch.setattr(window_device, "_actuator", lambda *_: pytest.fail("focus must not load a driver"))
    monkeypatch.setattr(window_device, "_request_focus", events.append)
    monkeypatch.setattr(desktop, "foreground_identity", lambda: state.current)
    monkeypatch.setattr(desktop, "input_activity", lambda: state.activity)
    monkeypatch.setattr(desktop, "idle_seconds", lambda: state.idle)
    monkeypatch.setattr(desktop, "window_identity", lambda hwnd: identity)
    monkeypatch.setattr(desktop, "focus_controls_held", lambda: False)
    monkeypatch.setattr("screph_input.input_devices.windows_coordinates.physical_coordinates", nullcontext)
    monkeypatch.setattr("runtime.host_capture._interactive.require_console", lambda _: None)
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        GetWindowText=lambda _: state.title, IsWindowVisible=lambda _: True, IsIconic=lambda _: False))
    monkeypatch.setitem(sys.modules, "screph_capture.win32_targets", SimpleNamespace(
        get_window_capture_rect=lambda _: PhysicalRect(0, 0, 640, 480)))
    plan = WindowPlan("guest", "assigned-window", 1, 2, "demo", 640, 480, "a" * 64, None,
                      (WindowOperation.focus("assigned-window"),))
    binding = Binding(plan.node, plan.slot, "session", "a" * 32, "window", "s", "pixels",
                      0, 0, 640, 480, "monotonic", "recording", "raw")
    window = SimpleNamespace(title=state.title, process_id=1, rect=SimpleNamespace(width=640, height=480),
                             reference=SimpleNamespace(native_id=identity[0]))
    device = window_device.WindowFocusDevice(window, plan)
    args = {"element": plan.slot}
    try:
        assert device.condition(FOCUS, binding) is False
        for key, changed, reason in (("activity", 14, "operator_active"),
                                     ("title", "demo 2", "target_changed"), ("alive", False, "target_changed"),
                                     ("current", identity, "already_focused")):
            attempt = window_device.WindowFocusDevice(window, plan)
            before = getattr(state, key)
            setattr(state, key, changed)
            try:
                with pytest.raises(Refused, match=reason):
                    attempt.perform(FOCUS, args, binding, events.append)
                setattr(state, key, before)
                if reason == "operator_active":
                    assert attempt.control_loss().code == "window." + reason
                    with pytest.raises(Refused, match=reason):
                        attempt.perform(FOCUS, args, binding, events.append)
            finally:
                attempt.close()
        assert events == ["closed"] * 4
        state.idle = 0
        events.clear()
        assert device.perform(FOCUS, args, binding, events.append) == "not_held"
        assert device.condition(FOCUS, binding) is False
        state.current = identity
        assert device.condition(FOCUS, binding) is True
        with pytest.raises(Refused, match="window.limit"):
            device.perform(FOCUS, args, binding, events.append)
    finally:
        device.close()
    assert events == ["applying", 3, "closed"]


def test_passive_window_holds_its_lifetime_without_opening_a_device(monkeypatch):
    from runtime.host_execution import window_device

    lifetime = SimpleNamespace(alive=lambda: True, close=lambda: None)
    monkeypatch.setattr("screph_process.windows_window_lifetime.WindowsWindowLifetime", lambda identity: lifetime)
    monkeypatch.setattr(window_device, "_actuator", lambda *_: pytest.fail("No input in a passive session"))
    plan = WindowPlan("guest", "assigned-window", 1, 2, "demo", 640, 480, "a" * 64, None, ())
    window = SimpleNamespace(title="demo 1", process_id=1, rect=SimpleNamespace(width=640, height=480),
                             reference=SimpleNamespace(native_id=3))
    device = window_device.WindowDevice(window, plan)
    try:
        assert not device.operations and device.resource == plan.resource
        with pytest.raises(Refused, match="denied"):
            device.validate("panel", {}, None)
        lifetime.alive = lambda: False
        with pytest.raises(Refused, match="process_changed"):
            device.check_frame()
    finally:
        device.close()


def test_window_commands_bind_the_approved_element_and_validate_without_desktop_coordinates():
    from runtime.host_execution.window_commands import WindowCommands

    op = WindowOperation("panel.choose", CLICK, "canvas-row")
    plan = WindowPlan("guest", "assigned-window", 1, 2, "demo", 640, 480, "a" * 64, "hid", (op,))
    binding = SimpleNamespace(node=plan.node, slot=plan.slot, kind="window", width=640, height=480, digest="b"*64)
    grant = SimpleNamespace(run="run", binding=binding.digest, release=plan.release,
                            resource=plan.resource, operations=plan.operations, conditions=())
    link = SimpleNamespace(run_id="run", binding=binding, executor=SimpleNamespace(grant=grant))
    commands = WindowCommands(plan, link, revision=plan.revision, operations=(op,))
    decision = commands.click(op.name, (100, 40, 20, 6), reason="visible")
    assert decision.operation == op.name and decision.arguments["element"] == op.element
    assert tuple(decision.arguments["area"]) == (100, 40, 20, 6)
    with pytest.raises(Refused, match="operation_denied"):
        commands.escape(op.name, reason="visible")
    with pytest.raises(Refused, match="operation_denied"):
        commands.click("other", (1, 2, 3, 4), reason="visible")
    with pytest.raises(Refused, match="outside_source"):
        commands.click(op.name, (620, 40, 30, 6), reason="visible")
    with pytest.raises(Refused, match="assignment_changed"):
        WindowCommands(plan, link, revision=plan.revision, operations=(WindowOperation(op.name, CLICK, "other"),))

def test_window_summary_distinguishes_requested_operations_from_a_lease(tmp_path):
    from dataclasses import replace
    import json
    from runtime.host_execution.application import describe_window, write_window_plan

    document = profile("server", "vm", dict(mode="embedded"))
    placement = Placement.from_document(document, local_node="computer")
    op = WindowOperation("panel", CLICK, "canvas-element", max_uses=2, order=1)
    plan = WindowPlan("vm", "assigned-window", 42, 170, "private title", 640, 480, "a" * 64, "hid", (op,))
    report = describe_window(placement, plan)
    assert report["placement"]["executor"]["node"] == "vm"
    assert report["capabilities"] == [asdict(op)] and report["operations"] == ("panel",)
    assert set(report) == {"release", "backend", "operations", "conditions", "capabilities", "placement"}
    assert "private title" not in json.dumps(report)
    path = tmp_path / "private.json"
    assert write_window_plan(path, placement, plan) == report
    first = path.read_bytes()
    assert WindowPlan.from_document(json.loads(first)) == plan
    with pytest.raises(Refused, match="window.plan_exists"):
        write_window_plan(path, placement, replace(plan, pid=999))
    assert path.read_bytes() == first
    with pytest.raises(Refused, match="assignment_changed"):
        describe_window(placement, replace(plan, node="other"))
    with pytest.raises(Refused, match="assignment_changed"):
        describe_window(replace(placement, resource="other"), plan)
    doc = dict(document)
    del doc["executor"]
    observer = Placement.from_document(doc, local_node="computer")
    with pytest.raises(Refused, match="assignment_changed"):
        describe_window(observer, plan)
    passive = describe_window(observer, replace(plan, backend=None, capabilities=()))
    assert not passive["capabilities"] and passive["backend"] is passive["placement"]["executor"] is None


def test_instance_survives_new_leases_but_frames_and_approvals_do_not(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from dataclasses import replace
    import json

    from runtime.host_capture.protocol import Binding
    from runtime.host_execution import window_route as routes
    from runtime.host_execution.application import BoundWindowSource, WindowRun
    from runtime.host_execution.protocol import Grant
    from runtime.inspection import FrameReference
    from runtime.program.frames import FrameView
    from runtime.program.observations import ObservationStage
    from runtime.sources import SourceFrame

    request = profile("server", "vm", dict(mode="embedded"))
    del request["executor"]
    placement = Placement.from_document(request, local_node="computer")
    run = WindowRun(tmp_path, placement, scenario="read", scope="demo")
    plan = WindowPlan("vm", "assigned-window", 42, 170, "private title", 2, 1, "a" * 64, None, ())
    binding = Binding(plan.node, plan.slot, "session", "a" * 32, "window", "1", "pixels",
                      0, 0, 2, 1, "monotonic", "recording", "raw")
    stop_reasons = []

    def lease(window, camera, run_id):
        grant = Grant(run_id, window.release, camera.digest, window.resource, "b" * 32,
                      window.operations, (), 1000000000)
        return SimpleNamespace(run_id=run_id, binding=camera, session_id=camera.session_id,
                               executor=SimpleNamespace(grant=grant, revoked=True, stop_report=None,
                                                        link_failure=None, wait_stopped=lambda timeout: False),
                               spec=camera.spec(), request_stop=stop_reasons.append,
                               read_next=lambda _: None, cleanup_complete=True)

    link = lease(plan, binding, run.run_id)
    monkeypatch.setattr(routes, "open_window", lambda *_: nullcontext(link))
    ref = FrameReference("session", link.spec.source_id, "a", 1, "pixels", 100,
                          metadata=dict(node="vm", clock=binding.clock, timestamp_origin=binding.timestamp_origin))
    frame = FrameView(SourceFrame(ref, 2, 1, 6, "bgr8", b"abcdef"))
    with pytest.raises(Refused, match="window.not_open"):
        run.identify_frame(frame)
    with run.open(None, plan, markup_revision=None):
        instance = run.identify_frame(frame)
        assert instance == run.source.instance_id == run.state["bound_source"]["instance_id"]
        assert "private title" not in json.dumps(run.state)
        for change in (dict(session_id="previous"), dict(source_id="other"), dict(coordinate_space_revision="old"),
                       dict(metadata=dict(ref.metadata, clock="other"))):
            unrelated = FrameView(replace(frame.packet, frame_ref=replace(ref, **change)))
            with pytest.raises(Refused, match="window.wrong_frame"):
                run.identify_frame(unrelated)
        with pytest.raises(Refused, match="window.assignment_changed"):
            run.bind_program(revision=plan.revision, operations=(), recognize=None, history=None, context={})
        readers = dict(revision=plan.revision, stages=(ObservationStage("read", lambda _: None, ()),),
                       versions={"reader": "v1"}, context={})
        run.bind_observations(**readers)
        with pytest.raises(Refused, match="window.already_bound"):
            run.bind_observations(**readers)
        run.stop.touch()
        with pytest.raises(Refused, match="execution.stopped"):
            run.identify_frame(frame)
    assert stop_reasons == ["operator"]
    run.stop.unlink()
    with pytest.raises(Refused, match="window.not_open"):
        run.identify_frame(frame)

    another = replace(binding, session_id="next", generation="c" * 32)

    def opened(window, camera=another):
        return BoundWindowSource.from_link(window, lease(window, camera, "second"), "second")

    assert opened(plan).instance_id == instance
    assert opened(plan).spec.source_id != link.spec.source_id
    assert opened(replace(plan, revision="d" * 64)).instance_id == instance
    assert opened(replace(plan, created_at=171)).instance_id != instance
    assert opened(replace(plan, node="other"), replace(another, node="other")).instance_id != instance
    with pytest.raises(Refused, match="window.assignment_changed"):
        BoundWindowSource.from_link(replace(plan, created_at=171), link, run.run_id)
    with pytest.raises(Refused, match="window.assignment_changed"):
        BoundWindowSource.from_link(plan, link, "other")
    link.spec = another.spec()
    with pytest.raises(Refused, match="window.binding_changed"):
        BoundWindowSource.from_link(plan, link, run.run_id)


def test_public_assignment_errors_reveal_no_private_values(tmp_path, monkeypatch):
    from runtime.program.clients import Client
    from runtime.host_execution.application import assigned_window
    from runtime.program.placement import PlacementError

    monkeypatch.setattr("runtime.program.clients.owner_directory", lambda: tmp_path)
    Client.enroll("vm")
    profile_doc = profile("server", "vm", dict(mode="service", node="vision", service="cv"))
    deployment = dict(node="computer", windows={"other": dict(installation="private")})
    with pytest.raises(PlacementError) as problem:
        assigned_window(profile_doc, deployment, access="input")
    assert problem.value.code == "placement.missing_window"
    with pytest.raises(PlacementError, match="unexpected_executor"):
        assigned_window(profile_doc, deployment, access="observe")
    roles = Placement.from_document(profile_doc, local_node="computer")
    with pytest.raises(PlacementError, match="missing_service"):
        roles.resolve_service({})
    with pytest.raises(PlacementError) as problem:
        roles.resolve_service({"cv": dict(node="vision", host="private address")})
    assert str(problem.value) == "placement.wrong_address"


def test_source_workspace_separates_output_from_client_ownership(tmp_path, monkeypatch):
    from runtime.program.clients import Client, SourceWorkspace
    from runtime.program.placement import PlacementError

    owner = tmp_path / "owner"
    monkeypatch.setattr("runtime.program.clients.owner_directory", lambda: owner)
    locked = []

    def reserve(client, runs):
        return SourceWorkspace.reserve(client, program="example", run_root=runs,
                                       hold_lock=lambda path: not locked.append(path))

    with pytest.raises(PlacementError, match="client_not_registered"):
        Client.resolve("client-a")
    assert not owner.exists()
    first = Client.enroll("client-a", ["left"])
    assert Client.resolve("LEFT") == first
    home = reserve(first, tmp_path / "copy1")
    assert locked == [first.directory, home.runs] and home.home.parent == first.directory
    assert home.home.name == "example" and home.runs.name == "client-a"
    locked.clear()
    export = reserve(Client.resolve("left"), tmp_path / "copy2")
    assert export.home == home.home and export.runs == tmp_path / "copy2/client-a"
    assert locked == [first.directory, export.runs]
    locked.clear()
    for node in ("..", "x/y", "NUL", "client-a."):
        with pytest.raises(PlacementError, match="invalid_name"):
            Client.enroll(node)
    with pytest.raises(PlacementError, match="aliased_workspace"):
        reserve(first, owner / "clients")
    with pytest.raises(PlacementError, match="client_conflict"):
        Client.enroll("client-b", ["two", "left"])
    with pytest.raises(PlacementError, match="client_not_registered"):
        Client.resolve("two")
    with pytest.raises(PlacementError, match="client_not_registered"):
        Client.resolve("client-b")
    second = Client.enroll("client-a", ["new-name"])
    assert second.id == first.id and Client.resolve("left") == Client.resolve("new-name")
    with pytest.raises(PlacementError, match="client_changed"):
        reserve(first, tmp_path / "elsewhere")
    assert not locked


def test_window_alias_pins_one_installation_before_open(tmp_path, monkeypatch):
    from runtime.host_execution.application import assigned_window
    from runtime.program.clients import Client
    from runtime.program.placement import PlacementError

    monkeypatch.setattr("runtime.program.clients.owner_directory", lambda: tmp_path / "owner")
    client = Client.enroll("client-a", ["left"])
    doc = profile("server", "left", {"mode": "embedded"})
    installation = _remote(tmp_path, "client-a")
    window = dict(installation=installation, pid=10, created_at=100, width=640, height=480, backend="hid")
    deployment = dict(node="computer", windows={"client-a": window})
    roles, route, spec, owner = assigned_window(doc, deployment, access="input")
    assert owner == client and roles.describe()["capture"]["client_id"] == client.id
    assert route.profile == roles.capture_node == roles.describe()["executor"]["node"] == "client-a"
    assert doc["capture"]["node"] == "left" and spec["pid"] == 10
    deployment["windows"]["left"] = dict(window, pid=11)
    with pytest.raises(PlacementError, match="client_conflict"):
        assigned_window(doc, deployment, access="input")


def test_shutdown_cannot_hide_a_lost_grant_or_make_a_pending_effect_safe(tmp_path):
    import json
    from runtime.host_execution.application import WindowRun

    placement = Placement.from_document(profile("server", "vm", dict(mode="embedded")), local_node="computer")
    run = WindowRun(tmp_path, placement, scenario="check", scope="demo")
    assert json.loads(run.status.read_bytes())["terminal"] is False
    run.state.update(grant="grant", cleanup_complete=True, revoked=True,
                     stop_report=dict(reason="execution.lease_expired", cancellation="returned",
                                      command_id=None, release=None))
    with pytest.raises(Refused, match="execution.lease_expired"):
        run.complete(status="confirmed", result={}, receipt={})
    run.state["stop_report"].update(command_id="c", reason="execution.finished", release="confirmed")
    with pytest.raises(Refused, match="execution.settlement_missing"):
        run.complete(status="confirmed", result={}, receipt={})
    assert not run.receipt.exists()
    run.stop.touch()
    run.state["stop_report"].update(reason="execution.lease_expired", release="unknown")
    run.fail(RuntimeError("private connection string"))
    assert run.state["status"] == "stopped" and run.state["review"]["command_id"] == "c"
    terminal = json.loads(run.status.read_bytes())
    assert terminal["terminal"] is True and "verification_request" not in terminal
    with pytest.raises(Refused, match="run_finished"):
        run.fail(RuntimeError("already closed"))
    assert json.loads(run.status.read_bytes()) == terminal
    failure = run.state["recovery"]
    assert failure["cause"] == "control" and not failure["retry_permitted"]
    assert failure["checks"] == ["verify_owner_stop", "review_command", "await_operator", "check_control"]
    message, = (run.directory / "mailbox" / "messages").glob("*.json")
    body = json.loads(json.loads(message.read_bytes())["body"])
    assert body["recovery"] == dict(code="execution.lease_expired", cause="control",
                                    next="verify_owner_stop", retry_permitted=False)
    assert b"private" not in run.status.read_bytes() + message.read_bytes()


def test_recovery_keeps_an_old_confirmation_separate_from_a_new_refusal():
    from runtime.host_execution.recovery import assess

    confirmed = dict(run_id="r", session_id="s", step_id="1", status="confirmed", phase="first",
                     operation="op", command_id="a", frame_id="f", sequence=3, captured_at_ns=123)
    events = [confirmed, dict(confirmed, status="rejected", step_id="2", command_id="b")]
    state = dict(events=events, grant="g", revoked=True, cleanup_complete=True,
                 stop_report=dict(reason="execution.finished", cancellation="returned",
                                  command_id="a", release="confirmed"))
    owner = dict(node="client", resource="device")
    command, review, recovery = assess(state, "execution.condition_changed", owner=owner)
    assert command == "b" and review is None and recovery.last_confirmed["command_id"] == "a"
    state["events"][-1].update(status="unknown", reason="decision")
    command, review, recovery = assess(state, "decision", owner=owner)
    assert recovery.code == "execution.uncertain" and recovery.checks[0] == "review_command"
    assert command == review["command_id"] == "b" and recovery.last_confirmed["step_id"] == "1"
    state["stop_report"].update(command_id="other")
    _, review, recovery = assess(state, "decision", owner=owner)
    assert review == dict(**owner, action="pending") and not recovery.summary()["retry_permitted"]


@pytest.mark.parametrize("lane", ["frames", "commands", "control"])
def test_connect_error_precedes_all_preparations_and_closes_siblings(lane, monkeypatch):
    from runtime.host_execution import lanes
    from runtime.host_execution.recovery import assess
    from runtime.host_execution.window_port import WindowConnectError

    opened, closed = [], []

    def channel(name, **options):
        if name == lane:
            raise WindowConnectError(name, "unassigned")
        opened.append(name)
        return SimpleNamespace(close=lambda: closed.append(name))

    monkeypatch.setattr(lanes, "invoke", lambda *a, **k: pytest.fail("unexpected prepare"))
    with pytest.raises(WindowConnectError) as failure:
        lanes.open_lanes(SimpleNamespace(channel=channel), "run", slot="left", release="test",
                         approval={}, validate=None)
    assert closed == opened[::-1] and failure.value.lane == lane
    _, review, recovery = assess(dict(events=[]), failure.value.code, owner=None)
    assert not review and recovery.cause == dict(frames="source", commands="executor", control="control")[lane]


@pytest.mark.parametrize("lane", ["frames", "commands", "control"])
def test_opening_failure_keeps_the_correct_lane_before_any_command(lane):
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_execution.session import opening_lane
    from runtime.host_execution.recovery import assess

    with pytest.raises(CaptureError if lane == "frames" else Refused) as failure:
        with opening_lane(lane):
            raise CaptureError("capture.disconnected")
    _, review, recovery = assess(dict(events=[]), failure.value.code, owner=None)
    assert not review and recovery.cause == dict(frames="source", commands="executor", control="control")[lane]
    assert recovery.checks == ("check_" + recovery.cause,)
