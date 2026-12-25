"""Portable UAV evidence refs: real loader and filesystem, without a Qt host."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path, PurePosixPath
import shutil

import pytest

from screen_selector.cv.uav.stored_run_loader import (
    read_run_json_artifact,
    read_run_jsonl_artifact,
    resolve_stored_run_artifact_path,
    root_relative_run_artifact_ref,
)


RUN_REF = "runs/run_1/run.json"


def _payload(ref: str) -> dict:
    return {"artifact_refs": {"evidence": ref}}


@pytest.fixture
def store_root(tmp_path: Path) -> Path:
    root = tmp_path / "store"
    contents = {
        RUN_REF: "{}",
        "runs/run_1/artifacts/report.json": '{"kind": "report"}',
        "telemetry/run_1.json": '{"kind": "telemetry"}',
        "inputs/run_1.jsonl": '{"frame_id": "frame_1"}\n\n{"frame_id": "frame_2"}\n',
    }
    for ref, content in contents.items():
        path = root / ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("run_ref", "ref", "expected"),
    [
        (RUN_REF, "artifacts/report.json", "runs/run_1/artifacts/report.json"),
        (RUN_REF, "./artifacts/../artifacts/report.json", "runs/run_1/artifacts/report.json"),
        (RUN_REF, "../../telemetry/run_1.json", "telemetry/run_1.json"),
        (RUN_REF, "../../inputs/run_1.jsonl", "inputs/run_1.jsonl"),
        (r"runs\run_1\run.json", r"..\..\telemetry\run_1.json", "telemetry/run_1.json"),
    ],
)
def test_reader_and_portable_ref_resolve_the_same_artifact(
    store_root: Path, run_ref: str, ref: str, expected: str
) -> None:
    payload = _payload(ref)
    before = deepcopy(payload)
    projected = root_relative_run_artifact_ref(payload, "evidence", run_ref)
    assert projected == expected
    assert ".." not in PurePosixPath(projected).parts
    assert not PurePosixPath(projected).is_absolute()
    resolved = resolve_stored_run_artifact_path(store_root, run_ref, ref)
    assert resolved == (store_root / projected).resolve()
    assert payload == before


def test_json_and_jsonl_readers_survive_store_relocation(
    store_root: Path, tmp_path: Path
) -> None:
    moved = tmp_path / "moved_store"
    shutil.copytree(store_root, moved)
    shutil.rmtree(store_root)
    assert read_run_json_artifact(
        moved, RUN_REF, _payload("../../telemetry/run_1.json"), "evidence"
    ) == {"kind": "telemetry"}
    assert read_run_jsonl_artifact(
        moved, RUN_REF, _payload(r"..\..\inputs\run_1.jsonl"), "evidence"
    ) == [{"frame_id": "frame_1"}, {"frame_id": "frame_2"}]


@pytest.mark.parametrize(
    "ref",
    [
        "/absolute/artifact.json",
        r"C:\store\artifact.json",
        "C:artifact.json",
        r"\store\artifact.json",
        r"\\server\share\artifact.json",
        "https://example.invalid/artifact.json",
        "artifacts/report.json:stream",
        "artifacts/bad\0name.json",
        "../../../outside.json",
        "../../../store/telemetry/run_1.json",
    ],
)
def test_invalid_artifact_ref_is_rejected_by_reader_and_projection(
    store_root: Path, ref: str
) -> None:
    with pytest.raises(ValueError):
        resolve_stored_run_artifact_path(store_root, RUN_REF, ref)
    with pytest.raises(ValueError):
        root_relative_run_artifact_ref(_payload(ref), "evidence", RUN_REF)


@pytest.mark.parametrize(
    "run_ref",
    ["../outside/run.json", r"C:\store\run.json", "C:run.json", r"\run.json", "."],
)
def test_invalid_run_ref_cannot_be_hidden_by_a_valid_artifact_ref(
    store_root: Path, run_ref: str
) -> None:
    with pytest.raises(ValueError):
        resolve_stored_run_artifact_path(store_root, run_ref, "artifacts/report.json")
    with pytest.raises(ValueError):
        root_relative_run_artifact_ref(_payload("artifacts/report.json"), "evidence", run_ref)


@pytest.mark.parametrize("reader", [read_run_json_artifact, read_run_jsonl_artifact])
@pytest.mark.parametrize("absolute_field", ["run", "artifact"])
def test_absolute_in_root_refs_fail_before_file_read(
    store_root: Path, monkeypatch: pytest.MonkeyPatch, reader, absolute_field: str
) -> None:
    run_ref = str(store_root / RUN_REF) if absolute_field == "run" else RUN_REF
    ref = (
        str(store_root / "runs/run_1/artifacts/report.json")
        if absolute_field == "artifact"
        else "artifacts/report.json"
    )

    def forbidden_read(*args, **kwargs):
        pytest.fail("invalid ref reached filesystem content read")

    monkeypatch.setattr(Path, "read_text", forbidden_read)
    with pytest.raises(ValueError):
        reader(store_root, run_ref, _payload(ref), "evidence")


def test_absent_optional_artifact_stays_absent(store_root: Path) -> None:
    assert read_run_json_artifact(store_root, RUN_REF, {}, "missing") == {}
    assert read_run_jsonl_artifact(store_root, RUN_REF, {}, "missing") == []
    assert root_relative_run_artifact_ref({}, "missing", RUN_REF) == ""


def test_root_relative_projection_without_run_does_not_invent_a_run() -> None:
    assert root_relative_run_artifact_ref(
        _payload(r"telemetry\run_1.json"), "evidence", ""
    ) == "telemetry/run_1.json"
    with pytest.raises(ValueError):
        root_relative_run_artifact_ref(_payload("../outside.json"), "evidence", "")


def test_reader_requires_run_ref(store_root: Path) -> None:
    with pytest.raises(ValueError):
        resolve_stored_run_artifact_path(store_root, "", "telemetry/run_1.json")


@pytest.mark.parametrize("ref", ["artifacts/missing.json", "artifacts"])
def test_missing_file_or_directory_is_not_an_artifact(store_root: Path, ref: str) -> None:
    with pytest.raises(FileNotFoundError):
        resolve_stored_run_artifact_path(store_root, RUN_REF, ref)


@pytest.mark.parametrize("reader", [read_run_json_artifact, read_run_jsonl_artifact])
def test_json_object_shape_validation_is_preserved(store_root: Path, reader) -> None:
    path = store_root / "runs/run_1/artifacts/report.json"
    path.write_text("[]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must be.*object"):
        reader(store_root, RUN_REF, _payload("artifacts/report.json"), "evidence")


def _symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"filesystem symlink capability is unavailable: {exc}")


def test_artifact_symlink_cannot_leave_store(store_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    _symlink(store_root / "runs/run_1/artifacts/link.json", outside)
    with pytest.raises(ValueError, match="escapes artifact root"):
        resolve_stored_run_artifact_path(store_root, RUN_REF, "artifacts/link.json")


def test_run_symlink_outside_cannot_reenter_through_artifact(
    store_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "run.json").write_text("{}", encoding="utf-8")
    _symlink(store_root / "runs/alias", outside, directory=True)
    with pytest.raises(ValueError, match="escapes artifact root"):
        resolve_stored_run_artifact_path(
            store_root, "runs/alias/run.json", "../store/telemetry/run_1.json"
        )


def test_symlink_cannot_make_read_and_projected_ref_name_different_files(
    store_root: Path,
) -> None:
    alias = store_root / "runs/alias.json"
    _symlink(alias, store_root / RUN_REF)
    with pytest.raises(ValueError, match="ambiguous through symlinks"):
        resolve_stored_run_artifact_path(
            store_root, "runs/alias.json", "artifacts/report.json"
        )


def test_in_root_artifact_symlink_is_still_supported(store_root: Path) -> None:
    target = store_root / "telemetry/run_1.json"
    _symlink(store_root / "runs/run_1/artifacts/link.json", target)
    assert resolve_stored_run_artifact_path(
        store_root, RUN_REF, "artifacts/link.json"
    ) == target.resolve()
