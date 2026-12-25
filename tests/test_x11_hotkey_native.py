"""Bounded Xlib/XI ABI fixtures; opt-in native checks use only an owned Xvfb."""

import ctypes as C
import json
import os
import select
import shutil
import subprocess
import sys
import threading
from unittest.mock import Mock

import pytest

from screen_selector.tray import x11_hotkey_native as module
from screen_selector.tray.x11_hotkey_connection import KEY_REPEAT, X11HotkeyError
from tests.test_x11_hotkey_keymap import default_map, native_description
from screen_selector.tray import x11_hotkey_keymap as map_module


MASTER, POINTER, SOURCE = 3, 2, 6
XI_OPCODE, XKB_EVENT = 131, 85


def _put_int(pointer, value):
    C.cast(pointer, C.POINTER(C.c_int))[0] = value


class FakeXlib:
    def __init__(self, events=()):
        self.queue = list(events)
        self.payloads = [getattr(event, "payload", None) for event in events]
        self.XSync = Mock(return_value=0)
        self.XFlush = Mock(return_value=0)
        self.XCloseDisplay = Mock(return_value=0)
        self.XGetEventData = Mock(return_value=1)
        self.XFreeEventData = Mock()
        self.XSetErrorHandler = Mock(return_value=None)
        self.XSetIOErrorHandler = Mock(return_value=None)
        self.XkbSelectEvents = Mock(return_value=1)
        self.XkbSelectEventDetails = Mock(return_value=1)
        self.control_values = {}
        self.control_memory = []
        self.XkbAllocKeyboard = Mock(side_effect=self._allocate_keyboard)
        self.XkbGetControls = Mock(side_effect=self._get_controls)
        self.XkbFreeKeyboard = Mock()

    def _allocate_keyboard(self):
        keyboard = module._XkbDesc()
        self.control_memory.append(keyboard)
        return C.pointer(keyboard)

    def _get_controls(self, display, which, keyboard):
        assert display == keyboard.contents.dpy == 101
        assert which == (1 << 31) | (1 << 28) | (1 << 27)
        value = module._XkbControls(num_groups=4)
        for name, setting in self.control_values.get(keyboard.contents.device_spec, {}).items():
            if name.startswith("internal."):
                setattr(value.internal, name.split(".")[1], setting)
            else:
                setattr(value, name, setting)
        self.control_memory.append(value)
        keyboard.contents.ctrls = C.pointer(value)
        return 0

    def XEventsQueued(self, display, mode):
        assert mode == 1
        return len(self.queue)

    def XNextEvent(self, display, pointer):
        assert self.queue, "XNextEvent would block without a queued event"
        C.memmove(pointer, C.byref(self.queue.pop(0)), C.sizeof(module._XEvent))
        return 0

    def XQueryKeymap(self, display, pointer):
        C.memset(pointer, 0, 32)
        return 1


def native(events=()):
    result = module.NativeX11Hotkeys(worker_process=True)
    result._owner = threading.get_ident()
    result._display, result._fd = 101, 7
    result._master, result._pointer, result._sources = MASTER, POINTER, frozenset({SOURCE})
    result._xi_opcode, result._xkb_event = XI_OPCODE, XKB_EVENT
    result._xlib = FakeXlib(events)
    return result


def raw_event(*, evtype=module._RAW_PRESS, device=MASTER, source=SOURCE, detail=15,
              flags=0, extension=XI_OPCODE, synthetic=False, mask_length=0):
    raw = module._XIRawEvent()
    raw.type, raw.extension, raw.evtype = module._GENERIC_EVENT, extension, evtype
    raw.deviceid, raw.sourceid, raw.detail, raw.flags = device, source, detail, flags
    raw.valuators.mask_len = mask_length
    raw.send_event = int(synthetic)
    event = module._XEvent()
    event.cookie.type, event.cookie.extension, event.cookie.evtype = module._GENERIC_EVENT, extension, evtype
    event.cookie.data = C.addressof(raw)
    event.payload = raw
    return event


