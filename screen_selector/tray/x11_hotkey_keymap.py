"""Bounded XKB map snapshots and action admission; no Xlib calls or resources.

ABI: xorgproto 2025.1 include/X11/extensions/XKBstr.h and XKB.h.
https://xorg.freedesktop.org/archive/individual/proto/xorgproto-2025.1.tar.xz
Action semantics: Xorg 21.1.24 xkb/xkbActions.c and xkb/xkbUtils.c.
https://xorg.freedesktop.org/archive/individual/xserver/xorg-server-21.1.24.tar.xz
The native owner keeps the description alive while copying and frees it once.
Only immutable, bounded values survive that ownership boundary.
"""

from __future__ import annotations

import ctypes as C
from dataclasses import dataclass

from .x11_hotkey_connection import ALL_BOOLEAN_CONTROLS, NativeControls, X11HotkeyError

MAX_MAP_UNITS = 262144  # Shared across master and sources, not per device.
MAX_LEVELS = 64
NO_ACTION = bytes(8)
_CAPS, _NUM = 0xFFE5, 0xFF7F
_SET_MODS, _LOCK_MODS, _SET_GROUP, _LOCK_GROUP = 1, 3, 4, 6
_SWITCH_SCREEN, _SET_CONTROLS, _LOCK_CONTROLS, _PRIVATE = 0x0D, 0x0E, 0x0F, 0x86
_POINTER_ACTIONS = frozenset(range(7, 11))


class _XkbMods(C.Structure):
    _fields_ = [("mask", C.c_ubyte), ("real_mods", C.c_ubyte), ("vmods", C.c_ushort)]


class _XkbKTMapEntry(C.Structure):
    _fields_ = [("active", C.c_int), ("level", C.c_ubyte), ("mods", _XkbMods)]


class _XkbKeyType(C.Structure):
    _fields_ = [("mods", _XkbMods), ("num_levels", C.c_ubyte), ("map_count", C.c_ubyte),
                ("map", C.POINTER(_XkbKTMapEntry)), ("preserve", C.POINTER(_XkbMods)),
                ("name", C.c_ulong), ("level_names", C.POINTER(C.c_ulong))]


class _XkbSymMap(C.Structure):
    _fields_ = [("kt_index", C.c_ubyte * 4), ("group_info", C.c_ubyte),
                ("width", C.c_ubyte), ("offset", C.c_ushort)]


class _XkbClientMap(C.Structure):
    _fields_ = [("size_types", C.c_ubyte), ("num_types", C.c_ubyte),
                ("types", C.POINTER(_XkbKeyType)), ("size_syms", C.c_ushort),
                ("num_syms", C.c_ushort), ("syms", C.POINTER(C.c_ulong)),
                ("key_sym_map", C.POINTER(_XkbSymMap)), ("modmap", C.POINTER(C.c_ubyte))]


class _XkbBehavior(C.Structure):
    _fields_ = [("type", C.c_ubyte), ("data", C.c_ubyte)]


class _XkbAction(C.Union):
    # Every action member has only bytes; the official union is 8B/align1.
    _fields_ = [("data", C.c_ubyte * 8)]


class _XkbServerMap(C.Structure):
    _fields_ = [("num_acts", C.c_ushort), ("size_acts", C.c_ushort),
                ("acts", C.POINTER(_XkbAction)), ("behaviors", C.POINTER(_XkbBehavior)),
                ("key_acts", C.POINTER(C.c_ushort)), ("explicit", C.POINTER(C.c_ubyte)),
                ("vmods", C.c_ubyte * 16), ("vmodmap", C.POINTER(C.c_ushort))]


@dataclass(frozen=True, slots=True)
class TypeEntry:
    active: bool
    level: int
    mask: int
    real_mods: int = 0
    vmods: int = 0


@dataclass(frozen=True, slots=True)
class KeyType:
    mask: int
    levels: int
    entries: tuple[TypeEntry, ...] = ()
    real_mods: int = 0
    vmods: int = 0


@dataclass(frozen=True, slots=True)
class Key:
    keycode: int
    modifier_mask: int
    group_info: int
    width: int
    type_indices: tuple[int, ...]
    symbols: tuple[int, ...]
    actions: tuple[bytes, ...]
    behavior: tuple[int, int] = (0, 0)
    virtual_mods: int = 0

    @property
    def groups(self) -> int:
        return self.group_info & 15


