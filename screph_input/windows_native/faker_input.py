"""Signed FakerInput deployment, device-stack validation and native lab adapter."""

from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..paths import resource_file


FAKER_INPUT_BACKEND_ID = "faker_input"
FAKER_INPUT_VERSION = "0.1.1"
FAKER_INPUT_MSI_NAME = "FakerInput_Setup_0.1.1_x64.msi"
FAKER_INPUT_MSI_SHA256 = (
    "4c0aefb7340051a91d606776243298b5cd1143ef5508bbae6800c474f9ed0840"
)
FAKER_INPUT_SIGNER = "Ryodigi Solutions LLC"

from .faker_input_transport import (
    FakerInputError, FakerInputProbe, FakerInputTransport, hid_key_spec,
)


@dataclass(frozen=True)
class FakerInputDeviceStackProbe:
    ready: bool
    detail: str
    control_path: str = ""
    keyboard_instances: tuple[str, ...] = ()
    mouse_instances: tuple[str, ...] = ()


@dataclass(frozen=True)
class FakerInputPackageProbe:
    complete: bool
    hash_valid: bool
    signature_valid: bool
    signer: str
    detail: str


@dataclass(frozen=True)
class FakerInputInstallResult:
    installed: bool
    ready: bool
    already_ready: bool
    reboot_required: bool
    detail: str


def _faker_input_instance_stem(control_path: str) -> str:
    """Return the shared HID instance prefix for all FakerInput collections."""

    parts = str(control_path).split("#")
    if len(parts) < 3:
        return ""
    instance = parts[2]
    if "&" not in instance:
        return ""
    return instance.rsplit("&", 1)[0].casefold()


def _enumerate_hid_system_children() -> list[dict[str, str]]:
    if sys.platform != "win32":
        return []
    import winreg

    result: list[dict[str, str]] = []
    root_path = r"SYSTEM\CurrentControlSet\Enum\HID"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root_path) as root:
        device_index = 0
        while True:
            try:
                device_name = winreg.EnumKey(root, device_index)
            except OSError:
                break
            device_index += 1
            if not device_name.casefold().startswith("system&col"):
                continue
            try:
                with winreg.OpenKey(root, device_name) as device_key:
                    instance_index = 0
                    while True:
                        try:
                            instance_name = winreg.EnumKey(
                                device_key, instance_index
                            )
                        except OSError:
                            break
                        instance_index += 1
                        try:
                            with winreg.OpenKey(
                                device_key, instance_name
                            ) as instance_key:
                                values: dict[str, str] = {}
                                for value_name, field in (
                                    ("ClassGUID", "class_guid"),
                                    ("Class", "class_name"),
                                    ("Service", "service"),
                                    ("DeviceDesc", "description"),
                                ):
                                    try:
                                        values[field] = str(
                                            winreg.QueryValueEx(
                                                instance_key, value_name
                                            )[0]
                                        )
                                    except OSError:
                                        values[field] = ""
                                values["device"] = device_name
                                values["instance"] = instance_name
                                values["instance_id"] = (
                                    f"HID\\{device_name}\\{instance_name}"
                                )
                                result.append(values)
                        except OSError:
                            continue
            except OSError:
                continue
    return result


def probe_faker_input_standard_stack(
    *,
    control_probe: Callable[[], FakerInputProbe] | None = None,
    child_enumerator: Callable[[], list[dict[str, str]]] | None = None,
) -> FakerInputDeviceStackProbe:
    """Require inbox keyboard and mouse children, not only the control TLC."""

    control = (control_probe or FakerInputTransport().probe)()
    if not control.ready:
        return FakerInputDeviceStackProbe(False, control.detail)
    stem = _faker_input_instance_stem(control.device_path)
    if not stem:
        return FakerInputDeviceStackProbe(
            False,
            f"Cannot correlate FakerInput HID collections: {control.device_path}",
            control_path=control.device_path,
        )

    keyboard_class_guid = "{4d36e96b-e325-11ce-bfc1-08002be10318}"
    mouse_class_guid = "{4d36e96f-e325-11ce-bfc1-08002be10318}"
    try:
        children = (child_enumerator or _enumerate_hid_system_children)()
    except OSError as exc:
        return FakerInputDeviceStackProbe(
            False,
            f"Cannot inspect FakerInput HID children: {exc}",
            control_path=control.device_path,
        )
    matching = [
        item
        for item in children
        if str(item.get("instance", "")).casefold().startswith(stem + "&")
    ]
    keyboards = tuple(
        str(item["instance_id"])
        for item in matching
        if str(item.get("class_guid", "")).casefold() == keyboard_class_guid
        and str(item.get("service", "")).casefold() == "kbdhid"
    )
    mice = tuple(
        str(item["instance_id"])
        for item in matching
        if str(item.get("class_guid", "")).casefold() == mouse_class_guid
        and str(item.get("service", "")).casefold() == "mouhid"
    )
    ready = bool(keyboards and mice)
    detail = (
        "FakerInput is exposed through standard Windows HID input classes: "
        f"kbdhid={len(keyboards)}, mouhid={len(mice)}"
        if ready
        else "FakerInput control collection exists, but standard kbdhid/mouhid "
        f"children are incomplete: kbdhid={len(keyboards)}, mouhid={len(mice)}"
    )
    return FakerInputDeviceStackProbe(
        ready,
        detail,
        control_path=control.device_path,
        keyboard_instances=keyboards,
        mouse_instances=mice,
    )