def test_native_constructor_and_forbidden_open_are_inert():
    loader = Mock(side_effect=AssertionError("native load"))
    result = module.NativeX11Hotkeys(library_loader=loader)
    loader.assert_not_called()
    with pytest.raises(X11HotkeyError, match="x11_worker_required"):
        result.open(":71")
    loader.assert_not_called()


def test_raw_cookie_is_decoded_and_freed_without_exposing_native_data_to_parent():
    result = native([raw_event(flags=KEY_REPEAT)])
    batch = result.events(0)
    assert [(event.kind, event.deviceid, event.sourceid, event.keycode, event.flags)
            for event in batch.events] == [("press", MASTER, SOURCE, 15, KEY_REPEAT)]
    assert batch.state is None
    result._xlib.XGetEventData.assert_called_once()
    result._xlib.XFreeEventData.assert_called_once()


@pytest.mark.parametrize("event", [raw_event(device=99), raw_event(source=0), raw_event(evtype=module._RAW_RELEASE)])
def test_only_selected_master_is_retained_but_unknown_source_is_preserved_for_fail_closed_matcher(event):
    result = native([event])
    batch = result.events(0)
    assert len(batch.events) == (event.payload.deviceid == MASTER)
    result._xlib.XFreeEventData.assert_called_once()
    if event.payload.sourceid == 0:
        assert batch.events[0].sourceid == 0  # The matcher refuses, never invents a source.


@pytest.mark.parametrize("event", [raw_event(synthetic=True), raw_event(mask_length=33), raw_event(mask_length=-1)])
def test_malformed_or_synthetic_raw_cookie_is_freed_on_failure(event):
    result = native([event])
    with pytest.raises(X11HotkeyError, match="x11_state_unproven"):
        result.events(0)
    result._xlib.XFreeEventData.assert_called_once()


def test_failed_cookie_acquisition_never_frees_unowned_data():
    result = native([raw_event()])
    result._xlib.XGetEventData.return_value = 0
    with pytest.raises(X11HotkeyError, match="x11_state_unproven"):
        result.events(0)
    result._xlib.XFreeEventData.assert_not_called()


def test_other_extensions_and_unselected_event_types_are_not_observed():
    result = native([raw_event(extension=77), raw_event(evtype=17)])
    assert result.events(0).events == ()
    result._xlib.XGetEventData.assert_not_called()
    result._xlib.XFreeEventData.assert_not_called()


def test_null_cookie_pointer_is_freed_and_reports_finite_failure():
    event = raw_event()
    event.cookie.data = None
    result = native([event])
    with pytest.raises(X11HotkeyError, match="x11_state_unproven"):
        result.events(0)
    result._xlib.XFreeEventData.assert_called_once()


def test_mapping_hierarchy_and_slave_switch_are_invalidation_metadata():
    mapping = module._XEvent()
    mapping.type = module._MAPPING_NOTIFY
    hierarchy = raw_event(evtype=module._HIERARCHY_CHANGED)
    changed = module._XIDeviceChangedEvent()
    changed.type, changed.extension, changed.evtype = module._GENERIC_EVENT, XI_OPCODE, module._DEVICE_CHANGED
    changed.deviceid, changed.sourceid, changed.reason = MASTER, SOURCE, 1
    device = raw_event(evtype=module._DEVICE_CHANGED)
    device.cookie.data, device.payload = C.addressof(changed), changed
    result = native([mapping, hierarchy, device])
    assert [event.kind for event in result.events(0).events] == ["mapping", "hierarchy", "device"]
    assert result._xlib.XFreeEventData.call_count == 2


def test_pointer_only_slave_switch_does_not_retire_the_independent_keyboard_map():
    changed = module._XIDeviceChangedEvent()
    changed.type, changed.extension, changed.evtype = module._GENERIC_EVENT, XI_OPCODE, module._DEVICE_CHANGED
    changed.deviceid, changed.sourceid, changed.reason = POINTER, 90, 1
    event = raw_event(evtype=module._DEVICE_CHANGED)
    event.cookie.data, event.payload = C.addressof(changed), changed
    result = native([event])
    assert result.events(0).events == ()
    result._xlib.XFreeEventData.assert_called_once()


