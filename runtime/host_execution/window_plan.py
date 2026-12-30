"""Local window capabilities and mandatory resource limits. The transport carries only its fingerprint."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re

from runtime.host_capture.protocol import number, token
from runtime.portable_values import valid_code

from .attempts import Admission, ResumeBinding
from .drag import DRAG, areas, check_area, project_area
from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, require, window_instance
from .window_actions import (
    CLICK, CLICKS, CTRL_CLICK, DOUBLE_CLICK, ESCAPE, FOCUS, HOTKEY, KEY, KEYBOARD, MOVE, POINTER,
    RIGHT_CLICK, SCROLL, TEXT, WindowAction, check_duration_ms, check_key, check_text, check_ticks,
)

MANUAL_ACTIONS = {action.removeprefix("gui."): action for action in (*POINTER, DRAG, ESCAPE)}
RESOURCE = DESKTOP_RESOURCE
PLAN_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class WindowOperation:
    actions = (*POINTER, ESCAPE, FOCUS)

    name: str
    action: str
    element: str
    max_uses: int | None = 1
    order: int | None = None

    def __post_init__(self):
        require(token(self.name) and self.action in self.actions
                and token(self.element), "window.invalid_operation")
        require(self.max_uses is None or number(self.max_uses, 1), "window.invalid_limit")
        require(self.order is None or number(self.order, 0), "window.invalid_order")

    @classmethod
    def focus(cls, slot):
        """One OS request against the already assigned surface. No coordinates or key."""
        return cls(FOCUS, FOCUS, slot)

    @staticmethod
    def from_document(row):
        require(isinstance(row, dict), "window.invalid_operation")
        if row.get("action") == DRAG:
            require("duration_ms" in row, "window.invalid_drag_duration")
            return WindowDrag(**row)
        if row.get("action") in (KEY, HOTKEY):
            modifiers = row.get("modifiers", ())
            require(isinstance(modifiers, (tuple, list)), "window.invalid_key")
            return WindowKey(**dict(row, modifiers=tuple(modifiers)))
        if row.get("action") == TEXT:
            return WindowText(**row)
        return WindowOperation(**row)

    def describe(self):
        """Only public capability metadata goes to status or history. Keep literal keys and text local."""
        return dict(name=self.name, action=self.action, element=self.element, max_uses=self.max_uses, order=self.order)

    def manual_for(self, slot):
        name = self.name.removeprefix("manual.")
        return (name != self.name and valid_code(name) and self.element == slot
                and self.max_uses == 1 and self.order is None
                and (self.action == MANUAL_ACTIONS[name] if name in MANUAL_ACTIONS
                     else self.action in (KEY, HOTKEY, TEXT)))

    def placement(self, arguments, binding):
        return self.resolve(arguments, binding)[1]

    def resolve(self, arguments, binding):
        require(isinstance(arguments, dict) and arguments.get("element") == self.element, "window.element")
        fields = {k: v for k, v in arguments.items() if k != "element"}
        if self.action == MOVE:
            require(set(fields) <= {"area", "avoid"}, "window.invalid_click")
            request = WindowAction.parse(MOVE, fields, binding)
            return request, request.points(binding)
        if self.action == DRAG:
            return self, areas(DRAG, fields, binding)
        if self.action == SCROLL:
            require(set(fields) == {"area", "ticks"}, "window.invalid_scroll")
            check_ticks(fields["ticks"])
            return self, (project_area(fields["area"], binding),)
        if self.action in POINTER:
            require(set(fields) == {"area"}, "window.invalid_click")
            return self, (project_area(fields["area"], binding),)
        require(not fields, "window.invalid_focus_arguments" if self.action == FOCUS else "window.invalid_key")
        return self, ()


@dataclass(frozen=True, slots=True, kw_only=True)
class WindowDrag(WindowOperation):
    """The owner chooses the nominal path duration. Holding and settling belong to the device."""

    actions = (DRAG,)
    duration_ms: int

    def __post_init__(self):
        WindowOperation.__post_init__(self)
        check_duration_ms(self.duration_ms)

    def describe(self):
        return dict(WindowOperation.describe(self), duration_ms=self.duration_ms)


@dataclass(frozen=True, slots=True, kw_only=True)
class WindowKey(WindowOperation):
    """A fixed physical key or chord named in the owner's plan. No key arguments on the wire."""

    actions = (KEY, HOTKEY)
    key: str
    modifiers: tuple[str, ...] = ()

    def __post_init__(self):
        WindowOperation.__post_init__(self)
        check_key(self.action, self.key, self.modifiers)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class WindowText(WindowOperation):
    """A short, non-secret, single-line UI literal. Never carry the literal in a command or log."""

    actions = (TEXT,)
    text: str

    def __post_init__(self):
        WindowOperation.__post_init__(self)
        check_text(self.text)


