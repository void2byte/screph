"""Opt-in installed Codex -> real Screph MCP/Selector owner qualification.

This exercises the external client with a synthetic owner fixture. It is not
a Desktop UI or packaged-application qualification, and never runs by default.
"""

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import time
import tomllib

import pytest

from ai_agent.external.session import ExternalAgentSession
from tests.test_agent_external_session import isolated_external_environment, drain
from tests.test_ai_agent_element_commands import commands


pytestmark = pytest.mark.skipif(
    os.environ.get("SCREPH_RUN_CODEX_EXTERNAL_LIVE") != "1",
    reason="Requires explicit opt-in to one real installed Codex model turn",
)


def audit_model_events(events, *, expected_color, expected_circles):
    """Verify actual returned content, not merely intended calls or model claims."""
    assert not any(event.get("type") in {"error", "turn.failed"} for event in events)
    items = [event["item"] for event in events if event.get("type") == "item.completed"]
    assert all(item["type"] in {"agent_message", "mcp_tool_call", "error"} for item in items)
    warnings = [item["message"] for item in items if item["type"] == "error"]
    # This CLI reports ignored pre-existing config keys as error items even
    # when the turn succeeds. Preserve them; reject actual execution errors.
    assert all(message.startswith("Codex is ignoring ")
               and "unrecognized configuration setting" in message for message in warnings)
    calls = [item for item in items if item["type"] == "mcp_tool_call"]
    assert [item["tool"] for item in calls] == [
        "screph_context", "screph_catalog", "screph_call", "screph_finish"]
    assert all(item["server"] == "screph" and item["status"] == "completed"
               and item.get("error") is None for item in calls)
    def result(item):
        return json.loads(next(block["text"] for block in item["result"]["content"]
                               if block["type"] == "text"))
    assert sum(block["type"] == "image" for block in calls[0]["result"]["content"]) == 1
    catalog = result(calls[1])
    assert "canvas.query_elements" in {tool["name"] for tool in catalog["tools"]}
    assert calls[2]["arguments"] == {"name": "canvas.query_elements", "arguments": {}}
    query = result(calls[2])
    assert query["status"] == "applied" and not query.get("error_code")
    count = query["output"]["total_count"]
    assert type(count) is int
    answer = json.loads(calls[3]["arguments"]["answer"])
    assert answer == {"background_color": expected_color,
        "black_circle_count": expected_circles, "canvas_element_count": count}
    assert result(calls[3])["status"] == "completed"
    return {"catalog_contains_owner_tool": True, "image_received": True,
        "owner_result_status": query["status"], "owner_total_count": count,
        "only_screph_tools_used": True, "configuration_warnings": warnings, "answer": answer}


