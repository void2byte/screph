"""Realistic bounded XKB action fixtures, entirely detached from a display."""

import ctypes as C
from dataclasses import replace

import pytest

from screen_selector.tray import x11_hotkey_keymap as module
from screen_selector.tray.x11_hotkey_connection import NativeControls, X11HotkeyError


MASTER, SOURCE = 3, 6
F2, F11, E, ALTGR, SUPER = 16, 15, 10, 24, 27


def action(kind, *fields):
    return bytes((kind, *fields)) + bytes(7 - len(fields))


def map_from_keys(keys, device=MASTER, *, extras=False):
    """A complete-like map with ordinary modifiers, locks and CTRL+ALT Fn."""
    alphabetic = module.KeyType(3, 2, (module.TypeEntry(True, 1, 1, 1),
                                      module.TypeEntry(True, 1, 2, 2),
                                      module.TypeEntry(True, 0, 3, 3)), real_mods=3)
    function = module.KeyType(13, 3, (module.TypeEntry(True, 1, 1, 1),
                                     module.TypeEntry(True, 2, 12, 12),
                                     module.TypeEntry(True, 2, 13, 13)), real_mods=13)
    types = (module.KeyType(0, 1), alphabetic, function)
    records = {}
    for item in keys:
        plain = tuple(group[0][0] for group in item.symbols)
        letter = item.keycode in {10, 11, 12, 13}
        fn = item.keycode in {14, 15, 16}
        width, type_index = (2, 1) if letter else (3, 2) if fn else (1, 0)
        values, actions = [], []
        for group, symbol in enumerate(plain):
            values.extend((symbol, item.symbols[group][0][1]) if letter
                          else (symbol, symbol, 0x1008FE00 + item.keycode) if fn else (symbol,))
            if item.modifier_mask:
                kind, flags = (3, 0) if symbol in (0xFFE5, 0xFF7F) else (1, 5)
                actions.append(action(kind, flags, item.modifier_mask, item.modifier_mask))
            elif fn:
                screen = {14: 9, 15: 10, 16: 1}[item.keycode]
                actions.extend((module.NO_ACTION, module.NO_ACTION, action(0x0D, 5, screen)))
            else:
                actions.extend((module.NO_ACTION,) * width)
        records[item.keycode] = module.Key(item.keycode, item.modifier_mask, 4, width,
                                           (type_index,) * 4, tuple(values), tuple(actions))
    if extras:
        for code, symbol, assigned in (
                (28, 0xFFB2, action(7, 0, 0, 1)),
                (29, 0xFE08, action(4, 0, 1)),
                (30, 0x1008FE22, b"\x86+VMode\0"),
                (31, 0xFEF4, action(0x0F, 0, 0, 0, 0, 16))):
            records[code] = module.Key(code, 0, 1, 1, (0,) * 4, (symbol,), (assigned,))
    maximum = max(records)
    for code in range(8, maximum + 1):
        records.setdefault(code, module.Key(code, 0, 0, 0, (0,) * 4, (), ()))
    return module.ServerKeymap(device, 8, maximum, types,
                               tuple(records[code] for code in sorted(records)), (0,) * 16)


def default_map(device=MASTER):
    # Portable logical lookup fixture; actual Xlib table generation is tested
    # separately. This map resembles complete/pc modifiers and CTRL+ALT Fn.
    from screen_selector.tray.x11_hotkey_connection import NativeKey

    values = ((10, ord("e"), 0), (11, ord("s"), 0), (12, ord("r"), 0), (13, ord("p"), 0),
              (14, 0xFFC7, 0), (15, 0xFFC8, 0), (16, 0xFFBF, 0),
              (20, 0xFFE3, 4), (21, 0xFFE4, 4), (22, 0xFFE9, 8), (23, 0xFFE1, 1),
              (24, 0xFE03, 128), (25, 0xFFE5, 2), (26, 0xFF7F, 16), (27, 0xFFEB, 64))
    keys = tuple(NativeKey(code, mask, tuple(tuple(tuple(
        symbol - 32 if ord("a") <= symbol <= ord("z") and bool(mod & 1) ^ bool(lock & 1)
        else symbol for mod in range(8)) for lock in range(4)) for _ in range(4)))
                 for code, symbol, mask in values)
    return map_from_keys(keys, device, extras=True)


def mutate_key(mapping, code, **changes):
    return replace(mapping, keys=tuple(replace(key, **changes) if key.keycode == code else key
                                       for key in mapping.keys))


def admit(mapping=None, *, source=None, contexts=None, controls=None):
    mapping = mapping or default_map()
    source = source or replace(mapping, deviceid=SOURCE)
    controls = controls or (NativeControls(MASTER), NativeControls(SOURCE))
    contexts = ((F2, 0, 0), (F11, 0, 0), (14, 0, 8), (E, 0, 9)) if contexts is None else contexts
    module.validate_keymaps((mapping, source), controls, MASTER, frozenset({SOURCE}),
                           contexts, {key.keycode: key.modifier_mask for key in mapping.keys})


