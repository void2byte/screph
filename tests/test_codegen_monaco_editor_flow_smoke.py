import json
import os
import subprocess
import sys
from pathlib import Path


def test_monaco_editor_flow_smoke_reports_monaco_flow():
    project_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    completed = subprocess.run(
        [sys.executable, str(project_root / "scripts" / "run_codegen_monaco_editor_flow_smoke.py")],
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
    assert payload.get("host_type") == "MonacoEditorHost"
    assert payload.get("selected_text") == "print"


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
