"""Verify the effective coding sandbox before sending any model input."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import tempfile
import time
import uuid

from llm.core.errors import LLMCancelledError, LLMError


def _command(workspace: Path, probe: Path, token: str, expected: str) -> list[str]:
    if os.name == "nt":
        def literal(value):
            return "'" + str(value).replace("'", "''") + "'"

        script = (
            "$ErrorActionPreference='Stop'; "
            f"if ((Get-Location).Path.TrimEnd('\\') -ne {literal(workspace)}.TrimEnd('\\')) {{ throw 'cwd' }}; "
            f"if ([IO.File]::ReadAllText({literal(probe)}) -ne {literal(token)}) {{ throw 'read' }}; "
            f"[IO.File]::WriteAllText({literal(probe)}, {literal(expected)}); "
            f"[Console]::Write({literal(expected)})"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    return ["/bin/sh", "-c",
            '[ "$(pwd -P)" = "$1" ] && [ "$(cat "$2")" = "$3" ] '
            '&& printf %s "$4" > "$2" && printf %s "$4"',
            "screph-workspace-check", str(workspace), str(probe), token, expected]


def verify_coding_workspace(client, workspace: Path, sandbox: dict, *, checkpoint) -> dict:
    """Run only our nonce round trip; never run project code or request escalation."""
    workspace = Path(workspace).resolve(strict=True)
    token = uuid.uuid4().hex
    expected = "SCREPH_CODING_READY:" + token
    started = time.monotonic()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=workspace,
                                     prefix=".screph-codex-probe-", suffix=".tmp", delete=False) as stream:
        probe = Path(stream.name)
        stream.write(token)
    try:
        checkpoint()
        result = client.request("command/exec", {
            "command": _command(workspace, probe, token, expected),
            "cwd": str(workspace), "sandboxPolicy": sandbox, "timeoutMs": 15000,
        }, timeout=30, cancelled=checkpoint)
        checkpoint()
        if (result.get("exitCode") != 0 or str(result.get("stdout", "")).strip() != expected
                or probe.is_symlink() or probe.stat().st_size != len(expected)
                or probe.read_text(encoding="utf-8") != expected):
            raise ValueError("Workspace nonce round trip failed")
        return {"passed": True, "duration_seconds": round(time.monotonic() - started, 3)}
    except LLMCancelledError:
        raise
    except Exception as exc:
        raise LLMError(
            "Codex cannot read and write in the project sandbox. Check the selected Codex runtime "
            "and Windows sandbox setup. No coding task was sent to the model.",
            code="coding_workspace_unavailable",
        ) from exc
    finally:
        probe.unlink(missing_ok=True)