def native_description(mapping=None):
    """Owned official ABI allocations; callers retain description.keepalive."""
    from screen_selector.tray.x11_hotkey_native import _XkbDesc

    mapping = mapping or default_map()
    keepalive, native_types = [], []
    for item in mapping.types:
        entries = (module._XkbKTMapEntry * len(item.entries))(*(
            module._XkbKTMapEntry(int(entry.active), entry.level,
                                 module._XkbMods(entry.mask, entry.real_mods, entry.vmods))
            for entry in item.entries))
        keepalive.append(entries)
        native_types.append(module._XkbKeyType(module._XkbMods(item.mask, item.real_mods, item.vmods),
                                               item.levels, len(item.entries), entries))
    types = (module._XkbKeyType * len(native_types))(*native_types)
    syms, acts = [], [module.NO_ACTION]
    symmaps = (module._XkbSymMap * (mapping.maximum + 1))()
    modmap = (C.c_ubyte * (mapping.maximum + 1))()
    behaviors = (module._XkbBehavior * (mapping.maximum + 1))()
    offsets = (C.c_ushort * (mapping.maximum + 1))()
    explicit = (C.c_ubyte * (mapping.maximum + 1))()
    vmodmap = (C.c_ushort * (mapping.maximum + 1))()
    for key in mapping.keys:
        symmaps[key.keycode] = module._XkbSymMap((C.c_ubyte * 4)(*key.type_indices),
                                                key.group_info, key.width, len(syms))
        syms.extend(key.symbols)
        modmap[key.keycode] = key.modifier_mask
        behaviors[key.keycode] = module._XkbBehavior(*key.behavior)
        vmodmap[key.keycode] = key.virtual_mods
        if any(assigned[0] for assigned in key.actions):
            offsets[key.keycode] = len(acts)
            acts.extend(key.actions)
    syms = (C.c_ulong * len(syms))(*syms)
    acts = (module._XkbAction * len(acts))(*(module._XkbAction((C.c_ubyte * 8)(*data)) for data in acts))
    client = module._XkbClientMap(len(types), len(types), types, len(syms), len(syms),
                                   syms, symmaps, modmap)
    server = module._XkbServerMap(len(acts), len(acts), acts, behaviors, offsets, explicit,
                                   (C.c_ubyte * 16)(*mapping.vmods), vmodmap)
    desc = _XkbDesc(device_spec=mapping.deviceid, min_key_code=mapping.minimum,
                   max_key_code=mapping.maximum, map=C.addressof(client), server=C.addressof(server))
    desc.keepalive = keepalive + [types, syms, acts, symmaps, modmap, behaviors, offsets,
                                 explicit, vmodmap, client, server]
    return desc


def test_default_like_map_admits_super_altgr_locks_group_key_disabled_pointer_and_fn_slots():
    admit()


def test_numlock_key_can_have_lockcontrols_pointer_enable_on_a_different_level():
    mapping = default_map()
    types = (*mapping.types, module.KeyType(9, 2, (module.TypeEntry(True, 1, 9, 9),), real_mods=9))
    mapping = replace(mapping, types=types)
    mapping = mutate_key(mapping, 26, width=2, type_indices=(3,) * 4,
                         symbols=(0xFF7F, 0xFEF4) * 4,
                         actions=(action(3, 0, 16, 16), action(0x0F, 0, 0, 0, 0, 16)) * 4)
    admit(mapping)


@pytest.mark.parametrize("kind", [2, 5, 0x0B, 0x11, 0x10, 0x12, 0x13, 0x14, 0x7F])
def test_other_raw_key_cannot_redirect_or_transform_catalog_or_install_unproved_filters(kind):
    mapping = default_map()
    altered = mutate_key(mapping, 28, actions=(action(kind, F2),))
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(source=replace(altered, deviceid=SOURCE))


@pytest.mark.parametrize("behavior", [(1, 0), (2, 1), (3, F2), (4, F2), (0x80, 0), (0, 1)])
def test_nondefault_unproved_behaviors_are_rejected_even_off_catalog(behavior):
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mutate_key(default_map(), 28, behavior=behavior))


@pytest.mark.parametrize("assigned", [action(0x0D, 5, 1), b"\x86+VMode\0", action(0x0F, 0, 0, 0, 0, 16)])
def test_reachable_catalog_main_key_cannot_have_an_own_consuming_or_control_action(assigned):
    mapping = default_map()
    key = next(key for key in mapping.keys if key.keycode == F2)
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mutate_key(mapping, F2, actions=(assigned, *key.actions[1:])))


