from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional

from settings_modules.settings_manager import SettingsManager
from utils.app_paths import get_runtime_file

from .guide_config import get_selected_guide_ids, iter_guide_specs
from .history import load_recent_clickermann_history
from .session import resolve_clickermann_executable


DIAGNOSTICS_POLICY_DISABLED = "disabled"
DIAGNOSTICS_POLICY_ERROR_ONLY = "error_only"
DIAGNOSTICS_POLICY_ALWAYS = "always"
RUNTIME_FIX_POLICY_DISABLED = "disabled"
RUNTIME_FIX_POLICY_SUMMARY_ONLY = "summary_only"
RUNTIME_FIX_POLICY_SUMMARY_AND_FILES = "summary_and_files"


def iter_clickermann_diagnostics_policies() -> tuple[tuple[str, str], ...]:
    return (
        (DIAGNOSTICS_POLICY_ERROR_ONLY, "Только при ошибке"),
        (DIAGNOSTICS_POLICY_ALWAYS, "При любом завершении"),
        (DIAGNOSTICS_POLICY_DISABLED, "Выключено"),
    )


def get_clickermann_diagnostics_policy(
    settings_manager: Optional[SettingsManager] = None,
) -> str:
    sm = settings_manager or SettingsManager.instance()
    raw = sm.get_setting(
        "clickermann.diagnostics_policy",
        DIAGNOSTICS_POLICY_ERROR_ONLY,
        expected_type=str,
    )
    value = str(raw or "").strip().lower()
    allowed = {key for key, _label in iter_clickermann_diagnostics_policies()}
    if value not in allowed:
        return DIAGNOSTICS_POLICY_ERROR_ONLY
    return value


def iter_clickermann_runtime_fix_policies() -> tuple[tuple[str, str], ...]:
    return (
        (RUNTIME_FIX_POLICY_SUMMARY_AND_FILES, "Summary + bundle files"),
        (RUNTIME_FIX_POLICY_SUMMARY_ONLY, "Только text summary"),
        (RUNTIME_FIX_POLICY_DISABLED, "Выключено"),
    )


def get_clickermann_runtime_fix_policy(
    settings_manager: Optional[SettingsManager] = None,
) -> str:
    sm = settings_manager or SettingsManager.instance()
    raw = sm.get_setting(
        "clickermann.runtime_fix_policy",
        RUNTIME_FIX_POLICY_SUMMARY_AND_FILES,
        expected_type=str,
    )
    value = str(raw or "").strip().lower()
    allowed = {key for key, _label in iter_clickermann_runtime_fix_policies()}
    if value not in allowed:
        return RUNTIME_FIX_POLICY_SUMMARY_AND_FILES
    return value


def should_use_clickermann_runtime_fix_context(
    settings_manager: Optional[SettingsManager] = None,
) -> bool:
    return get_clickermann_runtime_fix_policy(settings_manager) != RUNTIME_FIX_POLICY_DISABLED


def should_attach_clickermann_runtime_fix_files(
    settings_manager: Optional[SettingsManager] = None,
) -> bool:
    return (
        get_clickermann_runtime_fix_policy(settings_manager)
        == RUNTIME_FIX_POLICY_SUMMARY_AND_FILES
    )


def should_auto_export_clickermann_diagnostics(
    summary: Optional[dict[str, object]] = None,
    *,
    settings_manager: Optional[SettingsManager] = None,
) -> bool:
    policy = get_clickermann_diagnostics_policy(settings_manager=settings_manager)
    if policy == DIAGNOSTICS_POLICY_DISABLED:
        return False
    state = str((summary or {}).get("state") or "").strip().lower()
    if policy == DIAGNOSTICS_POLICY_ALWAYS:
        return state in {"error", "finished", "stopped"}
    return state == "error"


def get_clickermann_health(
    settings_manager: Optional[SettingsManager] = None,
) -> dict[str, object]:
    sm = settings_manager or SettingsManager.instance()
    executable = resolve_clickermann_executable(settings_manager=sm)
    selected_ids = set(get_selected_guide_ids(sm))
    selected_guides: list[str] = []
    missing_guides: list[str] = []
    for spec in iter_guide_specs():
        if spec.guide_id not in selected_ids:
            continue
        target = Path(spec.path)
        if target.exists():
            selected_guides.append(spec.label)
        else:
            missing_guides.append(spec.label)
    ok = executable is not None and not missing_guides
    return {
        "ok": ok,
        "executable_path": executable,
        "selected_guides": selected_guides,
        "missing_guides": missing_guides,
        "diagnostics_policy": get_clickermann_diagnostics_policy(sm),
        "runtime_fix_policy": get_clickermann_runtime_fix_policy(sm),
    }


