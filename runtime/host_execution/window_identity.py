"""Private, local evidence for window verification and session qualification."""

from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path
from uuid import uuid4

from runtime.host_capture.protocol import number

from .protocol import Refused, digest, hex_string, require


def initial_window(journal, run):
    require(hex_string(run, 32), "session.invalid_run")
    return journal / "window-starts" / (run + ".json")


@dataclass(frozen=True, slots=True)
class Surface:
    hwnd: int
    pid: int
    created_at: int
    executable: str
    session: int
    user: str
    title: str
    window_class: str
    left: int
    top: int
    width: int
    height: int

    def __post_init__(self):
        require(number(self.hwnd, 1, 2**64 - 1) and number(self.pid, 1, 2**32 - 1)
                and number(self.created_at, 1) and number(self.session)
                and all(isinstance(v, str) and v for v in (self.executable, self.user, self.window_class))
                and isinstance(self.title, str) and type(self.left) is int and type(self.top) is int
                and number(self.width, 1) and number(self.height, 1), "window.invalid_surface")

    @property
    def subject(self):
        """Stable across process replacement. Never export the title, user or binary path."""
        return digest(dict(title=self.title, executable=os.path.normcase(self.executable),
                           window_class=self.window_class, session=self.session, user=self.user))

    @property
    def stamp(self):
        return digest(dict(asdict(self), executable=os.path.normcase(self.executable)))

    @property
    def resource_stamp(self):
        """A bound process surface can update its caption without changing its identity."""
        return replace(self, title="").stamp


def inspect_surface(hwnd, pid=None, *, variable_title=False):
    """No title search or enumeration. Inspect the exact handle in this user's interactive session."""
    import win32gui
    from runtime.host_capture._interactive import require_console
    from screph_capture.win32_targets import get_window_capture_rect, get_window_info
    from screph_process.windows_process_identity import process_context

    require_console(os.getpid())
    info = get_window_info(hwnd)
    if pid is None:
        pid = info.process_id
    require(info.process_id == pid and not info.minimized and win32gui.IsWindowVisible(hwnd)
            and win32gui.GetAncestor(hwnd, 2) == hwnd, "window.wrong_target")
    local, process = process_context(), process_context(pid, include_image=True)
    require(local and process and process["running"] and process["user_sid"] == local["user_sid"]
            and process["session_id"] == local["session_id"], "window.wrong_user")
    rect = get_window_capture_rect(hwnd)
    current = get_window_info(hwnd)
    require(current == (replace(info, title=current.title) if variable_title else info), "window.target_changed")
    return Surface(hwnd, pid, process["created_at"], process["image"],
                   process["session_id"], process["user_sid"], current.title, info.class_name,
                   rect.left, rect.top, rect.width, rect.height)


def read_document(path, *, limit=16 * 1024):
    require(path.is_file() and path.resolve() == path, "window.no_plan")
    with path.open("rb") as stream:
        body = stream.read(limit + 1)
    require(len(body) <= limit, "window.no_plan")
    result = json.loads(body)
    require(isinstance(result, dict), "window.invalid_plan")
    return result


def create_document(path, data):
    """Publish a complete file exclusively, as for Runtime notices. No partial approval survives an exit."""
    temporary = path.with_name(".tmp-" + uuid4().hex)
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, allow_nan=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise Refused("window.approval_used") from None
    finally:
        temporary.unlink(missing_ok=True)