def test_lock_combinations_select_the_actual_type_level_before_ordinary_delivery_proof():
    mapping = default_map()
    key = next(key for key in mapping.keys if key.keycode == E)
    mapping = mutate_key(mapping, E, actions=(module.NO_ACTION, action(0x0D, 5, 1), *key.actions[2:]))
    admit(mapping, contexts=((E, 0, 11),))  # Shift+Caps selects ordinary level 0.
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mapping, contexts=((E, 0, 9), (E, 0, 11)))


@pytest.mark.parametrize("private", [b"\x86+VMode\0", b"\x86-vmode\0", b"\x86+VMODE\0"])
def test_exact_known_private_handler_case_normalization_is_finite(private):
    admit(mutate_key(default_map(), 30, actions=(private,)))


@pytest.mark.parametrize("private", [b"\x86PrGrbs\0", b"\x86ungrab\0", b"\x86+VModeX", b"\x86random\0"])
def test_arbitrary_private_payload_is_not_blessed_by_own_key_filter_class(private):
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mutate_key(default_map(), 30, actions=(private,)))


def test_source_group_can_select_known_own_filter_without_consuming_independent_master_copy():
    # mi/mieq.c copies master before slave XKB processing; _XkbFilterSwitchScreen
    # and _XkbFilterXF86Private consume only their own device event. Source
    # group/state need not equal master, and master F2/F11 remain NoAction.
    mapping = default_map()
    source = mutate_key(replace(mapping, deviceid=SOURCE), F2,
                        actions=(action(0x0D, 5, 1),) * 12)
    source = mutate_key(source, F11, actions=(b"\x86-VMode\0",) * 12)
    admit(mapping, source=source)


@pytest.mark.parametrize("kind", [7, 8, 9, 10])
def test_disabled_pointer_action_range_is_ordinary_even_on_a_catalog_slot(kind):
    mapping = default_map()
    key = next(key for key in mapping.keys if key.keycode == F2)
    altered = mutate_key(mapping, F2, actions=(action(kind), *key.actions[1:]))
    admit(altered)
    with pytest.raises(X11HotkeyError, match="x11_controls_unsupported"):
        admit(altered, controls=(NativeControls(MASTER, 1 << 4), NativeControls(SOURCE)))


def test_virtual_modifier_fields_must_match_computed_effect_even_with_use_modmap():
    mapping = default_map()
    virtual = (64, 128, *(0 for _ in range(14)))
    mapping = replace(mapping, vmods=virtual)
    mapping = mutate_key(mapping, SUPER, actions=(action(1, 5, 64, 64, 0, 1),) * 4)
    mapping = mutate_key(mapping, ALTGR, actions=(action(1, 5, 128, 128, 0, 2),) * 4)
    admit(mapping)
    bad = mutate_key(mapping, SUPER, actions=(action(1, 5, 64, 64, 0, 2),) * 4)
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(bad)


@pytest.mark.parametrize("assigned", [action(1, 8, 64, 64), action(1, 5, 1, 1),
                                      action(3, 0, 64, 64)])
def test_unproved_modifier_masks_flags_and_arbitrary_lock_roles_are_rejected(assigned):
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mutate_key(default_map(), SUPER, actions=(assigned,) * 4))


@pytest.mark.parametrize("assigned", [action(0x0E, 0, 0, 0, 0, 16),
                                      action(0x0F, 3, 0, 0, 1, 0)])
def test_known_boolean_controls_actions_outside_catalog_are_admitted(assigned):
    admit(mutate_key(default_map(), 31, actions=(assigned,)))


@pytest.mark.parametrize("assigned", [action(0x0E, 1, 0, 0, 0, 16),
                                      action(0x0F, 4, 0, 0, 0, 16),
                                      action(0x0F, 0, 0, 0, 32, 0)])
def test_controls_action_unknown_fields_are_rejected(assigned):
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mutate_key(default_map(), 31, actions=(assigned,)))


def test_device_wrap_and_per_key_redirect_have_separate_bounds():
    mapping = default_map()
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mapping, controls=(NativeControls(MASTER, num_groups=2, groups_wrap=0x82), NativeControls(SOURCE)))
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mutate_key(mapping, 31, group_info=0xB1))
    admit(mapping, controls=(NativeControls(MASTER, num_groups=2, groups_wrap=0x81), NativeControls(SOURCE)))


def test_source_group_action_is_checked_against_its_own_controls_count():
    mapping = default_map()
    source = mutate_key(replace(mapping, deviceid=SOURCE), 29, actions=(action(4, 4, 1),))
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(mapping, source=source,
              controls=(NativeControls(MASTER), NativeControls(SOURCE, num_groups=1)))