@dataclass(frozen=True, slots=True)
class ServerKeymap:
    deviceid: int
    minimum: int
    maximum: int
    types: tuple[KeyType, ...]
    keys: tuple[Key, ...]
    vmods: tuple[int, ...]

    @property
    def units(self) -> int:
        return (len(self.keys) + len(self.types) + sum(len(item.entries) for item in self.types)
                + sum(len(key.symbols) + len(key.actions) for key in self.keys))


def _unsupported() -> None:
    raise X11HotkeyError("x11_mapping_unsupported")


def copy_keymap(description, deviceid: int, *, budget: int = MAX_MAP_UNITS) -> ServerKeymap:
    """Copy an owned XkbDesc after checking every native array read's bounds."""
    minimum, maximum = int(description.min_key_code), int(description.max_key_code)
    if (not 0 < deviceid < 128 or int(description.device_spec) != deviceid
            or not 8 <= minimum <= maximum <= 255 or not description.map):
        _unsupported()
    client = C.cast(description.map, C.POINTER(_XkbClientMap)).contents
    server = (C.cast(description.server, C.POINTER(_XkbServerMap)).contents
              if description.server else _XkbServerMap())
    # A fresh FULL GetMap reply can omit absent/default components. Xorg
    # xkb.c XkbSize{KeyActions,KeyBehaviors,Explicit,VirtualModMap} clears
    # present for absent arrays; libX11 1.8.13 XKBGetMap.c/XKBMAlloc.c allocates
    # only present components. NULL behaviors/vmodmap/modmap mean defaults;
    # NULL key_acts is safe only with no non-sentinel actions to associate.
    if (not 1 <= client.num_types <= client.size_types <= 255 or not client.types
            or client.num_syms > client.size_syms or client.num_syms and not client.syms
            or server.num_acts > server.size_acts or server.num_acts and not server.acts
            or not client.key_sym_map or not server.key_acts and server.num_acts > 1):
        _unsupported()
    used = maximum - minimum + 1 + int(client.num_types)

    def reserve(count):
        nonlocal used
        used += count
        if used > budget:
            _unsupported()

    reserve(0)
    types = []
    for index in range(client.num_types):
        value = client.types[index]
        if not 1 <= value.num_levels <= MAX_LEVELS or value.map_count and not value.map:
            _unsupported()
        reserve(int(value.map_count))
        entries = []
        for entry_index in range(value.map_count):
            entry = value.map[entry_index]
            if entry.active not in (0, 1) or not 0 <= entry.level < value.num_levels:
                _unsupported()
            entries.append(TypeEntry(bool(entry.active), int(entry.level), int(entry.mods.mask),
                                     int(entry.mods.real_mods), int(entry.mods.vmods)))
        types.append(KeyType(int(value.mods.mask), int(value.num_levels), tuple(entries),
                             int(value.mods.real_mods), int(value.mods.vmods)))
    keys = []
    for code in range(minimum, maximum + 1):
        value = client.key_sym_map[code]
        groups, width = int(value.group_info) & 15, int(value.width)
        if not 0 <= groups <= 4 or (groups == 0) != (width == 0) or width > MAX_LEVELS:
            _unsupported()
        count, offset = groups * width, int(value.offset)
        action_offset = int(server.key_acts[code]) if server.key_acts else 0
        # key_acts==0 is the explicit no-actions sentinel. Never index acts[0]
        # as though it described this key, nor use a type's width as the stride.
        if (offset + count > client.num_syms or action_offset and (
                not count or action_offset + count > server.num_acts)):
            _unsupported()
        indices = tuple(int(index) for index in value.kt_index)
        if any(index >= len(types) or types[index].levels > width for index in indices[:groups]):
            _unsupported()
        reserve(count * 2)
        behavior = server.behaviors[code] if server.behaviors else _XkbBehavior()
        actions = (tuple(bytes(server.acts[action_offset + index].data) for index in range(count))
                   if action_offset else (NO_ACTION,) * count)
        keys.append(Key(code, int(client.modmap[code]) if client.modmap else 0,
                        int(value.group_info), width, indices,
                        tuple(int(client.syms[offset + index]) for index in range(count)), actions,
                        (int(behavior.type), int(behavior.data)),
                        int(server.vmodmap[code]) if server.vmodmap else 0))
    return ServerKeymap(deviceid, minimum, maximum, tuple(types), tuple(keys), tuple(map(int, server.vmods)))


