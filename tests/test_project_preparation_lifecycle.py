from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from screen_selector.selector.persistence import (
    project_python_environment_adapter as env,
)
from screen_selector.selector.persistence.project_job import (
    cancel_token,
    check_cancelled,
    ProjectJobCancelled,
)


def _profile(manager):
    return dict(
        enabled=True,
        manager=manager,
        create_pyproject=True,
        create_requirements=True,
        sync_dependencies=True,
        allow_network=False,
        include_target_dependencies=False,
        include_ml_dependencies=False,
        setup_timeout_seconds=90,
    )


@pytest.mark.parametrize("manager", ["venv", "uv"])
def test_offline_dependency_add_remove_and_failed_upgrade_preserve_active_environment(
    tmp_path, manager
):
    uv = shutil.which("uv")
    if manager == "uv" and uv is None:
        pytest.skip("uv is not installed")
    root = tmp_path / "projects" / "demo"
    root.mkdir(parents=True)
    wheel = tmp_path / "screph_probe_dep-1.0-py3-none-any.whl"
    metadata = "screph_probe_dep-1.0.dist-info"
    files = {
        "screph_probe_dep.py": 'def main():\n    print("probe-ready")\n',
        f"{metadata}/METADATA": "Metadata-Version: 2.1\nName: screph-probe-dep\nVersion: 1.0\n",
        f"{metadata}/WHEEL": "Wheel-Version: 1.0\nGenerator: screph-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{metadata}/entry_points.txt": "[console_scripts]\nscreph-project-probe = screph_probe_dep:main\n",
    }
    files[f"{metadata}/RECORD"] = (
        "".join(f"{name},,\n" for name in files) + f"{metadata}/RECORD,,\n"
    )
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    arguments = dict(
        project_dir=root,
        workspace_root=root.parent,
        project_name="demo",
        project_target="internal",
        profile=_profile(manager),
        language_code="en_US",
        bootstrap_python=sys.executable,
        uv_executable=uv if manager == "uv" else None,
    )
    initial = env.prepare_project_python_environment(**arguments)
    assert initial.status == "ready", initial.message
    pyproject = root / "pyproject.toml"
    original = pyproject.read_text("utf-8")
    dependency = f"screph-probe-dep @ {wheel.as_uri()}"
    pyproject.write_text(
        original.replace(
            "dependencies = [", f"dependencies = [\n    {json.dumps(dependency)},"
        )
        + '\n[tool.example]\nkeep = "user data"\n',
        "utf-8",
    )
    assert not env.load_project_python_environment(root).ready
    added = env.prepare_project_python_environment(**arguments)
    assert added.status == "ready", added.message
    assert initial.local_environment_path != added.local_environment_path
    assert initial.local_environment_path.is_dir()
    assert 'keep = "user data"' in pyproject.read_text("utf-8")
    command = added.local_environment_path / (
        "Scripts/screph-project-probe.exe"
        if os.name == "nt"
        else "bin/screph-project-probe"
    )
    assert (
        subprocess.check_output([str(command)], text=True, timeout=15).strip()
        == "probe-ready"
    )
    assert "screph-probe-dep==1.0" in (root / "requirements.txt").read_text("utf-8")
    repeated = env.prepare_project_python_environment(**arguments)
    assert repeated.local_environment_path == added.local_environment_path
    # A failed new preparation cannot select its incomplete candidate.
    pyproject.write_text(
        original.replace(
            "dependencies = [",
            'dependencies = [\n    "screph-nonexistent-offline-package==1",',
        ),
        "utf-8",
    )
    failed = env.prepare_project_python_environment(**arguments)
    assert failed.status == "failed"
    assert not env.load_project_python_environment(root).ready
    assert command.is_file()
    assert (
        subprocess.check_output([str(command)], text=True, timeout=15).strip()
        == "probe-ready"
    )
    pyproject.write_text(original, "utf-8")
    removed = env.prepare_project_python_environment(**arguments)
    assert removed.status == "ready", removed.message
    assert "screph-probe-dep" not in (root / "requirements.txt").read_text("utf-8")
    python = env.project_python_command_for_path(root / "main.py")[0]
    assert (
        subprocess.check_output(
            [
                python,
                "-I",
                "-c",
                "import importlib.util;print(importlib.util.find_spec('screph_probe_dep'))",
            ],
            text=True,
            timeout=15,
        ).strip()
        == "None"
    )
    if manager == "uv":
        assert "screph-probe-dep" not in (root / "uv.lock").read_text("utf-8")


def test_dependency_metadata_preserves_comments_and_rejects_edited_exports(tmp_path):
    profile = env._normalize_profile(_profile("venv"))
    pyproject = tmp_path / "pyproject.toml"
    original = (
        env._MANAGED_MARKER
        + '\n[project]\ndependencies = ["click>=8"]\nrequires-python = ">=3.9" # user comment\n[tool.user]\nkeep = true\n'
    )
    pyproject.write_text(original, "utf-8")
    probe = env._PythonProbe(
        Path(sys.executable), "3.12.10", 3, 12, sys.base_prefix, "explicit"
    )
    dependencies, owned = env._prepare_pyproject(
        project_root=tmp_path,
        project_name="demo",
        project_target="internal",
        profile=profile,
        python_probe=probe,
        diagnostics=[],
        language_code="en_US",
    )
    assert owned and dependencies == ("click>=8",)
    assert pyproject.read_text("utf-8") == original.replace('">=3.9"', '"==3.12.10"')
    env._prepare_requirements(
        project_root=tmp_path,
        profile=profile,
        dependencies=dependencies,
        previous_contract=None,
        language_code="en_US",
    )
    baseline = {
        "dependencies": {"requirements_managed": True},
        "integrity": env._dependency_file_integrity(tmp_path),
    }
    requirements = tmp_path / "requirements.txt"
    changed = requirements.read_bytes() + b"# user explanation\n"
    requirements.write_bytes(changed)
    with pytest.raises(env.ProjectPythonEnvironmentError, match="changed"):
        env._prepare_requirements(
            project_root=tmp_path,
            profile=profile,
            dependencies=dependencies,
            previous_contract=baseline,
            language_code="en_US",
        )
    assert requirements.read_bytes() == changed


