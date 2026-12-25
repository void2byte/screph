"""One-time migration of a Screph project to pixel image identities (ADR-050).

Rewrites only the stored PNG identities of the canonical project JSON, in the
same JSON formatting, then reopens the project through the owner loader.
Run it on a copy first; a project read by bots or the recognition server is
migrated only when they are stopped or warned.

    .\\.venv\\Scripts\\python.exe scripts\\dev\\migrate_project_image_identity.py <project.json> --dry-run
    .\\.venv\\Scripts\\python.exe scripts\\dev\\migrate_project_image_identity.py <project.json> --backup <file>

Open the migrated project in Screph and save it once: Save regenerates derived
outputs (main.py, cv_delivery.json, PROJECT.md) and validates the artifacts.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_FORMATS = {
    "compact": {"ensure_ascii": False, "allow_nan": False, "separators": (",", ":")},
    "indent2": {"ensure_ascii": False, "allow_nan": False, "indent": 2},
}


def _detect_format(raw: bytes, payload: dict) -> str:
    for name, options in _FORMATS.items():
        for tail in ("", "\n"):
            if (json.dumps(payload, **options) + tail).encode("utf-8") == raw:
                return name + ("+newline" if tail else "")
    raise SystemExit("The JSON formatting cannot be reproduced exactly; nothing was written.")


def _dump(payload: dict, layout: str) -> bytes:
    name, _, tail = layout.partition("+")
    return (json.dumps(payload, **_FORMATS[name]) + ("\n" if tail else "")).encode("utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project", type=Path, help="canonical project JSON")
    parser.add_argument("--dry-run", action="store_true", help="report without writing")
    parser.add_argument("--backup", type=Path, help="copy the original JSON here before writing")
    args = parser.parse_args(argv)

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])
    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state
    from screen_selector.selector.persistence.image_identity_migration import (
        migrate_project_image_identities, needs_image_identity_migration,
    )

    path = args.project.resolve(strict=True)
    raw = path.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    if payload.get("json_role") != "canonical_project":
        raise SystemExit("Not a canonical Screph project JSON.")
    if not needs_image_identity_migration(payload):
        print(json.dumps({"status": "already_migrated", "project": str(path)}, ensure_ascii=False))
        return 0
    layout = _detect_format(raw, payload)
    report = migrate_project_image_identities(
        payload, project_dir=path.parent, timeline_state=read_project_timeline_state(path),
    )
    summary = {"status": "dry_run" if args.dry_run else "migrated", "project": str(path),
               "json_layout": layout, **report.to_dict()}
    if args.dry_run:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    if args.backup is not None:
        args.backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, args.backup)
        summary["backup"] = str(args.backup)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("xb") as stream:
        stream.write(_dump(payload, layout))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)

    from screen_selector.selector.persistence.project_load_preparation import prepare_project_load

    prepared = prepare_project_load(str(path), attempt_id="image-identity-migration")
    load = prepared.report
    summary["reopened"] = {"status": load.get("status"), "errors": len(load.get("errors", [])),
                           "warnings": len(load.get("warnings", [])),
                           "elements": len(prepared.domain.graph_manager.elements),
                           "features": len(prepared.domain.features)}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    del app
    return 0 if not load.get("errors") else 1


if __name__ == "__main__":
    raise SystemExit(main())
