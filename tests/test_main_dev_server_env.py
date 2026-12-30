from pathlib import Path
from types import SimpleNamespace
import os
import re
import shutil
import sys
import types

import main
import pytest
from runtime.startup import diagnostics, modes, session
import utils.runtime_mode as runtime_mode_module
from utils.dev_server_launcher import (
    _build_server_env,
    DevServerSupervisor,
    format_process_output,
    get_dev_server_pid_file,
    get_dev_server_restart_script,
    get_dev_server_start_script,
    get_website_root,
    get_dev_server_launch_mode,
    get_website_venv_python,
    is_running_in_vscode_terminal,
    start_dev_server_if_needed,
    start_dev_server_async,
)
from utils.runtime_mode import get_default_mode_for_runtime, setup_environment_mode


def test_setup_environment_mode_dev_overrides_django_debug(monkeypatch):
    monkeypatch.setenv("DEBUG", "release")
    monkeypatch.setenv("DJANGO_LOCAL_DEV", "0")

    setup_environment_mode("dev", start_server=False)

    assert os.environ["SCREPH_MODE"] == "development"
    assert os.environ["DJANGO_LOCAL_DEV"] == "1"
    assert os.environ["DJANGO_SETTINGS_MODULE"] == "backend.settings"
    assert os.environ["DEBUG"] == "True"

    for key in (
        "SCREPH_MODE",
        "SCREPH_API_BASE_URL",
        "SCREPH_AUTH_CALLBACK_PORT",
        "SCREPH_USE_HTTPS",
        "SCREPH_LOG_LEVEL",
        "SCREPH_DEBUG",
        "DJANGO_LOCAL_DEV",
        "DJANGO_SETTINGS_MODULE",
        "DEBUG",
    ):
        os.environ.pop(key, None)


def test_format_process_output_keeps_last_lines():
    stdout = "\n".join(f"out-{i}" for i in range(6))
    stderr = "\n".join(f"err-{i}" for i in range(6))

    result = format_process_output(stdout, stderr)

    assert "out-0" not in result
    assert "err-5" in result


