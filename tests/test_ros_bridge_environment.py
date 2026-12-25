"""Selected RoboStack layout adaptation and actual child/parent isolation."""
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from ros_integration.bridge import environment


@pytest.fixture
def ros_prefix(tmp_path, monkeypatch):
    monkeypatch.setattr(environment, "sys", SimpleNamespace(platform="win32"))
    prefix = tmp_path / "selected ROS"
    prefix.mkdir()
    (prefix / "python.exe").touch()
    (prefix / "conda-meta").mkdir()
    library = prefix / "Library"
    (library / "bin").mkdir(parents=True)
    marker = library / "share" / "ament_index" / "resource_index" / "packages" / "rclpy"
    marker.parent.mkdir(parents=True)
    marker.touch()
    hooks = library / "share" / "ros_environment" / "environment"
    hooks.mkdir(parents=True)
    (hooks / "1.ros_distro.dsv").write_text("set;ROS_DISTRO;jazzy\n", encoding="utf-8")
    (hooks / "1.ros_version.dsv").write_text("set;ROS_VERSION;2\n", encoding="utf-8")
    return prefix


def test_selected_layout_prepares_child_without_parent_mutation(ros_prefix, monkeypatch):
    monkeypatch.setenv("AMENT_PREFIX_PATH", "foreign-prefix")
    monkeypatch.setenv("PATH", "inherited-path")
    monkeypatch.setenv("PYTHONHOME", "foreign-python")
    monkeypatch.setenv("PYTHONPATH", "foreign-modules")
    monkeypatch.setenv("PYTHONNOUSERSITE", "0")
    monkeypatch.setenv("ROS_DISTRO", "foreign-distro")
    monkeypatch.setenv("ROS_VERSION", "1")
    monkeypatch.setenv("ROS_DOMAIN_ID", "91")
    monkeypatch.setenv("RMW_IMPLEMENTATION", "rmw_fastrtps_cpp")
    before = os.environ.copy()
    child = environment.build_child_environment(ros_prefix / "python.exe", domain_id=42)
    assert child["AMENT_PREFIX_PATH"] == str(ros_prefix / "Library")
    assert child["PATH"] == str(ros_prefix / "Library" / "bin") + ";inherited-path"
    assert "PYTHONHOME" not in child and "PYTHONPATH" not in child
    assert child["PYTHONNOUSERSITE"] == "1"
    assert child["ROS_DISTRO"] == "jazzy" and child["ROS_VERSION"] == "2"
    assert child["ROS_DOMAIN_ID"] == "42"
    assert child["RMW_IMPLEMENTATION"] == before["RMW_IMPLEMENTATION"]
    assert os.environ == before


@pytest.mark.parametrize("missing", ["python.exe", "conda-meta", "rclpy"])
def test_partial_layout_preserves_prepared_environment(ros_prefix, missing):
    target = {"python.exe": ros_prefix / "python.exe", "conda-meta": ros_prefix / "conda-meta",
              "rclpy": ros_prefix / "Library/share/ament_index/resource_index/packages/rclpy"}[missing]
    target.rmdir() if target.is_dir() else target.unlink()
    before = os.environ.copy()
    child = environment.build_child_environment(ros_prefix / "python.exe", domain_id=17)
    assert child == {**before, "ROS_DOMAIN_ID": "17"}
    assert os.environ == before


def test_non_windows_preserves_even_matching_layout(ros_prefix, monkeypatch):
    monkeypatch.setattr(environment, "sys", SimpleNamespace(platform="linux"))
    before = os.environ.copy()
    child = environment.build_child_environment(ros_prefix / "python.exe")
    assert child == before and child is not os.environ


def test_nonstandard_executable_is_not_activated(ros_prefix):
    executable = ros_prefix / "other.exe"
    executable.touch()
    assert environment.build_child_environment(executable) == os.environ.copy()


@pytest.mark.parametrize("contents", [
    "set;ROS_DISTRO;$(whoami)\n", "set;ROS_DISTRO;jazzy;extra\n",
    "set;ROS_DISTRO;jazzy\nset;PATH;foreign\n", "source;ROS_DISTRO;jazzy\n",
    "set;OTHER;jazzy\n", "set;ROS_DISTRO;" + "a" * 1100, "\ufffd",
], ids=["shell-expression", "extra-field", "second-command", "source-command",
        "wrong-variable", "oversized", "non-assignment"])
def test_unrecognized_dsv_is_never_interpreted(ros_prefix, monkeypatch, contents):
    monkeypatch.setenv("ROS_DISTRO", "inherited")
    hook = ros_prefix / "Library/share/ros_environment/environment/1.ros_distro.dsv"
    hook.write_text(contents, encoding="utf-8")
    child = environment.build_child_environment(ros_prefix / "python.exe")
    assert child["ROS_DISTRO"] == "inherited"
    assert child["ROS_VERSION"] == "2"


@pytest.mark.parametrize("domain", [-1, 233, True, "1", 1.5])
def test_domain_is_validated_before_environment_creation(domain):
    with pytest.raises(ValueError, match="domain_id"):
        environment.build_child_environment(sys.executable, domain_id=domain)


def test_actual_child_receives_isolated_environment(ros_prefix, monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "must-not-reach-child")
    monkeypatch.setenv("PYTHONPATH", "must-not-reach-child")
    monkeypatch.setenv("ROS_DOMAIN_ID", "91")
    before = os.environ.copy()
    child = environment.build_child_environment(ros_prefix / "python.exe", domain_id=42)
    # The layout fixture is not a runnable Python; probe the produced environment
    # with the real project interpreter, without importing ROS or altering it.
    keys = ["PYTHONHOME", "PYTHONPATH", "PYTHONNOUSERSITE", "AMENT_PREFIX_PATH", "ROS_DOMAIN_ID"]
    code = ("import json,os,site; print(json.dumps({'env':{k:os.environ.get(k) for k in "
            + repr(keys) + "},'user_site':site.ENABLE_USER_SITE}))")
    completed = subprocess.run([sys.executable, "-c", code], env=child, text=True,
                               capture_output=True, timeout=15, check=True)
    result = json.loads(completed.stdout)
    assert result["env"] == {key: child.get(key) for key in keys}
    assert result["user_site"] is False
    assert os.environ == before
