from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from screen_selector.selector.application import project_save_flow_service
from screen_selector.selector.application import project_script_service
from screen_selector.selector.application.save_profile_service import (
    get_default_save_profile,
)

from screen_selector.selector.persistence.result_project_adapter import (
    _recover_result_transactions,
    RESULT_PROJECT_JSON_ROLE,
    SOURCE_PROJECT_DIR_NAME,
    declared_result_source_files,
    migrate_existing_project,
    paths_for_result_project,
    rebuild_result_project,
    resolve_result_project_source,
    ResultSourceFile,
    update_source_save_profile,
)


@pytest.mark.parametrize("failure_move", range(1, 6))
@pytest.mark.parametrize("crash", [False, True])
def test_result_transaction_recovers_each_backup_and_publication(
    tmp_path, monkeypatch, failure_move, crash
):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text("{}", encoding="utf-8")
    source = paths.source_root / "main.py"
    source.write_text("old", encoding="utf-8")
    rebuild_result_project(paths, source_files=[source], language_code="en_US")
    source.write_text("new", encoding="utf-8")
    added = paths.source_root / "extra.py"
    added.write_text("new extra", encoding="utf-8")
    previous = paths.result_project_path.read_bytes()
    original = Path.replace
    moves = 0

    def fail_move(path, destination):
        nonlocal moves
        if path.parent.name == "staged" or Path(destination).parent.name == "backup":
            moves += 1
            if moves == failure_move:
                raise SystemExit("crash") if crash else PermissionError("locked")
        return original(path, destination)

    # Staging the descriptor, then four backup/publication moves.
    another = paths.source_root / "other.py"
    another.write_text("other", encoding="utf-8")
    with monkeypatch.context() as patcher:
        patcher.setattr(Path, "replace", fail_move)
        with pytest.raises((SystemExit, PermissionError)):
            rebuild_result_project(
                paths, source_files=[source, added, another], language_code="en_US"
            )
    _recover_result_transactions(paths.result_root)
    _recover_result_transactions(paths.result_root)
    assert (paths.result_root / "main.py").read_text(encoding="utf-8") == "old"
    assert paths.result_project_path.read_bytes() == previous
    assert not (paths.result_root / "extra.py").exists()
    assert not (paths.result_root / "other.py").exists()
    assert not list(paths.result_root.glob(".screph-result-txn-*"))


def test_result_recovery_retains_backup_on_conflict_and_rollback_failure(
    tmp_path, monkeypatch
):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text("{}", encoding="utf-8")
    source = paths.source_root / "main.py"
    source.write_text("old", encoding="utf-8")
    rebuild_result_project(paths, source_files=[source], language_code="en_US")
    source.write_text("new", encoding="utf-8")
    original = Path.replace

    def fail_publication_and_rollback(path, destination):
        if path.name == "main.py" and path.parent.name in {"staged", "backup"}:
            raise PermissionError("locked")
        return original(path, destination)

    with monkeypatch.context() as patcher:
        patcher.setattr(Path, "replace", fail_publication_and_rollback)
        with pytest.raises(PermissionError):
            rebuild_result_project(paths, source_files=[source], language_code="en_US")
    (transaction,) = paths.result_root.glob(".screph-result-txn-*")
    assert (transaction / "backup/main.py").read_text(encoding="utf-8") == "old"
    target = paths.result_root / "main.py"
    target.write_text("external", encoding="utf-8")
    with pytest.raises(ValueError, match="conflict"):
        _recover_result_transactions(paths.result_root)
    assert target.read_text(encoding="utf-8") == "external"
    assert (transaction / "backup/main.py").exists()
    target.unlink()
    _recover_result_transactions(paths.result_root)
    assert target.read_text(encoding="utf-8") == "old"