def test_actual_xkb_state_notification_includes_group_and_modifier_components():
    event = module._XEvent()
    event.state.type, event.state.xkb_type, event.state.device = XKB_EVENT, 2, MASTER
    event.state.group, event.state.locked_group = 1, 1
    event.state.mods, event.state.base_mods, event.state.locked_mods = 14, 12, 2
    event.state.lookup_mods = 14
    event.state.keycode, event.state.time, event.state.event_type = 20, 12345, b"\x02"
    result = native([event])
    decoded = result.events(0).events[0]
    state = decoded.state
    assert state.group_signature == (1, 0, 0, 1)
    assert (state.mods, state.base_mods, state.locked_mods, state.lookup_mods) == (14, 12, 2, 14)
    assert (decoded.keycode, decoded.time, decoded.event_type) == (20, 12345, 2)


def test_initial_snapshot_tail_keys_suppress_the_idle_proof():
    result = native()
    result._query_state = Mock(return_value=module.NativeState())
    calls = 0

    def sync(display, discard):
        nonlocal calls
        calls += 1
        if calls == 2:
            event = raw_event()
            result._xlib.queue.append(event)
            result._xlib.payloads.append(event.payload)

    result._xlib.XSync.side_effect = sync
    batch = result.idle_batch(0)
    assert not batch.settled
    assert [event.kind for event in batch.events] == ["press"]
    assert batch.held == frozenset()


def test_initial_snapshot_does_not_invent_source_ids_for_aggregate_held_keys():
    result = native()
    result._query_state = Mock(return_value=module.NativeState())

    def held(display, pointer):
        C.memset(pointer, 0, 32)
        C.cast(pointer, C.POINTER(C.c_ubyte))[2] = 1 << 4  # keycode 20
        return 1

    result._xlib.XQueryKeymap = held
    batch = result.idle_batch(0)
    assert batch.held == frozenset({20})
    assert batch.events == ()
    assert batch.settled


def test_event_budget_counts_ignored_events_too_and_never_blocks_next_event():
    result = native([raw_event(extension=77) for _ in range(module.MAX_EVENTS + 1)])
    with pytest.raises(X11HotkeyError, match="x11_event_budget_exceeded"):
        result.events(0)
    assert len(result._xlib.queue) == 1


class FakeXi:
    def __init__(self, records=None, *, pointer=POINTER, client_pointer=True, excessive_keys=False):
        records = records or [(POINTER, 1, MASTER, 1), (MASTER, 2, POINTER, 1), (SOURCE, 4, MASTER, 1)]
        self.keycodes = (C.c_int * 2)(10, 15)
        self.key_class = module._XIKeyClassInfo(0, SOURCE, 249 if excessive_keys else 2, self.keycodes)
        self.classes = (C.POINTER(module._XIAnyClassInfo) * 1)(
            C.cast(C.pointer(self.key_class), C.POINTER(module._XIAnyClassInfo)))
        self.records = (module._XIDeviceInfo * len(records))()
        for index, (deviceid, use, attachment, enabled) in enumerate(records):
            self.records[index] = module._XIDeviceInfo(deviceid, None, use, attachment, enabled,
                                                      1 if use in {2, 4} else 0,
                                                      self.classes if use in {2, 4} else None)
        self.pointer, self.client_pointer = pointer, client_pointer
        self.XIFreeDeviceInfo = Mock()
        self.selected = []

    def XIQueryDevice(self, display, which, count):
        assert which == 0
        _put_int(count, len(self.records))
        return self.records

    def XIGetClientPointer(self, display, window, pointer):
        assert window == 0
        _put_int(pointer, self.pointer)
        return int(self.client_pointer)

    def XISelectEvents(self, display, root, masks, count):
        self.selected = [(masks[index].deviceid, bytes(masks[index].mask[:masks[index].mask_len]))
                         for index in range(count)]
        return 0


