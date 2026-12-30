"""One source and executor API for an application on a server or on a client machine."""

from contextlib import closing
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re

from runtime.host_capture.channels import ZenohChannel
from runtime.host_capture.protocol import MAX_BODY, CaptureError, number, token
from runtime.transport.zenoh_link import FRAME_POOLS, frame_pool_bytes

from .lanes import open_lanes
from .window_access import KIT, WindowAccess
from .window_resource import WindowEndpoint
from .window_service import WindowConnectError, connect
from .protocol import DESKTOP_RESOURCE, invoke, reply_limit, require

_ENDPOINT = "runtime.host_execution.window_console"


def _lane(name):
    require(name in ("frames", "commands", "control"), "window.invalid_lane")
    return name


def warning_options(input_warning_timer=None, input_warning_ms=None):
    """Validate the wire options only. Device defaults are resolved exclusively by the owner."""
    require((input_warning_timer is None or type(input_warning_timer) is bool)
            and (input_warning_ms is None or number(input_warning_ms, 1, 60_000)), "window.invalid_input_warning")
    return {k: v for k, v in (("input_warning_timer", input_warning_timer), ("input_warning_ms", input_warning_ms))
            if v is not None}


@dataclass(frozen=True, slots=True, kw_only=True)
class _Notice:
    input_warning_timer: bool | None = None
    input_warning_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ResidentWindow(_Notice):
    """One explicitly paired window owner. The host cannot submit programs or select ports."""

    access: WindowAccess
    resource: str | None
    address: str | None = None

    @property
    def profile(self):
        return self.access.binding.node

    @property
    def driver(self):
        return self.access.binding.driver

    def channel(self, name, *, response_limit=MAX_BODY):
        return connect(self.access, name, response_limit=response_limit, address=self.address)


@dataclass(frozen=True, slots=True)
class LocalWindow(_Notice):
    """The program runs beside its node. Use a private loopback session and the same resource owner."""

    profile: str
    root: Path
    python: Path
    driver: str
    resource: str | None

    def __post_init__(self):
        require(isinstance(self.profile, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}", self.profile)
                and self.driver in ("hardware", "warp"), "window.invalid_route")
        require(self.root.is_absolute() and self.python.is_absolute()
                and self.python.name.lower() == "python.exe" and self.python.is_file()
                and (self.root / "window-node.json").is_file()
                and (self.root / "runtime/host_execution/window_console.py").is_file(), "window.invalid_node")
        manifest = json.loads((self.root / "window-node.json").read_bytes())
        require(isinstance(manifest, dict) and manifest.get("schema") == KIT,
                "window.incompatible_node")

    @property
    def cwd(self):
        return str(self.root)

    def channel(self, name, *, response_limit=MAX_BODY, image_pool_bytes=None):
        command = self.lane(name)
        if image_pool_bytes is not None:
            require(name == "frames" and image_pool_bytes in FRAME_POOLS, "window.invalid_image_pool")
            command.extend(["--image-pool-bytes", str(image_pool_bytes)])
        try:
            return ZenohChannel(command, cwd=self.cwd, response_limit=response_limit)
        except CaptureError as error:
            raise WindowConnectError(name, error.code.removeprefix("capture.")) from None

    def lane(self, name):
        # Ignore the program checkout's PYTHONPATH. The approved node owns its own installation.
        return [str(self.python), "-E", "-s", "-B", "-u", "-m", _ENDPOINT, "relay", _lane(name)]


def window_route(placement, installation: dict) -> ResidentWindow | LocalWindow:
    """Only trusted node settings choose the fixed worker, never the application label."""
    require(placement.source == "assigned-window" and placement.resource in (None, DESKTOP_RESOURCE), "window.invalid_pair")
    return installed_window(placement.capture_node, placement.resource, installation, local_node=placement.node)


def with_input_warning(route, *, input_warning_timer=None, input_warning_ms=None):
    """Derive a client-specific route. No mutable host default and no selection of a device."""
    require(isinstance(route, (ResidentWindow, LocalWindow)), "window.invalid_route")
    return replace(route, **warning_options(input_warning_timer, input_warning_ms))


def installed_window(node, resource, installation, *, local_node):
    """Resolve the approved install without selecting a process or constructing an application."""
    require(resource in (None, DESKTOP_RESOURCE) and isinstance(local_node, str) and local_node,
            "window.invalid_pair")
    keys = {"root", "python", "driver"}
    fields = dict(installation)
    warning = warning_options(fields.pop("input_warning_timer", None), fields.pop("input_warning_ms", None))
    if node != local_node:
        require(set(fields) - {"address"} == {"access"}, "window.invalid_pairing")
        access = WindowAccess.load(fields["access"], owner=False)
        require(access.binding.node == node and not access.loopback,
                "window.invalid_pairing")
        return ResidentWindow(access, resource, fields.get("address"), **warning)
    require(set(fields) == keys, "window.invalid_local_profile")
    return LocalWindow(node, Path(fields["root"]), Path(fields["python"]), fields["driver"], resource, **warning)


def _validate(route, plan):
    require(isinstance(route, (ResidentWindow, LocalWindow)) and route.profile == plan.node
            and route.resource == (DESKTOP_RESOURCE if plan.operations else None),
            "window.invalid_route")


def review_attempt(route, run_id, plan, *, resolve, closure_only=False):
    """A fresh authenticated owner query. It never opens a frame source or resends a command."""
    from .window_plan import ResumedWindow, WindowPlan

    _validate(route, plan)
    require(isinstance(plan, ResumedWindow) or (resolve and type(plan) is WindowPlan and not plan.verification),
            "resume.invalid_plan")
    require(type(closure_only) is bool and (not closure_only or
            (type(plan) is WindowPlan and not plan.operations)), "window.reader_required")
    option = {"closure_only": True} if closure_only else {}
    operation = "attempt.resolve" if resolve else "attempt.inspect"
    with closing(route.channel("frames", response_limit=reply_limit(operation))) as channel:
        return invoke(channel, operation, run=run_id,
                      node=route.profile, release=plan.release, timeout=15, **option)


def open_window(route: ResidentWindow | LocalWindow, run_id: str, plan, *, presentation_run=None):
    _validate(route, plan)
    pool = None
    encoding = "zstd"
    if isinstance(route, LocalWindow):
        # Only the local launcher sets this budget, before prepare or any exchange with the worker.
        geometry = plan.assigned if isinstance(plan, WindowEndpoint) else plan
        pool = frame_pool_bytes(geometry.width, geometry.height)
        encoding = "raw"

    def validate(binding, grant):
        plan.check_binding(binding)
        require(grant.resource == plan.resource and grant.operations == plan.operations
                and grant.conditions == plan.conditions, "window.capabilities")

    options = (warning_options(route.input_warning_timer, route.input_warning_ms)
               if plan.operations and not plan.conditions else {})
    optional = {}
    if presentation_run is not None and isinstance(route, ResidentWindow):
        require(token(presentation_run), "window.invalid_presentation_run")
        optional["presentation_run"] = presentation_run
    return open_lanes(route, run_id, slot=plan.slot, release=plan.release,
                      approval=dict(release=plan.release, encoding=encoding, **options),
                      encoding=encoding, validate=validate, optional=optional, image_pool_bytes=pool)
