"""Read-only, bounded discovery of native Codex installations for the sign-in UI."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from screph_process import platform_support
from . import codex


@dataclass(frozen=True)
class CodexInstallation:
    executable: str
    version: str
    source: str


@dataclass(frozen=True)
class CodexDiscovery:
    installation: CodexInstallation | None = None
    error_code: str = ""


def _candidates(settings):
    host = platform_support.current_platform()
    if host not in {"windows", "linux"}:
        return
    try:
        selected = codex.selected_executable(settings)
    except codex.CodexRuntimeError:
        pass
    else:
        from .service import RuntimeDependencyService
        source = RuntimeDependencyService(settings_manager=settings).load_policy()[codex.COMPONENT_ID]["selected_source"]
        yield selected, source

    native = shutil.which(codex.native_executable_name())
    if native:
        yield Path(native), "global"
    home = Path.home()
    if host == "linux":
        for path in (home / ".codex/packages/standalone/current/bin/codex",
                     home / ".local/bin/codex", home / ".cargo/bin/codex"):
            yield path, "custom"
        return
    try:
        yield codex.managed_executable(), "local"
    except codex.CodexRuntimeError:
        pass

    for path in (home / ".codex/packages/standalone/current/bin/codex.exe",
                 home / ".local/bin/codex.exe", home / ".cargo/bin/codex.exe",
                 home / "scoop/apps/codex/current/codex.exe"):
        yield path, "custom"
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        yield Path(local_appdata) / "Programs/OpenAI/Codex/bin/codex.exe", "custom"
        yield Path(local_appdata) / "Microsoft/WinGet/Links/codex.exe", "custom"

    npm_roots = []
    shim = shutil.which("codex.cmd")
    if shim:
        npm_roots.append(Path(shim).parent / "node_modules/@openai")
    appdata = os.environ.get("APPDATA")
    if appdata:
        npm_roots.append(Path(appdata) / "npm/node_modules/@openai")
    for root in npm_roots:
        for package in (root / "codex", root / "codex-win32-x64"):
            # Search only the official npm package, never the user's whole disk.
            for pattern in ("vendor/*/codex/codex.exe", "bin/codex.exe",
                            "node_modules/@openai/codex-win32-x64/vendor/*/codex/codex.exe"):
                for path in sorted(package.glob(pattern), reverse=True):
                    yield path, "custom"

    for editor in (".vscode", ".vscode-insiders", ".cursor"):
        extensions = home / editor / "extensions"
        for path in sorted(extensions.glob("openai.chatgpt-*/bin/windows-x86_64/codex.exe"), reverse=True):
            yield path, "custom"


def discover_installation(settings, *, checkpoint=lambda: None) -> CodexDiscovery:
    """Return the first runnable Codex candidate, including non-recommended versions.

    Discovery does not persist a selection or start an account.
    """
    seen = set()
    error = "runtime_unavailable"
    for index, (candidate, source) in enumerate(_candidates(settings)):
        checkpoint()
        if index >= 64:
            break
        try:
            path = candidate.resolve()
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            version = codex.probe(path)
        except codex.CodexRuntimeError as exc:
            if exc.code == "runtime_incompatible":
                error = exc.code
            continue
        except OSError:
            continue
        return CodexDiscovery(CodexInstallation(str(path), version, source))
    return CodexDiscovery(error_code=error)


def activate_installation(settings, installation: CodexInstallation, *, checkpoint=lambda: None) -> None:
    """Revalidate the displayed executable and persist it on explicit sign-in."""
    checkpoint()
    path = Path(installation.executable)
    codex.probe(path)
    if installation.source == "global":
        current = shutil.which(codex.native_executable_name())
        if not current or Path(current).resolve() != path:
            raise codex.CodexRuntimeError("Codex in PATH changed. Search again.")
    elif installation.source == "local" and codex.managed_executable().resolve() != path:
        raise codex.CodexRuntimeError("The managed Codex installation changed. Search again.")
    try:
        selected = codex.selected_executable(settings)
    except codex.CodexRuntimeError:
        selected = None
    if selected == path:
        return
    from llm.core.chatgpt import release_idle_chatgpt_runtimes
    release_idle_chatgpt_runtimes()
    checkpoint()
    codex.choose_source(settings, source=installation.source,
                        custom_path=str(path) if installation.source == "custom" else "")