def test_single_client_pointer_pair_is_verified_and_device_info_always_freed():
    result = native()
    result._xi = FakeXi()
    assert result._topology() == (MASTER, POINTER, frozenset({SOURCE}))
    result._xi.XIFreeDeviceInfo.assert_called_once()


@pytest.mark.parametrize("arguments", [
    {"client_pointer": False}, {"pointer": 90}, {"excessive_keys": True},
    {"records": [(POINTER, 1, MASTER, 1), (MASTER, 2, POINTER, 1), (SOURCE, 4, MASTER, 1),
                 (10, 1, 11, 1), (11, 2, 10, 1)]},
    {"records": [(POINTER, 1, MASTER, 1), (MASTER, 2, 90, 1), (SOURCE, 4, MASTER, 1)]},
    {"records": [(POINTER, 1, MASTER, 1), (MASTER, 2, POINTER, 0), (SOURCE, 4, MASTER, 1)]},
])
def test_unset_mismatch_multimaster_disabled_or_unbounded_topology_fails_closed_and_frees(arguments):
    result = native()
    result._xi = FakeXi(**arguments)
    with pytest.raises(X11HotkeyError) as error:
        result._topology()
    assert error.value.code in {"x11_topology_unsupported", "x11_mapping_unsupported"}
    result._xi.XIFreeDeviceInfo.assert_called_once()


def test_only_verified_master_receives_raw_selection_and_all_devices_receive_only_metadata():
    result = native()
    result._xi, result._root = FakeXi(), 100
    result._read_keymap = Mock(return_value="verified-map")
    assert result.prepare() == "verified-map"
    selected = dict(result._xi.selected)
    assert set(selected) == {MASTER, 0}
    for event in (module._RAW_PRESS, module._RAW_RELEASE):
        assert selected[MASTER][event >> 3] & (1 << (event & 7))
        assert not selected[0][event >> 3] & (1 << (event & 7))
    assert selected[0][module._HIERARCHY_CHANGED >> 3] & (1 << (module._HIERARCHY_CHANGED & 7))
    assert result._xlib.XkbSelectEvents.call_args_list == [
        ((101, MASTER, module._XKB_SELECTED, module._XKB_SELECTED),),
        ((101, SOURCE, module._XKB_SOURCE_SELECTED, module._XKB_SOURCE_SELECTED),),
    ]
    assert [call.args[2].contents.device_spec for call in result._xlib.XkbGetControls.call_args_list] == [MASTER, SOURCE]
    assert result._xlib.XkbAllocKeyboard.call_count == result._xlib.XkbFreeKeyboard.call_count == 2
    details = {call.args[1:]: None for call in result._xlib.XkbSelectEventDetails.call_args_list}
    for device in (MASTER, SOURCE):
        assert (device, module._XKB_MAP, 0xFF, 0xFF) in details
        assert (device, module._XKB_COMPAT, 3, 3) in details
    assert not any(call.args[1] == SOURCE and call.args[2] == module._XKB_STATE
                   for call in result._xlib.XkbSelectEventDetails.call_args_list)


