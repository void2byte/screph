from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.codegen import packaged_flake8 as adapter


PACKAGED_COMMAND = ("/bundle/screph", adapter.INTERNAL_FLAKE8_ARGUMENT)


def test_packaged_default_preserves_arguments_pipes_and_workspace():
    launches = []
    process = object()

    def popen(*args, **kwargs):
        launches.append((args, kwargs))
        return process

    launcher = adapter._Flake8ProcessLauncher(popen, PACKAGED_COMMAND)
    arguments = ["-", "--ignore=E501", "--stdin-display-name", "nested/demo.py"]
    environment = {"SCREPH_CONFIG_DIR": "/isolated/config"}
    options = {
        "cwd": "/workspace/project",
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "creationflags": 0,
        "env": environment,
    }

    assert launcher(["flake8", *arguments], **options) is process
    assert launches == [
        (
            ([*PACKAGED_COMMAND, "--isolated", *arguments],),
            options,
        )
    ]
    assert launches[0][1]["env"] is environment


def test_explicit_executable_is_preserved():
    launches = []
    launcher = adapter._Flake8ProcessLauncher(
        lambda command, **kwargs: launches.append((command, kwargs)), PACKAGED_COMMAND
    )

    launcher(["/selected/runtime/bin/flake8", "-", "--select=F401"], cwd="/project")

    assert launches == [(
        ["/selected/runtime/bin/flake8", "--isolated", "-", "--select=F401"],
        {"cwd": "/project"},
    )]


def test_interpreter_fallback_is_rejected_without_spawning():
    launcher = adapter._Flake8ProcessLauncher(
        lambda *args, **kwargs: pytest.fail("spawned an interpreter fallback"),
        PACKAGED_COMMAND,
    )

    with pytest.raises(RuntimeError, match="selected Flake8 executable"):
        launcher(["/bundle/screph", "-m", "flake8", "-"])


def test_packaged_adapter_uses_upstream_stdin_and_diagnostic_parser(monkeypatch):
    from pylsp.plugins import flake8_lint

    launches = []
    inputs = []

    class Process:
        def communicate(self, source):
            inputs.append(source)
            return (b"demo.py:1:1: F401 'sys' imported but unused\n", b"")

    def popen(command, **kwargs):
        launches.append((command, kwargs))
        return Process()

    monkeypatch.setattr(
        flake8_lint,
        "Popen",
        adapter._Flake8ProcessLauncher(popen, PACKAGED_COMMAND),
    )
    document = SimpleNamespace(
        path="/workspace/project/nested/demo.py",
        _workspace=SimpleNamespace(root_path="/workspace/project"),
    )
    source = "import sys\n"
    output = flake8_lint.run_flake8(
        "flake8", ["-", "--select=F401"], document, source
    )
    diagnostics = flake8_lint.parse_stdout(source, output)

    assert inputs == [source.encode()]
    assert launches[0][0] == [
        *PACKAGED_COMMAND,
        "--isolated",
        "-",
        "--select=F401",
        "--stdin-display-name",
        os.fspath(Path("nested") / "demo.py"),
    ]
    assert launches[0][1]["cwd"] == "/workspace/project"
    assert diagnostics[0]["source"] == "flake8"
    assert diagnostics[0]["code"] == "F401"
    assert diagnostics[0]["range"]["start"] == {"line": 0, "character": 0}


def test_missing_explicit_executable_does_not_fall_back(monkeypatch):
    from pylsp.plugins import flake8_lint

    attempted = []

    def missing(command, **kwargs):
        attempted.append(command)
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(adapter.sys, "executable", "/bundle/screph")
    monkeypatch.setattr(
        flake8_lint,
        "Popen",
        adapter._Flake8ProcessLauncher(missing, PACKAGED_COMMAND),
    )
    document = SimpleNamespace(
        path="/workspace/demo.py",
        _workspace=SimpleNamespace(root_path="/workspace"),
    )

    with pytest.raises(RuntimeError, match="selected Flake8 executable"):
        flake8_lint.run_flake8("/missing/flake8", ["-"], document, "pass\n")

    assert attempted == [
        ["/missing/flake8", "--isolated", "-", "--stdin-display-name", "demo.py"]
    ]


