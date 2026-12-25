"""Standalone read-only inventory entry point."""

from __future__ import annotations

import argparse
import json

from .composition import build_default_data_privacy_service


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect Screph-managed local data without changing it."
    )
    parser.add_argument(
        "--max-entries",
        type=int,
        default=100_000,
        help="Maximum filesystem entries scanned per provider.",
    )
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=5.0,
        help="Maximum scan duration per provider.",
    )
    parser.add_argument(
        "--project",
        action="append",
        default=[],
        help="Canonical project or result descriptor to inventory (repeatable).",
    )
    args = parser.parse_args()
    service = build_default_data_privacy_service(project_entries=args.project)
    summary = service.inventory(
        max_entries_per_provider=args.max_entries,
        max_seconds_per_provider=args.max_seconds,
    )
    payload = {
        "descriptors": [item.to_dict() for item in service.registry.descriptors()],
        "inventory": summary.to_dict(),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