def test_installed_codex_reads_catalog_image_and_owner_result(commands, tmp_path, qtbot):
    from PIL import Image, ImageDraw

    executable = shutil.which("codex")
    assert executable, "Installed Codex CLI is unavailable"
    codex_root = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    config_path = codex_root / "config.toml"
    config_bytes = config_path.read_bytes()
    config = tomllib.loads(config_bytes.decode("utf-8"))
    report_root = Path(os.environ.get("SCREPH_CODEX_LIVE_REPORT", str(tmp_path / "report"))).resolve()
    report_root.mkdir(parents=True, exist_ok=True)
    report = {
        "qualification": "installed_cli_real_model_source_mcp_owner_fixture",
        "configured_model": config.get("model"),
        "configured_reasoning": config.get("model_reasoning_effort"),
        "model_or_reasoning_overrides": False,
        "cli": executable,
        "status": "running",
        "calls": [],
    }
    report["cli_version"] = subprocess.run([executable, "--version"], capture_output=True,
        text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    color = secrets.choice(("red", "blue", "yellow"))
    circles = 2 + secrets.randbelow(3)
    image_path = tmp_path / "approved.png"
    image = Image.new("RGB", (400, 180), color)
    drawing = ImageDraw.Draw(image)
    for index in range(circles):
        x = 30 + index * 90
        drawing.ellipse((x, 55, x + 45, 100), fill="black")
    image.save(image_path)
    prompt = (
        "One bounded Screph integration qualification. Use ONLY the screph MCP tools; "
        "do not use shell, files, other services or subagents. Call screph_context and "
        "inspect its attached image pixels, then screph_catalog, then screph_call with "
        "name canvas.query_elements and arguments {}. Read the actual owner result. "
        "Call screph_finish with answer containing only a JSON object with keys "
        "background_color (English color name), black_circle_count (integer), "
        "canvas_element_count (actual query total_count integer). No mutations. "
        "If any tool or image is unavailable, report that instead of guessing."
    )
    request = replace(commands.request, text=prompt, attachment_context={
        "mode": "text_with_images", "allow_images": True,
        "require_artifact_consent": True, "artifact_consent_granted": True,
        "image_refs": [{"id": "approved-fixture", "path": str(image_path)}],
    })
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {"phase": "running"})
    original_call = session.call
    answers = []

    def observed_call(name, arguments):
        result = original_call(name, arguments)
        row = {"name": name}
        if name == "screph_call":
            row["tool"] = arguments.get("name")
        if name == "screph_context":
            row["image_blocks"] = sum(item.get("type") == "image" for item in result.content)
        if name == "screph_finish":
            answers.append(arguments.get("answer"))
        report["calls"].append(row)
        return result

    session.call = observed_call
    session.begin_turn(request, commands.context)
    session.open(tmp_path / "delivery")
    process = None
    connection_path = None
    descendants = {}
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        bundle = session.bundle
        connection_path = bundle.connection_path
        project_config = tomllib.loads((bundle.workspace / ".codex" / "config.toml").read_text(encoding="utf-8"))
        server = project_config["mcp_servers"]["screph"]
        # Only this process receives the existing generated bridge settings. Do
        # not trust a directory globally or edit the user's config/account/model.
        arguments = [executable, "exec", "--ephemeral", "--skip-git-repo-check", "--json",
            "--color", "never", "-C", str(bundle.workspace)]
        # Codex exec otherwise persists implicit trust for this disposable cwd.
        # Supply trust only in this invocation's effective configuration.
        trust_key = json.dumps(os.path.normcase(str(bundle.workspace.resolve())))
        # CLI dotted keys do not unquote segments; pass the path as a TOML
        # table key inside the value, rather than creating a quoted literal key.
        arguments.extend(("-c", f'projects={{{trust_key}={{trust_level="trusted"}}}}'))
        for key in ("command", "args", "required", "startup_timeout_sec", "tool_timeout_sec"):
            arguments.extend(("-c", "mcp_servers.screph." + key + "=" + json.dumps(server[key])))
        for tool in server["tools"]:
            arguments.extend(("-c", f'mcp_servers.screph.tools.{tool}.approval_mode="approve"'))
        arguments.append(bundle.desktop_prompt + "\n" + prompt)
        started = time.monotonic()
        with (report_root / "events.jsonl").open("w", encoding="utf-8") as stdout, (
                report_root / "stderr.txt").open("w", encoding="utf-8") as stderr:
            process = subprocess.Popen(arguments, cwd=bundle.workspace, stdout=stdout, stderr=stderr,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            def finished():
                import psutil
                try:
                    for child in psutil.Process(process.pid).children(recursive=True):
                        descendants[(child.pid, child.create_time())] = child
                except psutil.NoSuchProcess:
                    pass
                return process.poll() is not None
            qtbot.waitUntil(finished, timeout=240000)
        report["elapsed_seconds"] = round(time.monotonic() - started, 2)
        report["exit_code"] = process.returncode
        events = []
        for line in (report_root / "events.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        report["usage"] = [event.get("usage") for event in events if event.get("type") == "turn.completed"]
        report["errors"] = [event for event in events if event.get("type") in {"error", "turn.failed"}]
        assert process.returncode == 0, report
        report["verified_evidence"] = audit_model_events(events,
            expected_color=color, expected_circles=circles)
        assert any(row["name"] == "screph_catalog" for row in report["calls"]), report
        assert any(row.get("image_blocks") == 1 for row in report["calls"]), report
        assert any(row.get("tool") == "canvas.query_elements" for row in report["calls"]), report
        assert answers, report
        answer = json.loads(answers[-1])
        report["answer"] = answer
        assert answer == {"background_color": color, "black_circle_count": circles, "canvas_element_count": 4}
        assert commands.history.stack.count() == 0
        report["status"] = "passed"
    except BaseException as exc:
        report["status"] = "failed"
        report["failure_type"] = type(exc).__name__
        raise
    finally:
        import psutil
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        for child in reversed(list(descendants.values())):
            try:
                child.terminate()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(list(descendants.values()), timeout=5)
        for child in alive:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(alive, timeout=5)
        drain(qtbot, session)
        report["connection_revoked"] = connection_path is None or not connection_path.exists()
        report["config_unchanged"] = hashlib.sha256(config_path.read_bytes()).digest() == hashlib.sha256(config_bytes).digest()
        report["owned_children_drained"] = not alive
        if not all(report[key] for key in ("config_unchanged", "connection_revoked", "owned_children_drained")):
            report["status"] = "failed"
            report["failure_type"] = "PostconditionFailed"
        (report_root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        assert report["config_unchanged"] and report["connection_revoked"] and report["owned_children_drained"]