def bundled_faker_input_msi() -> Path:
    return resource_file("windows_native", "native_driver", "faker_input", FAKER_INPUT_MSI_NAME)


class PowerShellAuthenticodeVerifier:
    """Verify the vendor signature using the Windows-bundled provider."""

    _SCRIPT = (
        "$ErrorActionPreference='Stop';"
        "$s=Get-AuthenticodeSignature -LiteralPath $env:SCREPH_SIGNATURE_PATH;"
        "[pscustomobject]@{status=$s.Status.ToString();"
        "signer=if($s.SignerCertificate){$s.SignerCertificate.Subject}else{''}}"
        "|ConvertTo-Json -Compress"
    )

    def __call__(self, path: Path) -> tuple[bool, str, str]:
        if sys.platform != "win32":
            return False, "Authenticode verification requires Windows", ""
        environment = os.environ.copy()
        environment["SCREPH_SIGNATURE_PATH"] = os.fspath(path)
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                self._SCRIPT,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=environment,
        )
        if completed.returncode != 0:
            detail = completed.stderr.strip() or f"exit code {completed.returncode}"
            return False, detail, ""
        try:
            payload = json.loads(completed.stdout)
        except Exception as exc:
            return False, f"Cannot parse Authenticode result: {exc}", ""
        status = str(payload.get("status", "Unknown"))
        signer = str(payload.get("signer", ""))
        return status.casefold() == "valid", status, signer


def probe_faker_input_package(
    path: Path | None = None,
    *,
    signature_verifier: Callable[[Path], tuple[bool, str, str]] | None = None,
) -> FakerInputPackageProbe:
    package = Path(path or bundled_faker_input_msi())
    if not package.is_file():
        return FakerInputPackageProbe(
            False,
            False,
            False,
            "",
            f"Bundled signed FakerInput package is missing: {package}",
        )
    digest = hashlib.sha256(package.read_bytes()).hexdigest().casefold()
    hash_valid = digest == FAKER_INPUT_MSI_SHA256
    if not hash_valid:
        return FakerInputPackageProbe(
            True,
            False,
            False,
            "",
            f"FakerInput package SHA-256 mismatch: {digest}",
        )
    verifier = signature_verifier or PowerShellAuthenticodeVerifier()
    signature_valid, signature_detail, signer = verifier(package)
    trusted_signer = FAKER_INPUT_SIGNER.casefold() in signer.casefold()
    valid = bool(signature_valid and trusted_signer)
    if not valid:
        detail = (
            f"FakerInput package signature is not trusted: "
            f"status={signature_detail}, signer={signer or 'none'}"
        )
    else:
        detail = (
            f"Official FakerInput {FAKER_INPUT_VERSION} package verified; "
            f"signer={FAKER_INPUT_SIGNER}"
        )
    return FakerInputPackageProbe(True, True, valid, signer, detail)


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    )