def test_result_ownership_preserves_edits_and_unowned_collisions(tmp_path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text("{}", encoding="utf-8")
    source = paths.source_root / "main.py"
    source.write_text("generated", encoding="utf-8")
    rebuild_result_project(paths, source_files=[source], language_code="en_US")
    target = paths.result_root / "main.py"
    target.write_text("edited", encoding="utf-8")
    other = paths.source_root / "other.py"
    other.write_text("generated other", encoding="utf-8")
    (paths.result_root / "other.py").write_text("foreign", encoding="utf-8")
    receipt = rebuild_result_project(
        paths, source_files=[source, other], language_code="en_US"
    )
    assert {change.path for change in receipt.conflicts} == {"main.py", "other.py"}
    rebuild_result_project(paths, language_code="en_US")
    assert target.read_text(encoding="utf-8") == "edited"
    assert (paths.result_root / "other.py").read_text(encoding="utf-8") == "foreign"


from screen_selector.selector.persistence import project_package_reader
from screen_selector.selector.persistence.save_strategies import (
    SaveContext,
    ScrephCvSaveStrategy,
)
from screen_selector.selector.persistence.project_package_reader import (
    ProjectPackageReader,
)


def test_result_resave_preserves_runtime_reports_beside_canonical_artifacts(tmp_path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    canonical = paths.source_root / "demo_artifacts" / "source.txt"
    canonical.parent.mkdir()
    canonical.write_text("canonical", encoding="utf-8")
    rebuild_result_project(paths, source_files=(), language_code="en_US")
    report = paths.result_root / "demo_artifacts" / "runtime" / "reports" / "run.json"
    report.parent.mkdir(parents=True)
    report.write_text('{"status":"completed"}', encoding="utf-8")
    migrate_existing_project(paths, language_code="en_US")
    assert canonical.read_text(encoding="utf-8") == "canonical"
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "completed"


def test_rebuild_uses_marked_source_and_preserves_venv_and_user_files(tmp_path: Path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text(
        '{"json_role":"canonical_project"}', encoding="utf-8"
    )
    (paths.source_root / "main.py").write_text("print('one')\n", encoding="utf-8")
    venv_marker = paths.result_root / ".venv" / "pyvenv.cfg"
    venv_marker.parent.mkdir()
    venv_marker.write_text("home=test\n", encoding="utf-8")
    user_file = paths.result_root / "notes.txt"
    user_file.write_text("keep", encoding="utf-8")

    rebuild_result_project(
        paths,
        source_files=declared_result_source_files(paths),
        language_code="en_US",
    )
    migrate_existing_project(paths, language_code="en_US")

    descriptor = json.loads(paths.result_project_path.read_text(encoding="utf-8"))
    assert descriptor["json_role"] == RESULT_PROJECT_JSON_ROLE
    assert descriptor["source_project_ref"] == f"{SOURCE_PROJECT_DIR_NAME}/demo.json"
    assert (paths.result_root / "main.py").read_text(
        encoding="utf-8"
    ) == "print('one')\n"
    assert venv_marker.read_text(encoding="utf-8") == "home=test\n"
    assert user_file.read_text(encoding="utf-8") == "keep"


def test_declared_generated_main_source_map_is_delivered_and_other_screph_paths_are_rejected(tmp_path: Path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    (paths.source_root / "main.py").write_text("print('generated')\n", encoding="utf-8")
    source_map = paths.source_root / ".screph" / "source_maps" / "main.py.json"
    source_map.parent.mkdir(parents=True)
    source_map.write_text('{"json_role":"screph_generated_main_source_map"}\n', encoding="utf-8")
    declared = declared_result_source_files(paths)
    map_source = next(item for item in declared if isinstance(item, ResultSourceFile)
                      and item.target_ref == ".screph/source_maps/main.py.json")
    assert map_source.expected_sha256
    rebuild_result_project(paths, source_files=declared, language_code="en_US")
    assert (paths.result_root / map_source.target_ref).read_bytes() == source_map.read_bytes()
    unsafe = ResultSourceFile(source_map, ".screph/source_maps/../other.json", map_source.expected_sha256)
    with pytest.raises(ValueError, match="Unsafe managed result path"):
        rebuild_result_project(paths, source_files=(unsafe,), language_code="en_US")


@pytest.mark.parametrize(
    ("language_code", "expected_notice"),
    (
        ("ru_RU", "канонические данные"),
        ("en_US", "canonical project data"),
        ("zh_CN", "规范数据"),
    ),
)
def test_source_project_marker_uses_the_selected_language(
    tmp_path: Path,
    language_code: str,
    expected_notice: str,
):
    paths = paths_for_result_project(tmp_path / language_code, "demo")
    migrate_existing_project(paths, language_code=language_code)

    marker = json.loads(
        (paths.source_root / "SOURCE_PROJECT.json").read_text(encoding="utf-8")
    )
    assert marker["language"] == language_code
    assert expected_notice in marker["notice"]


def test_screph_cv_strategy_copies_guide_into_result_project(
    tmp_path: Path,
):
    guide = tmp_path / "bundled" / "AGENT_INSTRUCTIONS.general.en_US.md"
    guide.parent.mkdir()
    guide.write_text("# Screph CV guide\n", encoding="utf-8")

    paths = paths_for_result_project(tmp_path / "general_project", "general_project")
    paths.result_root.mkdir(parents=True)
    legacy_guide = paths.result_root / "LLM_SCREPH_CV_GUIDE.md"
    legacy_guide.write_text("legacy\n", encoding="utf-8")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text(
        '{"json_role":"canonical_project"}',
        encoding="utf-8",
    )

    class _Handler:
        @staticmethod
        def _copy_guide(
            project_dir: str,
            guide_path: str,
            output_name: str | None = None,
        ) -> None:
            project_script_service.copy_guide(
                project_dir,
                guide_path,
                output_name,
            )

    context = SaveContext(
        project_dir=str(paths.source_root),
        project_name="general_project",
        json_path=str(paths.source_project_path),
        elements=[],
        agent_guide_path=str(guide),
        language_code="en_US",
    )

    assert ScrephCvSaveStrategy().prepare_project(context, _Handler()) is True
    rebuild_result_project(
        paths,
        source_files=declared_result_source_files(paths),
        language_code="en_US",
    )

    result_guide = paths.result_root / "AGENT_INSTRUCTIONS.md"
    assert result_guide.read_text(encoding="utf-8") == "# Screph CV guide\n"
    assert legacy_guide.read_text(encoding="utf-8") == "legacy\n"
    assert not (paths.source_root / legacy_guide.name).exists()


@pytest.mark.parametrize("user_modified", [False, True])
def test_instruction_rename_obeys_existing_generated_file_ownership(tmp_path: Path, user_modified):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text("{}", encoding="utf-8")
    previous = paths.source_root / "AGENT_GUIDE.md"
    previous.write_text("generated previous instructions", encoding="utf-8")
    rebuild_result_project(paths, source_files=(previous,), language_code="en_US")
    old_working_file = paths.result_root / previous.name
    if user_modified:
        old_working_file.write_text("user instructions", encoding="utf-8")
    current = paths.source_root / "AGENT_INSTRUCTIONS.md"
    current.write_text("new instructions", encoding="utf-8")
    rebuild_result_project(paths, source_files=(current,), language_code="en_US")
    assert (paths.result_root / current.name).read_text(encoding="utf-8") == "new instructions"
    if user_modified:
        assert old_working_file.read_text(encoding="utf-8") == "user instructions"
    else:
        assert not old_working_file.exists()


def test_rebuild_removes_only_previously_managed_files(tmp_path: Path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text("{}", encoding="utf-8")
    source_main = paths.source_root / "main.py"
    source_main.write_text("old\n", encoding="utf-8")
    rebuild_result_project(
        paths,
        source_files=(source_main,),
        language_code="en_US",
    )
    source_main.unlink()

    rebuild_result_project(paths, language_code="en_US")

    assert not (paths.result_root / "main.py").exists()
    assert paths.result_project_path.exists()


def test_result_settings_update_the_saved_source_before_rebuild(tmp_path: Path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text(
        '{"json_role":"canonical_project","save_profile":{}}',
        encoding="utf-8",
    )
    profile = {"result_project": {"python_environment": {"enabled": False}}}

    update_source_save_profile(paths, profile)
    rebuild_result_project(paths, language_code="en_US")

    source = json.loads(paths.source_project_path.read_text(encoding="utf-8"))
    assert source["save_profile"] == profile


def test_existing_result_profile_is_applied_by_source_rebuild(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text(
        '{"json_role":"canonical_project","save_profile":{},"artifact_root":"demo_artifacts",'
        '"project_info":{"project_id":"00000000-0000-0000-0000-000000000001","name":"demo"}}',
        encoding="utf-8",
    )
    (paths.source_root / "main.py").write_text(
        "from pathlib import Path\nPROJECT_PATH = Path(__file__).with_name('demo.json')\nprint('source')\n",
        encoding="utf-8",
    )
    rebuild_result_project(
        paths,
        source_files=declared_result_source_files(paths),
        language_code="en_US",
    )
    controller = SimpleNamespace(
        current_project_file_path=str(paths.result_project_path),
        current_project_name="demo",
    )
    from screen_selector.cv.delivery_contracts import CVDeliveryProfile

    controller.data_manager = SimpleNamespace(
        current_project_id="00000000-0000-0000-0000-000000000001",
        current_platform_target={},
        cv_delivery_state=SimpleNamespace(profile=CVDeliveryProfile()),
        get_current_cv_delivery_profile=lambda: CVDeliveryProfile().to_dict(),
    )
    (paths.result_root / "main.py").write_text("print('user')\n", encoding="utf-8")
    status_messages = []
    selected_guide = tmp_path / "selected-guide.md"
    selected_guide.write_text("# selected guide\n", encoding="utf-8")

    def _copy_guide(project_dir, guide_path, output_name=None):
        source = Path(guide_path)
        (Path(project_dir) / (output_name or source.name)).write_bytes(
            source.read_bytes()
        )

    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(
            canvas_controller=controller,
            update_status_bar=status_messages.append,
            settings_manager=SimpleNamespace(
                get_setting=lambda _key, default=None, **_kwargs: default,
            ),
            translation_manager=SimpleNamespace(
                get_current_language=lambda: "en_US",
            ),
        ),
        _current_program_mode=lambda: "gui_automation",
        _copy_guide=_copy_guide,
    )
    monkeypatch.setattr(
        project_save_flow_service,
        "_agent_guide_path_for_save",
        lambda *_args, **_kwargs: str(selected_guide),
    )
    monkeypatch.setattr(
        project_save_flow_service,
        "_build_agent_documents_after_save",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        project_save_flow_service,
        "_prepare_python_environment_after_save",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        project_save_flow_service.notifications,
        "critical",
        lambda _parent, _title, text, *_args, **_kwargs: pytest.fail(text),
    )
    monkeypatch.setattr(
        project_save_flow_service,
        "resolve_code_tool_workspace_dir",
        lambda _handler, project_dir: project_dir,
    )

    assert project_save_flow_service.rebuild_existing_result_project(
        handler,
        get_default_save_profile(),
    )
    source = json.loads(paths.source_project_path.read_text(encoding="utf-8"))
    assert "result_project" in source["save_profile"]
    assert (paths.result_root / "main.py").read_text(encoding="utf-8") == (
        "print('user')\n"
    )
    assert any("main.py" in message for message in status_messages)
    assert (paths.result_root / "AGENT_INSTRUCTIONS.md").read_text(
        encoding="utf-8"
    ) == "# selected guide\n"


def test_source_project_entry_resolves_back_to_result_root(tmp_path: Path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text("{}", encoding="utf-8")
    controller = SimpleNamespace(
        current_project_file_path=str(paths.source_project_path),
        current_project_name="demo",
        data_manager=None,
    )
    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(canvas_controller=controller),
    )

    assert project_save_flow_service.get_current_project_base_dir(handler) == str(
        paths.result_root
    )
    assert project_save_flow_service._resolve_save_location_for_profile(
        handler,
        get_default_save_profile(),
        default_project_dir=str(tmp_path),
        default_project_name="demo",
    ) == (
        str(paths.result_root),
        "demo",
        str(paths.result_project_path),
    )


def test_migration_moves_canonical_and_artifacts_but_never_venv(tmp_path: Path):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    paths.result_root.mkdir(parents=True)
    paths.result_project_path.write_text(
        '{"json_role":"canonical_project"}', encoding="utf-8"
    )
    artifact = paths.result_root / "demo_artifacts" / "value.json"
    artifact.parent.mkdir()
    artifact.write_text("{}", encoding="utf-8")
    venv_marker = paths.result_root / ".venv" / "pyvenv.cfg"
    venv_marker.parent.mkdir()
    venv_marker.write_text("keep", encoding="utf-8")

    migrate_existing_project(paths, language_code="en_US")

    assert paths.source_project_path.exists()
    assert (paths.source_root / "demo_artifacts" / "value.json").exists()
    assert venv_marker.exists()


@pytest.mark.parametrize(
    "unsafe_ref",
    ("../demo.json", "C:/secret.json", "/secret.json", "https://example.test/a.json"),
)
def test_result_descriptor_rejects_unsafe_source_refs(tmp_path: Path, unsafe_ref: str):
    descriptor = tmp_path / "demo.json"
    descriptor.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        resolve_result_project_source(
            descriptor,
            {"json_role": RESULT_PROJECT_JSON_ROLE, "source_project_ref": unsafe_ref},
        )


def test_project_reader_opens_canonical_source_from_result_descriptor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    paths = paths_for_result_project(tmp_path / "demo", "demo")
    migrate_existing_project(paths, language_code="en_US")
    paths.source_project_path.write_text(
        json.dumps(
            {
                "json_role": "canonical_project",
                "artifact_root": "demo_artifacts",
                "gui_elements": [],
                "edges": [],
            }
        ),
        encoding="utf-8",
    )
    rebuild_result_project(paths, language_code="en_US")
    monkeypatch.setattr(
        ProjectPackageReader,
        "_project_schema_validation_error",
        staticmethod(lambda _payload: ""),
    )
    monkeypatch.setattr(
        project_package_reader,
        "validate_feature_payloads_schema",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        project_package_reader,
        "validate_current_project_geometry_payloads",
        lambda *_args, **_kwargs: [],
    )

    result = ProjectPackageReader().read(str(paths.result_project_path))

    assert result.ok
    assert result.entry_project_path == str(paths.result_project_path)
    assert result.canonical_project_path == str(paths.source_project_path)
    assert result.project_dir == str(paths.source_root)