def _valid_predecessor(client_id, run_id, release):
    return (all(isinstance(x, str) and re.fullmatch("[0-9a-f]{32}", x) for x in (client_id, run_id))
            and isinstance(release, str) and re.fullmatch(r"(?:(?:window|observe)\.4|resume\.(?:window|observe)\.2)\.[0-9a-f]{64}", release))


@dataclass(frozen=True, slots=True)
class VerificationRequest:
    """Only these four public fields may cross from the interrupted run to the local owner."""

    client_id: str
    previous_run: str
    previous_release: str
    revision: str

    def __post_init__(self):
        require(_valid_predecessor(self.client_id, self.previous_run, self.previous_release)
                and isinstance(self.revision, str) and re.fullmatch("[0-9a-f]{64}", self.revision),
                "window.invalid_request")

    @classmethod
    def from_document(cls, document):
        try:
            return cls(**document)
        except TypeError:
            raise Refused("window.invalid_request") from None


@dataclass(frozen=True, slots=True)
class WindowVerification:
    """One local owner's approval to inspect an interrupted window or its replacement, without any executor operations."""

    client_id: str
    previous_run: str
    previous_release: str
    previous_instance: str
    stamp: str
    expires_at: int
    instance: str

    def __post_init__(self):
        require(_valid_predecessor(self.client_id, self.previous_run, self.previous_release)
                and all(isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x)
                        for x in (self.previous_instance, self.stamp))
                and number(self.expires_at, 1) and self.instance in ("current", "replacement"), "window.invalid_verification")