class ElevatedProcessRunner:
    """Run one signed installer behind the standard Windows UAC dialog."""

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SW_HIDE = 0
    WAIT_OBJECT_0 = 0
    WAIT_TIMEOUT = 0x00000102

    def run(
        self,
        executable: str,
        arguments: list[str],
        *,
        timeout_seconds: int = 300,
    ) -> int:
        if sys.platform != "win32":
            raise FakerInputError("FakerInput installation requires Windows")
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(_SHELLEXECUTEINFOW),)
        shell32.ShellExecuteExW.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.GetExitCodeProcess.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL

        execute = _SHELLEXECUTEINFOW()
        execute.cbSize = ctypes.sizeof(execute)
        execute.fMask = self.SEE_MASK_NOCLOSEPROCESS
        execute.lpVerb = "runas"
        execute.lpFile = executable
        execute.lpParameters = subprocess.list2cmdline(arguments)
        execute.nShow = self.SW_HIDE
        if not shell32.ShellExecuteExW(ctypes.byref(execute)):
            error = ctypes.get_last_error()
            if error == 1223:
                raise FakerInputError("FakerInput installation was cancelled")
            raise FakerInputError(
                f"Cannot start elevated FakerInput installer: "
                f"{ctypes.FormatError(error)} ({error})"
            )
        try:
            wait_result = kernel32.WaitForSingleObject(
                execute.hProcess,
                max(1, int(timeout_seconds)) * 1000,
            )
            if wait_result == self.WAIT_TIMEOUT:
                raise FakerInputError("FakerInput installer timed out")
            if wait_result != self.WAIT_OBJECT_0:
                raise FakerInputError(
                    f"Cannot wait for FakerInput installer: 0x{wait_result:08X}"
                )
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(execute.hProcess, ctypes.byref(exit_code)):
                error = ctypes.get_last_error()
                raise FakerInputError(
                    f"Cannot read FakerInput installer status: "
                    f"{ctypes.FormatError(error)} ({error})"
                )
            return int(exit_code.value)
        finally:
            if execute.hProcess:
                kernel32.CloseHandle(execute.hProcess)


class FakerInputDeploymentManager:
    """Install the bundled vendor-signed MSI without target-side dependencies."""

    SUCCESS_CODES = frozenset({0, 1641, 3010})

    def __init__(
        self,
        package_path: Path | None = None,
        *,
        signature_verifier: Callable[[Path], tuple[bool, str, str]] | None = None,
        driver_probe: Callable[[], Any] | None = None,
        elevated_runner: Any | None = None,
        poll_timeout_seconds: float = 15.0,
    ) -> None:
        self.package_path = Path(package_path or bundled_faker_input_msi())
        self.signature_verifier = signature_verifier
        self.driver_probe = driver_probe or probe_faker_input_standard_stack
        self.elevated_runner = elevated_runner or ElevatedProcessRunner()
        self.poll_timeout_seconds = max(0.0, float(poll_timeout_seconds))
        self._probe_cleanup_owner = None
        self._probe_cleanup_error = None

    def probe(self) -> Any:
        if self._probe_cleanup_owner is not None:
            raise self._probe_cleanup_error
        try:
            return self.driver_probe()
        except BaseException as error:
            owner = getattr(error, "cleanup_owner", None)
            if owner is not None:
                self._probe_cleanup_owner = owner
                self._probe_cleanup_error = error
            raise

    def cleanup(self) -> None:
        if self._probe_cleanup_owner is not None:
            self._probe_cleanup_owner.close(send_release=False)
            self._probe_cleanup_owner = self._probe_cleanup_error = None

    def install_if_needed(self) -> FakerInputInstallResult:
        current = self.probe()
        if current.ready:
            return FakerInputInstallResult(
                True,
                True,
                True,
                False,
                current.detail,
            )
        package = probe_faker_input_package(
            self.package_path,
            signature_verifier=self.signature_verifier,
        )
        if not package.complete or not package.hash_valid or not package.signature_valid:
            raise FakerInputError(package.detail)

        exit_code = int(
            self.elevated_runner.run(
                "msiexec.exe",
                [
                    "/i",
                    os.fspath(self.package_path),
                    "/qn",
                    "/norestart",
                ],
            )
        )
        if exit_code not in self.SUCCESS_CODES:
            raise FakerInputError(
                f"FakerInput MSI installation failed with Windows Installer code {exit_code}"
            )

        deadline = time.monotonic() + self.poll_timeout_seconds
        latest = self.probe()
        while not latest.ready and time.monotonic() < deadline:
            time.sleep(0.25)
            latest = self.probe()
        reboot_required = exit_code in {1641, 3010} or not latest.ready
        return FakerInputInstallResult(
            True,
            latest.ready,
            False,
            reboot_required,
            (
                latest.detail
                if latest.ready
                else "FakerInput was installed; restart Windows to activate Virtual HID"
            ),
        )


