import json
import os
import subprocess
import sys
from pathlib import Path

from tests.built_editor import needs_built_editor


@needs_built_editor
def test_monaco_editor_startup_smoke_uses_monaco_runtime():
    project_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "windows" if sys.platform == "win32" else "offscreen"
    completed = subprocess.run(
        [sys.executable, str(project_root / "scripts" / "run_codegen_monaco_startup_smoke.py")],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        encoding="utf-8",
        errors="replace",
    )

    assert completed.returncode == 0, completed.stderr or completed.stdout
    payload = _parse_last_json_line(completed.stdout)
    assert payload.get("requested") is True
    assert payload.get("editor_type") == "MonacoEditorWidget"
    assert payload.get("has_dispatch_command") is True


def _parse_last_json_line(stdout: str) -> dict[str, object]:
    for line in reversed([item.strip() for item in str(stdout or "").splitlines()]):
        if not line:
            continue
        try:
            payload = json.loads(line)
        except Exception:
            continue
        if isinstance(payload, dict):
            return payload
    return {}
