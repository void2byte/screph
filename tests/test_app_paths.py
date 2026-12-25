from pathlib import Path

import pytest

from utils import app_paths
from utils.packaged_layout import PackagedLayoutError, write_packaged_layout


@pytest.fixture(autouse=True)
def source_windows_runtime(monkeypatch):
    monkeypatch.setattr(app_paths, "current_platform", lambda: "windows")
    monkeypatch.delenv("SCREPH_CONFIG_DIR", raising=False)
    monkeypatch.setattr(app_paths.sys, "frozen", False, raising=False)
    monkeypatch.delattr(app_paths.sys, "__compiled__", raising=False)
    monkeypatch.delattr(app_paths, "__compiled__", raising=False)


def test_source_roots_keep_project_data_and_resources(monkeypatch, tmp_path):
    monkeypatch.setattr(app_paths, "get_project_root", lambda: tmp_path)
    assert app_paths.get_install_root() == tmp_path
    assert app_paths.get_resource_root() == tmp_path
    assert app_paths.get_runtime_data_dir() == tmp_path / "ScrephData"


@pytest.mark.parametrize("layout", ["standalone", "installed"])
@pytest.mark.parametrize("packaging", ["frozen", "compiled"])
def test_packaged_windows_main_and_pro_share_data_but_keep_resource_roots(
    monkeypatch, tmp_path, layout, packaging
):
    install = tmp_path / "Установка with spaces"
    bundle = install / "app" if layout == "installed" else install
    pro_root = bundle / "pro_agent"
    pro_root.mkdir(parents=True)
    main = bundle / "screph.exe"
    pro = pro_root / "pro_agent.exe"
    main.touch()
    pro.touch()
    write_packaged_layout(bundle, layout=layout)
    if packaging == "compiled":
        monkeypatch.setattr(app_paths, "__compiled__", True, raising=False)
    else:
        monkeypatch.setattr(app_paths.sys, "frozen", True)
    unrelated = tmp_path / "cwd"
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)

    for binary in (main, pro):
        monkeypatch.setattr(app_paths.sys, "executable", str(binary))
        assert app_paths.get_install_root() == install
        assert app_paths.get_runtime_data_dir() == install / "ScrephData"
        assert app_paths.get_resource_root() == binary.parent
        assert app_paths.get_resource_file("assets", "icon.ico") == binary.parent / "assets/icon.ico"
    assert not (install / "ScrephData").exists()
    assert not (bundle / "ScrephData").exists()
    assert not (pro_root / "ScrephData").exists()


@pytest.mark.parametrize("resolver", ["get_install_root", "get_resource_root", "get_runtime_data_dir"])
def test_packaged_windows_without_descriptor_fails_without_ancestor_or_cwd_probe(
    monkeypatch, tmp_path, resolver
):
    bundle = tmp_path / "app"
    bundle.mkdir()
    binary = bundle / "screph.exe"
    binary.touch()
    (tmp_path / "screph.exe").touch()
    write_packaged_layout(tmp_path, layout="standalone")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app_paths.sys, "frozen", True)
    monkeypatch.setattr(app_paths.sys, "executable", str(binary))
    with pytest.raises(PackagedLayoutError, match="screph-layout.json"):
        getattr(app_paths, resolver)()


def test_packaged_windows_relative_executable_fails(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "screph.exe").touch()
    write_packaged_layout(tmp_path, layout="standalone")
    monkeypatch.setattr(app_paths.sys, "frozen", True)
    monkeypatch.setattr(app_paths.sys, "executable", "screph.exe")
    with pytest.raises(PackagedLayoutError, match="absolute"):
        app_paths.get_install_root()


def test_explicit_runtime_data_override_keeps_priority(monkeypatch, tmp_path):
    monkeypatch.setattr(app_paths.sys, "frozen", True)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "custom-data"))
    assert app_paths.get_runtime_data_dir() == tmp_path / "custom-data"


@pytest.mark.parametrize("platform", ["linux", "macos"])
@pytest.mark.parametrize("packaged", [False, True])
def test_non_windows_roots_and_data_are_unchanged(monkeypatch, tmp_path, platform, packaged):
    monkeypatch.setattr(app_paths, "current_platform", lambda: platform)
    monkeypatch.setattr(app_paths.sys, "frozen", packaged)
    monkeypatch.setattr(app_paths, "get_project_root", lambda: tmp_path / "source")
    binary = tmp_path / "payload" / "screph"
    binary.parent.mkdir()
    binary.touch()
    monkeypatch.setattr(app_paths.sys, "executable", str(binary))
    expected_root = binary.parent if packaged else tmp_path / "source"
    assert app_paths.get_install_root() == expected_root
    assert app_paths.get_resource_root() == expected_root
    if platform == "linux":
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
        assert app_paths.get_runtime_data_dir() == tmp_path / "xdg/screph"
    else:
        assert app_paths.get_runtime_data_dir() == Path.home() / "Library/Application Support/Screph"