def test_explicit_selected_xkb_map_lookup_and_both_native_allocations_are_freed():
    result = native()
    x = result._xlib
    x.XDisplayKeycodes = lambda display, low, high: (_put_int(low, 8), _put_int(high, 31), 1)[-1]
    codes = (C.c_ubyte * 16)(23, 0, 25, 0, 20, 21, 22, 0, 26, 0, 0, 0, 27, 0, 24, 0)
    modifiers = module._XModifierKeymap(2, codes)
    x.XGetModifierMapping = Mock(return_value=C.pointer(modifiers))
    x.XFreeModifiermap = Mock()
    keyboards = {device: C.pointer(native_description(default_map(device))) for device in (MASTER, SOURCE)}
    x.XkbGetMap = Mock(side_effect=lambda display, which, device: keyboards[device])
    x.XkbFreeKeyboard = Mock()
    values = {10: ord("e"), 11: ord("s"), 12: ord("r"), 13: ord("p"),
              14: 0xFFC7, 15: 0xFFC8, 16: 0xFFBF, 20: 0xFFE3, 21: 0xFFE4, 22: 0xFFE9,
              23: 0xFFE1, 24: 0xFE03, 25: 0xFFE5, 26: 0xFF7F, 27: 0xFFEB}

    def translate(keyboard, code, modifiers, remaining, output):
        assert keyboard is keyboards[MASTER]
        value = values.get(code, 0)
        if ord("a") <= value <= ord("z") and bool(modifiers & 1) ^ bool(modifiers & 2):
            value -= 32
        C.cast(output, C.POINTER(C.c_ulong))[0] = value
        return int(bool(value))

    x.XkbTranslateKeyCode = translate
    mapping = result._read_keymap(MASTER, POINTER, frozenset({SOURCE}))
    assert (mapping.alt_mask, mapping.caps_mask, mapping.num_mask) == (8, 2, 16)
    assert [call.args for call in x.XkbGetMap.call_args_list] == [(101, 0xFF, MASTER), (101, 0xFF, SOURCE)]
    assert [call.args for call in x.XkbFreeKeyboard.call_args_list] == [(keyboards[MASTER], 0, 1), (keyboards[SOURCE], 0, 1)]
    assert {snapshot.deviceid for snapshot in mapping.server_maps} == {MASTER, SOURCE}
    x.XFreeModifiermap.assert_called_once()
    assert mapping.keys[10 - 8].symbols[0][1][0] == ord("E")


def test_selected_xkb_allocation_is_freed_if_lookup_fails():
    result = native()
    x = result._xlib
    x.XDisplayKeycodes = lambda display, low, high: (_put_int(low, 8), _put_int(high, 31), 1)[-1]
    mapping = default_map()
    result._modifier_map = Mock(return_value={key.keycode: key.modifier_mask for key in mapping.keys})
    keyboard = C.pointer(native_description(mapping))
    x.XkbGetMap = Mock(return_value=keyboard)
    x.XkbFreeKeyboard = Mock()
    x.XkbTranslateKeyCode = Mock(side_effect=RuntimeError("lookup failed"))
    with pytest.raises(RuntimeError, match="lookup failed"):
        result._read_keymap(MASTER, POINTER, frozenset({SOURCE}))
    x.XkbFreeKeyboard.assert_called_once_with(keyboard, 0, 1)


@pytest.mark.parametrize("failure", ["span", "missing", "protocol"])
def test_source_map_owned_description_is_freed_once_when_copy_or_server_proof_fails(failure):
    result = native()
    x = result._xlib
    mapping = default_map()
    x.XDisplayKeycodes = lambda display, low, high: (_put_int(low, 8), _put_int(high, 31), 1)[-1]
    result._modifier_map = Mock(return_value={key.keycode: key.modifier_mask for key in mapping.keys})
    master = C.pointer(native_description(mapping))
    source = C.pointer(native_description(default_map(SOURCE)))
    if failure == "span":
        server = C.cast(source.contents.server, C.POINTER(map_module._XkbServerMap)).contents
        server.key_acts[16] = server.num_acts - 1

    def getmap(display, which, device):
        if device == MASTER:
            return master
        if failure == "protocol":
            result._errors.append(8)
        return None if failure == "missing" else source

    x.XkbGetMap = Mock(side_effect=getmap)
    values = {key.keycode: key.symbols[0] if key.symbols else 0 for key in mapping.keys}

    def translate(keyboard, code, modifiers, remaining, output):
        value = values.get(code, 0)
        C.cast(output, C.POINTER(C.c_ulong))[0] = value
        return int(bool(value))

    x.XkbTranslateKeyCode = translate
    code = {"span": "x11_mapping_unsupported", "missing": "x11_xkb_unavailable", "protocol": "x11_protocol_error"}[failure]
    with pytest.raises(X11HotkeyError, match=code):
        result._read_keymap(MASTER, POINTER, frozenset({SOURCE}))
    expected = [(master, 0, 1)] if failure == "missing" else [(master, 0, 1), (source, 0, 1)]
    assert [call.args for call in x.XkbFreeKeyboard.call_args_list] == expected