@dataclass(frozen=True, slots=True)
class WindowPlan:
    node: str
    slot: str
    pid: int
    created_at: int
    title_prefix: str
    width: int
    height: int
    revision: str
    backend: str | None
    capabilities: tuple[WindowOperation, ...]
    verification: WindowVerification | None = None

    def __post_init__(self):
        require(token(self.node) and token(self.slot) and number(self.pid, 1, 2**32 - 1)
                and number(self.created_at, 1) and number(self.width, 1, 32768) and number(self.height, 1, 32768)
                and isinstance(self.title_prefix, str) and 0 < len(self.title_prefix.strip()) <= 120
                and isinstance(self.revision, str) and re.fullmatch("[0-9a-f]{64}", self.revision),
                "window.invalid_plan")
        require(isinstance(self.capabilities, tuple)
                and all(isinstance(s, WindowOperation) for s in self.capabilities)
                and len({op.name for op in self.capabilities}) == len(self.capabilities), "window.invalid_capabilities")
        if self.manual:
            require(type(self) is WindowPlan and all(op.manual_for(self.slot) for op in self.capabilities),
                    "window.invalid_manual_plan")
        if self.verification is not None:
            require(isinstance(self.verification, WindowVerification) and not self.capabilities
                    and (self.instance_id == self.verification.previous_instance)
                    == (self.verification.instance == "current"), "window.invalid_verification")
        if self.conditions or any(op.name == FOCUS for op in self.capabilities):
            require(self.backend is None and self.capabilities == (WindowOperation.focus(self.slot),),
                    "window.invalid_focus_plan")
        elif self.capabilities:
            require(self.backend in ("hid", "serial", "faker_input"), "window.invalid_backend")
        else:
            require(self.backend is None, "window.observation_only")

    @classmethod
    def read(cls, path):
        """Only the typed window assignment needs space for a full catalogue of actions."""
        from .window_identity import read_document

        return cls.from_document(read_document(path, limit=PLAN_BYTES))

    @classmethod
    def from_document(cls, document):
        try:
            require(isinstance(document, dict) and isinstance(document.get("capabilities"), (list, tuple)),
                    "window.invalid_plan")
            fields = dict(document)
            fields["capabilities"] = tuple(WindowOperation.from_document(s) for s in fields["capabilities"])
            if "successor" in fields:
                from .session_plan import ExternalSuccessor, PreparationWindow

                fields["successor"] = ExternalSuccessor.read(fields["successor"])
                return PreparationWindow(**fields)
            if "request" in fields:
                fields["request"] = LauncherBinding(**fields["request"])
                fields["area"] = tuple(fields["area"])
                return ExitWindow(**fields)
            if "launcher" in fields:
                fields["launcher"] = LauncherBinding(**fields["launcher"])
                fields["ancestors"] = tuple(fields["ancestors"])
                return LauncherWindow(**fields)
            if "resume" in fields:
                fields["resume"] = ResumeBinding(**fields["resume"])
                if "debits" in fields:
                    from .milestone_plan import GrantDebit, MilestoneWindow

                    fields["debits"] = tuple(GrantDebit.read(row) for row in fields["debits"])
                    return MilestoneWindow(**fields)
                return ResumedWindow(**fields)
            if fields["verification"] is not None:
                fields["verification"] = WindowVerification(**fields["verification"])
            return cls(**fields)
        except (KeyError, TypeError, ValueError):
            raise Refused("window.invalid_plan") from None

    @property
    def instance_id(self):
        """Stable only for this process lifetime and assigned source, including across approvals."""
        return window_instance(self.node, self.slot, self.pid, self.created_at)

    @property
    def release(self):
        if self.manual:
            return "manual.1." + digest(asdict(self))
        prefix = "verify.4." if self.verification else "window.4." if self.capabilities else "observe.4."
        return prefix + digest(asdict(self))

    @property
    def manual(self):
        return any(op.name.startswith("manual.") for op in self.capabilities)

    @property
    def resource(self):
        return RESOURCE if self.capabilities else f"window.observe.{self.pid}"

    @property
    def permitted(self):
        return self.capabilities

    @property
    def operations(self):
        return tuple(step.name for step in self.permitted)

    @property
    def conditions(self):
        return tuple(op.name for op in self.capabilities if op.action == FOCUS)

    def check_binding(self, binding):
        require((binding.node, binding.slot, binding.kind, binding.width, binding.height)
                == (self.node, self.slot, "window", self.width, self.height), "window.binding_changed")


@dataclass(frozen=True, slots=True)
class LauncherBinding:
    """Public chain of an exit request, its optional confirmation action and the previous instance."""

    node: str
    slot: str
    client_id: str
    stop_run: str
    grant: str
    command_id: str
    previous_run: str
    previous_release: str
    previous_instance_id: str
    exit_review: str | None = field(default=None, kw_only=True)
    exit_run: str | None = field(default=None, kw_only=True)
    exit_proof: str | None = field(default=None, kw_only=True)
    rejected_runs: tuple[str, ...] = field(default=(), kw_only=True)

    def __post_init__(self):
        require(token(self.node) and token(self.slot)
                and _valid_predecessor(self.client_id, self.previous_run, self.previous_release)
                and all(hex_string(v, 32) for v in (self.stop_run, self.command_id))
                and self.stop_run != self.previous_run and hex_string(self.grant)
                and hex_string(self.previous_instance_id)
                and (self.exit_review is None or hex_string(self.exit_review)), "session.invalid_launcher")
        require((self.exit_run is None and self.exit_proof is None) or (
                self.exit_review and hex_string(self.exit_run, 32) and hex_string(self.exit_proof)
                and self.exit_run not in (self.previous_run, self.stop_run)), "session.invalid_exit")
        require(isinstance(self.rejected_runs, (tuple, list))
                and (not self.rejected_runs or self.exit_review)
                and all(hex_string(r, 32) and r not in (self.previous_run, self.stop_run, self.exit_run)
                        for r in self.rejected_runs)
                and len(set(self.rejected_runs)) == len(self.rejected_runs), "session.invalid_rejection")
        object.__setattr__(self, "rejected_runs", tuple(self.rejected_runs))


