from __future__ import annotations

import pytest

from screph_input.backend_qualification import (
    qualify_gui_input_backend,
)
from screph_input.backend_profiles import (
    GUI_INPUT_BACKEND_IDS,
    GUI_INPUT_BACKEND_PROFILE_BY_ID,
    get_gui_input_backend_profile,
    gui_input_backend_supported,
)


def test_gui_input_backend_profiles_are_exact_and_immutable():
    assert GUI_INPUT_BACKEND_IDS == {"hid", "serial", "faker_input", "uinput", "vhf", "ps2_filter"}
    assert {
        profile.probe_kind.value for profile in GUI_INPUT_BACKEND_PROFILE_BY_ID.values()
    } == {"hid_control", "serial_port", "faker_input_device", "uinput_device", "native_driver_device"}
    with pytest.raises(TypeError):
        GUI_INPUT_BACKEND_PROFILE_BY_ID["other"] = get_gui_input_backend_profile(
            "serial"
        )


def test_backend_qualification_separates_runtime_and_setup_assets(tmp_path):
    runtime_asset = tmp_path / "MouseMoveData.xml"
    runtime_asset.write_text("<tracks />", encoding="utf-8")

    def resolve_resource(*parts):
        return tmp_path / parts[-1]

    runtime_report = qualify_gui_input_backend(
        "serial",
        platform_name="win32",
        import_module=lambda _name: object(),
        resource_resolver=resolve_resource,
    )
    packaged_report = qualify_gui_input_backend(
        "serial",
        platform_name="win32",
        include_setup_assets=True,
        import_module=lambda _name: object(),
        resource_resolver=resolve_resource,
    )

    assert runtime_report.ready
    assert not packaged_report.ready
    assert {issue.code for issue in packaged_report.issues} == {
        "setup_resource_missing"
    }


def test_linux_profiles_have_native_imports_and_no_windows_setup_payload():
    hid = get_gui_input_backend_profile("hid", platform_name="linux")
    serial = get_gui_input_backend_profile("serial", platform_name="linux")
    assert "hid" in hid.python_imports
    assert {"fcntl", "termios"}.issubset(serial.python_imports)
    assert not any(name.startswith("win32") for profile in (hid, serial) for name in profile.python_imports)
    assert hid.setup_resources == serial.setup_resources == ()
    assert gui_input_backend_supported("hid", platform_name="linux")
    assert gui_input_backend_supported("uinput", platform_name="linux")
    assert not gui_input_backend_supported("faker_input", platform_name="linux")
    assert not gui_input_backend_supported("uinput", platform_name="win32")


@pytest.mark.parametrize("backend, target", [
    ("faker_input", "linux"), ("uinput", "win32"), ("vhf", "linux"), ("ps2_filter", "linux"),
])
def test_unsupported_platform_qualification_does_not_import_native_backend(backend, target):
    report = qualify_gui_input_backend(
        backend, platform_name=target,
        import_module=lambda _name: pytest.fail("unsupported native modules must not be loaded"),
        resource_resolver=lambda *_parts: pytest.fail("unsupported resources must not be resolved"),
    )
    assert not report.ready
    assert [issue.code for issue in report.issues] == ["platform_unsupported"]
    assert not report.checked_imports