@pytest.mark.parametrize("group_info,selected_group", [(2, 0), (0x42, 1), (0x92, 1)])
def test_key_group_wrap_clamp_and_redirect_choose_the_reachable_slot(group_info, selected_group):
    mapping = default_map()
    key = next(key for key in mapping.keys if key.keycode == F2)
    altered = mutate_key(mapping, F2, group_info=group_info,
                         symbols=key.symbols[:6], actions=(module.NO_ACTION,) * 3 + (action(0x0D, 5, 1),) * 3)
    if selected_group:
        with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
            admit(altered, contexts=((F2, 2, 0),))
    else:
        admit(altered, contexts=((F2, 2, 0),))


def test_action_stride_is_whole_key_width_and_uses_actual_group_not_latin_fallback():
    mapping = default_map()
    key = next(key for key in mapping.keys if key.keycode == F2)
    altered = mutate_key(mapping, F2, actions=(*key.actions[:3], action(0x0D, 5, 1), *key.actions[4:]))
    admit(altered, contexts=((F2, 0, 0),))
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        admit(altered, contexts=((F2, 1, 0),))


def test_copy_owned_abi_preserves_bounded_immutable_action_values():
    desc = native_description()
    copied = module.copy_keymap(desc, MASTER)
    assert copied == default_map()
    server = C.cast(desc.server, C.POINTER(module._XkbServerMap)).contents
    server.acts[server.key_acts[30]].data[1] = ord("X")
    assert next(key for key in copied.keys if key.keycode == 30).actions == (b"\x86+VMode\0",)


def test_full_getmap_null_default_component_arrays_are_not_mistaken_for_overrides():
    mapping = default_map()
    desc = native_description(mapping)
    server = C.cast(desc.server, C.POINTER(module._XkbServerMap)).contents
    server.behaviors = C.POINTER(module._XkbBehavior)()
    server.explicit = C.POINTER(C.c_ubyte)()
    server.vmodmap = C.POINTER(C.c_ushort)()
    assert module.copy_keymap(desc, MASTER) == mapping
    server.key_acts = C.POINTER(C.c_ushort)()
    server.num_acts = server.size_acts = 0
    server.acts = C.POINTER(module._XkbAction)()
    copied = module.copy_keymap(desc, MASTER)
    assert all(all(assigned == module.NO_ACTION for assigned in key.actions) for key in copied.keys)


@pytest.mark.parametrize("field", ["span", "num", "allocated", "symbols", "type_index", "level", "pointer"])
def test_native_read_bounds_reject_before_dereferencing_an_unowned_span(field):
    desc = native_description()
    server = C.cast(desc.server, C.POINTER(module._XkbServerMap)).contents
    client = C.cast(desc.map, C.POINTER(module._XkbClientMap)).contents
    if field == "span":
        server.key_acts[F2] = server.num_acts - 1
    elif field == "num":
        server.num_acts = server.size_acts + 1
    elif field == "allocated":
        client.num_syms = client.size_syms + 1
    elif field == "symbols":
        client.key_sym_map[F2].offset = client.num_syms
    elif field == "type_index":
        client.key_sym_map[F2].kt_index[0] = client.num_types
    elif field == "level":
        client.types[1].map[0].level = client.types[1].num_levels
    elif field == "pointer":
        server.key_acts = C.POINTER(C.c_ushort)()
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        module.copy_keymap(desc, MASTER)


def test_copy_and_whole_observation_share_a_finite_budget():
    desc = native_description()
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        module.copy_keymap(desc, MASTER, budget=5)
    mapping = default_map()
    with pytest.raises(X11HotkeyError, match="x11_mapping_unsupported"):
        module.validate_keymaps((mapping,), (NativeControls(MASTER),), MASTER,
                               frozenset({SOURCE}), (), {})


def test_action_and_behavior_abi_are_byte_aligned_on_every_fixture_host():
    assert (C.sizeof(module._XkbAction), C.alignment(module._XkbAction)) == (8, 1)
    assert C.sizeof(module._XkbBehavior) == 2


@pytest.mark.skipif(C.sizeof(C.c_ulong) != 8, reason="LP64 Xlib ABI is qualified only on a Linux LP64 host")
def test_official_lp64_client_server_and_key_type_layouts():
    assert C.sizeof(module._XkbMods) == 4
    assert C.sizeof(module._XkbKTMapEntry) == 12
    assert C.sizeof(module._XkbKeyType) == 40
    assert C.sizeof(module._XkbSymMap) == 8
    assert C.sizeof(module._XkbClientMap) == 48
    assert C.sizeof(module._XkbServerMap) == 64
    assert module._XkbServerMap.acts.offset == 8
    assert module._XkbServerMap.vmods.offset == 40
    assert module._XkbServerMap.vmodmap.offset == 56