def test_native_thread_affinity_precedes_every_event_read_or_cleanup():
    result = native()
    failures = []

    def foreign_thread():
        for operation in (lambda: result.events(0), lambda: result.idle_batch(0),
                          lambda: result._read_controls(MASTER), result.close):
            try:
                operation()
            except X11HotkeyError as error:
                failures.append(error.code)

    worker = threading.Thread(target=foreign_thread)
    worker.start()
    worker.join(3)
    assert not worker.is_alive()
    assert failures == ["x11_worker_thread_required"] * 4
    result._xlib.XSync.assert_not_called()
    result._xlib.XkbAllocKeyboard.assert_not_called()
    result._xlib.XCloseDisplay.assert_not_called()


def test_error_handlers_are_bounded_and_restored_only_after_owned_display_close():
    result = native()
    x = result._xlib
    result._install_handlers()
    error = module._XErrorEvent()
    error.error_code = 8
    for _ in range(20):
        result._error_callback(101, C.pointer(error))
    assert len(result._errors) == 16
    with pytest.raises(X11HotkeyError, match="x11_protocol_error"):
        result.events(0)
    assert not result._errors
    result.close()
    x.XCloseDisplay.assert_called_once_with(101)
    assert x.XSetErrorHandler.call_count == 2
    assert x.XSetIOErrorHandler.call_count == 2
    assert result._display is None


def controls_event(device=MASTER, *, synthetic=False):
    event = module._XEvent()
    event.controls.type, event.controls.xkb_type, event.controls.device = XKB_EVENT, module._XKB_CONTROLS, device
    event.controls.changed_ctrls = 1 << 31
    event.controls.enabled_ctrls = 2
    event.controls.enabled_ctrl_changes = 2
    event.controls.send_event = int(synthetic)
    return event


@pytest.mark.parametrize("device", [MASTER, SOURCE, 99])
@pytest.mark.parametrize("kind", [0, module._XKB_MAP, module._XKB_COMPAT])
def test_source_map_and_compat_notifications_retain_identity_for_whole_batch_admission(device, kind):
    changed = module._XEvent()
    changed.xkb.type, changed.xkb.xkb_type, changed.xkb.device = XKB_EVENT, kind, device
    result = native([raw_event(), changed])
    assert [(event.kind, event.deviceid) for event in result.events(0).events] == [
        ("press", MASTER), ("mapping", device),
    ]


@pytest.mark.parametrize("device", [MASTER, SOURCE, 99])
def test_controls_notifications_preserve_source_identity_for_whole_batch_invalidation(device):
    result = native([raw_event(), controls_event(device)])
    batch = result.events(0)
    assert [value.kind for value in batch.events] == ["press", "controls"]
    assert batch.events[-1].deviceid == device
    result._xlib.XFreeEventData.assert_called_once()


def test_synthetic_controls_notification_is_not_an_admission_proof():
    result = native([controls_event(SOURCE, synthetic=True)])
    with pytest.raises(X11HotkeyError, match="x11_state_unproven"):
        result.events(0)


@pytest.mark.parametrize("location", ["before", "after"])
def test_controls_mutation_on_either_side_of_idle_snapshot_defeats_the_fence(location):
    result = native([controls_event(SOURCE)] if location == "before" else [])
    result._query_state = Mock(return_value=module.NativeState())
    if location == "after":
        calls = 0

        def sync(_display, _discard):
            nonlocal calls
            calls += 1
            if calls == 2:
                result._xlib.queue.append(controls_event(SOURCE))

        result._xlib.XSync.side_effect = sync
    batch = result.idle_batch(0)
    assert not batch.settled
    assert [(value.kind, value.deviceid) for value in batch.events] == [("controls", SOURCE)]