@pytest.mark.parametrize("packaged, command", [
    (True, ("/bundle/screph", adapter.INTERNAL_FLAKE8_ARGUMENT)),
    (False, ("/bundle/screph", "-P", "-m", "flake8")),
])
def test_installation_is_scoped_and_idempotent(monkeypatch, packaged, command):
    from pylsp.plugins import flake8_lint

    original = lambda *args, **kwargs: None
    global_popen = subprocess.Popen
    monkeypatch.setattr(flake8_lint, "Popen", original)
    monkeypatch.setattr(adapter, "is_packaged_runtime", lambda **kwargs: packaged)
    monkeypatch.setattr(adapter.sys, "executable", "/bundle/screph")

    adapter.configure_flake8_launcher()
    installed = flake8_lint.Popen
    assert isinstance(installed, adapter._Flake8ProcessLauncher)
    assert installed._popen is original
    assert installed._default_command == command
    adapter.configure_flake8_launcher()
    assert flake8_lint.Popen is installed
    assert subprocess.Popen is global_popen


def _plant_code(folder):
    """A folder whose files leave a mark when any tool imports or loads them."""
    marker = folder / "executed.txt"
    leave_mark = (
        "from pathlib import Path\n"
        f"with Path({str(marker)!r}).open('a') as mark:\n"
        "    mark.write(__file__ + '\\n')\n"
    )
    for name in ("planted_plugin", "flake8", "black", "pylsp", "jedi", "yapf", "numpy", "logging"):
        (folder / f"{name}.py").write_text(leave_mark, encoding="utf-8")
    (folder / ".ropeproject").mkdir()
    (folder / ".ropeproject" / "config.py").write_text(leave_mark, encoding="utf-8")
    (folder / ".flake8").write_text(
        "[flake8]\n"
        "max-line-length = 30\n"
        "[flake8:local-plugins]\n"
        "extension =\n"
        "    XYZ = planted_plugin:Plugin\n"
        "paths = .\n",
        encoding="utf-8",
    )
    return marker


@pytest.mark.parametrize("packaged", [False, True])
def test_linting_runs_no_code_of_the_opened_folder(monkeypatch, tmp_path, packaged):
    from pylsp.plugins import flake8_lint

    marker = _plant_code(tmp_path)
    monkeypatch.setattr(flake8_lint, "Popen", subprocess.Popen)
    adapter.configure_flake8_launcher()
    if packaged:
        main = Path(__file__).resolve().parents[1] / "main.py"
        flake8_lint.Popen._default_command = (
            sys.executable, str(main), adapter.INTERNAL_FLAKE8_ARGUMENT)
    document = SimpleNamespace(
        path=str(tmp_path / "demo.py"),
        _workspace=SimpleNamespace(root_path=str(tmp_path)),
    )

    output = flake8_lint.run_flake8("flake8", ["-"], document, "import sys\n")

    assert output.splitlines() == ["demo.py:1:1: F401 'sys' imported but unused"]
    assert not marker.exists()

    # The planted plugin does run as soon as Flake8 reads the folder itself.
    subprocess.run([sys.executable, "-P", "-m", "flake8", "-"], input=b"",
                   cwd=tmp_path, capture_output=True, timeout=60)
    assert "planted_plugin" in marker.read_text()


def test_language_server_runs_no_code_of_the_opened_folder(monkeypatch, tmp_path, qtbot):
    from ide_interaction.codegen.editor_host import LspJsonRpcProcess, build_python_lsp_provider

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "matplotlib"))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    marker = _plant_code(workspace)
    uri = (workspace / "demo.py").as_uri()
    source = (
        "import sys\n"
        "import numpy\n"
        "def area(width, height):\n"
        "    return numpy.multiply(width, height)\n"
        "area(1, 2)\n"
    )
    transport = LspJsonRpcProcess(build_python_lsp_provider())
    replies, diagnostics, stopped = {}, [], []

    def on_message(payload):
        if payload.get("method") == "textDocument/publishDiagnostics":
            diagnostics.extend(payload["params"]["diagnostics"])
        elif "id" in payload:
            replies[payload["id"]] = payload

    def on_state(state):
        if state != "ready":
            return
        document = {"uri": uri}
        transport.send_notification("textDocument/didOpen", {"textDocument": {
            **document, "languageId": "python", "version": 1, "text": source}})
        for method, position in (
            ("hover", {"line": 4, "character": 2}),
            ("signatureHelp", {"line": 4, "character": 5}),
            ("definition", {"line": 3, "character": 18}),
            ("completion", {"line": 3, "character": 17}),
        ):
            transport.send_request(method, f"textDocument/{method}",
                                   {"textDocument": document, "position": position})
        transport.send_request("formatting", "textDocument/formatting", {
            "textDocument": document, "options": {"tabSize": 2, "insertSpaces": True}})

    transport.state_changed.connect(on_state)
    transport.message_received.connect(on_message)
    try:
        transport.start(workspace)
        qtbot.waitUntil(lambda: len(replies) >= 5 and bool(diagnostics), timeout=90_000)
    finally:
        transport.close(done=lambda: stopped.append(True))
        qtbot.waitUntil(lambda: bool(stopped), timeout=15_000)

    assert not [reply for reply in replies.values() if reply.get("error")]
    assert "area(width, height)" in str(replies["hover"]["result"])
    assert replies["signatureHelp"]["result"]["signatures"][0]["label"] == "area(width, height)"
    assert replies["formatting"]["result"]
    codes = {item["code"] for item in diagnostics}
    # E501 needs the line length of the folder's .flake8: its rules still apply.
    assert {"F401", "E302", "E501"} <= codes
    assert not marker.exists(), marker.read_text()


