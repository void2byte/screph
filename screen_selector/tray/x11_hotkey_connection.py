"""Private-worker, passive X11 shortcut matching; importing this module is inert.

Only the finite PortableText catalog below is accepted.  Matching uses the
selected master's observed physical keys and a frozen XKB lookup table, rather
than fixed Linux scan codes or a guessed effective XKB state.  A non-Latin
group can use the first *verified* Latin group, provided that group uniquely
maps all four catalog letters.  Caps/Num Lock are ignored only after checking
their actual modifier roles and all four lock combinations in that table.

This source foundation deliberately refuses multi-master topology, unsupported
XKB processing controls, unproved modifier state and unfamiliar releases.
Group/map/control changes discard the complete observation and rearm saved
bindings only after a newly compiled map and a fenced, fully idle baseline.
It does not claim exclusive shortcut availability or qualified desktop parity.
The parent must isolate Xlib in its own process: X calls can block or terminate
that process.  No keystroke payload belongs on the parent transport.

Controls are checked on both the master and its verified keyboard sources:
Xorg processes each device's XKB filters separately before logical delivery.
An observation_epoch belongs to this native observation, independently of the
parent request generation. Native desktop and packaged-runtime qualification
remain separate from this source contract.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .x11_hotkey_keymap import ServerKeymap

MAX_BINDINGS = 8
MAX_EVENTS = 4096
MAX_DEVICES = 256
MAX_KEYCODE = 255
KEY_REPEAT = 1 << 16
MAX_PENDING_PROOFS = 128
MAX_PENDING_ACTIVATIONS = 64
PROOF_TIMEOUT = 0.5
MAX_OBSERVATION_EPOCH = (1 << 63) - 1
# XKB.h: SlowKeys, BounceKeys, StickyKeys, MouseKeys, Overlay1 and Overlay2.
# These filter/delay events, latch modifiers, replace keys or turn keys into
# pointer events. Feedback/bell and repeat controls do not rewrite this match.
UNSUPPORTED_CONTROLS = sum(1 << bit for bit in (1, 2, 3, 4, 10, 11))
ALL_BOOLEAN_CONTROLS = 0x1FFF

# These are logical modifier indexes, not X11 modifier masks.
SHIFT, CONTROL, ALT = 1, 2, 4
SHORTCUTS = {
    "Alt+Shift+E": (ALT | SHIFT, ord("e")),
    "Ctrl+Alt+S": (CONTROL | ALT, ord("s")),
    "Ctrl+Shift+E": (CONTROL | SHIFT, ord("e")),
    "Alt+F10": (ALT, 0xFFC7),
    "F11": (0, 0xFFC8),
    "F2": (0, 0xFFBF),
    "Ctrl+Alt+R": (CONTROL | ALT, ord("r")),
    "Ctrl+Alt+P": (CONTROL | ALT, ord("p")),
}
ERROR_CODES = frozenset({
    "x11_worker_required", "x11_worker_thread_required", "x11_connection_closed",
    "x11_session_unsupported", "x11_display_unavailable", "x11_native_library_missing",
    "x11_xinput_unavailable", "x11_xkb_unavailable", "x11_topology_unsupported",
    "x11_mapping_unsupported", "x11_mapping_changed", "x11_state_unproven",
    "x11_event_budget_exceeded", "x11_protocol_error", "x11_native_failed",
    "x11_bindings_invalid", "x11_controls_unsupported",
})


class X11HotkeyError(RuntimeError):
    """An intentionally finite diagnostic, safe to send to the parent process."""

    def __init__(self, code: str) -> None:
        self.code = code if code in ERROR_CODES else "x11_native_failed"
        super().__init__(self.code)


@dataclass(frozen=True, slots=True)
class NativeState:
    group: int = 0
    base_group: int = 0
    latched_group: int = 0
    locked_group: int = 0
    mods: int = 0
    base_mods: int = 0
    latched_mods: int = 0
    locked_mods: int = 0
    lookup_mods: int = 0

    @property
    def group_signature(self) -> tuple[int, ...]:
        return (self.group, self.base_group, self.latched_group, self.locked_group)


@dataclass(frozen=True, slots=True)
class NativeKey:
    keycode: int
    modifier_mask: int
    # [XKB group 0..3][none/caps/num/both][logical modifier index 0..7]
    symbols: tuple[tuple[tuple[int, ...], ...], ...]


@dataclass(frozen=True, slots=True)
class NativeControls:
    deviceid: int
    enabled: int = 0
    internal_mask: int = 0
    internal_real_mods: int = 0
    internal_vmods: int = 0
    num_groups: int = 4
    groups_wrap: int = 0


@dataclass(frozen=True, slots=True)
class NativeKeymap:
    master_keyboard: int
    master_pointer: int
    sources: frozenset[int]
    keys: tuple[NativeKey, ...]
    alt_mask: int
    caps_mask: int = 0
    num_mask: int = 0
    controls: tuple[NativeControls, ...] = ()
    server_maps: tuple[ServerKeymap, ...] = ()


@dataclass(frozen=True, slots=True)
class NativeEvent:
    kind: str
    deviceid: int = 0
    sourceid: int = 0
    keycode: int = 0
    flags: int = 0
    state: NativeState | None = None
    time: int = 0
    event_type: int = 0


@dataclass(frozen=True, slots=True)
class NativeBatch:
    events: tuple[NativeEvent, ...] = ()
    # These fields exist only on initial/rearm idle proofs, never guessed from
    # raw events.  settled=False means input crossed the snapshot fence.
    held: frozenset[int] = frozenset()
    state: NativeState | None = None
    settled: bool = True


@dataclass(frozen=True, slots=True)
class _Binding:
    action: str
    modifiers: int
    keycodes: frozenset[int]


@dataclass(frozen=True, slots=True)
class _PendingBinding:
    action: str
    modifiers: int
    groups: tuple[frozenset[int], ...]


@dataclass(slots=True)
class _ModifierFact:
    mask: int
    required: bool
    created: float
    verified: bool = False


@dataclass(slots=True)
class _StateProof:
    mask: int
    created: float
    matched: bool = False


_ACTION = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
_DISPLAY = re.compile(r"(?::|unix:|unix/:)[0-9]{1,5}(?:\.[0-9]{1,3})?\Z")
_MODIFIER_SYMBOLS = {
    0xFFE1: SHIFT, 0xFFE2: SHIFT, 0xFFE3: CONTROL, 0xFFE4: CONTROL,
    0xFFE9: ALT, 0xFFEA: ALT,
}
_CAPS, _NUM = 0xFFE5, 0xFF7F
_ALTGR = frozenset({0xFE03, 0xFE11, 0xFF7E})  # Level3, Level5, Mode_switch
_TERMINAL_EVENTS = frozenset({"hierarchy", "device"})
_REARM_EVENTS = frozenset({"mapping", "controls"})


def validate_bindings(bindings: Mapping[str, str]) -> dict[str, str]:
    """Validate the complete candidate before altering a working registration."""
    if not isinstance(bindings, Mapping) or len(bindings) > MAX_BINDINGS:
        raise X11HotkeyError("x11_bindings_invalid")
    result: dict[str, str] = {}
    used: set[str] = set()
    for action, shortcut in bindings.items():
        if (not isinstance(action, str) or not _ACTION.fullmatch(action)
                or not isinstance(shortcut, str) or shortcut not in SHORTCUTS
                or shortcut in used):
            raise X11HotkeyError("x11_bindings_invalid")
        result[action] = shortcut
        used.add(shortcut)
    return result


def _normalized(symbol: int) -> int:
    return symbol + 32 if ord("A") <= symbol <= ord("Z") else symbol


def _single_bit(mask: int) -> bool:
    return isinstance(mask, int) and 0 < mask < 256 and mask & (mask - 1) == 0


def _default_native():
    # Deliberately deferred; construction and ordinary imports never load Xlib.
    from .x11_hotkey_native import NativeX11Hotkeys

    return NativeX11Hotkeys(worker_process=True)


class X11HotkeyConnection:
    """Thread-owned observer used exclusively by the isolated hotkey helper.

    The injectable adapter provides open(display), prepare()->NativeKeymap,
    idle_batch(timeout)->NativeBatch, events(timeout)->NativeBatch and close().
    A valid nonempty replacement starts a fresh observation epoch and idle gate. An
    invalid candidate preserves the old registration; native proof failures
    retire it. Group/map/control changes rearm automatically; topology and
    unproved state remain terminal. At most one prepare runs in one poll.
    Modifier transition proofs can arrive on either side of a batch boundary;
    pending actions stay private for at most PROOF_TIMEOUT, with finite budgets.
    """

    def __init__(self, *, worker_process: bool = False,
                 native_factory: Callable | None = None,
                 environment: Mapping[str, str] | None = None,
                 platform: str | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._worker_process = worker_process
        self._native_factory = native_factory or _default_native
        self._environment = dict(environment) if environment is not None else None
        self._platform = platform
        self._clock = clock or time.monotonic
        self._native = None
        self._owner: int | None = None
        self._bindings: dict[str, str] = {}
        self._compiled: tuple[_Binding, ...] = ()
        self._pending_bindings: tuple[_PendingBinding, ...] = ()
        self._keymap: NativeKeymap | None = None
        self._keys: dict[int, NativeKey] = {}
        self._roles: dict[int, int] = {}
        self._forbidden: set[int] = set()
        self._held: set[tuple[int, int]] = set()
        self._state: NativeState | None = None
        self._facts: dict[tuple[int, int, int], _ModifierFact] = {}
        self._proofs: dict[tuple[int, int, int], _StateProof] = {}
        self._pending_actions: list[str] = []
        self._observation_epoch = 0
        self._observation_identity = None
        self._identity_retired = False
        self._needs_prepare = False
        self.readiness = "closed"
        self.last_error: str | None = None

    @property
    def observation_epoch(self) -> int:
        return self._observation_epoch

    def _check_thread(self, *, opened: bool = True) -> None:
        if self._owner is not None and self._owner != threading.get_ident():
            raise X11HotkeyError("x11_worker_thread_required")
        if opened and self._native is None:
            raise X11HotkeyError("x11_connection_closed")

    def _display(self) -> str:
        env = os.environ if self._environment is None else self._environment
        display = env.get("DISPLAY", "")
        if ((self._platform or sys.platform) != "linux"
                or env.get("XDG_SESSION_TYPE", "").lower() != "x11"
                or env.get("WAYLAND_DISPLAY") or env.get("XWAYLAND_DISPLAY")):
            raise X11HotkeyError("x11_session_unsupported")
        if not isinstance(display, str) or not _DISPLAY.fullmatch(display):
            raise X11HotkeyError("x11_display_unavailable")
        return display

    def open(self, bindings: Mapping[str, str]) -> None:
        self._check_thread(opened=False)
        if self._native is not None:
            raise X11HotkeyError("x11_native_failed")
        candidate = validate_bindings(bindings)
        if not self._worker_process:
            raise X11HotkeyError("x11_worker_required")
        display = self._display()
        self._owner = threading.get_ident()
        try:
            self._native = self._native_factory()
            self._native.open(display)
            # This is a new native display; a retired numeric identity from a
            # previous display cannot be restored merely by prepare().
            self._observation_identity = None
            self._identity_retired = False
            self._rearm(candidate)
        except Exception as error:
            code = error.code if isinstance(error, X11HotkeyError) else "x11_native_failed"
            self._retire(code, "unsupported")
            if self._native is not None:
                try:
                    self._native.close()
                except Exception:
                    pass
            self._native = None
            self._owner = None
            raise X11HotkeyError(code) from None

    def replace_bindings(self, bindings: Mapping[str, str]) -> None:
        self._check_thread()
        candidate = validate_bindings(bindings)
        # Candidate errors above are atomic.  A map/topology/native proof error
        # below must never keep an old numeric device identity alive.
        try:
            self._rearm(candidate)
        except Exception as error:
            code = error.code if isinstance(error, X11HotkeyError) else "x11_native_failed"
            self._retire(code, "mapping_changed")
            raise X11HotkeyError(code) from None

    def _rearm(self, bindings: dict[str, str]) -> None:
        # Invalidate before a native call or read can block, fail or reenter.
        self._retire(None, "arming" if bindings else "muted")
        if self.last_error:
            raise X11HotkeyError(self.last_error)
        if self._identity_retired:
            raise X11HotkeyError("x11_topology_unsupported")
        self._bindings = dict(bindings)
        if not bindings:
            return
        self._needs_prepare = True
        self._prepare_observation(0.0)

    def _prepare_observation(self, timeout: float) -> None:
        if self._identity_retired:
            raise X11HotkeyError("x11_topology_unsupported")
        keymap = self._native.prepare()
        compiled, keys, roles, forbidden = self._compile(self._bindings, keymap)
        identity = (keymap.master_keyboard, keymap.master_pointer, keymap.sources)
        if self._observation_identity is not None and identity != self._observation_identity:
            raise X11HotkeyError("x11_topology_unsupported")
        self._observation_identity = identity
        self._keymap, self._keys, self._roles = keymap, keys, roles
        self._forbidden, self._pending_bindings = forbidden, compiled
        self._needs_prepare = False
        self._try_idle(self._native.idle_batch(timeout))

    def _restart_observation(self) -> None:
        self._retire(None, "arming")
        if self.last_error:
            raise X11HotkeyError(self.last_error)
        self._needs_prepare = True

    @staticmethod
    def _validate_controls(keymap: NativeKeymap) -> None:
        required = keymap.sources | {keymap.master_keyboard}
        if (len(keymap.controls) != len(required)
                or any(not isinstance(value, NativeControls) for value in keymap.controls)
                or {value.deviceid for value in keymap.controls} != required):
            raise X11HotkeyError("x11_controls_unsupported")
        for value in keymap.controls:
            if (type(value.enabled) is not int or value.enabled & ~ALL_BOOLEAN_CONTROLS
                    or value.enabled & UNSUPPORTED_CONTROLS
                    or value.internal_mask or value.internal_real_mods or value.internal_vmods
                    or type(value.num_groups) is not int or not 1 <= value.num_groups <= 4
                    or type(value.groups_wrap) is not int or not 0 <= value.groups_wrap <= 255):
                raise X11HotkeyError("x11_controls_unsupported")

    def _compile(self, bindings: dict[str, str], keymap: NativeKeymap):
        if (not isinstance(keymap, NativeKeymap)
                or not 0 < keymap.master_keyboard < 256
                or not 0 < keymap.master_pointer <= 65535
                or keymap.master_keyboard == keymap.master_pointer
                or not 0 < len(keymap.sources) <= MAX_DEVICES
                or any(not isinstance(source, int) or not 0 < source <= 65535
                       or source in {keymap.master_keyboard, keymap.master_pointer}
                       for source in keymap.sources)):
            raise X11HotkeyError("x11_topology_unsupported")
        self._validate_controls(keymap)
        if (not _single_bit(keymap.alt_mask) or keymap.alt_mask & (1 | 4)
                or any(mask and not _single_bit(mask)
                       for mask in (keymap.caps_mask, keymap.num_mask))
                or keymap.caps_mask & keymap.num_mask
                or (keymap.caps_mask | keymap.num_mask) & (1 | 4 | keymap.alt_mask)
                or not 1 <= len(keymap.keys) <= 248):
            raise X11HotkeyError("x11_mapping_unsupported")
        keys, roles, forbidden = {}, {}, set()
        expected_masks = {SHIFT: 1, CONTROL: 4, ALT: keymap.alt_mask}
        locks = keymap.caps_mask | keymap.num_mask
        seen_locks = 0
        for key in keymap.keys:
            if (not isinstance(key, NativeKey) or not 8 <= key.keycode <= MAX_KEYCODE
                    or key.keycode in keys or not 0 <= key.modifier_mask <= 255
                    or len(key.symbols) != 4
                    or any(len(group) != 4 or any(len(row) != 8 for row in group)
                           for group in key.symbols)):
                raise X11HotkeyError("x11_mapping_unsupported")
            keys[key.keycode] = key
            plain = {group[0][0] for group in key.symbols if group[0][0]}
            role_symbols = plain & (_MODIFIER_SYMBOLS.keys() | {_CAPS, _NUM} | _ALTGR)
            role_values = {_MODIFIER_SYMBOLS[symbol] for symbol in role_symbols
                           if symbol in _MODIFIER_SYMBOLS}
            if plain & _ALTGR:
                forbidden.add(key.keycode)
            elif role_values:
                if len(role_values) != 1 or plain - _MODIFIER_SYMBOLS.keys():
                    raise X11HotkeyError("x11_mapping_unsupported")
                role = next(iter(role_values))
                if key.modifier_mask != expected_masks[role]:
                    raise X11HotkeyError("x11_mapping_unsupported")
                roles[key.keycode] = role
            elif role_symbols & {_CAPS, _NUM}:
                if len(plain) != 1:
                    raise X11HotkeyError("x11_mapping_unsupported")
                expected = keymap.caps_mask if _CAPS in plain else keymap.num_mask
                if not expected or key.modifier_mask != expected:
                    raise X11HotkeyError("x11_mapping_unsupported")
                seen_locks |= expected
            elif key.modifier_mask:
                forbidden.add(key.keycode)
            if key.modifier_mask & locks and plain not in ({_CAPS}, {_NUM}):
                raise X11HotkeyError("x11_mapping_unsupported")
        if (seen_locks != locks
                or not {SHIFT, CONTROL, ALT}.issubset(set(roles.values()))):
            raise X11HotkeyError("x11_mapping_unsupported")
        # First complete unambiguous Latin group, rather than assuming group 0.
        latin = None
        for group in range(4):
            if all(sum(_normalized(key.symbols[group][0][0]) == ord(letter)
                       and not key.modifier_mask for key in keys.values()) == 1
                   for letter in "esrp"):
                latin = group
                break
        if latin is None:
            raise X11HotkeyError("x11_mapping_unsupported")
        # The active group is supplied by the initial native state.  Compile
        # every frozen group up front so an idle proof can select it atomically.
        compiled = []
        for action, shortcut in bindings.items():
            modifiers, wanted = SHORTCUTS[shortcut]
            per_group = []
            for group in range(4):
                matches = [key for key in keys.values() if not key.modifier_mask
                           and _normalized(key.symbols[group][0][modifiers]) == wanted]
                if not matches and wanted < 128:
                    matches = [key for key in keys.values() if not key.modifier_mask
                               and _normalized(key.symbols[latin][0][modifiers]) == wanted]
                    lookup_group = latin
                else:
                    lookup_group = group
                if not matches or any(
                        any(_normalized(key.symbols[lookup_group][lock][modifiers]) != wanted
                            for lock in range(4)) for key in matches):
                    raise X11HotkeyError("x11_mapping_unsupported")
                per_group.append(frozenset(key.keycode for key in matches))
            compiled.append(_PendingBinding(action, modifiers, tuple(per_group)))
        from .x11_hotkey_keymap import validate_keymaps

        groups = next(control.num_groups for control in keymap.controls
                      if control.deviceid == keymap.master_keyboard)
        contexts = tuple((code, group,
                          (1 if binding.modifiers & SHIFT else 0)
                          | (4 if binding.modifiers & CONTROL else 0)
                          | (keymap.alt_mask if binding.modifiers & ALT else 0) | lock)
                         for binding in compiled for group in range(groups)
                         for code in binding.groups[group]
                         for lock in (0, keymap.caps_mask, keymap.num_mask, locks))
        validate_keymaps(keymap.server_maps, keymap.controls, keymap.master_keyboard,
                         keymap.sources, contexts,
                         {code: key.modifier_mask for code, key in keys.items()})
        return tuple(compiled), keys, roles, forbidden

    def _validate_state(self, state: NativeState, *, transient_group=False) -> None:
        locks = self._keymap.caps_mask | self._keymap.num_mask
        groups = next(control.num_groups for control in self._keymap.controls
                      if control.deviceid == self._keymap.master_keyboard)
        if (not isinstance(state, NativeState) or not 0 <= state.group < groups
                or not 0 <= state.locked_group < groups
                or not transient_group and (state.base_group or state.latched_group
                                            or state.group != state.locked_group)
                or state.latched_mods or state.locked_mods & ~locks
                or state.mods != (state.base_mods | state.locked_mods)
                or state.lookup_mods & ~locks != state.mods & ~locks):
            raise X11HotkeyError("x11_state_unproven")

    def _check_continuity(self, batch: NativeBatch) -> None:
        if not isinstance(batch, NativeBatch) or len(batch.events) > MAX_EVENTS:
            raise X11HotkeyError("x11_event_budget_exceeded")
        # Invalidation dominates all candidate actions from this batch, even
        # when its event occurs after a seemingly matching key press.
        if any(not isinstance(event, NativeEvent) for event in batch.events):
            raise X11HotkeyError("x11_state_unproven")
        if any(event.kind in _TERMINAL_EVENTS for event in batch.events):
            self._identity_retired = True
            raise X11HotkeyError("x11_mapping_changed")
        if self._observation_identity is not None:
            master, _pointer, sources = self._observation_identity
            if any((event.kind == "controls" and event.deviceid not in sources | {master})
                   or (event.kind == "mapping" and event.deviceid
                       and event.deviceid not in sources | {master})
                   or (event.kind in {"press", "release"} and event.deviceid == master
                       and event.sourceid not in sources) for event in batch.events):
                self._identity_retired = True
                raise X11HotkeyError("x11_topology_unsupported")

    def _validate_batch(self, batch: NativeBatch) -> bool:
        self._check_continuity(batch)
        changed = any(event.kind in _REARM_EVENTS for event in batch.events)
        group = self._state.group_signature if self._state is not None else None
        for event in batch.events:
            if event.kind in _REARM_EVENTS:
                continue
            elif event.kind in {"press", "release"}:
                if event.deviceid != self._keymap.master_keyboard:
                    continue
                if (event.sourceid not in self._keymap.sources
                        or event.keycode not in self._keys or event.flags & ~KEY_REPEAT
                        or event.kind == "release" and event.flags & KEY_REPEAT
                        or not isinstance(event.time, int) or not 0 <= event.time <= 0xFFFFFFFF):
                    raise X11HotkeyError("x11_state_unproven")
            elif event.kind == "state":
                if event.deviceid != self._keymap.master_keyboard:
                    continue
                # Controls/map notification invalidates the old state too:
                # e.g. StickyKeys may already have latched a modifier here.
                # Reread controls before interpreting any of that observation.
                if changed:
                    continue
                self._validate_state(event.state, transient_group=True)
                if group is not None and event.state.group_signature != group:
                    changed = True
                group = event.state.group_signature
            else:
                raise X11HotkeyError("x11_state_unproven")
        return changed

    def _try_idle(self, batch: NativeBatch) -> None:
        if self._validate_batch(batch):
            # A map/controls event inside either side of the idle fence cannot
            # certify the just-read map. Reread once on the next poll instead.
            self._restart_observation()
            return
        if not batch.settled or batch.state is None:
            return
        self._validate_state(batch.state, transient_group=True)
        locks = self._keymap.caps_mask | self._keymap.num_mask
        if (batch.held or batch.state.base_mods & ~locks or batch.state.base_group
                or batch.state.latched_group or batch.state.group != batch.state.locked_group):
            return
        self._state = batch.state
        self._compiled = tuple(_Binding(binding.action, binding.modifiers, binding.groups[batch.state.group])
                               for binding in self._pending_bindings)
        self._pending_bindings = ()
        self._held.clear()
        self.readiness = "ready"

    def _physical_modifiers(self) -> tuple[int, int, bool]:
        logical, native, forbidden = 0, 0, False
        for _, keycode in self._held:
            logical |= self._roles.get(keycode, 0)
            native |= self._keys[keycode].modifier_mask
            forbidden |= keycode in self._forbidden
        return logical, native, forbidden

    def _match_proof(self, token: tuple[int, int, int]) -> None:
        fact, proof = self._facts.get(token), self._proofs.get(token)
        if fact is not None and proof is not None:
            if fact.mask != proof.mask:
                raise X11HotkeyError("x11_state_unproven")
            fact.verified = proof.matched = True

    def _record_modifier(self, event: NativeEvent, before: int, after: int) -> None:
        locks = self._keymap.caps_mask | self._keymap.num_mask
        if not self._keys[event.keycode].modifier_mask & ~locks:
            return
        before, after = before & ~locks, after & ~locks
        token = (event.time, event.keycode, 2 if event.kind == "press" else 3)
        required = before != after
        existing = self._facts.get(token)
        if existing is not None:
            # XKB has no sourceid.  Two same-time physical edges with different
            # union states cannot be distinguished; two required transitions
            # sharing one token likewise cannot borrow one state notification.
            if existing.mask != after or existing.required and required:
                raise X11HotkeyError("x11_state_unproven")
            existing.required |= required
        else:
            self._facts[token] = _ModifierFact(after, required, self._clock())
        self._match_proof(token)

    def _record_state(self, event: NativeEvent) -> None:
        locks = self._keymap.caps_mask | self._keymap.num_mask
        previous = self._state.base_mods & ~locks
        observed = event.state.base_mods & ~locks
        self._state = event.state
        if observed == previous:
            return  # Proven benign lock changes do not need raw correlation.
        if (event.keycode not in self._keys or event.event_type not in {2, 3}
                or not self._keys[event.keycode].modifier_mask & ~locks
                or not isinstance(event.time, int) or not 0 <= event.time <= 0xFFFFFFFF):
            raise X11HotkeyError("x11_state_unproven")
        token = (event.time, event.keycode, event.event_type)
        if token in self._proofs:
            raise X11HotkeyError("x11_state_unproven")
        self._proofs[token] = _StateProof(observed, self._clock())
        self._match_proof(token)

    def _publish_proven_actions(self) -> tuple[str, ...]:
        now = self._clock()
        if (len(self._facts) > MAX_PENDING_PROOFS or len(self._proofs) > MAX_PENDING_PROOFS
                or len(self._pending_actions) > MAX_PENDING_ACTIVATIONS):
            raise X11HotkeyError("x11_event_budget_exceeded")
        pending = [fact for fact in self._facts.values() if fact.required and not fact.verified]
        pending.extend(proof for proof in self._proofs.values() if not proof.matched)
        if any(now - proof.created >= PROOF_TIMEOUT for proof in pending):
            raise X11HotkeyError("x11_state_unproven")
        # Remember completed tokens briefly so an opposite-extension event in
        # the adjacent batch can still be checked.  Never grow a key history.
        self._facts = {token: fact for token, fact in self._facts.items()
                       if fact.required and not fact.verified or now - fact.created < PROOF_TIMEOUT}
        self._proofs = {token: proof for token, proof in self._proofs.items()
                        if not proof.matched or now - proof.created < PROOF_TIMEOUT}
        if pending:
            return ()
        _, physical_mask, _ = self._physical_modifiers()
        locks = self._keymap.caps_mask | self._keymap.num_mask
        if physical_mask & ~locks != self._state.base_mods & ~locks:
            raise X11HotkeyError("x11_state_unproven")
        result = tuple(self._pending_actions)
        self._pending_actions.clear()
        return result

    def poll(self, timeout: float) -> tuple[str, ...]:
        self._check_thread()
        if (not isinstance(timeout, (int, float)) or not 0 <= timeout <= 1
                or isinstance(timeout, bool)):
            raise X11HotkeyError("x11_native_failed")
        try:
            if self.readiness in {"mapping_changed", "unsupported", "muted"}:
                # Still drain a bounded adapter queue while muted/retired.
                # Topology destruction must remain sticky across mute: fresh
                # idle/tuple equality cannot prove continuity after ID reuse.
                self._check_continuity(self._native.events(float(timeout)))
                return ()
            if self.readiness == "arming":
                if self._needs_prepare:
                    self._prepare_observation(float(timeout))
                else:
                    self._try_idle(self._native.idle_batch(float(timeout)))
                return ()
            batch = self._native.events(float(timeout))
            if self._validate_batch(batch):
                self._restart_observation()
                self._prepare_observation(0.0)
                return ()
            for event in batch.events:
                if event.deviceid != self._keymap.master_keyboard:
                    continue
                if event.kind == "state":
                    self._record_state(event)
                    continue
                pair = (event.sourceid, event.keycode)
                if event.kind == "release":
                    if pair not in self._held:
                        raise X11HotkeyError("x11_state_unproven")
                    _, before, _ = self._physical_modifiers()
                    self._held.remove(pair)
                    _, after, _ = self._physical_modifiers()
                    self._record_modifier(event, before, after)
                    continue
                if event.flags & KEY_REPEAT:
                    if pair not in self._held:
                        raise X11HotkeyError("x11_state_unproven")
                    continue
                if pair in self._held:
                    continue
                already_held = any(keycode == event.keycode for _, keycode in self._held)
                _, before, _ = self._physical_modifiers()
                self._held.add(pair)
                modifiers, after, forbidden = self._physical_modifiers()
                self._record_modifier(event, before, after)
                if not already_held and not forbidden:
                    self._pending_actions.extend(binding.action for binding in self._compiled
                                                 if modifiers == binding.modifiers
                                                 and event.keycode in binding.keycodes)
            return self._publish_proven_actions()
        except Exception as error:
            code = error.code if isinstance(error, X11HotkeyError) else "x11_native_failed"
            self._retire(code, "mapping_changed")
            raise X11HotkeyError(code) from None

    def _retire(self, code: str | None, readiness: str) -> None:
        exhausted = self._observation_epoch >= MAX_OBSERVATION_EPOCH
        if not exhausted:
            self._observation_epoch += 1
        self._compiled = ()
        self._pending_bindings = ()
        self._held.clear()
        self._keymap = None
        self._keys.clear()
        self._roles.clear()
        self._forbidden.clear()
        self._state = None
        self._facts.clear()
        self._proofs.clear()
        self._pending_actions.clear()
        self._needs_prepare = False
        self.readiness, self.last_error = readiness, code
        if exhausted:
            # Exhaustion cannot revive an old epoch, but it must not prevent
            # native cleanup. Callers admitting a new observation reject it.
            self.last_error = "x11_state_unproven"
            if readiness != "closed":
                self.readiness = "mapping_changed"

    def close(self) -> None:
        self._check_thread(opened=False)
        native = self._native
        self._retire(None, "closed")
        self._native, self._owner = None, None
        self._observation_identity = None
        self._identity_retired = False
        if native is not None:
            try:
                native.close()
            except Exception as error:
                code = error.code if isinstance(error, X11HotkeyError) else "x11_native_failed"
                self.last_error = code
                raise X11HotkeyError(code) from None