def test_parse_arguments_defaults_to_dev_from_source(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    # The open source copy has no WebSite folder and starts in prod.
    monkeypatch.setattr("utils.runtime_mode.has_backend_checkout", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    args, extra_args = main.parse_arguments()

    assert args.mode == "dev"
    assert extra_args == []


def test_parse_arguments_defaults_to_prod_for_frozen_build(monkeypatch):
    monkeypatch.setattr(main.sys, "frozen", True, raising=False)
    monkeypatch.setattr(main.sys, "argv", ["main.exe"])

    args, extra_args = main.parse_arguments()

    assert args.mode == "prod"
    assert extra_args == []


def test_parse_arguments_defaults_to_prod_for_compiled_build(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    monkeypatch.setattr(runtime_mode_module, "__compiled__", True, raising=False)
    monkeypatch.setattr(main.sys, "argv", ["main.exe"])

    args, extra_args = main.parse_arguments()

    assert args.mode == "prod"
    assert extra_args == []


def test_parse_arguments_supports_pro_agent_flag(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--pro-agent"])

    args, extra_args = main.parse_arguments()

    assert args.pro_agent is True
    assert extra_args == []


def test_parse_arguments_supports_codegen_gui_flag(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--codegen-gui"])

    args, extra_args = main.parse_arguments()

    assert args.codegen_gui is True
    assert extra_args == []


def test_parse_arguments_supports_codegen_remote_workspace_smoke(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    monkeypatch.setattr(
        main.sys,
        "argv",
        ["main.py", "--codegen-remote-workspace-smoke", "C:/workspace"],
    )

    args, extra_args = main.parse_arguments()

    assert args.codegen_remote_workspace_smoke == "C:/workspace"
    assert extra_args == []


def test_parse_arguments_supports_packaged_codegen_openhands_smoke_flag(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    monkeypatch.setattr(
        main.sys, "argv", ["main.py", "--packaged-codegen-openhands-smoke"]
    )

    args, extra_args = main.parse_arguments()

    assert args.packaged_codegen_openhands_smoke is True
    assert extra_args == []


def test_parse_arguments_supports_runtime_dependency_repair_flag(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    monkeypatch.setattr(
        main.sys,
        "argv",
        ["main.py", "--runtime-dependencies", "install", "--runtime-dependency-repair"],
    )

    args, extra_args = main.parse_arguments()

    assert args.runtime_dependencies == "install"
    assert args.runtime_dependency_repair is True
    assert extra_args == []


def test_parse_arguments_supports_runtime_dependency_remove(monkeypatch):
    monkeypatch.delattr(main.sys, "frozen", raising=False)
    monkeypatch.setattr(
        main.sys,
        "argv",
        ["main.py", "--runtime-dependencies", "remove", "--runtime-dependency-dry-run"],
    )

    args, extra_args = main.parse_arguments()

    assert args.runtime_dependencies == "remove"
    assert args.runtime_dependency_dry_run is True
    assert extra_args == []


def test_main_rejects_unknown_arguments_before_starting_gui(monkeypatch, capsys):
    monkeypatch.delenv("SCREPH_CONFIG_DIR", raising=False)
    monkeypatch.setattr(
        main,
        "parse_arguments",
        lambda: (
            SimpleNamespace(
                agent_control_dir=None,
                config_dir="should-not-be-applied",
                runtime_dependencies="manifest",
            ),
            ["--typo"],
        ),
    )
    started = []
    monkeypatch.setattr(
        session,
        "setup_environment_mode",
        lambda *_args, **_kwargs: started.append(True),
    )

    assert main.main() == 2
    assert started == []
    assert "SCREPH_CONFIG_DIR" not in os.environ
    assert "ERROR: unrecognized arguments: --typo" in capsys.readouterr().err


@pytest.mark.parametrize("host", ["win32", "linux", "darwin"])
def test_missing_dependency_hint_reports_venv_drift(monkeypatch, host):
    monkeypatch.setattr(main.sys, "platform", host)
    logged: list[str] = []

    class FakeLogger:
        def error(self, message, *args):
            logged.append(message % args)

    monkeypatch.setattr(diagnostics, "logger", FakeLogger())

    exc = ModuleNotFoundError("No module named 'defusedxml'")
    exc.name = "defusedxml"
    diagnostics.log_missing_dependency_hint(exc)

    assert logged
    assert "defusedxml" in logged[0]
    if host == "win32":
        assert "windows.lock.txt" in logged[0]
        assert "verify_python_venv.ps1" in logged[0]
        scripts = re.findall(r"scripts\\[\w\\]+\.\w+", logged[0])
        assert len(scripts) == 2 and all(Path(name.replace("\\", "/")).is_file() for name in scripts)
    else:
        assert "portable.lock.txt" in logged[0]
        assert "portable_source.py preflight" in logged[0]
        assert "powershell" not in logged[0]


def test_missing_stdlib_hint_reports_incomplete_packaged_runtime(monkeypatch):
    logged: list[str] = []

    class FakeLogger:
        def error(self, message, *args):
            logged.append(message % args)

    monkeypatch.setattr(diagnostics, "logger", FakeLogger())

    exc = ModuleNotFoundError("No module named 'pydoc'")
    exc.name = "pydoc"
    diagnostics.log_missing_dependency_hint(exc)

    assert logged == [
        "Missing Python standard-library module 'pydoc'. "
        "The packaged runtime is incomplete and must be rebuilt."
    ]


@pytest.mark.build_tooling
def test_release_installer_shortcuts_launch_prod():
    installscript = Path(
        "installer/packages/com.screph.boteye/meta/installscript.qs"
    ).read_text(encoding="utf-8")

    assert "--mode prod" in installscript


@pytest.mark.parametrize("backend_checkout, source_mode", [(True, "dev"), (False, "prod")])
def test_runtime_mode_helper_defaults(backend_checkout, source_mode):
    def mode(**kwargs):
        return get_default_mode_for_runtime(backend_checkout=backend_checkout, **kwargs)

    assert mode(frozen=False) == source_mode
    assert mode(frozen=False, compiled=False) == source_mode
    assert mode(frozen=True) == "prod"
    assert mode(frozen=False, compiled=True) == "prod"


def test_source_copy_without_backend_sends_reports_to_the_site(monkeypatch, tmp_path):
    from utils import environment
    from utils.diagnostics_upload import get_diagnostics_upload_url

    for name in ("SCREPH_MODE", "SCREPH_API_BASE_URL", "SCREPH_WEBSITE_ROOT"):
        monkeypatch.delenv(name, raising=False)
    copy, repository = tmp_path / "copy" / "screph", tmp_path / "private" / "screph"
    copy.mkdir(parents=True)
    (repository / "WebSite").mkdir(parents=True)  # an unchecked-out submodule is an empty folder
    assert not runtime_mode_module.has_backend_checkout(copy)
    assert runtime_mode_module.has_backend_checkout(repository)

    # A folder of the same name next to the copy is not the backend.
    (copy.parent / "WebSite").mkdir()
    assert not runtime_mode_module.has_backend_checkout(copy)

    monkeypatch.setattr(runtime_mode_module, "has_backend_checkout", lambda: False)
    assert environment.is_production()
    assert get_diagnostics_upload_url() == "https://screph.com/api/v1/diagnostics-reports/"
    monkeypatch.setattr(runtime_mode_module, "has_backend_checkout", lambda: True)
    assert environment.is_development()
    assert get_diagnostics_upload_url() == "https://127.0.0.1:8000/api/v1/diagnostics-reports/"


def test_vscode_terminal_uses_background_mode_by_default():
    env = {"VSCODE_PID": "12345"}

    assert is_running_in_vscode_terminal(env) is True
    assert get_dev_server_launch_mode(env) == "background"


def test_visible_dev_server_console_requires_explicit_flag():
    env = {"VSCODE_PID": "12345", "SCREPH_DEV_SERVER_VISIBLE_CONSOLE": "1"}

    assert is_running_in_vscode_terminal(env) is True
    assert get_dev_server_launch_mode(env) == "visible_console"


def test_non_vscode_terminal_uses_background_mode():
    env = {}

    assert is_running_in_vscode_terminal(env) is False
    assert get_dev_server_launch_mode(env) == "background"


def test_main_server_only_returns_after_dev_server_start(monkeypatch):
    monkeypatch.setattr(
        main,
        "parse_arguments",
        lambda: (
            SimpleNamespace(
                agent_control_dir=None,
                mode="dev",
                server_only=True,
                config_dir=None,
                verbose=False,
                log_file=None,
                oauth_callback=None,
                profile_startup=False,
            ),
            [],
        ),
    )
    monkeypatch.setattr(
        modes, "setup_environment_mode", lambda mode, start_server=True: None
    )
    monkeypatch.setattr(modes, "start_dev_server_if_needed", lambda: True)

    assert main.main() == 0


def test_main_dispatches_to_pro_agent_server(monkeypatch):
    monkeypatch.setattr(
        main,
        "parse_arguments",
        lambda: (
            SimpleNamespace(
                agent_control_dir=None,
                mode="dev",
                server_only=False,
                config_dir=None,
                verbose=False,
                log_file=None,
                oauth_callback=None,
                profile_startup=False,
                pro_agent=True,
            ),
            [],
        ),
    )
    called = {"count": 0}

    def fake_run_pro_agent_server():
        called["count"] += 1
        return 0

    monkeypatch.setattr(modes, "run_pro_agent_server", fake_run_pro_agent_server)

    assert main.main() == 0
    assert called["count"] == 1


@pytest.mark.parametrize("profile_startup", [False, True])
def test_main_dispatches_to_codegen_gui(monkeypatch, capsys, profile_startup):
    monkeypatch.setattr(
        main,
        "parse_arguments",
        lambda: (
            SimpleNamespace(
                agent_control_dir=None,
                mode="prod",
                server_only=False,
                config_dir=None,
                verbose=False,
                log_file=None,
                oauth_callback=None,
                profile_startup=profile_startup,
                pro_agent=False,
                codegen_gui=True,
            ),
            [],
        ),
    )
    monkeypatch.setattr(session, "setup_environment_mode", lambda mode: None)
    monkeypatch.setattr(session, "configure_startup_logging", lambda args: (None, None))
    monkeypatch.setattr(session, "register_exception_logger", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        session, "initialize_crash_reporting", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(session, "shutdown_crash_reporting", lambda *args, **kwargs: None)
    monkeypatch.setattr(session, "get_app_version", lambda: "1.0.0")

    called = {"count": 0}

    def fake_run_codegen_gui():
        called["count"] += 1
        return 0

    monkeypatch.setattr(session, "run_codegen_gui", fake_run_codegen_gui)
    monkeypatch.setattr(
        session._Window, "_create",
        lambda *args, **kwargs: pytest.fail("Screph Code must not create the desktop window"),
    )

    assert main.main() == 0
    assert called["count"] == 1
    assert ("function calls" in capsys.readouterr().out) is profile_startup


def test_profiled_lab_session_keeps_window_guard_and_connection(monkeypatch, tmp_path):
    workspace = str(tmp_path)
    args = SimpleNamespace(
        mode="prod", config_dir=None, agent_control_dir=None,
        profile_startup=True, oauth_callback=None,
    )
    events = []

    def create_window(self, **options):
        events.append(options.get("test_dialog_guard_root"))
        self._app = SimpleNamespace(run=lambda: events.append("run") or 7)

    def connect_lab(self):
        events.append("connect")
        self._lab_server = SimpleNamespace(close=lambda: events.append("close"))

    monkeypatch.setattr(session._Window, "_create", create_window)
    monkeypatch.setattr(session._Window, "_connect_lab", connect_lab)
    monkeypatch.setattr(session._Window, "record", lambda *args, **kwargs: None)
    monkeypatch.setattr(session, "setup_environment_mode", lambda mode: None)
    monkeypatch.setattr(session, "configure_startup_logging", lambda args: (None, None))
    monkeypatch.setattr(session, "_start_crash_reporting", lambda *args: None)
    monkeypatch.setattr(session, "shutdown_crash_reporting", lambda **kwargs: None)
    from PySide6.QtCore import QTimer

    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
    assert session.run(args, session.LabSession("test", workspace)) == 7
    assert events == [workspace, "connect", "run", "close"]


def test_run_codegen_gui_uses_private_gui_entry(monkeypatch):
    stub_module = types.ModuleType("ide_interaction.codegen.gui_entry")
    stub_module.main = lambda: 123
    monkeypatch.setitem(sys.modules, "ide_interaction.codegen.gui_entry", stub_module)

    assert modes.run_codegen_gui() == 123


def test_build_server_env_prefers_website_dot_venv():
    root = Path(".build/test_dev_server_launcher_env").resolve()
    if root.exists():
        shutil.rmtree(root)

    website_python = root / "WebSite" / ".venv" / "Scripts" / "python.exe"
    try:
        website_python.parent.mkdir(parents=True, exist_ok=True)
        website_python.write_text("", encoding="utf-8")

        env = _build_server_env(
            project_root=root,
            env={
                "PATH": r"C:\base\bin",
                "VIRTUAL_ENV": r"C:\Users\Test\project\screph\.venv",
            },
        )

        assert get_website_venv_python(root) == website_python.resolve()
        assert env["VIRTUAL_ENV"] == str((root / "WebSite" / ".venv").resolve())
        assert env["SCREPH_WEBSITE_VENV_PYTHON"] == str(website_python.resolve())
        assert env["PATH"].split(os.pathsep)[0] == str(
            (root / "WebSite" / ".venv" / "Scripts").resolve()
        )
    finally:
        if root.exists():
            shutil.rmtree(root)


def test_start_dev_server_async_swallows_thread_exceptions(monkeypatch):
    notifications: list[tuple[str, str]] = []

    def boom(*, notify_failure):
        raise RuntimeError("boom")

    monkeypatch.setattr("utils.dev_server_launcher.start_dev_server_if_needed", boom)
    supervisor = DevServerSupervisor()
    supervisor.subscribe(lambda title, message: notifications.append((title, message)))

    thread = start_dev_server_async(supervisor)
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert notifications == []


def test_missing_optional_dev_server_is_informational(
    monkeypatch, tmp_path, caplog
):
    notifications: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "utils.dev_server_launcher._project_root",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        "utils.dev_server_launcher._is_dev_server_running",
        lambda: False,
    )

    with caplog.at_level("INFO", logger="utils.dev_server_launcher"):
        result = start_dev_server_if_needed(
            notify_failure=lambda title, message: notifications.append(
                (title, message)
            )
        )

    assert result is False
    assert notifications == []
    assert "Optional development server is not installed" in caplog.text


def test_dev_server_supervisor_replays_failure_to_late_listener():
    supervisor = DevServerSupervisor()
    supervisor.publish_failure("early", "details")
    notifications: list[tuple[str, str]] = []

    supervisor.subscribe(lambda title, message: notifications.append((title, message)))

    assert notifications == [("early", "details")]


def test_gui_app_does_not_import_main_for_dev_server_callback():
    source = Path("gui/app.py").read_text(encoding="utf-8")

    assert "from main import" not in source
    assert "set_dev_server_result_callback" not in source


def test_website_https_start_script_prefers_project_venv():
    script_path = Path("WebSite/local_dev/start_https.ps1")
    if not script_path.is_file():
        pytest.skip("optional WebSite submodule is not installed")
    script = script_path.read_text(encoding="utf-8")

    assert "SCREPH_WEBSITE_VENV_PYTHON" in script
    assert "function Test-PythonExe" in script
    assert "'..\\.venv\\Scripts\\python.exe'" in script
    assert "'..\\.python\\python.exe'" in script
    assert "SCREPH_DEV_SERVER_OPEN_BROWSER" in script
    assert "'.\\.venv'" in script
    assert "'.\\.venv'" in script
    assert "if ($env:VIRTUAL_ENV) { return }" not in script


def test_dev_server_paths_resolve_sibling_website_for_packaged_dist():
    root = Path(".build/test_dev_server_paths").resolve()
    if root.exists():
        shutil.rmtree(root)

    try:
        dist_root = root / "main.dist"
        website_root = root / "WebSite"
        (website_root / "local_dev").mkdir(parents=True, exist_ok=True)

        assert get_website_root(dist_root) == website_root.resolve()
        assert (
            get_dev_server_start_script(dist_root)
            == (website_root / "local_dev" / "start_https.ps1").resolve()
        )
        assert (
            get_dev_server_restart_script(dist_root)
            == (website_root / "local_dev" / "restart_https.ps1").resolve()
        )
        assert (
            get_dev_server_pid_file(dist_root)
            == (website_root / ".tmp" / "local_dev_server" / "server.pid").resolve()
        )
    finally:
        if root.exists():
            shutil.rmtree(root)
