"""Passive import/resource qualification for packaged GUI input backends."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .paths import resource_file

from .backend_profiles import (
    GUI_INPUT_BACKEND_PROFILES,
    GuiInputBackendProfile,
    get_gui_input_backend_profile,
    gui_input_backend_supported,
)

GUI_BACKEND_QUALIFICATION_SCHEMA = "gui.automation.backend_qualification/0.1"
_DETAIL_LIMIT = 800


@dataclass(frozen=True, slots=True)
class GuiBackendQualificationIssue:
    code: str
    component: str
    detail: str
    repair_hint: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "detail", str(self.detail)[:_DETAIL_LIMIT])
        object.__setattr__(self, "repair_hint", str(self.repair_hint)[:_DETAIL_LIMIT])


@dataclass(frozen=True, slots=True)
class GuiBackendQualificationReport:
    backend: str
    title: str
    ready: bool
    include_setup_assets: bool
    checked_imports: tuple[str, ...]
    checked_resources: tuple[str, ...]
    issues: tuple[GuiBackendQualificationIssue, ...]
    schema: str = GUI_BACKEND_QUALIFICATION_SCHEMA

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def qualify_gui_input_backend(
    backend: str | GuiInputBackendProfile,
    *,
    include_setup_assets: bool = False,
    import_module: Callable[[str], Any] = importlib.import_module,
    resource_resolver: Optional[Callable[..., Path]] = None,
    platform_name: str | None = None,
) -> GuiBackendQualificationReport:
    """Check one profile without probing devices, installing, or emitting input."""

    profile = (
        get_gui_input_backend_profile(backend.backend_id, platform_name=platform_name)
        if isinstance(backend, GuiInputBackendProfile)
        else get_gui_input_backend_profile(backend, platform_name=platform_name)
    )
    resolve_resource = resource_resolver or resource_file
    issues: list[GuiBackendQualificationIssue] = []
    target = platform_name or sys.platform
    current = "linux" if target.startswith("linux") else target
    if current not in profile.platforms:
        issues.append(GuiBackendQualificationIssue(
            code="platform_unsupported", component=current,
            detail=f"input backend {profile.backend_id!r} requires {', '.join(profile.platforms)}; current platform is {current}",
            repair_hint="Select an input backend supported by the execution platform explicitly."))
        return GuiBackendQualificationReport(
            backend=profile.backend_id, title=profile.title, ready=False,
            include_setup_assets=bool(include_setup_assets), checked_imports=(),
            checked_resources=(), issues=tuple(issues),
        )

    for module_name in profile.python_imports:
        try:
            import_module(module_name)
        except Exception as exc:
            issues.append(
                GuiBackendQualificationIssue(
                    code="python_import_unavailable",
                    component=module_name,
                    detail=f"cannot import {module_name!r}: {exc}",
                    repair_hint=profile.dependency_repair_hint,
                )
            )

    resources = profile.runtime_resources + (
        profile.setup_resources if include_setup_assets else ()
    )
    for relative_path in resources:
        path = Path(resolve_resource(*profile.resource_root, *relative_path.split("/")))
        if not path.is_file():
            scope = "setup" if relative_path in profile.setup_resources else "runtime"
            issues.append(
                GuiBackendQualificationIssue(
                    code=f"{scope}_resource_missing",
                    component=relative_path,
                    detail=f"required {scope} resource is missing: {path}",
                    repair_hint=(
                        "Repair or reinstall the Screph application payload; "
                        "do not substitute an unverified backend resource."
                    ),
                )
            )

    return GuiBackendQualificationReport(
        backend=profile.backend_id,
        title=profile.title,
        ready=not issues,
        include_setup_assets=bool(include_setup_assets),
        checked_imports=profile.python_imports,
        checked_resources=resources,
        issues=tuple(issues),
    )


def qualify_gui_input_backends(
    backends: Iterable[str] = (),
    *,
    include_setup_assets: bool = False,
) -> tuple[GuiBackendQualificationReport, ...]:
    """Qualify selected profiles, or all host-applicable profiles when omitted."""

    selected = tuple(backends)
    profiles = (
        tuple(get_gui_input_backend_profile(item) for item in selected)
        if selected
        else tuple(get_gui_input_backend_profile(item.backend_id) for item in GUI_INPUT_BACKEND_PROFILES
                   if gui_input_backend_supported(item.backend_id))
    )
    return tuple(
        qualify_gui_input_backend(
            profile,
            include_setup_assets=include_setup_assets,
        )
        for profile in profiles
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Passively qualify Screph GUI input backend imports and packaged assets"
        )
    )
    parser.add_argument(
        "--backend",
        action="append",
        default=[],
        help="Exact backend id; repeat to select several. Omit to check all applicable to this host.",
    )
    parser.add_argument(
        "--include-setup-assets",
        action="store_true",
        help="Also require firmware/flasher or signed driver setup payloads.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        reports = qualify_gui_input_backends(
            args.backend,
            include_setup_assets=args.include_setup_assets,
        )
        payload: dict[str, Any] = {
            "schema": GUI_BACKEND_QUALIFICATION_SCHEMA,
            "ready": all(report.ready for report in reports),
            "profiles": [report.as_dict() for report in reports],
        }
        exit_code = 0 if payload["ready"] else 2
    except Exception as exc:
        payload = {
            "schema": GUI_BACKEND_QUALIFICATION_SCHEMA,
            "ready": False,
            "profiles": [],
            "error": str(exc)[:_DETAIL_LIMIT],
        }
        exit_code = 2
    print(json.dumps(payload, ensure_ascii=False), flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "GUI_BACKEND_QUALIFICATION_SCHEMA",
    "GuiBackendQualificationIssue",
    "GuiBackendQualificationReport",
    "qualify_gui_input_backend",
    "qualify_gui_input_backends",
]
