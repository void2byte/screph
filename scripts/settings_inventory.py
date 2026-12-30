#!/usr/bin/env python
"""Inventory Screph settings keys used from Python call sites."""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


ROOTS = (
    "settings_modules",
    "gui",
    "screen_selector",
    "utils",
    "voice_control",
    "ide_interaction",
    "automation_runtime",
    "vision",
    "llm",
    "auth",
    "optional_features",
    "ai_agent",
    "main.py",
    "runtime/startup",
    "logging_config.py",
    "i18n/translation_manager.py",
)

EXCLUDED_PARTS = {
    "__pycache__",
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    "public_commit_candidate",
    "tests",
}


def iter_python_files(repo_root: Path) -> list[Path]:
    files: list[Path] = []
    for root in ROOTS:
        path = repo_root / root
        if path.is_file() and path.suffix == ".py":
            files.append(path)
            continue
        if not path.is_dir():
            continue
        for candidate in path.rglob("*.py"):
            if any(part in EXCLUDED_PARTS for part in candidate.parts):
                continue
            files.append(candidate)
    return sorted(set(files))


def collect_setting_calls(
    files: list[Path],
) -> tuple[list[dict[str, Any]], int]:
    calls: list[dict[str, Any]] = []
    dynamic_calls = 0
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(text, filename=str(path))
        except Exception:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = ""
            if isinstance(node.func, ast.Attribute):
                name = node.func.attr
            elif isinstance(node.func, ast.Name):
                name = node.func.id
            if name not in {"get_setting", "set_setting"}:
                continue
            if not node.args:
                dynamic_calls += 1
                continue
            first_arg = node.args[0]
            if (
                isinstance(first_arg, ast.Constant)
                and isinstance(first_arg.value, str)
            ):
                calls.append(
                    {
                        "file": str(path),
                        "line": int(getattr(node, "lineno", 0) or 0),
                        "function": name,
                        "key": first_arg.value,
                    }
                )
            else:
                dynamic_calls += 1
    return calls, dynamic_calls


def has_dotted_path(data: dict[str, Any], dotted_key: str) -> bool:
    current: Any = data
    for part in dotted_key.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True


def load_known_schema_keys(repo_root: Path) -> set[str]:
    repo_root_text = str(repo_root)
    if repo_root_text not in sys.path:
        sys.path.insert(0, repo_root_text)

    from settings_modules.settings_manager import DEFAULT_SETTINGS
    from settings_modules.settings_registry import build_settings_registry

    known_keys = flatten_default_keys(DEFAULT_SETTINGS)
    known_keys.update(spec.key for spec in build_settings_registry().specs())
    return known_keys


def flatten_default_keys(data: dict[str, Any], prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        keys.add(dotted)
        if isinstance(value, dict):
            keys.update(flatten_default_keys(value, dotted))
    return keys


def build_inventory(repo_root: Path) -> dict[str, Any]:
    files = iter_python_files(repo_root)
    calls, dynamic_calls = collect_setting_calls(files)
    known_schema_keys = load_known_schema_keys(repo_root)
    unique_keys = sorted({item["key"] for item in calls})
    missing_keys = [
        key for key in unique_keys if key not in known_schema_keys
    ]
    namespaces = Counter(key.split(".", 1)[0] for key in unique_keys)
    return {
        "python_files_scanned": len(files),
        "literal_call_count": len(calls),
        "dynamic_call_count": dynamic_calls,
        "unique_literal_key_count": len(unique_keys),
        "missing_from_schema_count": len(missing_keys),
        "missing_from_schema": missing_keys,
        "namespaces": dict(namespaces.most_common()),
        "calls": calls,
    }


def print_text_report(inventory: dict[str, Any], *, limit: int) -> None:
    print("Screph settings inventory")
    print(f"Python files scanned: {inventory['python_files_scanned']}")
    print(f"Literal get/set calls: {inventory['literal_call_count']}")
    print(f"Dynamic get/set calls: {inventory['dynamic_call_count']}")
    print(f"Unique literal keys: {inventory['unique_literal_key_count']}")
    print(
        "Missing from DEFAULT_SETTINGS/providers: "
        f"{inventory['missing_from_schema_count']}"
    )
    print()
    print("Top namespaces:")
    for namespace, count in list(inventory["namespaces"].items())[:limit]:
        print(f"  {namespace}: {count}")
    print()
    print("Missing keys:")
    for key in inventory["missing_from_schema"][:limit]:
        print(f"  {key}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inventory Screph SettingsManager literal keys.",
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root. Defaults to current directory.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print JSON output.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=80,
        help="Limit text report sections.",
    )
    parser.add_argument(
        "--fail-on-missing",
        action="store_true",
        help="Exit with code 2 when keys are missing from known schema.",
    )
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    inventory = build_inventory(repo_root)
    if args.json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print_text_report(inventory, limit=max(1, int(args.limit)))
    if (
        args.fail_on_missing
        and inventory["missing_from_schema_count"]
    ):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
