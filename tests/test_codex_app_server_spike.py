from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codex_app_server_spike import probe as probe_module


def test_resolve_codex_executable_prefers_explicit_file(tmp_path):
    executable = tmp_path / "codex.exe"
    executable.write_text("", encoding="utf-8")

    assert probe_module.resolve_codex_executable(executable) == str(executable)


def test_probe_initialize_sends_only_initialize_and_returns_response(
    monkeypatch,
):
    calls = []

    class _Stdin:
        def write(self, value):
            calls.append(json.loads(value))

        def flush(self):
            return None

    class _Stdout:
        def __iter__(self):
            yield json.dumps({"id": 0, "result": {"userAgent": "test"}}) + "\n"

    class _Process:
        stdin = _Stdin()
        stdout = _Stdout()

        def poll(self):
            return None

        def terminate(self):
            return None

        def wait(self, timeout=None):
            return 0

        def kill(self):
            return None

    monkeypatch.setattr(probe_module, "resolve_codex_executable", lambda _: "codex")
    monkeypatch.setattr(
        probe_module.subprocess,
        "Popen",
        lambda *args, **kwargs: _Process(),
    )

    result = probe_module.probe_initialize("codex")

    assert result.available is True
    assert result.initialize_response == {
        "id": 0,
        "result": {"userAgent": "test"},
    }
    assert len(calls) == 1
    assert calls[0]["method"] == "initialize"
    assert calls[0]["id"] == 0


def test_probe_schema_is_ephemeral_and_reports_generated_files(monkeypatch):
    def fake_run(command, **kwargs):
        output_dir = Path(command[command.index("--out") + 1])
        (output_dir / "schema.json").write_text("{}", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(probe_module, "resolve_codex_executable", lambda _: "codex")
    monkeypatch.setattr(probe_module.subprocess, "run", fake_run)

    result = probe_module.probe_schema("codex")

    assert result.generated is True
    assert result.files == ("schema.json",)
    assert result.output_dir is None
