from types import SimpleNamespace

import pytest

import pro_agent_main


def test_pro_agent_main_parse_arguments_supports_codegen_gui(monkeypatch):
    monkeypatch.setattr(pro_agent_main.sys, "argv", ["pro_agent_main.py", "--codegen-gui"])

    args = pro_agent_main.parse_arguments()

    assert args.codegen_gui is True


def test_pro_agent_main_parse_arguments_supports_python_lsp(monkeypatch):
    monkeypatch.setattr(
        pro_agent_main.sys,
        "argv",
        ["pro_agent_main.py", "--codegen-python-lsp"],
    )

    args = pro_agent_main.parse_arguments()

    assert args.codegen_python_lsp is True


def test_pro_agent_main_dispatches_to_terminal_worker(monkeypatch):
    monkeypatch.setattr(
        pro_agent_main.sys,
        "argv",
        ["pro_agent_main.py", "--codegen-terminal-worker", "C:/terminal/config.json"],
    )
    called = []
    monkeypatch.setattr(
        pro_agent_main,
        "run_codegen_terminal_worker",
        lambda config_path: called.append(config_path) or 7,
    )

    assert pro_agent_main.main() == 7
    assert called == ["C:/terminal/config.json"]


def test_pro_agent_main_parse_arguments_supports_remote_workspace_smoke(
    monkeypatch,
):
    monkeypatch.setattr(
        pro_agent_main.sys,
        "argv",
        [
            "pro_agent_main.py",
            "--codegen-remote-workspace-smoke",
            "C:/workspace",
        ],
    )

    args = pro_agent_main.parse_arguments()

    assert args.codegen_remote_workspace_smoke == "C:/workspace"


def test_pro_agent_main_dispatches_to_server(monkeypatch):
    monkeypatch.setattr(
        pro_agent_main,
        "parse_arguments",
        lambda: SimpleNamespace(codegen_gui=False),
    )
    called = {"count": 0}

    def fake_run_pro_agent_server():
        called["count"] += 1
        return 0

    monkeypatch.setattr(pro_agent_main, "run_pro_agent_server", fake_run_pro_agent_server)

    assert pro_agent_main.main() == 0
    assert called["count"] == 1


def test_pro_agent_main_dispatches_to_codegen_gui(monkeypatch):
    monkeypatch.setattr(
        pro_agent_main,
        "parse_arguments",
        lambda: SimpleNamespace(codegen_gui=True),
    )
    called = {"count": 0}

    def fake_run_codegen_gui():
        called["count"] += 1
        return 0

    monkeypatch.setattr(pro_agent_main, "run_codegen_gui", fake_run_codegen_gui)

    assert pro_agent_main.main() == 0
    assert called["count"] == 1


def test_pro_agent_main_dispatches_to_python_lsp_before_server(monkeypatch):
    monkeypatch.setattr(
        pro_agent_main,
        "parse_arguments",
        lambda: SimpleNamespace(
            codegen_gui=False,
            codegen_python_lsp=True,
            packaged_codegen_lsp_smoke=False,
        ),
    )
    called = {"lsp": 0, "server": 0}

    def fake_run_lsp():
        called["lsp"] += 1
        return 0

    def fake_run_server():
        called["server"] += 1
        return 0

    monkeypatch.setattr(pro_agent_main, "run_codegen_python_lsp", fake_run_lsp)
    monkeypatch.setattr(pro_agent_main, "run_pro_agent_server", fake_run_server)

    assert pro_agent_main.main() == 0
    assert called == {"lsp": 1, "server": 0}


def test_pro_agent_main_dispatches_to_remote_workspace_smoke(monkeypatch):
    monkeypatch.setattr(
        pro_agent_main,
        "parse_arguments",
        lambda: SimpleNamespace(
            codegen_gui=False,
            codegen_python_lsp=False,
            codegen_remote_workspace_smoke="C:/workspace",
            packaged_codegen_lsp_smoke=False,
        ),
    )
    called = {"workspace": "", "server": 0}

    def fake_run_remote(workspace_root):
        called["workspace"] = workspace_root
        return 0

    def fake_run_server():
        called["server"] += 1
        return 0

    monkeypatch.setattr(
        pro_agent_main,
        "run_codegen_remote_workspace_smoke",
        fake_run_remote,
    )
    monkeypatch.setattr(pro_agent_main, "run_pro_agent_server", fake_run_server)

    assert pro_agent_main.main() == 0
    assert called == {"workspace": "C:/workspace", "server": 0}


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_pro_agent_main_detects_shared_runtime_root_for_component_layout(monkeypatch, tmp_path, platform, suffix):
    monkeypatch.setattr(pro_agent_main, "sys", SimpleNamespace(platform=platform))
    install_root = tmp_path / "Screph"
    bundle_root = install_root / "pro_agent"
    bundle_root.mkdir(parents=True, exist_ok=True)
    (install_root / f"screph{suffix}").write_text("binary", encoding="utf-8")

    shared_root = pro_agent_main._resolve_shared_runtime_root(bundle_root)

    assert shared_root == install_root.resolve()


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_pro_agent_main_runtime_roots_keep_bundle_before_shared_root(monkeypatch, tmp_path, platform, suffix):
    monkeypatch.setattr(pro_agent_main, "sys", SimpleNamespace(platform=platform))
    install_root = tmp_path / "Screph"
    bundle_root = install_root / "pro_agent"
    bundle_root.mkdir(parents=True, exist_ok=True)
    (install_root / f"screph{suffix}").write_text("binary", encoding="utf-8")

    runtime_roots = pro_agent_main._resolve_runtime_roots(bundle_root)

    assert runtime_roots == (bundle_root.resolve(), install_root.resolve())


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_pro_agent_main_detects_shared_runtime_root_for_short_name_layout(monkeypatch, tmp_path, platform, suffix):
    monkeypatch.setattr(pro_agent_main, "sys", SimpleNamespace(platform=platform))
    install_root = tmp_path / "Screph"
    bundle_root = install_root / "PRO_AG~1"
    bundle_root.mkdir(parents=True, exist_ok=True)
    (bundle_root / f"pro_agent{suffix}").write_text("binary", encoding="utf-8")
    (install_root / f"screph{suffix}").write_text("binary", encoding="utf-8")

    shared_root = pro_agent_main._resolve_shared_runtime_root(bundle_root)

    assert shared_root == install_root.resolve()


def test_pro_agent_main_prepends_import_roots_in_declared_order(monkeypatch, tmp_path):
    bundle_root = tmp_path / "bundle"
    shared_root = tmp_path / "shared"
    bundle_root.mkdir(parents=True, exist_ok=True)
    shared_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(pro_agent_main.sys, "path", ["existing-entry"])

    added = pro_agent_main._prepend_import_roots(bundle_root, shared_root)

    assert added == [str(bundle_root.resolve()), str(shared_root.resolve())]
    assert pro_agent_main.sys.path[:3] == [
        str(bundle_root.resolve()),
        str(shared_root.resolve()),
        "existing-entry",
    ]