@dataclass(frozen=True, slots=True, kw_only=True)
class ExitWindow(WindowPlan):
    """The last action on the original instance. Its only positive result is a witnessed process exit."""

    request: LauncherBinding
    stamp: str
    expires_at: int
    area: tuple[int, int, int, int]

    def __post_init__(self):
        WindowPlan.__post_init__(self)
        require(type(self.request) is LauncherBinding and self.request.exit_review and not self.request.exit_run
                and self.verification is None and (self.node, self.slot) == (self.request.node, self.request.slot)
                and self.instance_id == self.request.previous_instance_id and hex_string(self.stamp)
                and number(self.expires_at, 1) and len(self.capabilities) == 1
                and type(self.capabilities[0]) is WindowOperation and self.capabilities[0].action == CLICK
                and self.capabilities[0].max_uses == 1 and self.capabilities[0].order is None
                and isinstance(self.area, tuple), "session.invalid_exit")
        check_area(list(self.area), self)

    def assignment(self):
        # A first admission has no predecessor. Its signed identity stays immutable after a refusal.
        document = asdict(self)
        if not self.request.rejected_runs:
            del document["request"]["rejected_runs"]
        return document

    @property
    def release(self):
        return "exit.1." + digest(self.assignment())

    def check_arguments(self, arguments):
        require(isinstance(arguments, dict) and check_area(arguments.get("area"), self) == self.area,
                "session.exit_area_changed")


@dataclass(frozen=True, slots=True)
class TriggerRefusal:
    """A closed, unapplied attempt. Bind both journals without carrying coordinates or credentials."""

    run_id: str
    proof: str

    def __post_init__(self):
        require(hex_string(self.run_id, 32) and hex_string(self.proof), "session.invalid_rejection")

    @classmethod
    def from_receipt(cls, *, run_id, grant, command_id, step, instance, release, operation, evidence, stop):
        require(hex_string(run_id, 32) and hex_string(grant) and hex_string(command_id, 32)
                and stop.grant == grant and stop.reason == "execution.finished" and stop.cancellation == "returned"
                and ((stop.command_id is None and stop.release is None)
                     or (stop.command_id == command_id and stop.release == "not_held"))
                and valid_code(evidence.get("code"))
                and evidence == dict(phase="admission", code=evidence["code"], state_version=0,
                                     release="not_held", boundary_ns=None), "session.invalid_rejection")
        return cls(run_id, digest(dict(run=run_id, grant=grant, id=command_id, step=step, instance=instance,
                                       release=release, operation=operation, evidence=evidence, stop=asdict(stop))))

    @classmethod
    def read_chain(cls, values):
        require(isinstance(values, (tuple, list)),
                "session.invalid_rejection")
        chain = tuple(cls(**v) if isinstance(v, dict) else v for v in values)
        require(all(type(v) is cls for v in chain) and len({v.run_id for v in chain}) == len(chain),
                "session.invalid_rejection")
        return chain


