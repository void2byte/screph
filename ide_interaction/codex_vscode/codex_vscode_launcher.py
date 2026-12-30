from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Iterable, Optional

from ide_interaction.code_interaction import CodeInteractionBase
from ide_interaction.launcher_settings import (
    CODEX_VSCODE_NAMESPACE,
    CONSENT_ACCEPTED,
    CONSENT_DECLINED,
    load_bridge_extension_consent,
    load_codex_vscode_bridge_options,
    load_codex_vscode_launcher_settings,
    load_launcher_workspace,
    save_bridge_extension_consent,
)
from screph_process.messages import translate


VSCODE_DOWNLOAD_URL = "https://code.visualstudio.com/"
CODEX_BRIDGE_STATE_MAX_HEARTBEAT_AGE_MS = 15_000
CODEX_BRIDGE_STARTUP_GRACE_MS = 20_000
CODEX_BRIDGE_STATE_FILENAME = "bridge_state.json"
CODEX_BRIDGE_STATE_SCHEMA = "screph.codex.bridge_window_state.v1"
CODEX_BRIDGE_PROTOCOL = "screph.codex_bridge.v1"
CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY = "safe_prompt_clipboard.v1"
CODEX_BRIDGE_EXTENSION_VERSION = "0.0.28"

logger = logging.getLogger(__name__)


def _project_label_from_path(
    project_json_path: Optional[Path],
) -> Optional[str]:
    if project_json_path is None:
        return None
    label = Path(project_json_path).stem
    return label or None


class CodexBridgeCapabilityError(RuntimeError):
    """The installed/running bridge cannot safely process a request contract."""

    code = "adapter_version_unsupported"


class CodexBridgeNotReadyError(RuntimeError):
    """The newly launched bridge has not published its live handshake yet."""

    code = "adapter_starting"


class CodexBridgeLaunchError(RuntimeError):
    """The requested workspace window could not be launched or verified."""

    code = "adapter_launch_failed"


class CodexBridgeRequestError(RuntimeError):
    """The bridge contract was valid, but the request artifact was not committed."""

    code = "request_not_materialized"


@dataclass
class CodexVSCodeConfig:
    executable_path: Optional[str] = None
    extra_args: tuple[str, ...] = ()


def _path_key(path_value: Path | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path_value)))


def _same_path(left: Path | str, right: Path | str) -> bool:
    return _path_key(left) == _path_key(right)


def _sanitize_vscode_extra_args(args: Iterable[str]) -> tuple[str, ...]:
    sanitized: list[str] = []
    for raw_arg in args:
        arg = str(raw_arg or "").strip()
        if not arg:
            continue
        normalized = arg.lower()
        if normalized == "--reuse-window":
            logger.warning(
                "VS Code extra arg --reuse-window removed: Codex VS Code "
                "must open in a separate window of the Screph workspace."
            )
            continue
        if normalized == "--new-window":
            continue
        sanitized.append(arg)
    return tuple(sanitized)


