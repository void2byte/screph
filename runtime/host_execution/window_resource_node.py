"""Private enrollment for one live window. Only hashes and physical rights leave the owner."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from uuid import uuid4

from .ledger import Ledger, journal_directory
from .protocol import Refused, digest, hex_string, require, window_instance
from .window_identity import Surface, create_document, inspect_surface, read_document
from .window_actions import FOCUS, RESOURCE_ACTIONS, TEXT, WindowAction
from .window_resource import WindowEndpoint, WindowResource, resource_key


def _path(journal, key):
    directory = journal / "window-resources"
    require(hex_string(key) and directory.resolve() == directory, "window.invalid_storage")
    return directory / (key + ".json")


def _reference(record):
    return WindowResource(record["node"], record["slot"], record["instance_id"], record["width"], record["height"],
                          tuple(record["operations"]), digest(record))


def assign(journal, *, node, pairing, slot, hwnd, instance_id, backend, operations):
    """Only invoked locally by the owner. Never take a selector from a message on the execution channel."""
    require(pairing is None or hex_string(pairing), "window.wrong_peer")
    needs_input = any(op != FOCUS for op in operations)
    require(backend in ("hid", "serial", "faker_input") if needs_input else backend is None,
            "window.invalid_backend")
    surface = inspect_surface(hwnd, variable_title=True)
    require(window_instance(node, slot, surface.pid, surface.created_at) == instance_id, "window.wrong_instance")
    record = dict(node=node, slot=slot, instance_id=instance_id, width=surface.width, height=surface.height,
                  operations=list(operations), backend=backend, hwnd=hwnd, resource_stamp=surface.resource_stamp,
                  pairing=pairing, generation=uuid4().hex)
    resource = _reference(record)
    path = _path(journal, resource.identity)
    path.parent.mkdir(parents=True, exist_ok=True)
    require(inspect_surface(hwnd, surface.pid, variable_title=True).resource_stamp == surface.resource_stamp,
            "window.target_changed")
    create_document(path, record)
    return resource


@dataclass(frozen=True, slots=True, repr=False)
class MountedWindow:
    endpoint: WindowEndpoint
    surface: Surface
    backend: str | None
    path: Path
    catalog_record: dict | None = None

    @property
    def operations(self):
        return self.endpoint.operations

    @property
    def conditions(self):
        return self.endpoint.conditions

    @property
    def resource(self):
        return self.endpoint.resource

    @property
    def pid(self):
        return self.surface.pid

    @property
    def created_at(self):
        return self.surface.created_at

    def check_live(self):
        require(self.path.is_file() and self.path.resolve() == self.path, "window.resource_revoked")
        if self.catalog_record is not None:
            from .window_catalog import validate
            validate(self.path.parent.parent, self.catalog_record)
        current = inspect_surface(self.surface.hwnd, self.pid, variable_title=True)
        require(current.resource_stamp == self.surface.resource_stamp, "window.target_changed")
        return current

    def check_binding(self, binding):
        self.endpoint.check_binding(binding)
        require((binding.left, binding.top) == (self.surface.left, self.surface.top), "window.geometry")

    def resolve(self, operation, arguments, binding):
        require(operation in self.operations, "window.operation_denied")
        # In execution.6 the element of a physical request is the fixed source slot.
        require(type(arguments) is dict and arguments.get("element") == self.endpoint.slot, "window.wrong_slot")
        fields = {k: v for k, v in arguments.items() if k != "element"}
        request = WindowAction.parse(operation, fields, binding)
        return request, request.points(binding)

    def layout(self):
        from screph_input.input_devices.windows_keyboard_layout import foreground_hkl
        require(TEXT in self.operations, "window.layout_denied")
        try:
            return foreground_hkl(self.surface.hwnd, self.surface.pid)
        except RuntimeError:
            raise Refused("window.layout_unavailable") from None

    def metadata(self, binding, operation):
        import win32api
        import win32gui
        from screph_input.input_devices.windows_coordinates import physical_coordinates

        self.check_binding(binding)
        current = self.check_live()
        hwnd = self.surface.hwnd
        with physical_coordinates():
            if operation == "window.layout":
                result = self.layout()
            elif operation == "window.pointer":
                require(self.endpoint.access == "input", "window.pointer_denied")
                x, y = win32api.GetCursorPos()
                result = [x - binding.left, y - binding.top]
            else:
                x, y = win32gui.ClientToScreen(hwnd, (0, 0))
                _, _, w, h = win32gui.GetClientRect(hwnd)
                work = None
                monitor = win32api.MonitorFromWindow(hwnd, 0)
                if monitor:
                    x0, y0, x1, y1 = win32api.GetMonitorInfo(monitor)["Work"]
                    work = [x0 - binding.left, y0 - binding.top, x1 - x0, y1 - y0]
                result = dict(instance_id=self.endpoint.instance_id, pid=self.pid, native_id=hwnd,
                              title=current.title,
                              client_rect=[x - binding.left, y - binding.top, w, h],
                              width=binding.width, height=binding.height, work_area=work,
                              foreground=win32gui.GetForegroundWindow() == hwnd,
                              reference=binding.digest)
        self.check_live()
        return result


def _assigned(journal, *, node, pairing, release):
    mode, key = resource_key(release)
    path = _path(journal, key)
    row = read_document(path)
    ref = _reference(row)
    require(ref.node == node and ref.identity == key and row["pairing"] == pairing, "window.wrong_peer")
    endpoint = ref.select(mode)
    return path, row, endpoint


def receipt(journal, fields, *, pairing):
    """Read the recorded device result after a lost reply. Do not reopen even if the surface still exists."""
    require(set(fields) == {"node", "release", "grant", "command_id"} and hex_string(fields["grant"])
            and hex_string(fields["command_id"], 32), "window.invalid_receipt")
    _, _, endpoint = _assigned(journal, node=fields["node"], pairing=pairing, release=fields["release"])
    require(endpoint.operations, "window.input_required")
    return Ledger.bound_receipt(journal, endpoint.resource, fields["grant"], fields["command_id"],
                                release=endpoint.release, instance_id=endpoint.instance_id)


def mount(journal, *, node, pairing, release):
    path, row, endpoint = _assigned(journal, node=node, pairing=pairing, release=release)
    ref = endpoint.assigned
    surface = inspect_surface(row["hwnd"], variable_title=True)
    require(surface.resource_stamp == row.get("resource_stamp") and
            window_instance(node, ref.slot, surface.pid, surface.created_at) == ref.instance_id,
            "window.target_changed")
    mounted = MountedWindow(endpoint, surface, row["backend"] if endpoint.access == "input" else None, path,
                            row if "catalog" in row else None)
    if mounted.catalog_record is not None:
        mounted.check_live()
    return mounted


def input_state(journal, fields, *, pairing):
    """Authenticated, read-only sample. Never expose the other foreground window or pressed keys."""
    from screph_input.input_devices import desktop

    require(set(fields) == {"node", "release"}, "window.invalid_input_state")
    mounted = mount(journal, node=fields["node"], release=fields["release"], pairing=pairing)
    require(mounted.operations, "window.input_required")
    busy = desktop.input_busy()
    mounted.check_live()
    # A foreground change is information for the application, not operator activity.
    current = desktop.foreground_identity()
    return dict(release=mounted.endpoint.release, instance_id=mounted.endpoint.instance_id,
                operator_active=busy,
                foreground=bool(current) and current[:2] == (mounted.surface.hwnd, mounted.pid))


def serve(stack, assignment, options, opening_deadline):
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_capture.window import WindowSource
    from . import bridge
    from .reservation import ResourceReservation
    from .window_device import WindowDevice, WindowFocusDevice

    journal = journal_directory()
    require(("owner_pairing" in assignment) == (opening_deadline is not None), "window.wrong_peer")
    mounted = mount(journal, node=assignment["node"], pairing=assignment.get("owner_pairing"),
                    release=assignment["release"])
    endpoint = mounted.endpoint
    require(not options or endpoint.access == "input", "window.input_required")

    def prepare(owner):
        mounted.check_live()
        source = WindowSource(mounted.pid, hwnd=mounted.surface.hwnd, variable_title=True)

        def bind(window):
            adapter = WindowFocusDevice if endpoint.conditions else WindowDevice
            device = adapter(window, mounted, **options)

            def check_frame():
                try:
                    device.check_frame()
                except Refused as error:
                    raise CaptureError("capture." + error.code) from error

            source.check_frame = check_frame
            return device
        return source, bind

    return bridge.serve(stack, assignment, prepare, resource=endpoint.resource, slot=endpoint.slot,
                        instance_id=endpoint.instance_id, release=endpoint.release,
                        admission=ResourceReservation.for_endpoint(journal, endpoint, assignment["run"]),
                        encoding=assignment["encoding"], opening_deadline=opening_deadline)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--access", type=Path)
    source.add_argument("--local-node")
    parser.add_argument("--slot", required=True)
    parser.add_argument("--hwnd", type=int, required=True)
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--allow", choices=RESOURCE_ACTIONS, nargs="+", default=[])
    parser.add_argument("--backend", choices=("hid", "serial", "faker_input"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        from .window_service import check_owner, _qualification
        owner = check_owner(args.access) if args.access else None
        if args.backend:
            require(_qualification(args.backend)["ready"], "window.package_unavailable")
        output = args.output.absolute()
        require(output.parent.resolve() == output.parent and output.parent.is_dir() and not output.exists(),
                "window.invalid_output")
        resource = assign(journal_directory(), node=owner.binding.node if owner else args.local_node,
                          pairing=owner.pairing if owner else None, slot=args.slot, hwnd=args.hwnd,
                          instance_id=args.instance_id, backend=args.backend, operations=args.allow)
        create_document(output, asdict(resource))
        print(json.dumps(dict(node=resource.node, reference=resource.identity, operations=resource.operations)))
        return 0
    except Exception as error:
        print(json.dumps(dict(error=error.code if isinstance(error, Refused) else "window.assignment_failed")))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