def test_temporal_recovery_keeps_foreign_edits_and_can_resume(tmp_path):
    from screen_selector.selector.persistence.material_sidecar_transaction import (
        publish_temporal_material,
        recover_temporal_material,
    )
    from screen_selector.selector.application.temporal_markup_service import (
        temporal_markup_path,
    )

    project, canonical_tmp = tmp_path / "demo.json", tmp_path / "new.json"
    project.write_bytes(b'{"revision":1}')
    canonical_tmp.write_bytes(b'{"revision":2}')

    def material(revision):
        return json.dumps(
            {
                "schema_version": 2,
                "json_role": "selector_temporal_markup",
                "revision": revision,
                "tracks": [],
                "keyframes": [],
            }
        ).encode("utf-8")

    before, after = material(1), material(2)
    target = temporal_markup_path(project)
    target.write_bytes(before)
    publish_temporal_material(project, canonical_tmp, after)
    target.write_bytes(b"foreign edit")
    with pytest.raises(ValueError, match="conflict"):
        recover_temporal_material(project)
    assert list(tmp_path.glob("*.backup")) or list(tmp_path.glob(".*.backup"))
    assert target.read_bytes() == b"foreign edit"
    target.write_bytes(after)
    recover_temporal_material(project)
    recover_temporal_material(project)
    assert target.read_bytes() == before
    publish_temporal_material(project, canonical_tmp, after)
    canonical_tmp.replace(project)
    recover_temporal_material(project)
    assert target.read_bytes() == after


def test_background_job_keeps_gui_responsive_and_cancels(qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog
    from screen_selector.selector.application.project_job_runner import run_project_job

    gui_thread = threading.get_ident()
    ticks = []
    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.append(True))
    timer.start()

    def work():
        assert threading.get_ident() != gui_thread
        while True:
            check_cancelled()
            time.sleep(0.01)

    def cancel():
        for widget in QApplication.topLevelWidgets():
            if isinstance(widget, QProgressDialog):
                widget.canceled.emit()

    QTimer.singleShot(100, cancel)
    with pytest.raises(ProjectJobCancelled):
        run_project_job(work, label="Test project preparation")
    timer.stop()
    assert ticks


def test_job_survives_active_notification_being_destroyed(qtbot, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QWidget
    from shiboken6 import isValid
    from ui_common import notifications
    from screen_selector.selector.application.project_job_runner import run_project_job

    owner = QWidget()
    qtbot.addWidget(owner)
    message = notifications.information(owner, "Saved", "Project saved")
    monkeypatch.setattr(QApplication, "activeWindow", lambda: message)
    released = threading.Event()
    message.destroyed.connect(lambda: released.set())
    QTimer.singleShot(0, message.close)

    def work():
        assert released.wait(2), "Notification did not close while the job was running"
        return "prepared"

    assert run_project_job(work, label="Preparing") == "prepared"
    assert not isValid(message)


def test_cancellation_stops_owned_package_process(tmp_path):
    token = threading.Event()
    context = cancel_token.set(token)
    timer = threading.Timer(0.4, token.set)
    timer.start()
    try:
        with pytest.raises(ProjectJobCancelled):
            env._run_checked(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                cwd=tmp_path,
                env=os.environ.copy(),
                timeout=40,
                label="cancel test",
            )
    finally:
        cancel_token.reset(context)
        timer.cancel()


def test_project_inventory_has_no_cleanup_authority(tmp_path):
    from data_privacy_center.providers.project import build_project_data_provider
    from data_privacy_center.contracts import CleanupCapability, InventoryRequest
    from screen_selector.selector.persistence.result_project_adapter import (
        paths_for_result_project,
        migrate_existing_project,
        rebuild_result_project,
    )
    from jsonschema import validate

    paths = paths_for_result_project(tmp_path / "project", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text('{"project_info":{"name":"Demo"}}', "utf-8")
    rebuild_result_project(paths, language_code="en_US")
    manifest = json.loads((paths.result_root / ".screph-result.json").read_bytes())
    schema = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "schemas/screph-result-ownership-2.0.0.schema.json"
        ).read_bytes()
    )
    validate(manifest, schema)
    retained = paths.result_root / ".screph/environments/retained/marker.txt"
    retained.parent.mkdir(parents=True)
    retained.write_text("active run", "utf-8")
    provider = build_project_data_provider(
        [paths.result_project_path, paths.source_project_path]
    )
    assert len(provider.descriptors()) == 2
    assert all(
        item.cleanup_capability == CleanupCapability.INVENTORY_ONLY
        for item in provider.descriptors()
    )
    snapshots = provider.inventory(InventoryRequest())
    assert snapshots
    assert retained.read_text("utf-8") == "active run"