def _resolved(real: int, virtual: int, vmods: tuple[int, ...]) -> int:
    value = real
    for index in range(16):
        if virtual & (1 << index):
            value |= vmods[index]
    return value


def _group_policy(groups: int, policy: int, *, key=False) -> None:
    action = policy & 0xC0
    redirect = (policy >> 4) & 3 if key else policy & 15
    if (action not in (0, 0x40, 0x80) or not key and policy & 0x30
            or action == 0x80 and redirect >= groups
            or action != 0x80 and redirect):
        _unsupported()


def _key_group(key: Key, group: int) -> int:
    if group < key.groups:
        return group
    policy = key.group_info & 0xC0
    if policy == 0x40:
        return key.groups - 1
    if policy == 0x80:
        return (key.group_info >> 4) & 3
    return group % key.groups


def key_action(mapping: ServerKeymap, key: Key, group: int, modifiers: int) -> bytes:
    """Xorg XkbGetKeyAction: effective per-key group, then active type entry."""
    if not key.groups:
        return NO_ACTION
    effective = _key_group(key, group)
    key_type = mapping.types[key.type_indices[effective]]
    level = 0
    masked = modifiers & key_type.mask
    for entry in key_type.entries:
        if entry.active and entry.mask == masked:
            level = entry.level
            break
    return key.actions[effective * key.width + level]


def _private_mode(action: bytes) -> bool:
    # Xorg hw/xfree86/xkb/xkbPrivate.c compares these strings with strcasecmp;
    # xkeyboard-config 2.43 compat/xfree86 emits '+VMode'/'-VMode'. Only finite
    # ASCII spellings with zero padding are admitted, not arbitrary DDX data.
    payload = action[1:]
    head, _, padding = payload.partition(b"\0")
    return not any(padding) and head.lower() in (b"+vmode", b"-vmode")


def _validate_action(mapping: ServerKeymap, key: Key, action: bytes, symbol: int,
                     controls: NativeControls) -> None:
    if not isinstance(action, bytes) or len(action) != 8:
        _unsupported()
    kind, flags = action[:2]
    if kind == 0:
        return
    if kind in (_SET_MODS, _LOCK_MODS):
        virtual = (action[4] << 8) | action[5]
        resolved = _resolved(action[3], virtual, mapping.vmods)
        # XkbSetActionKeyMods computes mask once. Runtime filters use mask,
        # so UseModMapMods does NOT make virtual fields irrelevant.
        if (flags & ~(5 if kind == _SET_MODS else 7) or not key.modifier_mask
                or action[2] != resolved or resolved != key.modifier_mask
                or flags & 4 and action[3] != key.modifier_mask):
            _unsupported()
        if kind == _LOCK_MODS:
            if symbol not in (_CAPS, _NUM) or resolved & (resolved - 1):
                _unsupported()
        return
    if kind in (_SET_GROUP, _LOCK_GROUP):
        group = action[2] if action[2] < 128 else action[2] - 256
        if (flags & ~(5 if kind == _SET_GROUP else 4)
                or (flags & 4 and not 0 <= group < controls.num_groups)
                or (not flags & 4 and group not in (-1, 0, 1))):
            _unsupported()
        return
    if kind in _POINTER_ACTIONS:
        # _FixUpAction turns this entire range into NoAction with MouseKeys
        # OFF, including keypad pointer actions in standard complete maps.
        if controls.enabled & (1 << 4):
            raise X11HotkeyError("x11_controls_unsupported")
        return
    if kind == _SWITCH_SCREEN:
        if flags & ~5:
            _unsupported()
        return
    if kind in (_SET_CONTROLS, _LOCK_CONTROLS):
        mask = int.from_bytes(action[2:6], "big")
        if flags & ~(3 if kind == _LOCK_CONTROLS else 0) or mask & ~ALL_BOOLEAN_CONTROLS:
            _unsupported()
        # _XkbFilterControls uses filterOthers=0 and sends ControlsNotify on
        # actual enabled changes. The connection retires the complete batch,
        # then rereads master AND source controls before admitting a new epoch.
        return
    if kind == _PRIVATE and _private_mode(action):
        return
    # RedirectKey can create a catalog chord from a different raw key;
    # ISO/Latch/filter effects can rewrite OTHER keys. Reject globally, not
    # merely on the requested shortcut. Unqualified private/actions/behaviors
    # are likewise not silently treated as ordinary keyboard delivery.
    _unsupported()