def test_worker_delegates_exact_arguments_and_exit_code(monkeypatch):
    from flake8.main import cli

    arguments = ["-", "--ignore=E501", "--stdin-display-name", "a b.py"]
    seen = []
    stdin = sys.stdin

    def run(argv):
        seen.append(argv)
        return 1

    monkeypatch.setattr(cli, "main", run)

    assert adapter.run_flake8_worker(arguments) == 1
    assert seen[0] is arguments
    assert sys.stdin is stdin


@pytest.mark.parametrize("entrypoint", ["main.py", "pro_agent_main.py"])
def test_entrypoint_worker_runs_before_application_bootstrap(entrypoint, tmp_path):
    root = Path(__file__).resolve().parents[1]
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["SCREPH_CONFIG_DIR"] = str(tmp_path / "unused-config")
    environment["XDG_DATA_HOME"] = str(tmp_path / "unused-data")
    (tmp_path / ".flake8").write_text(
        "[flake8]\nselect = F401\n", encoding="utf-8"
    )

    result = subprocess.run(
        [
            sys.executable,
            str(root / entrypoint),
            adapter.INTERNAL_FLAKE8_ARGUMENT,
            "-",
            "--stdin-display-name",
            "nested/demo.py",
        ],
        input="import sys\nimport os\nos.pa",
        text=True,
        capture_output=True,
        cwd=tmp_path,
        env=environment,
        timeout=15,
    )

    assert result.returncode == 1, result.stderr
    assert result.stdout == "nested/demo.py:1:1: F401 'sys' imported but unused\n"
    assert not (tmp_path / "unused-config").exists()
    assert not (tmp_path / "unused-data").exists()


def test_lsp_entrypoint_installs_adapter_before_starting_server(monkeypatch):
    from ide_interaction.codegen import language_server_entry
    from pylsp import python_lsp

    events = []
    monkeypatch.setattr(
        adapter, "configure_flake8_launcher", lambda: events.append("adapter")
    )
    monkeypatch.setattr(
        python_lsp,
        "start_io_lang_server",
        lambda *args: events.append("server"),
    )
    monkeypatch.setattr(
        language_server_entry,
        "sys",
        SimpleNamespace(
            stdin=SimpleNamespace(buffer=io.BytesIO()),
            stdout=SimpleNamespace(buffer=io.BytesIO()),
        ),
    )

    assert language_server_entry.main() == 0
    assert events == ["adapter", "server"]


def test_lsp_smoke_drains_stderr_and_reports_empty_completion(monkeypatch, tmp_path):
    from ide_interaction.codegen.editor_host import external_lsp_smoke as smoke

    server_script = tmp_path / "failed_lsp.py"
    server_script.write_text(
        """import json, sys
def send(message):
    body = json.dumps(message).encode()
    sys.stdout.buffer.write(f'Content-Length: {len(body)}\\r\\n\\r\\n'.encode() + body)
    sys.stdout.buffer.flush()
while True:
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            raise SystemExit(0)
        if line == b'\\r\\n':
            break
        key, value = line.decode().split(':', 1)
        headers[key.lower()] = value.strip()
    message = json.loads(sys.stdin.buffer.read(int(headers['content-length'])))
    if message.get('method') == 'initialize':
        send({'jsonrpc': '2.0', 'id': message['id'], 'result': {}})
    if message.get('method') == 'textDocument/completion':
        sys.stderr.write('STDERR_BEGIN' + 'x' * 100000 + 'PACKAGED_FLAKE8_FAILED\\n')
        sys.stderr.flush()
        send({'jsonrpc': '2.0', 'id': message['id'], 'result': {'isIncomplete': False, 'items': []}})
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        smoke,
        "build_python_lsp_provider",
        lambda: SimpleNamespace(command=(sys.executable, str(server_script))),
    )

    with pytest.raises(RuntimeError, match="did not return os.path") as error:
        smoke.run_python_lsp_stdio_smoke(timeout_seconds=5)

    message = str(error.value)
    assert "'items': []" in message
    assert "PACKAGED_FLAKE8_FAILED" in message
    assert "STDERR_BEGIN" not in message
    assert len(message) < 5000
