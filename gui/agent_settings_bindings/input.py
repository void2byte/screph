"""Local Input preferences projection. Never invokes the input emulator."""

from copy import deepcopy
from settings_modules.control_bindings import ControlBinding, control, validate_control


class InputBinding(ControlBinding):
    """Read the local owner snapshot for preflight, independently of UI drafts."""

    def stored_values(self):
        from screph_input.settings import (
            load_input_emulation_settings,
        )

        return {
            "INPUT_EMULATION." + key: value
            for key, value in load_input_emulation_settings(allow_missing=True).items()
        }


def bind_input(page):
    if not hasattr(page, "typing_preferences"):
        return None
    attrs = {
        "connection_mode": "connection_mode_combo",
        "usb_profile": "usb_profile_combo",
        "active_monitor": "monitor_combo",
        "baud_rate": "baud_edit",
        "mouse_tracks_file": "tracks_path",
        "avrdude_path": "avrdude_path_edit",
        "hex_file_path": "hex_path_edit",
    }
    controls = {
        "INPUT_EMULATION." + k: control(getattr(page, a)) for k, a in attrs.items()
    }
    controls["INPUT_EMULATION.port"] = (
        page._get_current_port,
        page.port_combo.setCurrentText,
        page.port_combo,
        lambda _: None,
    )
    for key, attr in (
        ("typing_speed", "typing_slider"),
        ("mouse_move_duration", "mouse_slider"),
    ):
        widget = getattr(page, attr)
        controls["INPUT_EMULATION." + key] = (
            lambda w=widget: w.value() / 10,
            lambda v, w=widget: w.setValue(round(v * 10)),
            widget,
            lambda v, w=widget: validate_control(w, v * 10),
        )
    typing = page.typing_preferences
    for key, attr in {
        "typing_profile": "profile",
        "keyboard_layout": "keyboard_layout",
        "typing_errors": "errors",
        "typing_random_pauses": "pauses",
    }.items():
        controls["INPUT_EMULATION." + key] = control(getattr(typing, attr))
    for key in (
        "hid_vendor_id",
        "hid_product_id",
        "hid_usage_page",
        "hid_usage",
        "hid_interface_number",
        "hid_control_report_id",
        "hid_control_method",
        "hid_serial_number",
        "serial_hex_file_path",
        "hid_hex_file_path",
        "hid_only_hex_file_path",
        "input_only_hex_file_path",
    ):
        if key in page._loaded_input_settings:
            controls["INPUT_EMULATION." + key] = (
                lambda k=key: page._loaded_input_settings[k],
                lambda v, k=key: page._loaded_input_settings.__setitem__(k, v),
                page,
            )

    def project(changed):
        page._loaded_input_settings.update(
            {k.split(".", 1)[1]: deepcopy(v) for k, v in changed.items()}
        )
        if "INPUT_EMULATION.typing_speed" in changed:
            page.typing_value_label.setText(f"{page.typing_slider.value()/10:.1f}")
        if "INPUT_EMULATION.mouse_move_duration" in changed:
            page.mouse_value_label.setText(f"{page.mouse_slider.value()/10:.1f}")
        page._last_connection_mode = page._get_connection_mode()
        page._update_connection_mode_ui()
        typing._refresh_enabled()

    return InputBinding(page, controls, after_sync=project)