def validate_keymaps(mappings: tuple[ServerKeymap, ...], controls: tuple[NativeControls, ...],
                     master: int, sources: frozenset[int],
                     contexts: tuple[tuple[int, int, int], ...],
                     modifier_masks: dict[int, int]) -> None:
    """Audit every selected map, then prove ordinary master catalog delivery.

    contexts are (main keycode, ACTUAL effective master group, real modifiers),
    including each admitted lock combination. Latin fallback chooses a keycode
    only; it never substitutes its Latin group's action for the active group.
    """
    required = sources | {master}
    if (not mappings or any(not isinstance(mapping, ServerKeymap) for mapping in mappings)
            or len(mappings) != len(required)
            or {mapping.deviceid for mapping in mappings} != required
            or sum(mapping.units for mapping in mappings) > MAX_MAP_UNITS):
        _unsupported()
    by_controls = {item.deviceid: item for item in controls}
    for mapping in mappings:
        if (len(mapping.vmods) != 16 or any(type(mask) is not int or not 0 <= mask <= 255
                                          for mask in mapping.vmods)
                or not 8 <= mapping.minimum <= mapping.maximum <= 255
                or tuple(key.keycode for key in mapping.keys) != tuple(range(mapping.minimum, mapping.maximum + 1))
                or not 1 <= len(mapping.types) <= 255):
            _unsupported()
        control = by_controls.get(mapping.deviceid)
        if control is None or not 1 <= control.num_groups <= 4:
            _unsupported()
        _group_policy(control.num_groups, control.groups_wrap)
        for key_type in mapping.types:
            if (not 1 <= key_type.levels <= MAX_LEVELS
                    or not 0 <= key_type.real_mods <= 255 or not 0 <= key_type.vmods <= 65535
                    or len(key_type.entries) > 255
                    or key_type.mask != _resolved(key_type.real_mods, key_type.vmods, mapping.vmods)):
                _unsupported()
            for entry in key_type.entries:
                if (not 0 <= entry.level < key_type.levels
                        or not 0 <= entry.real_mods <= 255 or not 0 <= entry.vmods <= 65535
                        or entry.active and entry.mask != _resolved(entry.real_mods, entry.vmods, mapping.vmods)
                        or entry.active and entry.mask & ~key_type.mask):
                    _unsupported()
        if len({key.keycode for key in mapping.keys}) != len(mapping.keys):
            _unsupported()
        for key in mapping.keys:
            if (key.behavior != (0, 0) or not 0 <= key.groups <= 4
                    or not 0 <= key.modifier_mask <= 255 or not 0 <= key.group_info <= 255
                    or (key.groups == 0) != (key.width == 0) or not 0 <= key.width <= MAX_LEVELS
                    or len(key.type_indices) != 4
                    or any(not 0 <= index < len(mapping.types) or mapping.types[index].levels > key.width
                           for index in key.type_indices[:key.groups])
                    or len(key.actions) != key.groups * key.width
                    or len(key.symbols) != len(key.actions)
                    or any(not 0 <= symbol <= 0xFFFFFFFF for symbol in key.symbols)):
                _unsupported()
            _group_policy(key.groups, key.group_info, key=True)
            for action, symbol in zip(key.actions, key.symbols):
                _validate_action(mapping, key, action, symbol, control)
    selected = next(mapping for mapping in mappings if mapping.deviceid == master)
    keys = {key.keycode: key for key in selected.keys}
    if any(code not in keys or keys[code].modifier_mask != mask for code, mask in modifier_masks.items()):
        _unsupported()
    for code, group, modifiers in contexts:
        if code not in keys or not keys[code].groups:
            _unsupported()
        action = key_action(selected, keys[code], group, modifiers)
        if action[0] != 0 and action[0] not in _POINTER_ACTIONS:
            _unsupported()
    # Xorg mi/mieq.c CopyGetMasterEvent makes the master copy BEFORE slave
    # processing; mieqProcessDeviceEvent later processes that independent copy.
    # Proven own-key-only SwitchScreen and finite +/-vmode source filters do
    # not consume the master's copy, even if source group/state differs. Source
    # maps still pass the COMPLETE global cross-key/actions/behaviors audit.