@dataclass(frozen=True, slots=True, kw_only=True)
class LauncherWindow(WindowPlan):
    """One local approval for either focus or a single UI trigger after the proved exit."""

    launcher: LauncherBinding
    stamp: str
    expires_at: int
    ancestors: tuple[str, ...]
    trigger_refusals: tuple[TriggerRefusal, ...] = ()

    def __post_init__(self):
        WindowPlan.__post_init__(self)
        rejected = TriggerRefusal.read_chain(self.trigger_refusals)
        object.__setattr__(self, "trigger_refusals", rejected)
        require(type(self.launcher) is LauncherBinding and self.verification is None
                and (self.node, self.slot) == (self.launcher.node, self.launcher.slot)
                and self.instance_id != self.launcher.previous_instance_id and hex_string(self.stamp)
                and number(self.expires_at, 1) and len(self.capabilities) == 1
                and type(self.capabilities[0]) is WindowOperation and self.capabilities[0].action in (FOCUS, CLICK)
                and self.capabilities[0].max_uses == 1 and self.capabilities[0].order is None
                and isinstance(self.ancestors, tuple) and len(self.ancestors) <= (0 if self.conditions else 1)
                and all(hex_string(run, 32) for run in self.ancestors)
                and (not rejected or (not self.conditions and not any(
                    r.run_id in self.ancestors for r in rejected))), "session.invalid_launcher")

    def assignment(self):
        """One canonical document for the approval and both admission journals."""
        document = asdict(self)
        if not self.trigger_refusals:
            del document["trigger_refusals"]
        return document

    @property
    def release(self):
        return "launcher.1." + digest(self.assignment())

    @property
    def purpose(self):
        return "focus" if self.conditions else "trigger"


@dataclass(frozen=True, slots=True, kw_only=True)
class ResumedWindow(WindowPlan):
    """The owner can approve only the remaining operations. No read lease can carry commands."""

    resume: ResumeBinding
    admission: int
    previous: str

    def __post_init__(self):
        WindowPlan.__post_init__(self)
        require(isinstance(self.resume, ResumeBinding) and self.verification is None
                and number(self.admission, 1)
                and (self.previous == "" if self.admission == 1 else hex_string(self.previous)), "resume.invalid_plan")
        self._check_limits()

    def _check_limits(self):
        require(all(op.max_uses == 1 for op in self.capabilities), "resume.invalid_plan")

    @property
    def release(self):
        prefix = "resume.window.2." if self.capabilities else "resume.observe.2."
        return prefix + digest(asdict(self))


def plan_admission(plan, run):
    """Bind the plan catalogue only for callers of the pilot protocol."""
    from .milestone_plan import MilestoneWindow
    from .session_plan import PreparationWindow

    require(isinstance(plan, ResumedWindow)
            or (type(plan) in (WindowPlan, ExitWindow, LauncherWindow, PreparationWindow) and not plan.verification),
            "resume.invalid_admission")
    template = plan.assignment() if isinstance(plan, (ExitWindow, LauncherWindow)) else asdict(plan)
    rights = tuple(digest(op) for op in template.pop("capabilities"))
    if not isinstance(plan, ResumedWindow):
        return Admission(1, "", run, plan.release, None, digest(template), rights)
    del template["admission"], template["previous"]
    if isinstance(plan, MilestoneWindow):
        # Every attempt must retain the original catalogue and interruption.
        # Additional debits can only come from prior, resolved grants.
        template["debits"] = template["debits"][:plan.original_grants]
        template["catalogue"] = rights
        del template["boundary"]
    return Admission(plan.admission, plan.previous, run, plan.release, plan.resume, digest(template), rights)


class WindowAllowance:
    """Per-grant resource constraints. Operations without an order may be interleaved freely."""

    def __init__(self, plan):
        self._operations = {op.name: op for op in plan.permitted}
        self._single = plan.manual
        self._uses = {}
        self._order = 0

    def check(self, name):
        op = self._operations.get(name)
        require(op is not None, "window.operation_denied")
        require(not self._single or not self._uses, "window.limit")
        require(op.order is None or op.order >= self._order, "window.order")
        require(op.max_uses is None or self._uses.get(name, 0) < op.max_uses, "window.limit")
        return op

    def consume(self, name):
        op = self.check(name)
        if op.max_uses is not None:
            self._uses[name] = self._uses.get(name, 0) + 1
        if op.order is not None:
            self._order = op.order