def test_master_and_source_controls_are_independent_selected_device_reads_and_own_their_allocations():
    result = native()
    x = result._xlib
    x.control_values = {MASTER: {"enabled_ctrls": 1}, SOURCE: {"enabled_ctrls": 2, "internal.vmods": 4}}
    master, source = result._read_controls(MASTER), result._read_controls(SOURCE)
    assert (master.deviceid, master.enabled, master.internal_vmods) == (MASTER, 1, 0)
    assert (source.deviceid, source.enabled, source.internal_vmods) == (SOURCE, 2, 4)
    assert x.XkbAllocKeyboard.call_count == x.XkbGetControls.call_count == x.XkbFreeKeyboard.call_count == 2
    allocated = [call.args[2] for call in x.XkbGetControls.call_args_list]
    assert C.addressof(allocated[0].contents) != C.addressof(allocated[1].contents)
    for pointer in allocated:
        assert any(call.args[0] is pointer and call.args[1:] == (0, 1)
                   for call in x.XkbFreeKeyboard.call_args_list)


def test_controls_allocation_failure_never_frees_unowned_keyboard():
    result = native()
    result._xlib.XkbAllocKeyboard.return_value = None
    result._xlib.XkbAllocKeyboard.side_effect = None
    with pytest.raises(X11HotkeyError, match="x11_xkb_unavailable"):
        result._read_controls(SOURCE)
    result._xlib.XkbGetControls.assert_not_called()
    result._xlib.XkbFreeKeyboard.assert_not_called()


@pytest.mark.parametrize("failure", ["status", "null_controls", "protocol", "groups"])
def test_controls_owner_is_freed_after_status_null_record_protocol_or_invalid_groups(failure):
    result = native()
    x = result._xlib
    expected = "x11_xkb_unavailable"
    if failure == "status":
        original = x.XkbGetControls.side_effect

        def query(*args):
            original(*args)  # Allocated ctrls must also be freed after a failed reply.
            return 8

        x.XkbGetControls.side_effect = query
    elif failure == "null_controls":
        x.XkbGetControls.side_effect = None
        x.XkbGetControls.return_value = 0
    elif failure == "protocol":
        x.XSync.side_effect = lambda *_args: result._errors.append(8)
        expected = "x11_protocol_error"
    else:
        x.control_values = {SOURCE: {"num_groups": 0}}
        expected = "x11_controls_unsupported"
    with pytest.raises(X11HotkeyError, match=expected):
        result._read_controls(SOURCE)
    pointer = x.XkbGetControls.call_args.args[2]
    x.XkbFreeKeyboard.assert_called_once_with(pointer, 0, 1)


def test_controls_change_during_prepare_remains_in_the_idle_batch_for_matcher_revalidation():
    result = native()
    result._xi, result._root = FakeXi(), 100
    result._read_keymap = Mock(return_value="map-before-controls-change")
    result._query_state = Mock(return_value=module.NativeState())
    original = result._xlib.XkbGetControls.side_effect

    def query(*args):
        status = original(*args)
        if args[2].contents.device_spec == SOURCE:
            result._xlib.queue.append(controls_event(SOURCE))
        return status

    result._xlib.XkbGetControls.side_effect = query
    assert result.prepare() == "map-before-controls-change"
    batch = result.idle_batch(0)
    assert not batch.settled and batch.events[0].kind == "controls"


def test_sources_outside_explicit_xkb_device_range_are_refused_before_control_subscriptions():
    result = native()
    result._xi, result._root = FakeXi(records=[(POINTER, 1, MASTER, 1), (MASTER, 2, POINTER, 1),
                                              (130, 4, MASTER, 1)]), 100
    result._sources = frozenset({130})
    with pytest.raises(X11HotkeyError, match="x11_controls_unsupported"):
        result.prepare()
    result._xlib.XkbSelectEvents.assert_not_called()
    result._xlib.XkbAllocKeyboard.assert_not_called()