def _diagnostics_root() -> Path:
    return get_runtime_file(
        "ide_interaction",
        "clickermann_integration",
        "diagnostics",
    )


def export_clickermann_diagnostics_bundle(
    *,
    script_path: Optional[Path] = None,
    log_path: Optional[Path] = None,
    summary: Optional[dict[str, object]] = None,
    log_tail: str = "",
    settings_manager: Optional[SettingsManager] = None,
    history_limit: int = 30,
) -> Path:
    root = _diagnostics_root()
    root.mkdir(parents=True, exist_ok=True)
    bundle_dir = root / datetime.now().strftime("%Y%m%d_%H%M%S")
    bundle_dir.mkdir(parents=True, exist_ok=True)

    health = get_clickermann_health(settings_manager=settings_manager)
    history = load_recent_clickermann_history(limit=history_limit)
    payload = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "script_path": str(script_path) if script_path else "",
        "log_path": str(log_path) if log_path else "",
        "summary": dict(summary or {}),
        "log_tail": str(log_tail or ""),
        "health": {
            "ok": bool(health.get("ok")),
            "executable_path": str(health.get("executable_path") or ""),
            "selected_guides": list(health.get("selected_guides") or []),
            "missing_guides": list(health.get("missing_guides") or []),
        },
        "recent_history": history,
    }

    report_json = bundle_dir / "report.json"
    report_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    summary_lines = [
        f"created_at={payload['created_at']}",
        f"script_path={payload['script_path']}",
        f"log_path={payload['log_path']}",
        f"health_ok={payload['health']['ok']}",
        f"executable_path={payload['health']['executable_path']}",
        f"selected_guides={', '.join(payload['health']['selected_guides'])}",
        f"missing_guides={', '.join(payload['health']['missing_guides'])}",
        "",
        "summary:",
        json.dumps(payload["summary"], ensure_ascii=False, indent=2),
    ]
    if log_tail:
        summary_lines.extend(["", "log_tail:", str(log_tail)])
    (bundle_dir / "summary.txt").write_text(
        "\n".join(summary_lines).strip() + "\n",
        encoding="utf-8",
    )

    if history:
        (bundle_dir / "history.json").write_text(
            json.dumps(history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    if log_tail:
        (bundle_dir / "log_tail.txt").write_text(str(log_tail), encoding="utf-8")

    if script_path is not None and Path(script_path).exists():
        src = Path(script_path)
        shutil.copy2(src, bundle_dir / src.name)

    if log_path is not None and Path(log_path).exists():
        src = Path(log_path)
        try:
            if src.stat().st_size <= 2_000_000:
                shutil.copy2(src, bundle_dir / src.name)
        except Exception:
            pass

    return bundle_dir


def list_recent_clickermann_diagnostics(limit: int = 30) -> list[dict[str, object]]:
    root = _diagnostics_root()
    if not root.exists():
        return []
    items: list[dict[str, object]] = []
    try:
        bundle_dirs = sorted(
            [p for p in root.iterdir() if p.is_dir()],
            key=lambda p: p.name,
            reverse=True,
        )
    except Exception:
        bundle_dirs = []
    for bundle_dir in bundle_dirs[: max(1, int(limit))]:
        report_path = bundle_dir / "report.json"
        payload: dict[str, object] = {}
        if report_path.exists():
            try:
                payload = json.loads(report_path.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
        items.append(
            {
                "bundle_dir": str(bundle_dir),
                "bundle_name": bundle_dir.name,
                "created_at": str(payload.get("created_at") or bundle_dir.name),
                "script_path": str(payload.get("script_path") or ""),
                "state": str((payload.get("summary") or {}).get("state") or ""),
                "last_error": str((payload.get("summary") or {}).get("last_error") or ""),
            }
        )
    return items


def load_clickermann_diagnostics_bundle(bundle_dir: Path) -> dict[str, object]:
    target = Path(bundle_dir)
    report_path = target / "report.json"
    summary_path = target / "summary.txt"
    payload: dict[str, object] = {
        "bundle_dir": str(target),
        "bundle_name": target.name,
        "report": {},
        "summary_text": "",
        "files": [],
        "file_paths": [],
    }
    if report_path.exists():
        try:
            payload["report"] = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            payload["report"] = {}
    if summary_path.exists():
        try:
            payload["summary_text"] = summary_path.read_text(
                encoding="utf-8",
                errors="replace",
            )
        except Exception:
            payload["summary_text"] = ""
    try:
        file_items = [p for p in sorted(target.iterdir(), key=lambda p: p.name.lower())]
        payload["files"] = [p.name for p in file_items]
        payload["file_paths"] = [str(p) for p in file_items]
    except Exception:
        payload["files"] = []
        payload["file_paths"] = []
    return payload