def _find_executable_in_directory(base: Path) -> Optional[str]:
    try:
        base = Path(base)
    except Exception:
        return None
    candidates = [
        base / "Code.exe",
        base / "Code - Insiders.exe",
        base / "bin" / "code.cmd",
        base / "bin" / "code-insiders.cmd",
        base / "code.cmd",
        base / "code-insiders.cmd",
        base / "bin" / "code",
        base / "bin" / "code-insiders",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def _prompt_user_for_vscode_path() -> Optional[str]:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
        import webbrowser
    except Exception:
        return None

    selected_executable: dict[str, Optional[str]] = {"path": None}

    def on_browse() -> None:
        file_path = filedialog.askopenfilename(
            title=translate("CodeIntegrationMessages", "Выберите исполняемый файл VS Code"),
            filetypes=[
                ("Executable Files", "*.exe"),
                ("Command Files", "*.cmd"),
                ("All Files", "*.*"),
            ],
        )
        if file_path:
            path_var.set(file_path)

    def on_open_download() -> None:
        try:
            webbrowser.open(VSCODE_DOWNLOAD_URL)
        except Exception:
            messagebox.showerror(
                translate("CodeIntegrationMessages", "Ошибка"),
                translate(
                    "CodeIntegrationMessages",
                    "Не удалось открыть страницу загрузки Visual Studio Code.",
                ),
            )

    def on_ok() -> None:
        raw_path = path_var.get().strip()
        if not raw_path:
            messagebox.showerror(translate("CodeIntegrationMessages", "Ошибка"), translate(
                "CodeIntegrationMessages",
                "Укажите путь к Code.exe или code.cmd.",
            ))
            return
        candidate = Path(raw_path)
        if candidate.is_dir():
            resolved = _find_executable_in_directory(candidate)
            if not resolved:
                messagebox.showerror(
                    translate("CodeIntegrationMessages", "Ошибка"),
                    translate(
                        "CodeIntegrationMessages",
                        "В указанной папке не найден исполняемый файл Visual Studio Code.",
                    ),
                )
                return
            selected_executable["path"] = resolved
        elif candidate.exists():
            selected_executable["path"] = str(candidate)
        else:
            messagebox.showerror(translate("CodeIntegrationMessages", "Ошибка"), translate(
                "CodeIntegrationMessages",
                "Указанный путь не существует.",
            ))
            return
        root.destroy()

    def on_cancel() -> None:
        root.destroy()

    root = tk.Tk()
    root.title(translate("CodeIntegrationMessages", "Настройка Codex VS Code"))
    root.geometry("560x160")
    root.resizable(False, False)
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    main_frame = ttk.Frame(root, padding=10)
    main_frame.pack(fill=tk.BOTH, expand=True)

    description = ttk.Label(
        main_frame,
        text=(
            translate(
                "CodeIntegrationMessages",
                "Screph не нашел Visual Studio Code. Укажите путь к Code.exe/code.cmd или "
                "откройте страницу загрузки.",
            )
        ),
        wraplength=530,
        justify="left",
    )
    description.pack(anchor="w", pady=(0, 8))

    path_row = ttk.Frame(main_frame)
    path_row.pack(fill=tk.X, pady=(0, 8))
    ttk.Label(path_row, text="VS Code:").pack(side="left")

    path_var = tk.StringVar()
    path_entry = ttk.Entry(path_row, textvariable=path_var)
    path_entry.pack(side="left", fill=tk.X, expand=True, padx=(5, 5))

    browse_button = ttk.Button(path_row, text=translate("CodeIntegrationMessages", "Обзор..."), command=on_browse)
    browse_button.pack(side="left")

    buttons_row = ttk.Frame(main_frame)
    buttons_row.pack(fill=tk.X)

    download_button = ttk.Button(
        buttons_row,
        text=translate("CodeIntegrationMessages", "Открыть страницу загрузки VS Code"),
        command=on_open_download,
    )
    download_button.pack(side="left")

    buttons_right = ttk.Frame(buttons_row)
    buttons_right.pack(side="right")
    ttk.Button(buttons_right, text="OK", command=on_ok).pack(side="left", padx=(0, 5))
    ttk.Button(buttons_right, text=translate("CodeIntegrationMessages", "Отмена"), command=on_cancel).pack(side="left")

    root.mainloop()
    return selected_executable["path"]


def _resolve_executable_with_source(
    explicit_path: Optional[str],
) -> tuple[Optional[str], str]:
    if explicit_path:
        try:
            candidate = Path(explicit_path)
            if candidate.exists():
                return str(candidate), "explicit_path"
        except Exception:
            pass
    env_path = (
        os.getenv("SCREPH_CODEX_VSCODE_EXECUTABLE")
        or os.getenv("VSCODE_EXECUTABLE")
        or os.getenv("SCREPH_VSCODE_EXECUTABLE")
    )
    if env_path:
        try:
            candidate = Path(env_path)
            if candidate.exists():
                return str(candidate), "env"
        except Exception:
            pass
    if sys.platform == "win32":
        common_paths: list[Path] = []
        for raw_base in (
            os.getenv("LOCALAPPDATA"),
            os.getenv("PROGRAMFILES"),
            os.getenv("PROGRAMFILES(X86)"),
        ):
            if not raw_base:
                continue
            base = Path(raw_base)
            common_paths.extend(
                [
                    base / "Programs" / "Microsoft VS Code",
                    base / "Programs" / "Microsoft VS Code Insiders",
                    base / "Microsoft VS Code",
                    base / "Microsoft VS Code Insiders",
                ]
            )
        for base in common_paths:
            candidate = _find_executable_in_directory(base)
            if candidate:
                return candidate, "default_location"
    for name in (
        "code",
        "code-insiders",
        "code.cmd",
        "code-insiders.cmd",
        "Code.exe",
        "Code - Insiders.exe",
    ):
        found = shutil.which(name)
        if found:
            return found, f"which:{name}"
    return None, "not_found"


def _ensure_workspace_vscode_settings(workspace: Optional[Path]) -> None:
    if workspace is None:
        return
    settings_dir = Path(workspace) / ".vscode"
    settings_dir.mkdir(parents=True, exist_ok=True)
    settings_path = settings_dir / "settings.json"
    data = {}
    if settings_path.exists():
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(
                f"VS Code workspace settings are invalid and were not modified: {settings_path}"
            ) from exc
    if not isinstance(data, dict):
        raise RuntimeError(
            f"VS Code workspace settings root must be an object: {settings_path}"
        )
    data["python.defaultInterpreterPath"] = (
        "${workspaceFolder}\\.venv\\Scripts\\python.exe"
    )
    data["python.terminal.activateEnvironment"] = True
    data["terminal.integrated.env.windows"] = {
        "VIRTUAL_ENV": "${workspaceFolder}\\.venv",
        "VIRTUAL_ENV_PROMPT": ".venv",
        "PATH": "${workspaceFolder}\\.venv\\Scripts;${env:PATH}",
    }
    settings_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _get_codex_bridge_source_dir() -> Optional[Path]:
    candidates: list[Path] = []
    env_dir = os.getenv("SCREPH_CODEX_VSCODE_BRIDGE_DIR")
    if env_dir:
        try:
            candidates.append(Path(env_dir))
        except Exception:
            pass
    try:
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidates.append(
                parent
                / "ide_interaction"
                / "codex_vscode"
                / "codex_vscode_bridge_extension"
            )
    except Exception:
        pass
    runtime_bases = (
        Path(sys.argv[0]).resolve().parent,
        Path(sys.executable).resolve().parent,
    )
    for base in runtime_bases:
        try:
            candidates.append(
                base
                / "ide_interaction"
                / "codex_vscode"
                / "codex_vscode_bridge_extension"
            )
        except Exception:
            pass
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return candidate
        except Exception:
            continue
    return None


def _get_vscode_extensions_dir(executable_path: Optional[str]) -> Optional[Path]:
    env_dir = os.getenv("SCREPH_CODEX_VSCODE_EXTENSIONS_DIR")
    if env_dir:
        try:
            return Path(env_dir)
        except Exception:
            return None
    try:
        home = Path.home()
    except Exception:
        return None
    lowered = str(executable_path or "").lower()
    if "insiders" in lowered:
        return home / ".vscode-insiders" / "extensions"
    return home / ".vscode" / "extensions"


def _read_extension_manifest(path: Path) -> Optional[dict]:
    try:
        raw = path.read_text(encoding="utf-8")
    except Exception:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return data


def _get_bridge_install_consent(settings_manager: Any) -> bool:
    stored = load_bridge_extension_consent(
        settings_manager,
        CODEX_VSCODE_NAMESPACE,
        context="CodexVSCode.bridge_consent",
    )
    logger.info("Codex VS Code Bridge consent stored=%s", stored)
    if stored == CONSENT_ACCEPTED:
        return True
    if stored == CONSENT_DECLINED:
        return False
    try:
        from ide_interaction.codex_vscode.codex_extension_dialog import (
            ask_codex_vscode_bridge_consent,
        )
    except Exception:
        logger.warning(
            "The consent dialog is unavailable, installation of Codex VS Code Bridge skipped"
        )
        return False
    choice = ask_codex_vscode_bridge_consent()
    logger.info("Codex VS Code Bridge consent dialog result=%s", choice)
    if choice is None:
        return False
    save_bridge_extension_consent(
        settings_manager,
        CODEX_VSCODE_NAMESPACE,
        bool(choice),
        context="CodexVSCode.bridge_consent",
    )
    return choice


def _ensure_codex_bridge_installed(
    executable_path: Optional[str],
    settings_manager: Any = None,
) -> bool:
    source_dir = _get_codex_bridge_source_dir()
    if source_dir is None:
        logger.warning("Codex VS Code Bridge source dir not found")
        return False
    if not _get_bridge_install_consent(settings_manager):
        logger.info("Codex VS Code Bridge consent declined")
        return False
    manifest = _read_extension_manifest(source_dir / "package.json")
    if not manifest:
        logger.warning("Codex VS Code Bridge package.json missing or invalid")
        return False
    name = str(manifest.get("name") or "").strip()
    publisher = str(manifest.get("publisher") or "").strip()
    version = str(manifest.get("version") or "").strip()
    if not name or not publisher or not version:
        logger.warning("Codex VS Code Bridge manifest missing fields")
        return False
    built_entry = source_dir / "out" / "extension.js"
    if not built_entry.exists():
        logger.warning("Codex VS Code Bridge build missing: %s", built_entry)
        return False
    extensions_dir = _get_vscode_extensions_dir(executable_path)
    if extensions_dir is None:
        logger.warning("VS Code extensions dir not found")
        return False
    target_name = f"{publisher}.{name}-{version}"
    target_dir = extensions_dir / target_name
    try:
        extensions_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.exception("Failed to prepare VS Code extensions dir")
        return False
    stale_prefix = f"{publisher}.{name}-"
    try:
        for candidate in extensions_dir.iterdir():
            if not candidate.is_dir():
                continue
            if candidate.name.startswith(stale_prefix) and candidate != target_dir:
                shutil.rmtree(candidate, ignore_errors=True)
                logger.info("Removed stale Codex VS Code Bridge version: %s", candidate)
    except Exception:
        logger.exception("Failed to cleanup stale Codex VS Code Bridge versions")
    if target_dir.is_dir() and not (target_dir / "out" / "extension.js").exists():
        try:
            shutil.rmtree(target_dir, ignore_errors=True)
        except Exception:
            logger.exception("Failed to remove broken Codex VS Code Bridge install")
            return False
    try:
        shutil.copytree(source_dir, target_dir, dirs_exist_ok=True)
        logger.info("Codex VS Code Bridge synced: %s", target_dir)
        return True
    except Exception:
        logger.exception("Failed to install Codex VS Code Bridge")
        return False


class CodexVSCodeLauncher:
    def __init__(self, config: Optional[CodexVSCodeConfig] = None) -> None:
        self.config = config or CodexVSCodeConfig()

    def launch(
        self,
        workspace: Path,
        extra_args: Optional[Iterable[str]] = None,
    ) -> subprocess.Popen:
        workspace = Path(workspace)
        workspace.mkdir(parents=True, exist_ok=True)
        _ensure_workspace_vscode_settings(workspace)
        executable, source = _resolve_executable_with_source(
            self.config.executable_path
        )
        if not executable:
            logger.warning("VS Code executable not found (source=%s)", source)
            executable = _prompt_user_for_vscode_path()
        if not executable:
            raise FileNotFoundError("VS Code executable not found")
        logger.info("VS Code executable resolved: %s (source=%s)", executable, source)
        args = [
            executable,
            "--new-window",
            str(workspace),
        ]
        if self.config.extra_args:
            args.extend(_sanitize_vscode_extra_args(self.config.extra_args))
        if extra_args:
            args.extend(_sanitize_vscode_extra_args(extra_args))
        logger.info("Launching VS Code: %s", " ".join(args))
        process = subprocess.Popen(args, cwd=str(workspace))
        try:
            if process.poll() is not None:
                logger.error(
                    "VS Code exited immediately (pid=%s, code=%s)",
                    process.pid,
                    process.returncode,
                )
        except Exception:
            logger.exception("Failed to probe VS Code process state")
        return process


class CodexVSCodeInteraction(CodeInteractionBase):
    mode = "codex_vscode"
    display_name = "Codex VS Code"

    def __init__(self, settings_manager: Optional[Any] = None):
        super().__init__(settings_manager=settings_manager)
        self.last_request_error_code = ""
        self.last_request_error_message = ""

    def is_enabled(self) -> bool:
        return True

    def open(self, workspace: Optional[Path] = None) -> bool:
        try:
            launcher_settings = load_codex_vscode_launcher_settings(
                self.settings_manager,
                context="CodexVSCodeInteraction.open",
                raise_on_error=True,
            )
            target_workspace = workspace
            if target_workspace is None:
                target_workspace = launcher_settings.workspace
            target_workspace = Path(target_workspace)
            logger.info("Launching Codex VS Code: workspace=%s", target_workspace)
            if not hasattr(self, "_process"):
                self._process = None
            if not hasattr(self, "_active_workspace"):
                self._active_workspace = None
            if not hasattr(self, "_active_workspace_started_at_monotonic"):
                self._active_workspace_started_at_monotonic = None
            if not hasattr(self, "_active_workspace_started_at_epoch_ms"):
                self._active_workspace_started_at_epoch_ms = None
            if self._process is not None:
                try:
                    if self._process.poll() is None:
                        if self._active_workspace is not None and _same_path(
                            self._active_workspace,
                            target_workspace,
                        ):
                            return True
                        logger.info(
                            "The current Codex VS Code process is open for another "
                            "workspace; a separate window will be created. "
                            "active_workspace=%s target_workspace=%s",
                            self._active_workspace,
                            target_workspace,
                        )
                except Exception:
                    logger.exception("Failed to check the state of the VS Code process")
            if (
                self._active_workspace is not None
                and _same_path(self._active_workspace, target_workspace)
                and self._is_codex_bridge_starting(target_workspace)
            ):
                logger.info(
                    "The Codex VS Code CLI has already launched this workspace; "
                    "startup grace is used regardless of Popen liveness."
                )
                return True
            try:
                self._require_codex_bridge_capability(
                    target_workspace,
                    CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY,
                )
            except (
                CodexBridgeCapabilityError,
                CodexBridgeNotReadyError,
            ):
                pass
            else:
                logger.info(
                    "The live Codex Bridge is reused for workspace=%s "
                    "regardless of the state of the short-lived VS Code CLI.",
                    target_workspace,
                )
                self._process = None
                self._active_workspace = target_workspace
                self._active_workspace_started_at_monotonic = None
                self._active_workspace_started_at_epoch_ms = None
                return True
            bridge_ready = _ensure_codex_bridge_installed(
                launcher_settings.executable_path,
                self.settings_manager,
            )
            logger.info("Codex VS Code Bridge install result=%s", bridge_ready)
            if not bridge_ready:
                logger.error(
                    "Codex VS Code Bridge is not installed; the Codex VS Code launch is cancelled"
                )
                return False
            launcher = CodexVSCodeLauncher(
                CodexVSCodeConfig(
                    executable_path=launcher_settings.executable_path,
                    extra_args=launcher_settings.extra_args,
                )
            )
            self._process = launcher.launch(target_workspace)
            self._active_workspace = target_workspace
            self._active_workspace_started_at_monotonic = time.monotonic()
            self._active_workspace_started_at_epoch_ms = int(time.time() * 1000)
            return True
        except Exception:
            logger.exception("Failed to open Codex VS Code")
            return False

    def _resolve_request_workspace(self, workspace: Optional[Path]) -> Optional[Path]:
        if workspace is not None:
            return Path(workspace)
        configured_workspace = load_launcher_workspace(
            getattr(self, "settings_manager", None),
            CODEX_VSCODE_NAMESPACE,
            context="CodexVSCodeInteraction.request_workspace",
        )
        if configured_workspace is not None:
            return configured_workspace
        active_workspace = getattr(self, "_active_workspace", None)
        if active_workspace is not None:
            logger.warning(
                "The Codex VS Code request uses active_workspace only because "
                "no explicit/configured workspace is set: %s",
                active_workspace,
            )
            return Path(active_workspace)
        return None

    def _ensure_codex_window_for_request(
        self,
        target_workspace: Path,
        *,
        operation: str,
    ) -> bool:
        if self.open(target_workspace):
            return True
        logger.error(
            "Codex VS Code request not written: failed to open a separate "
            "VS Code window for workspace=%s operation=%s",
            target_workspace,
            operation,
        )
        raise CodexBridgeLaunchError(
            translate(
                "CodeIntegrationMessages",
                "{code}: не удалось открыть Codex для workspace {target_workspace} "
                "({operation})",
            ).format(
                code=CodexBridgeLaunchError.code,
                target_workspace=target_workspace,
                operation=operation,
            )
        )

    def _is_existing_workspace_window_active(self, target_workspace: Path) -> bool:
        process = getattr(self, "_process", None)
        active_workspace = getattr(self, "_active_workspace", None)
        if process is None or active_workspace is None:
            return False
        try:
            if process.poll() is not None:
                return False
        except Exception:
            logger.exception("Failed to check the state of the VS Code process")
            return False
        return _same_path(active_workspace, target_workspace)

    def _existing_window_elapsed_since_launch_ms(
        self,
        target_workspace: Path,
    ) -> Optional[int]:
        if not self._is_existing_workspace_window_active(target_workspace):
            return None
        started_at = getattr(self, "_active_workspace_started_at_monotonic", None)
        if started_at is None:
            logger.warning(
                "Codex VS Code window is active, but launch timer is missing; "
                "fixed_delay will not be shortened. workspace=%s",
                target_workspace,
            )
            return None
        elapsed = max(0.0, time.monotonic() - float(started_at))
        return int(elapsed * 1000)

    def _codex_bridge_window_state_path(self, target_workspace: Path) -> Path:
        return Path(target_workspace) / "codex_artifacts" / CODEX_BRIDGE_STATE_FILENAME

    def _codex_bridge_window_elapsed_since_launch_ms(
        self,
        target_workspace: Path,
    ) -> Optional[int]:
        state_path = self._codex_bridge_window_state_path(target_workspace)
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            logger.info(
                "The Codex VS Code bridge window state is not written yet; "
                "fixed_delay will be finalized inside the bridge extension. "
                "workspace=%s state=%s",
                target_workspace,
                state_path,
            )
            return None
        except Exception:
            logger.exception(
                "Failed to read the Codex VS Code bridge window state: %s",
                state_path,
            )
            return None
        if not isinstance(data, dict):
            logger.warning(
                "The Codex VS Code bridge window state has an invalid format: "
                "state=%s payload=%s",
                state_path,
                data,
            )
            return None

        state_workspace = str(data.get("workspace") or "").strip()
        if state_workspace and not _same_path(state_workspace, target_workspace):
            logger.warning(
                "The Codex VS Code bridge window state belongs to another workspace: "
                "state_workspace=%s target_workspace=%s state=%s",
                state_workspace,
                target_workspace,
                state_path,
            )
            return None

        try:
            started_ms = int(data.get("bridge_window_started_at_epoch_ms"))
            heartbeat_ms = int(data.get("last_heartbeat_epoch_ms"))
        except Exception:
            logger.warning(
                "The Codex VS Code bridge window state does not contain a valid timer: "
                "state=%s payload=%s",
                state_path,
                data,
            )
            return None

        local_started_ms = getattr(self, "_active_workspace_started_at_epoch_ms", None)
        if (
            local_started_ms is not None
            and self._is_existing_workspace_window_active(target_workspace)
            and started_ms + 1_000 < int(local_started_ms)
        ):
            logger.warning(
                "The Codex VS Code bridge window state is older than the current window "
                "launched by Screph; the state is ignored. "
                "state_started_ms=%s local_started_ms=%s state=%s",
                started_ms,
                local_started_ms,
                state_path,
            )
            return None

        now_ms = int(time.time() * 1000)
        heartbeat_age_ms = now_ms - heartbeat_ms
        if heartbeat_age_ms < -5_000:
            logger.warning(
                "The Codex VS Code bridge window state has a heartbeat from the future: "
                "age_ms=%s state=%s",
                heartbeat_age_ms,
                state_path,
            )
            return None
        if heartbeat_age_ms > CODEX_BRIDGE_STATE_MAX_HEARTBEAT_AGE_MS:
            logger.warning(
                "The Codex VS Code bridge window state is stale; fixed_delay will be "
                "finalized inside the bridge extension. age_ms=%s max_age_ms=%s "
                "state=%s",
                heartbeat_age_ms,
                CODEX_BRIDGE_STATE_MAX_HEARTBEAT_AGE_MS,
                state_path,
            )
            return None

        elapsed_ms = max(0, now_ms - started_ms)
        logger.info(
            "Codex VS Code bridge window timer: elapsed_ms=%s heartbeat_age_ms=%s "
            "workspace=%s state=%s",
            elapsed_ms,
            heartbeat_age_ms,
            target_workspace,
            state_path,
        )
        return elapsed_ms

    def _require_codex_bridge_capability(
        self,
        target_workspace: Path,
        capability: str,
    ) -> dict[str, Any]:
        """Validate the live bridge handshake before writing a gated request."""

        state_path = self._codex_bridge_window_state_path(target_workspace)
        instruction = (
            translate(
                "CodeIntegrationMessages",
                "Откройте или обновите Screph Codex Bridge и дождитесь, пока расширение "
                "станет готово.",
            )
        )
        bridge_starting = self._is_codex_bridge_starting(target_workspace)
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            if bridge_starting:
                raise CodexBridgeNotReadyError(
                    translate(
                        "CodeIntegrationMessages",
                        "{code}: Codex bridge еще активируется. {instruction}",
                    ).format(code=CodexBridgeNotReadyError.code, instruction=instruction)
                ) from exc
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge state недоступен. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            ) from exc
        except Exception as exc:
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge state недоступен. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            ) from exc
        if not isinstance(data, dict):
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge state имеет неверный формат. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            )
        if data.get("schema") != CODEX_BRIDGE_STATE_SCHEMA:
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge state schema не поддерживается. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            )
        state_workspace = str(data.get("workspace") or "").strip()
        if not state_workspace or not _same_path(
            state_workspace,
            target_workspace,
        ):
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge запущен для другого workspace. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            )
        if str(data.get("protocol") or "").strip() != CODEX_BRIDGE_PROTOCOL:
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge protocol не поддерживается. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            )
        if (
            str(data.get("extension_version") or "").strip()
            != CODEX_BRIDGE_EXTENSION_VERSION
        ):
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge extension version не поддерживается. Требуется "
                    "{codex_bridge_extension_version}. {instruction}",
                ).format(
                    code=CodexBridgeCapabilityError.code,
                    codex_bridge_extension_version=CODEX_BRIDGE_EXTENSION_VERSION,
                    instruction=instruction,
                )
            )
        raw_capabilities = data.get("capabilities")
        if (
            not isinstance(raw_capabilities, list)
            or any(not isinstance(item, str) for item in raw_capabilities)
            or len(raw_capabilities) != len(set(raw_capabilities))
            or capability not in raw_capabilities
        ):
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge не объявляет capability {capability!r}. "
                    "{instruction}",
                ).format(
                    code=CodexBridgeCapabilityError.code,
                    capability=capability,
                    instruction=instruction,
                )
            )
        try:
            heartbeat_ms = int(data["last_heartbeat_epoch_ms"])
            started_ms = int(data["bridge_window_started_at_epoch_ms"])
        except Exception as exc:
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge heartbeat отсутствует. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            ) from exc
        now_ms = int(time.time() * 1000)
        heartbeat_age_ms = now_ms - heartbeat_ms
        if (
            heartbeat_age_ms < -5_000
            or heartbeat_age_ms > CODEX_BRIDGE_STATE_MAX_HEARTBEAT_AGE_MS
        ):
            if bridge_starting:
                raise CodexBridgeNotReadyError(
                    translate(
                        "CodeIntegrationMessages",
                        "{code}: Codex bridge heartbeat еще не стабилизировался. "
                        "{instruction}",
                    ).format(code=CodexBridgeNotReadyError.code, instruction=instruction)
                )
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge heartbeat устарел. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            )
        local_started_ms = getattr(
            self,
            "_active_workspace_started_at_epoch_ms",
            None,
        )
        active_workspace = getattr(self, "_active_workspace", None)
        if (
            local_started_ms is not None
            and active_workspace is not None
            and _same_path(active_workspace, target_workspace)
            and started_ms + 1_000 < int(local_started_ms)
        ):
            raise CodexBridgeCapabilityError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: Codex bridge state относится к старому окну. {instruction}",
                ).format(code=CodexBridgeCapabilityError.code, instruction=instruction)
            )
        return dict(data)

    def _is_codex_bridge_starting(self, target_workspace: Path) -> bool:
        active_workspace = getattr(self, "_active_workspace", None)
        if active_workspace is None or not _same_path(
            active_workspace,
            target_workspace,
        ):
            return False
        started_ms = getattr(self, "_active_workspace_started_at_epoch_ms", None)
        if started_ms is None:
            return False
        elapsed_ms = int(time.time() * 1000) - int(started_ms)
        return 0 <= elapsed_ms <= CODEX_BRIDGE_STARTUP_GRACE_MS

    def _build_request_attachments(
        self,
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
    ) -> list[Path]:
        attachments: list[Path] = []
        for item in (guide_path, project_json_path):
            if item is None:
                continue
            attachments.append(Path(item))
        return attachments

    def _trigger_bridge_request_scan(
        self,
        target_workspace: Path,
        request_path: Path,
    ) -> None:
        logger.info(
            "The Codex VS Code bridge request is waiting to be processed by the extension's "
            "watcher/startup scan. Direct launch of Code.exe --command is disabled because "
            "the VS Code CLI does not support this flag as an extension command. "
            "workspace=%s request=%s",
            target_workspace,
            request_path,
        )

    def _codex_bridge_options_payload(
        self,
        *,
        target_workspace: Optional[Path] = None,
    ) -> dict[str, Any]:
        payload = load_codex_vscode_bridge_options(
            getattr(self, "settings_manager", None),
            context="CodexVSCodeInteraction.bridge_options",
        ).to_payload()
        if payload.get("readiness_strategy") != "fixed_delay":
            return payload

        original_delay_ms = int(payload.get("readiness_fixed_delay_ms") or 0)
        payload["readiness_fixed_delay_original_ms"] = original_delay_ms
        payload["readiness_fixed_delay_timer_source"] = "bridge_extension_runtime"
        if target_workspace is None:
            return payload

        elapsed_ms = self._codex_bridge_window_elapsed_since_launch_ms(target_workspace)
        timer_source = "screph_bridge_state"
        if elapsed_ms is None:
            elapsed_ms = self._existing_window_elapsed_since_launch_ms(target_workspace)
            timer_source = "screph_launcher_window"
            if elapsed_ms is not None:
                logger.warning(
                    "The Codex VS Code bridge timer is unavailable; the local "
                    "Screph timer is used for fixed_delay. workspace=%s elapsed_ms=%s",
                    target_workspace,
                    elapsed_ms,
                )
        if elapsed_ms is None:
            logger.info(
                "Codex VS Code fixed_delay left to be recalculated inside the bridge "
                "extension: workspace=%s delay_ms=%s",
                target_workspace,
                original_delay_ms,
            )
            return payload

        remaining_ms = max(0, original_delay_ms - elapsed_ms)
        payload["readiness_fixed_delay_elapsed_since_window_launch_ms"] = elapsed_ms
        payload["readiness_fixed_delay_started_at_window_launch"] = True
        payload["readiness_fixed_delay_timer_source"] = timer_source
        payload["readiness_fixed_delay_ms"] = remaining_ms
        payload.pop("skip_fixed_delay_for_existing_window", None)
        if remaining_ms <= 0:
            payload["skip_fixed_delay_for_existing_window"] = True
        return payload

    def _start_codex_bridge_monitor(self, request_path: Path) -> None:
        from ide_interaction.codex_vscode.bridge_response_monitor import (
            start_bridge_response_monitor,
        )

        start_bridge_response_monitor(request_path)

    def _send_v2_task_request(
        self,
        *,
        target_workspace: Path,
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        kind: str,
        objective: str,
        task_context: dict[str, Any] | None = None,
        delivery_resources: Iterable[Any] = (),
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        """Build one immutable v2 generation/task/delivery and queue it."""

        from ide_interaction.codex_vscode.codex_protocol import (
            codex_v2_request_id,
            find_committed_codex_v2_request,
            write_codex_chat_request,
        )
        from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
        from ide_interaction.agent_handoff_v2.receipts import (
            export_delivery_receipt,
        )

        if project_json_path is None:
            raise CodexBridgeRequestError(
                f"{CodexBridgeRequestError.code}: canonical project is required"
            )
        preparation = prepare_agent_handoff(
            workspace=Path(target_workspace),
            canonical_project_path=Path(project_json_path),
            guide_paths=(None if guide_path is None else (guide_path,)),
            adapter_profile_id="codex_vscode_manual_bridge",
            objective=objective,
            settings_manager=getattr(self, "settings_manager", None),
            task_context=task_context,
            delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
        )
        store = preparation.control_store
        delivery_id = preparation.intent.delivery.delivery_id
        request_id = codex_v2_request_id(delivery_id)
        metadata = {
            "schema": "screph.agent_handoff.transport.v2",
            "schema_version": "2.0.0",
            "adapter_profile_id": preparation.profile.profile_id,
            "adapter_profile_version": preparation.profile.version,
            "delivery_id": preparation.intent.delivery.delivery_id,
            "task_id": preparation.intent.task.task_id,
            "task_sha256_bytes": str(preparation.bundle.transport["task_sha256_bytes"]),
            "generation_id": preparation.intent.task.generation_id,
            "manifest_sha256_bytes": (preparation.intent.task.manifest_sha256_bytes),
            "workspace": str(Path(target_workspace).resolve()),
            "bundle_path": str(preparation.bundle.transport_path),
            "bundle_sha256_bytes": (preparation.bundle.transport_sha256_bytes),
            "visual_evidence_policy": "inspect_when_needed",
            "maximum_state": "prepared_for_user",
            "projection_strategy_id": (preparation.projection_strategy_id),
            "projection_strategy_version": str(
                preparation.bundle.transport["projection_strategy"]["version"]
            ),
            "request_id": request_id,
        }
        existing_request_path = find_committed_codex_v2_request(
            workspace=Path(target_workspace),
            expected_handoff=metadata,
            expected_kind=kind,
            expected_message=preparation.composer_message,
            expected_attachments=preparation.bundle.attachment_paths,
        )
        if existing_request_path is not None:
            store.reconcile_materialized_transport(
                delivery_id=delivery_id,
                transport_request_id=request_id,
                producer="screph-desktop/codex-vscode-adapter",
                summary={
                    "request_id": request_id,
                    "request_path": str(existing_request_path),
                    "attachment_count": len(preparation.bundle.attachment_paths),
                },
            )
            self._start_codex_bridge_monitor(existing_request_path)
            self._trigger_bridge_request_scan(
                target_workspace,
                existing_request_path,
            )
            return existing_request_path

        delivery_snapshot = store.delivery_snapshot(delivery_id)
        if str(delivery_snapshot["delivery"]["state"]) in {
            "materialized",
            "adapter_accepted",
            "prepared_for_user",
            "submitted",
            "running",
            "terminal",
        }:
            raise CodexBridgeRequestError(
                f"{CodexBridgeRequestError.code}: committed request artifact "
                "is unavailable"
            )
        claimed = store.claim_delivery(
            delivery_id,
            lease_owner=f"codex_vscode:{request_id}",
        )
        try:
            from ide_interaction.codex_vscode.bridge_log_server import start_codex_bridge_log_server

            request_path = write_codex_chat_request(
                workspace=Path(target_workspace),
                message=preparation.composer_message,
                project_json=None,
                guide_path=None,
                kind=kind,
                project_label=_project_label_from_path(project_json_path),
                composer_message=preparation.composer_message,
                attachments=preparation.bundle.attachment_paths,
                screph_log_endpoint=start_codex_bridge_log_server(),
                bridge_options=self._codex_bridge_options_payload(
                    target_workspace=target_workspace
                ),
                agent_handoff_v2=metadata,
                request_id=request_id,
                attach_payload=False,
            )
            if request_path is None:
                raise CodexBridgeRequestError(
                    f"{CodexBridgeRequestError.code}: request was not committed"
                )
            validated_request_path = find_committed_codex_v2_request(
                workspace=Path(target_workspace),
                expected_handoff=metadata,
                expected_kind=kind,
                expected_message=preparation.composer_message,
                expected_attachments=preparation.bundle.attachment_paths,
            )
            if validated_request_path is None:
                raise CodexBridgeRequestError(
                    f"{CodexBridgeRequestError.code}: committed request "
                    "artifact disappeared"
                )
            request_path = validated_request_path
        except Exception as exc:
            store.fail_attempt(
                claimed,
                error_code=str(getattr(exc, "code", "") or "adapter_request_invalid"),
                error_message=str(exc),
                retryable=False,
            )
            raise

        # The request file above is the durable transport commit point.  The
        # deterministic id plus the reconciliation path at the start of this
        # method make the post-commit bookkeeping restart-safe.
        try:
            store.reconcile_materialized_transport(
                delivery_id=delivery_id,
                transport_request_id=request_id,
                producer="screph-desktop/codex-vscode-adapter",
                summary={
                    "request_id": request_id,
                    "request_path": str(request_path),
                    "attachment_count": len(preparation.bundle.attachment_paths),
                },
            )
        except Exception:
            logger.exception(
                "Codex request committed but control-plane bookkeeping failed: %s",
                request_path,
            )
        try:
            export_delivery_receipt(
                store,
                preparation.intent.delivery.delivery_id,
            )
        except Exception:
            logger.exception(
                "Codex request committed but receipt export failed: %s",
                request_path,
            )
        if request_path is not None:
            try:
                self._start_codex_bridge_monitor(request_path)
                self._trigger_bridge_request_scan(target_workspace, request_path)
            except Exception:
                # Request materialization is the idempotent commit point.  A
                # diagnostic monitor/scan failure must not make the caller
                # retry and create a second generate_code artifact.
                logger.exception(
                    "Codex request materialized but bridge monitor/scan setup failed: %s",
                    request_path,
                )
        return request_path

    def send_prompt_message(
        self,
        message: str,
        *,
        workspace: Optional[Path] = None,
        kind: str = "ad_hoc_prompt",
        project_label: Optional[str] = None,
        attachments: Optional[Iterable[Path | str]] = None,
        composer_message: Optional[str] = None,
    ) -> Optional[Path]:
        return self._send_prompt_message(
            message,
            workspace=workspace,
            kind=kind,
            project_label=project_label,
            attachments=attachments,
            composer_message=composer_message,
            ensure_window=True,
        )

    def materialize_prompt_message_after_bridge_start(
        self,
        message: str,
        *,
        workspace: Optional[Path] = None,
        kind: str = "ad_hoc_prompt",
        project_label: Optional[str] = None,
        attachments: Optional[Iterable[Path | str]] = None,
        composer_message: Optional[str] = None,
    ) -> Optional[Path]:
        """Retry only the live handshake/materialization after one launch.

        This entry point deliberately does not invoke ``open()`` again.  It is
        intended for a bounded UI retry after ``adapter_starting`` so a short-
        lived ``code --new-window`` CLI process cannot cause repeated windows.
        """

        return self._send_prompt_message(
            message,
            workspace=workspace,
            kind=kind,
            project_label=project_label,
            attachments=attachments,
            composer_message=composer_message,
            ensure_window=False,
        )

    def _send_prompt_message(
        self,
        message: str,
        *,
        workspace: Optional[Path],
        kind: str,
        project_label: Optional[str],
        attachments: Optional[Iterable[Path | str]],
        composer_message: Optional[str],
        ensure_window: bool,
    ) -> Optional[Path]:
        normalized_message = str(message or "").strip()
        self.last_request_error_code = ""
        self.last_request_error_message = ""
        if not normalized_message:
            logger.error("Empty ad-hoc prompt for Codex VS Code was not sent")
            self.last_request_error_code = "rejected_empty_message"
            self.last_request_error_message = (
                translate(
                    "CodeIntegrationMessages",
                    "Пустой prompt нельзя поставить в очередь Codex.",
                )
            )
            return None
        try:
            target_workspace = self._resolve_request_workspace(workspace)
            if target_workspace is None:
                logger.error(
                    "No workspace found for sending the ad-hoc prompt to Codex VS Code"
                )
                self.last_request_error_code = "adapter_request_invalid"
                self.last_request_error_message = (
                    translate("CodeIntegrationMessages", "Не найден workspace для Codex VS Code.")
                )
                return None
            if ensure_window:
                if not self._ensure_codex_window_for_request(
                    target_workspace,
                    operation="ad_hoc_prompt",
                ):
                    return None
            self._require_codex_bridge_capability(
                target_workspace,
                CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY,
            )
            from ide_interaction.codex_vscode.codex_protocol import (
                write_codex_chat_request,
            )

            from ide_interaction.codex_vscode.bridge_log_server import start_codex_bridge_log_server

            request_path = write_codex_chat_request(
                workspace=target_workspace,
                message=normalized_message,
                project_json=None,
                guide_path=None,
                kind=kind,
                project_label=project_label,
                attachments=attachments,
                composer_message=composer_message,
                screph_log_endpoint=start_codex_bridge_log_server(),
                bridge_options=self._codex_bridge_options_payload(
                    target_workspace=target_workspace
                ),
            )
            if request_path is not None:
                try:
                    self._start_codex_bridge_monitor(request_path)
                    self._trigger_bridge_request_scan(target_workspace, request_path)
                except Exception:
                    # Materialization is the durable commit point for ad-hoc,
                    # selection and tree-module requests as well.  A local
                    # diagnostic failure must not report a false rejection and
                    # invite the caller to create a duplicate request.
                    logger.exception(
                        "Codex ad-hoc request materialized but bridge "
                        "monitor/scan setup failed: %s",
                        request_path,
                    )
            return request_path
        except (
            CodexBridgeCapabilityError,
            CodexBridgeNotReadyError,
            CodexBridgeLaunchError,
            CodexBridgeRequestError,
        ) as exc:
            self.last_request_error_code = str(
                getattr(exc, "code", "") or "adapter_unavailable"
            )
            self.last_request_error_message = str(exc)
            logger.warning(
                "Ad-hoc Codex request not created: code=%s details=%s",
                self.last_request_error_code,
                exc,
            )
            return None
        except Exception as exc:
            self.last_request_error_code = str(
                getattr(exc, "code", "") or "adapter_request_invalid"
            )
            self.last_request_error_message = str(exc)
            logger.exception("Failed to send the ad-hoc prompt to Codex VS Code")
            return None

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *, project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        try:
            target_workspace = self._resolve_request_workspace(workspace)
            if target_workspace is None:
                logger.error(
                    "No workspace found for sending the context to Codex VS Code"
                )
                return None
            if not self._ensure_codex_window_for_request(
                target_workspace,
                operation="project_context",
            ):
                return None
            self._require_codex_bridge_capability(
                target_workspace,
                CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY,
            )
            request_path = self._send_v2_task_request(
                project_file_policy=project_file_policy,
                target_workspace=target_workspace,
                project_json_path=project_json_path,
                guide_path=guide_path,
                kind="project_context",
                objective=(
                    "Изучи контекст проекта и подготовься к следующей задаче. "
                    "Код пока не меняй; изображения открывай только при "
                    "необходимости визуальной проверки."
                ),
            )
            if request_path is None:
                raise CodexBridgeRequestError(
                    translate(
                        "CodeIntegrationMessages",
                        "{code}: bridge request не был записан",
                    ).format(code=CodexBridgeRequestError.code)
                )
            return request_path
        except (
            CodexBridgeCapabilityError,
            CodexBridgeNotReadyError,
            CodexBridgeLaunchError,
            CodexBridgeRequestError,
        ):
            raise
        except Exception:
            logger.exception("Failed to send the context to Codex VS Code")
            return None

    def send_generation_request(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *,
        delivery_resources: Iterable[Any] = (),
        objective: str | None = None,
        auto_generate: bool = True,
        project_file_policy: dict | None = None,
        request_kind: str = "generate_code",
    ) -> Optional[Path]:
        try:
            target_workspace = self._resolve_request_workspace(workspace)
            if target_workspace is None:
                logger.error(
                    "No workspace found for sending generate_code to Codex VS Code"
                )
                return None
            if not self._ensure_codex_window_for_request(
                target_workspace,
                operation=request_kind,
            ):
                return None
            self._require_codex_bridge_capability(
                target_workspace,
                CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY,
            )
            request_path = self._send_v2_task_request(
                target_workspace=target_workspace,
                project_json_path=project_json_path,
                guide_path=guide_path,
                kind=request_kind,
                objective=(str(objective or "").strip() or (
                    "Сгенерируй или обнови рабочий код автоматизации в "
                    "пределах write scope, внеси изменения в проект и "
                    "сообщи об изменённых файлах и проверке. Изображения "
                    "открывай только если задача требует визуального "
                    "доказательства."
                )),
                delivery_resources=tuple(delivery_resources),
                project_file_policy=project_file_policy,
            )
            if request_path is None:
                raise CodexBridgeRequestError(
                    translate(
                        "CodeIntegrationMessages",
                        "{code}: bridge request не был записан",
                    ).format(code=CodexBridgeRequestError.code)
                )
            return request_path
        except (
            CodexBridgeCapabilityError,
            CodexBridgeNotReadyError,
            CodexBridgeLaunchError,
            CodexBridgeRequestError,
        ):
            raise
        except Exception as exc:
            logger.exception("Failed to send the generation request to Codex VS Code")
            error = CodexBridgeRequestError(
                translate(
                    "CodeIntegrationMessages",
                    "{code}: ошибка подготовки v2 task delivery: {exc}",
                ).format(code=CodexBridgeRequestError.code, exc=exc)
            )
            error.code = "adapter_request_invalid"
            raise error from exc

    def send_selection_request_v2(
        self,
        *,
        workspace: Path,
        project_json_path: Path,
        task_context: dict[str, Any],
        delivery_resources: Iterable[Any] = (),
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        """Queue one typed selection task through the common v2 transport."""

        target_workspace = self._resolve_request_workspace(workspace)
        if target_workspace is None:
            raise CodexBridgeRequestError(
                f"{CodexBridgeRequestError.code}: selection workspace missing"
            )
        if not self._ensure_codex_window_for_request(
            target_workspace,
            operation="selection_context",
        ):
            return None
        self._require_codex_bridge_capability(
            target_workspace,
            CODEX_BRIDGE_MANUAL_COMPOSER_CAPABILITY,
        )
        return self._send_v2_task_request(
            target_workspace=target_workspace,
            project_json_path=project_json_path,
            guide_path=None,
            kind="selection_context_v2",
            objective=(
                "Используй typed selection context как дополнительный "
                "staged-контекст новой области. Сверяй его с immutable base "
                "generation; изображение открывай только при необходимости."
            ),
            task_context=task_context,
            delivery_resources=tuple(delivery_resources),
            project_file_policy=project_file_policy,
        )