def test_prepare_cannot_replace_a_previously_verified_source_identity_without_hierarchy_retirement():
    result = native()
    result._xi, result._root = FakeXi(records=[(POINTER, 1, MASTER, 1), (MASTER, 2, POINTER, 1),
                                              (7, 4, MASTER, 1)]), 100
    with pytest.raises(X11HotkeyError, match="x11_topology_unsupported"):
        result.prepare()
    result._xlib.XkbAllocKeyboard.assert_not_called()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux LP64 native ABI not executed on this host")
def test_linux_lp64_public_abi_sizes_and_offsets():
    assert C.sizeof(module._XEvent) == 192
    assert C.sizeof(module._XGenericEventCookie) == 56
    assert C.sizeof(module._XIRawEvent) == 96
    assert module._XIRawEvent.sourceid.offset == 52
    assert module._XIRawEvent.valuators.offset == 64
    assert C.sizeof(module._XIDeviceInfo) == 40
    assert C.sizeof(module._XkbState) == 18
    assert C.sizeof(module._XkbStateNotifyEvent) == 104
    assert C.sizeof(module._XkbMods) == 4
    assert C.sizeof(module._XkbControls) == 84
    assert module._XkbControls.internal.offset == 4
    assert module._XkbControls.enabled_ctrls.offset == 12
    assert module._XkbControls.per_key_repeat.offset == 52
    assert C.sizeof(module._XkbDesc) == 72
    assert module._XkbDesc.ctrls.offset == 16
    assert C.sizeof(module._XkbControlsNotifyEvent) == 72


@pytest.fixture
def owned_xvfb():
    if sys.platform != "linux" or os.environ.get("SCREPH_RUN_X11_HOTKEY_NATIVE_TESTS") != "1":
        pytest.skip("Native X11 hotkey ABI is opt-in on Linux; fake ABI tests do not qualify it")
    executable = shutil.which("Xvfb")
    if not executable:
        pytest.fail("Opt-in qualification requires an existing Xvfb; no installation is attempted")
    read_fd, write_fd = os.pipe()
    server = None
    try:
        server = subprocess.Popen([executable, "-displayfd", str(write_fd), "-screen", "0", "640x480x24",
                                   "-nolisten", "tcp", "-ac"], pass_fds=(write_fd,),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        os.close(write_fd)
        write_fd = -1
        ready, _, _ = select.select([read_fd], [], [], 10)
        if not ready:
            pytest.fail("Owned Xvfb did not publish a display before the native startup deadline")
        number = os.read(read_fd, 32).decode("ascii").strip()
        if not number.isdigit() or server.poll() is not None:
            pytest.fail("Owned Xvfb did not start a valid dedicated test display")
        yield ":" + number
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


def test_opt_in_owned_xvfb_observer_open_idle_mute_and_close_without_input(owned_xvfb):
    script = r'''
import json
from screen_selector.tray.x11_hotkey_connection import SHORTCUTS, X11HotkeyConnection
from screen_selector.tray import x11_hotkey_native
observer = X11HotkeyConnection(worker_process=True)
observer.open({str(index): shortcut for index, shortcut in enumerate(SHORTCUTS)})
assert observer.readiness == "ready", observer.readiness
assert observer.poll(0) == ()
observer.replace_bindings({})
assert observer.readiness == "muted"
assert observer.poll(0) == ()
observer.close()
assert observer.readiness == "closed"
assert x11_hotkey_native._HANDLER_OWNER is None
print(json.dumps({"native_abi_open_idle_close": True}))
'''
    environment = {**os.environ, "DISPLAY": owned_xvfb, "XDG_SESSION_TYPE": "x11"}
    environment.pop("WAYLAND_DISPLAY", None)
    environment.pop("XWAYLAND_DISPLAY", None)
    result = subprocess.run([sys.executable, "-c", script], env=environment,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"native_abi_open_idle_close": True}