class FakerInputBackend:
    """Native lab backend backed by the signed FakerInput Virtual HID device."""

    backend_id = FAKER_INPUT_BACKEND_ID
    display_name = "Signed Virtual HID (FakerInput)"

    def __init__(
        self,
        *,
        transport: FakerInputTransport | None = None,
        api: Any | None = None,
        deployment: FakerInputDeploymentManager | None = None,
    ) -> None:
        from .backends import Win32InputApi

        self.transport = transport or FakerInputTransport()
        self.api = api if api is not None else Win32InputApi()
        self.deployment = deployment or FakerInputDeploymentManager()
        self._connected = False
        self._cleanup_pending = False

    def probe(self):
        from .backends import BackendProbe

        if self._cleanup_pending:
            raise FakerInputError("FakerInput cleanup is still pending")
        self.transport.require_cleanup_complete()
        result = self.deployment.probe()
        detail = result.detail
        if not result.ready:
            package = probe_faker_input_package()
            detail = f"{detail}; package=[{package.detail}]"
        return BackendProbe(
            self.backend_id,
            self.display_name,
            result.ready,
            self._connected,
            detail,
        )

    def initialize(self) -> bool:
        if self._cleanup_pending:
            raise FakerInputError("FakerInput cleanup is still pending")
        self.transport.require_cleanup_complete()
        if self._connected:
            return True
        result = self.deployment.probe()
        if not result.ready:
            installation = self.deployment.install_if_needed()
            if not installation.ready:
                raise FakerInputError(installation.detail)
        self.transport.open()
        self._connected = True
        return True

    def cleanup(self) -> None:
        self._cleanup_pending = True
        self._connected = False
        errors = []
        try:
            self.transport.close(send_release=True)
        except Exception as error:
            errors.append(error)
        try:
            self.deployment.cleanup()
        except Exception as error:
            errors.append(error)
        if errors:
            error = FakerInputError("FakerInput cleanup failed: " + "; ".join(map(str, errors)))
            error.cleanup_owner = self
            raise error from errors[0]
        self._cleanup_pending = False

    def get_cursor_position(self) -> tuple[int, int]:
        return self.api.cursor_position()

    def move_to(self, x: int, y: int) -> bool:
        self.initialize()
        current_x, current_y = self.get_cursor_position()
        delta_x, delta_y = int(x) - current_x, int(y) - current_y
        steps = max(1, math.ceil(max(abs(delta_x), abs(delta_y)) / 5))
        previous_x = previous_y = 0
        for index in range(1, steps + 1):
            progress_x = round(delta_x * index / steps)
            progress_y = round(delta_y * index / steps)
            self.transport.move_relative(
                progress_x - previous_x,
                progress_y - previous_y,
            )
            previous_x, previous_y = progress_x, progress_y
        return True

    def mouse_press(self, button: str) -> bool:
        self.initialize()
        self.transport.mouse_button(button, True)
        return True

    def mouse_release(self, button: str) -> bool:
        self.initialize()
        self.transport.mouse_button(button, False)
        return True

    def scroll(self, vertical: int = 0, horizontal: int = 0) -> bool:
        self.initialize()
        self.transport.scroll(vertical, horizontal)
        return True

    def validate_text(self, text: str) -> None:
        for index, character in enumerate(text):
            try:
                hid_key_spec(character)
            except FakerInputError as exc:
                raise FakerInputError(
                    f"Unsupported text character at index {index}: {character!r}: {exc}"
                ) from exc

    def key_press_with_delay(self, key: str, delay_ms: int = 100) -> bool:
        self.initialize()
        self.transport.key_down(key)
        try:
            time.sleep(max(0, int(delay_ms)) / 1000.0)
        finally:
            self.transport.key_up(key)
        return True

    def stop_input(self) -> bool:
        if self._cleanup_pending:
            raise FakerInputError("FakerInput cleanup is still pending")
        if self._connected:
            self.transport.release_all()
        return True


__all__ = [
    "ElevatedProcessRunner",
    "FAKER_INPUT_BACKEND_ID",
    "FAKER_INPUT_MSI_NAME",
    "FAKER_INPUT_MSI_SHA256",
    "FAKER_INPUT_VERSION",
    "FakerInputBackend",
    "FakerInputDeploymentManager",
    "FakerInputDeviceStackProbe",
    "FakerInputInstallResult",
    "FakerInputPackageProbe",
    "PowerShellAuthenticodeVerifier",
    "bundled_faker_input_msi",
    "probe_faker_input_package",
    "probe_faker_input_standard_stack",
]
