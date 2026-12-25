from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from learning_data import (
    require_valid_annotation_head,
    require_valid_annotation_revision,
    require_valid_dataset_catalog,
    require_valid_dataset_version,
)
from project_core import (
    AdvisoryFileLock,
    ArtifactPathError,
    ArtifactReader,
    ArtifactRecord,
    ArtifactRefError,
    AtomicFileStore,
    AtomicStoreConflictError,
    AtomicStoreRollbackError,
    AtomicStoreRootChangedError,
    AtomicStoreSourceChangedError,
    FILE_COPY_CHUNK_BYTES,
    FilesystemKind,
    ProjectModuleSnapshotContribution,
    LockUnavailableError,
    MAX_ARTIFACT_METADATA_BYTES,
    MAX_LOCK_METADATA_BYTES,
    ProjectLockMetadata,
    ProjectPathService,
    ProjectWriterLock,
    canonical_json_bytes,
    export_frozen_project_snapshot,
    parse_canonical_json_bytes,
    probe_project_filesystem,
    project_lock_path,
    read_lock_metadata,
    require_casefold_unique_refs,
    resolve_artifact_ref,
    validate_artifact_ref,
)
from schemas.contract_validation import contract_schema_errors
from project_core.locking import LOCK_FILE_PREFIX
from project_core.safe_fs import PinnedDirectory
from project_core.filesystem import _project_lock_contender_command


FIXTURE_PATH = Path("tests/fixtures/learning_foundation/contracts_v1.json")


def _fixtures() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _json_validator(require_valid):
    def validate(raw: bytes) -> None:
        payload = json.loads(raw.decode("utf-8"))
        require_valid(payload)

    return validate


@pytest.mark.parametrize(
    "value",
    (
        "CON",
        "datasets/AUX.txt/value.json",
        "datasets/image.",
        "datasets/.../value.json",
        "C:/outside.json",
        "//server/share.json",
        "datasets/../outside.json",
        "datasets\\outside.json",
        ".screph-locks/private.bin",
        ".SCREPH-internal/value.json",
    ),
)
def test_artifact_ref_rejects_nonportable_or_escaping_values(value):
    with pytest.raises(ArtifactRefError):
        validate_artifact_ref(value)


def test_casefold_uniqueness_covers_every_directory_prefix():
    with pytest.raises(ArtifactRefError, match="components collide"):
        require_casefold_unique_refs(("Foo/a.json", "foo/b.json"))


def test_store_rejects_casefold_collisions_for_parent_and_leaf(tmp_path):
    store = AtomicFileStore(tmp_path.resolve() / "store")
    store.create_immutable_bytes("Foo/First.json", b"first")

    with pytest.raises(ArtifactRefError, match="case-insensitively"):
        store.create_immutable_bytes("foo/second.json", b"second")
    with pytest.raises(ArtifactRefError, match="case-insensitively"):
        store.create_immutable_bytes("Foo/first.json", b"collision")
    with pytest.raises(ArtifactRefError, match="case-insensitively"):
        store.read_bytes("foo/First.json")


def test_artifact_ref_schema_uses_the_public_strict_parser():
    head = deepcopy(_fixtures()["annotation_head"])
    head["revision_ref"] = "datasets/CON/revision.json"
    errors = contract_schema_errors(
        "screph-dataset-annotation-head-1.0.0.schema.json",
        head,
    )
    assert any("screph-artifact-ref-v1" in error for error in errors)


def test_artifact_reader_opens_only_existing_roots_without_publication_side_effects(tmp_path):
    root = tmp_path / "artifacts"
    with pytest.raises(FileNotFoundError):
        ArtifactReader(root)
    assert not root.exists()
    root.mkdir()
    data = b'{"published":true}'
    (root / "manifest.json").write_bytes(data)
    reader = ArtifactReader(root)
    assert reader.load_json("manifest.json") == {"published": True}
    assert reader.current_digest("manifest.json") == "sha256:" + hashlib.sha256(data).hexdigest()
    assert reader.has_artifact("manifest.json") and reader.current_digest("missing/a") is None
    with pytest.raises(ArtifactRefError):
        reader.read_bytes("../outside")
    assert not tuple(root.glob("missing")) and not (tmp_path / ".screph-locks").exists()
    assert not hasattr(reader, "write_json")
    root.rename(tmp_path / "old")
    root.mkdir()
    with pytest.raises(AtomicStoreRootChangedError):
        reader.load_json("manifest.json")


def test_missing_artifact_lookup_is_narrow_and_invalid_refs_are_not_hidden(tmp_path):
    store = AtomicFileStore(tmp_path.resolve() / "store")

    assert store.has_artifact("missing/deep/value.bin") is False
    assert store.current_digest("missing/deep/value.bin") is None

    with pytest.raises(ArtifactRefError):
        store.has_artifact("../outside.bin")
    with pytest.raises(ArtifactRefError):
        store.current_digest("../outside.bin")


def test_artifact_store_never_writes_json_that_its_reader_refuses(tmp_path):
    from project_core import ArtifactStore, MAX_CANONICAL_JSON_BYTES

    store = ArtifactStore(tmp_path.resolve() / "store")
    with pytest.raises(ValueError, match="canonical JSON artifact exceeds"):
        store.write_json(
            "oversized.json",
            {"value": "x" * (MAX_CANONICAL_JSON_BYTES + 1)},
        )
    assert store.has_artifact("oversized.json") is False


def test_artifact_store_facade_enforces_bounded_binary_reads(tmp_path):
    from project_core import ArtifactStore

    store = ArtifactStore(tmp_path.resolve() / "store")
    store.write_bytes("payload.bin", b"12345")

    assert store.read_bytes("payload.bin", max_bytes=5) == b"12345"
    with pytest.raises(ValueError, match="artifact exceeds byte limit 4"):
        store.read_bytes("payload.bin", max_bytes=4)


def test_artifact_lookup_rejects_link_like_ancestor_as_topology_change(tmp_path):
    root = tmp_path / "store"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    linked = root / "linked"
    try:
        linked.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlink creation is unavailable: {exc}")

    store = AtomicFileStore(root.resolve())
    with pytest.raises(AtomicStoreRootChangedError, match="topology"):
        store.has_artifact("linked/value.bin")
    with pytest.raises(AtomicStoreRootChangedError, match="topology"):
        store.current_digest("linked/value.bin")


@pytest.mark.parametrize(
    "raw",
    (
        b'{"a":1,"a":2}',
        b'{ "a":1}',
        b'{"a":1}\n',
        b'{"a":1e0}',
        b'\xef\xbb\xbf{"a":1}',
    ),
)
def test_canonical_json_reader_rejects_noncanonical_raw_bytes(raw):
    with pytest.raises(ValueError):
        parse_canonical_json_bytes(raw)


def test_canonical_json_reader_accepts_only_its_exact_writer_bytes():
    payload = {"a": [1, True, None], "z": "value"}
    assert parse_canonical_json_bytes(canonical_json_bytes(payload)) == payload


def test_streaming_immutable_file_publication_is_chunked_and_memory_bounded(
    tmp_path,
    monkeypatch,
):
    source = (tmp_path / "source.bin").resolve()
    payload = b"A" * (FILE_COPY_CHUNK_BYTES * 2 + 173)
    source.write_bytes(payload)
    store = AtomicFileStore((tmp_path / "store").resolve())

    def reject_read_bytes(_path):
        raise AssertionError("streaming publication must not use Path.read_bytes")

    monkeypatch.setattr(Path, "read_bytes", reject_read_bytes)
    record = store.create_immutable_file(
        "datasets/media/source.bin",
        source,
        expected_source_digest=f"sha256:{hashlib.sha256(payload).hexdigest()}",
        media_type="application/octet-stream",
        file_ext="bin",
        producer="test.streaming",
    )

    assert record.size_bytes == len(payload)
    assert record.content_sha256 == f"sha256:{hashlib.sha256(payload).hexdigest()}"
    with store.resolve_ref("datasets/media/source.bin").open("rb") as stream:
        assert stream.read() == payload


def test_streaming_file_digest_mismatch_leaves_target_absent(tmp_path):
    source = (tmp_path / "source.bin").resolve()
    source.write_bytes(b"source")
    store = AtomicFileStore((tmp_path / "store").resolve())

    with pytest.raises(AtomicStoreSourceChangedError, match="digest"):
        store.create_immutable_file(
            "datasets/media/source.bin",
            source,
            expected_source_digest=f"sha256:{'0' * 64}",
        )

    assert not store.has_artifact("datasets/media/source.bin")
    assert not list(store.coordination_root.glob("stage-*"))


def test_streaming_file_detects_source_metadata_change_during_copy(
    tmp_path,
    monkeypatch,
):
    import project_core.storage as storage_module

    source = (tmp_path / "source.bin").resolve()
    source.write_bytes(b"source" * 100)
    store = AtomicFileStore((tmp_path / "store").resolve())
    original_copy = storage_module._copy_open_file

    def mutate_after_copy(source_stream, destination_stream, *, max_bytes):
        result = original_copy(
            source_stream,
            destination_stream,
            max_bytes=max_bytes,
        )
        source_stat = source.stat()
        os.utime(
            source,
            ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns + 1_000_000_000),
        )
        return result

    monkeypatch.setattr(storage_module, "_copy_open_file", mutate_after_copy)
    with pytest.raises(AtomicStoreSourceChangedError, match="changed"):
        store.create_immutable_file("datasets/media/source.bin", source)

    assert not store.has_artifact("datasets/media/source.bin")
    assert not list(store.coordination_root.glob("stage-*"))


def test_streaming_file_rejects_symlink_source(tmp_path):
    source = (tmp_path / "source.bin").resolve()
    source.write_bytes(b"source")
    link = tmp_path / "source-link.bin"
    try:
        link.symlink_to(source)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    store = AtomicFileStore((tmp_path / "store").resolve())

    with pytest.raises(ValueError, match="symlink"):
        store.create_immutable_file("datasets/media/source.bin", link)


def test_store_rejects_external_root_replacement(tmp_path):
    root = (tmp_path / "store").resolve()
    store = AtomicFileStore(root)
    displaced = tmp_path / "displaced-store"
    root.rename(displaced)
    root.mkdir()

    with pytest.raises(AtomicStoreRootChangedError, match="identity"):
        store.create_immutable_bytes("datasets/catalog.json", b"{}")

    assert not (root / "datasets" / "catalog.json").exists()


def test_immutable_bytes_rechecks_root_after_staging(tmp_path, monkeypatch):
    root = (tmp_path / "store").resolve()
    store = AtomicFileStore(root)
    displaced = tmp_path / "displaced-store"
    original_stage = store._stage_bytes

    replacement_blocked = False

    def stage_then_replace(coordination, payload, validator):
        nonlocal replacement_blocked
        temporary = original_stage(coordination, payload, validator)
        try:
            root.rename(displaced)
        except PermissionError:
            replacement_blocked = True
            return temporary
        root.mkdir()
        return temporary

    monkeypatch.setattr(store, "_stage_bytes", stage_then_replace)
    if os.name == "nt":
        store.create_immutable_bytes("artifact.bin", b"artifact")
        assert replacement_blocked is True
        assert (root / "artifact.bin").read_bytes() == b"artifact"
    else:
        with pytest.raises(AtomicStoreRootChangedError, match="identity"):
            store.create_immutable_bytes("artifact.bin", b"artifact")
        assert not (root / "artifact.bin").exists()
        assert not (displaced / "artifact.bin").exists()


def test_pointer_rechecks_root_after_staging(tmp_path, monkeypatch):
    root = (tmp_path / "store").resolve()
    store = AtomicFileStore(root)
    first = store.create_pointer_json(
        "pointer.json",
        {"previous": None, "revision": 1},
        revision_field="revision",
        previous_digest_field="previous",
    )
    original_payload = (root / "pointer.json").read_bytes()
    displaced = tmp_path / "displaced-store"
    original_stage = store._stage_bytes

    replacement_blocked = False

    def stage_then_replace(coordination, payload, validator):
        nonlocal replacement_blocked
        temporary = original_stage(coordination, payload, validator)
        try:
            root.rename(displaced)
        except PermissionError:
            replacement_blocked = True
            return temporary
        root.mkdir()
        (root / "pointer.json").write_bytes(original_payload)
        return temporary

    monkeypatch.setattr(store, "_stage_bytes", stage_then_replace)
    if os.name == "nt":
        store.replace_pointer_json(
            "pointer.json",
            {"previous": first.content_sha256, "revision": 2},
            expected_current_digest=first.content_sha256,
            expected_revision=1,
            revision_field="revision",
            previous_digest_field="previous",
        )
        assert replacement_blocked is True
        assert json.loads((root / "pointer.json").read_bytes())["revision"] == 2
    else:
        with pytest.raises(AtomicStoreRootChangedError, match="identity"):
            store.replace_pointer_json(
                "pointer.json",
                {"previous": first.content_sha256, "revision": 2},
                expected_current_digest=first.content_sha256,
                expected_revision=1,
                revision_field="revision",
                previous_digest_field="previous",
            )
        assert (root / "pointer.json").read_bytes() == original_payload
        assert (displaced / "pointer.json").read_bytes() == original_payload


def test_immutable_publication_pins_descendant_directory_against_link_swap(
    tmp_path,
    monkeypatch,
):
    root = (tmp_path / "store").resolve()
    (root / "artifacts").mkdir(parents=True)
    outside = (tmp_path / "outside").resolve()
    outside.mkdir()
    displaced = (tmp_path / "displaced-artifacts").resolve()
    store = AtomicFileStore(root)
    original_stage = store._stage_bytes
    replacement_blocked = False

    def stage_then_attack(coordination, payload, validator):
        nonlocal replacement_blocked
        temporary = original_stage(coordination, payload, validator)
        try:
            (root / "artifacts").rename(displaced)
        except PermissionError:
            replacement_blocked = True
            return temporary
        try:
            (root / "artifacts").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"directory symlink creation is unavailable: {exc}")
        return temporary

    monkeypatch.setattr(store, "_stage_bytes", stage_then_attack)
    if os.name == "nt":
        store.create_immutable_bytes("artifacts/item.bin", b"artifact")
        assert replacement_blocked is True
        assert (root / "artifacts" / "item.bin").read_bytes() == b"artifact"
    else:
        with pytest.raises(AtomicStoreRootChangedError, match="topology"):
            store.create_immutable_bytes("artifacts/item.bin", b"artifact")
    assert not (outside / "item.bin").exists()


def test_pointer_publication_pins_descendant_directory_against_link_swap(
    tmp_path,
    monkeypatch,
):
    root = (tmp_path / "store").resolve()
    store = AtomicFileStore(root)
    first = store.create_pointer_json(
        "heads/pointer.json",
        {"previous": None, "revision": 1},
        revision_field="revision",
        previous_digest_field="previous",
    )
    outside = (tmp_path / "outside").resolve()
    outside.mkdir()
    displaced = (tmp_path / "displaced-heads").resolve()
    original_stage = store._stage_bytes
    replacement_blocked = False

    def stage_then_attack(coordination, payload, validator):
        nonlocal replacement_blocked
        temporary = original_stage(coordination, payload, validator)
        try:
            (root / "heads").rename(displaced)
        except PermissionError:
            replacement_blocked = True
            return temporary
        try:
            (root / "heads").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"directory symlink creation is unavailable: {exc}")
        return temporary

    monkeypatch.setattr(store, "_stage_bytes", stage_then_attack)
    if os.name == "nt":
        store.replace_pointer_json(
            "heads/pointer.json",
            {"previous": first.content_sha256, "revision": 2},
            expected_current_digest=first.content_sha256,
            expected_revision=1,
            revision_field="revision",
            previous_digest_field="previous",
        )
        assert replacement_blocked is True
        assert json.loads((root / "heads" / "pointer.json").read_bytes())[
            "revision"
        ] == 2
    else:
        with pytest.raises(AtomicStoreRootChangedError, match="topology"):
            store.replace_pointer_json(
                "heads/pointer.json",
                {"previous": first.content_sha256, "revision": 2},
                expected_current_digest=first.content_sha256,
                expected_revision=1,
                revision_field="revision",
                previous_digest_field="previous",
            )
    assert not (outside / "pointer.json").exists()


def test_publication_pins_coordination_directory_against_link_swap(
    tmp_path,
    monkeypatch,
):
    root = (tmp_path / "store").resolve()
    store = AtomicFileStore(root)
    outside = (tmp_path / "outside").resolve()
    outside.mkdir()
    displaced = (tmp_path / "displaced-coordination").resolve()
    original_stage = store._stage_bytes
    replacement_blocked = False

    def stage_then_attack(coordination, payload, validator):
        nonlocal replacement_blocked
        temporary = original_stage(coordination, payload, validator)
        try:
            coordination.path.rename(displaced)
        except PermissionError:
            replacement_blocked = True
            return temporary
        try:
            coordination.path.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"directory symlink creation is unavailable: {exc}")
        return temporary

    monkeypatch.setattr(store, "_stage_bytes", stage_then_attack)
    if os.name == "nt":
        store.create_immutable_bytes("artifact.bin", b"artifact")
        assert replacement_blocked is True
        assert (root / "artifact.bin").read_bytes() == b"artifact"
    else:
        with pytest.raises(AtomicStoreRootChangedError, match="topology"):
            store.create_immutable_bytes("artifact.bin", b"artifact")
    assert not tuple(outside.iterdir())


def test_lock_metadata_is_bounded_and_strict(tmp_path):
    lock_path = (tmp_path / "project.lock").resolve()
    with pytest.raises(ValueError, match="exceeds"):
        AdvisoryFileLock(
            lock_path,
            metadata={"payload": "x" * (MAX_LOCK_METADATA_BYTES + 1)},
        )

    lock_path.write_bytes(
        LOCK_FILE_PREFIX + b"x" * (MAX_LOCK_METADATA_BYTES + 1)
    )
    with pytest.raises(ValueError, match="exceeds"):
        read_lock_metadata(lock_path)

    lock_path.write_bytes(
        LOCK_FILE_PREFIX
        + canonical_json_bytes(
            {
                "app_version": "1.0.0",
                "nonce": "lock:invalid",
                "pid": True,
                "process_started_at": "2026-08-23T10:00:00Z",
                "project_id": "project:strict",
            }
        )
    )
    with pytest.raises(ValueError, match="pid"):
        read_lock_metadata(lock_path)


def test_advisory_lock_never_clobbers_foreign_or_hardlinked_files(tmp_path):
    foreign = (tmp_path / "foreign.lock").resolve()
    original = b"valuable unrelated user bytes"
    foreign.write_bytes(original)
    with pytest.raises(ValueError, match="foreign"):
        AdvisoryFileLock(foreign).acquire()
    assert foreign.read_bytes() == original

    valuable = (tmp_path / "valuable.bin").resolve()
    valuable.write_bytes(original)
    hardlink = (tmp_path / "hardlinked.lock").resolve()
    try:
        os.link(valuable, hardlink)
    except OSError as exc:
        pytest.skip(f"hardlink creation is unavailable: {exc}")
    with pytest.raises(ValueError, match="one unlinked regular"):
        AdvisoryFileLock(hardlink).acquire()
    assert valuable.read_bytes() == original
    assert hardlink.read_bytes() == original


def test_reacquiring_persistent_lock_does_not_write_another_initializer(tmp_path, monkeypatch):
    path = (tmp_path / "persistent.lock").resolve()
    with AdvisoryFileLock(path):
        identity = path.stat().st_ino
    original = path.read_bytes()

    def unexpected_initialize(*_args):
        pytest.fail("An existing lock must be opened and validated without new writes")

    monkeypatch.setattr(AdvisoryFileLock, "_initialize_lock_file", unexpected_initialize)
    with AdvisoryFileLock(path) as lock:
        assert lock.is_held
        assert path.stat().st_ino == identity
    assert path.read_bytes() == original
    path.write_bytes(b"foreign replacement")
    with pytest.raises(ValueError, match="foreign"):
        AdvisoryFileLock(path).acquire()


def test_pinned_artifact_batch_rejects_entry_on_another_thread_before_acquiring(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from project_core import ArtifactStore

    store = ArtifactStore(tmp_path / "store")
    batch = store.pinned_batch()

    def enter_elsewhere():
        with batch:
            pytest.fail("A batch cannot migrate to another thread")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError, match="creating thread"):
            pool.submit(enter_elsewhere).result(timeout=3)
    assert store._atomic._batch is None
    with store.pinned_batch():
        store.write_bytes("value.bin", b"still usable")
    store.root_dir.rename(tmp_path / "released")


def test_pinned_artifact_batch_rechecks_cached_directory_casefold(tmp_path, monkeypatch):
    from project_core import ArtifactStore
    from project_core import safe_fs

    store = ArtifactStore(tmp_path / "store")
    real_listdir = safe_fs.os.listdir
    with store.pinned_batch():
        store.write_bytes("feature/a.bin", b"a")

        def colliding_listdir(path):
            names = real_listdir(path)
            return [*names, "Feature"] if "feature" in names else names

        # Windows normally has a case-insensitive volume. Model the sibling
        # appearing on a case-sensitive volume after the first pinned access.
        monkeypatch.setattr(safe_fs.os, "listdir", colliding_listdir)
        with pytest.raises(ArtifactRefError, match="case-insensitively"):
            store.read_bytes("feature/a.bin")


def test_pinned_artifact_batch_preserves_guards_and_releases_directory_handles(tmp_path):
    from project_core.storage import ArtifactStore

    root = (tmp_path / "batch-artifacts").resolve()
    store = ArtifactStore(root)
    with store.pinned_batch():
        first = store.write_bytes("feature/crop.png", b"crop")
        second = store.write_bytes("feature/mask.png", b"mask")
        assert store.current_digest(first.artifact_ref) == first.content_sha256
        assert store.read_bytes(second.artifact_ref) == b"mask"
        with pytest.raises(FileExistsError):
            store.write_bytes(first.artifact_ref, b"replacement")
        with pytest.raises(ArtifactRefError):
            store.write_bytes("Feature/other.png", b"case collision")
        # No digest cache may make a later read inside the batch stale.
        (root / second.artifact_ref).write_bytes(b"changed externally")
        assert store.current_digest(second.artifact_ref) != second.content_sha256
    assert store._atomic._batch is None
    root.rename(root.with_name("rotated-artifacts"))


def test_pinned_artifact_batch_releases_on_exception_and_rejects_cross_thread_use(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from project_core.storage import ArtifactStore

    root = (tmp_path / "batch-errors").resolve()
    store = ArtifactStore(root)
    with pytest.raises(ValueError, match="abort batch"):
        with store.pinned_batch():
            store.write_bytes("asset/data.bin", b"data")
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(store.read_bytes, "asset/data.bin")
                with pytest.raises(RuntimeError, match="creating thread"):
                    future.result(timeout=5)
            raise ValueError("abort batch")
    assert store._atomic._batch is None
    root.rename(root.with_name("released-batch"))


def test_concurrent_lock_initialization_does_not_collide_or_reject_temporary_link(tmp_path, monkeypatch):
    import threading
    import project_core.locking as module

    linked, release, contending = threading.Event(), threading.Event(), threading.Event()
    acquired, errors = [], []
    original_link = module.PinnedDirectory.link_from
    original_publish = module.PinnedDirectory.publish_new_file
    original_validate = AdvisoryFileLock._validate_open_lock_file
    lock_path = (tmp_path / "concurrent.lock").resolve()

    def delayed_link(parent, source, source_name, target_name):
        original_link(parent, source, source_name, target_name)
        if target_name == lock_path.name:
            linked.set()
            assert release.wait(2)

    def delayed_publish(parent, source_name, target_name):
        original_publish(parent, source_name, target_name)
        if target_name == lock_path.name:
            linked.set()
            assert release.wait(2)

    def observe_validation(*args, **kwargs):
        if linked.is_set() and not release.is_set():
            contending.set()
        return original_validate(*args, **kwargs)

    def acquire(index):
        try:
            with AdvisoryFileLock(lock_path, timeout_seconds=1):
                acquired.append(index)
        except BaseException as exc:
            errors.append(exc)

    monkeypatch.setattr(module.time, "monotonic_ns", lambda: 123)
    if os.name == "nt":
        monkeypatch.setattr(module.PinnedDirectory, "publish_new_file", delayed_publish)
    else:
        monkeypatch.setattr(module.PinnedDirectory, "link_from", delayed_link)
    monkeypatch.setattr(AdvisoryFileLock, "_validate_open_lock_file", staticmethod(observe_validation))
    first, second = threading.Thread(target=acquire, args=(0,)), threading.Thread(target=acquire, args=(1,))
    first.start()
    try:
        assert linked.wait(1)
        second.start()
        assert contending.wait(1)
    finally:
        release.set()
        first.join(2)
        if second.ident is not None:
            second.join(2)
    assert not errors
    assert sorted(acquired) == [0, 1]
    assert lock_path.stat().st_nlink == 1
    assert not list(tmp_path.glob("lock-init-*"))


@pytest.mark.parametrize("stage", ["initial_validation", "acquire", "final_validation"])
def test_lock_interruption_closes_handles_at_every_acquire_stage(tmp_path, monkeypatch, stage):
    import project_core.locking as module

    streams = []
    original_fdopen = module.os.fdopen
    original_validate = AdvisoryFileLock._validate_open_lock_file

    def track_fdopen(*args, **kwargs):
        stream = original_fdopen(*args, **kwargs)
        streams.append(stream)
        return stream

    def validate(*args, **kwargs):
        target_stage = "final_validation" if kwargs["validate_payload"] else "initial_validation"
        if target_stage == stage:
            raise KeyboardInterrupt("injected cancellation")
        return original_validate(*args, **kwargs)

    def interrupted_lock(*args, **kwargs):
        raise KeyboardInterrupt("injected cancellation")

    monkeypatch.setattr(module.os, "fdopen", track_fdopen)
    monkeypatch.setattr(AdvisoryFileLock, "_validate_open_lock_file", staticmethod(validate))
    if stage == "acquire":
        monkeypatch.setattr(module, "_lock_byte", interrupted_lock)
    lock = AdvisoryFileLock((tmp_path / "interrupt.lock").resolve())
    with pytest.raises(KeyboardInterrupt, match="injected"):
        lock.acquire()
    assert streams and all(stream.closed for stream in streams)
    assert lock._owned_parent is None
    assert not lock.is_held
    monkeypatch.undo()
    with AdvisoryFileLock(lock.path) as subsequent:
        assert subsequent.is_held


def test_windows_cloud_sync_classification_fails_closed(tmp_path, monkeypatch):
    import project_core.filesystem as filesystem_module

    monkeypatch.setattr(
        filesystem_module,
        "_windows_cloud_sync_root_state",
        lambda _path: True,
    )
    assert (
        filesystem_module._windows_filesystem_kind(tmp_path)
        is FilesystemKind.CLOUD_SYNC
    )
    monkeypatch.setattr(
        filesystem_module,
        "_windows_cloud_sync_root_state",
        lambda _path: None,
    )
    assert (
        filesystem_module._windows_filesystem_kind(tmp_path)
        is FilesystemKind.UNKNOWN
    )


@pytest.mark.parametrize(
    ("drive_type", "expected"),
    (
        (2, FilesystemKind.REMOVABLE),
        (3, FilesystemKind.LOCAL),
        (4, FilesystemKind.REMOTE),
        (5, FilesystemKind.REMOVABLE),
        (6, FilesystemKind.VOLATILE),
        (0, FilesystemKind.UNKNOWN),
    ),
)
def test_windows_drive_types_fail_closed_except_fixed_local(drive_type, expected):
    import project_core.filesystem as filesystem_module

    assert filesystem_module._kind_for_windows_drive_type(drive_type) is expected


@pytest.mark.parametrize(
    ("filesystem_type", "expected"),
    (
        ("ext4", FilesystemKind.LOCAL),
        ("overlay", FilesystemKind.LOCAL),
        ("nfs4", FilesystemKind.REMOTE),
        ("fuse.rclone", FilesystemKind.REMOTE),
        ("tmpfs", FilesystemKind.VOLATILE),
        ("futurefs", FilesystemKind.UNKNOWN),
    ),
)
def test_posix_mount_types_use_explicit_allowlists(filesystem_type, expected):
    import project_core.filesystem as filesystem_module

    mountinfo = f"1 0 0:1 / / rw - {filesystem_type} source rw\n"
    assert (
        filesystem_module._kind_from_posix_mountinfo(Path("/project"), mountinfo)
        is expected
    )


def test_posix_mountinfo_decodes_all_kernel_path_escapes_and_rejects_unknown():
    import project_core.filesystem as filesystem_module

    assert filesystem_module._decode_mountinfo_path(
        r"/media/space\040tab\011newline\012slash\134name"
    ) == "/media/space tab\tnewline\nslash\\name"
    assert filesystem_module._decode_mountinfo_path(r"/media/unknown\777") is None


def test_artifact_refs_and_resolver_reject_casefold_collisions(tmp_path):
    with pytest.raises(ArtifactRefError, match="case-insensitively"):
        require_casefold_unique_refs(("datasets/Cats.json", "datasets/cats.json"))

    root = (tmp_path / "root").resolve()
    (root / "Datasets").mkdir(parents=True)
    with pytest.raises(ArtifactPathError, match="case-insensitively"):
        resolve_artifact_ref(root, "datasets/item.json")


def test_artifact_resolver_rejects_symlink_or_junction_ancestor(tmp_path):
    root = (tmp_path / "root").resolve()
    outside = (tmp_path / "outside").resolve()
    root.mkdir()
    outside.mkdir()
    linked = root / "linked"
    try:
        linked.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"link creation is unavailable: {exc}")
    with pytest.raises(ArtifactPathError, match="symlink or junction"):
        resolve_artifact_ref(root, "linked/escape.json")


def test_artifact_record_has_one_exact_wire_shape_and_no_aliases():
    record = ArtifactRecord(
        artifact_ref="datasets/media/image.bin",
        content_sha256="sha256:" + "1" * 64,
        size_bytes=4,
        media_type="application/octet-stream",
        file_ext="bin",
        created_at="2026-08-23T10:00:00Z",
        producer="learning_data.import",
    )
    payload = record.to_mapping()
    assert set(payload) == {
        "artifact_ref",
        "content_sha256",
        "created_at",
        "file_ext",
        "media_type",
        "metadata",
        "producer",
        "size_bytes",
    }
    assert not hasattr(record, "content_hash")
    with pytest.raises(ValueError, match="exactly"):
        ArtifactRecord.from_mapping({**payload, "sha256": payload["content_sha256"]})


def test_artifact_record_metadata_is_recursively_immutable_and_bounded():
    source = {"nested": {"labels": ["cat", "dog"]}}
    record = ArtifactRecord(
        artifact_ref="datasets/media/image.bin",
        content_sha256="sha256:" + "1" * 64,
        size_bytes=4,
        media_type="application/octet-stream",
        file_ext="bin",
        created_at="2026-08-23T10:00:00Z",
        producer="learning_data.import",
        metadata=source,
    )
    source["nested"]["labels"].append("changed-after-construction")

    assert record.to_mapping()["metadata"] == {
        "nested": {"labels": ["cat", "dog"]}
    }
    with pytest.raises(TypeError):
        record.metadata["nested"]["new"] = True
    with pytest.raises(AttributeError):
        record.metadata["nested"]["labels"].append("mutation")

    too_deep: dict[str, object] = {}
    cursor = too_deep
    for index in range(10):
        child: dict[str, object] = {}
        cursor[str(index)] = child
        cursor = child
    with pytest.raises(ValueError, match="depth limit"):
        ArtifactRecord(
            artifact_ref="datasets/media/deep.bin",
            content_sha256="sha256:" + "2" * 64,
            size_bytes=0,
            created_at="2026-08-23T10:00:00Z",
            metadata=too_deep,
        )

    for invalid_timestamp in (
        "",
        "2026-08-23T10:00:00+00:00",
        "2026-02-30T10:00:00Z",
        "2026-08-23 10:00:00Z",
    ):
        with pytest.raises(ValueError, match="timestamp"):
            ArtifactRecord(
                artifact_ref="datasets/media/timestamp.bin",
                content_sha256="sha256:" + "3" * 64,
                size_bytes=0,
                created_at=invalid_timestamp,
            )

    with pytest.raises(ValueError, match="canonical JSON limit"):
        ArtifactRecord(
            artifact_ref="datasets/media/oversized-metadata.bin",
            content_sha256="sha256:" + "4" * 64,
            size_bytes=0,
            created_at="2026-08-23T10:00:00Z",
            metadata={"value": "x" * (MAX_ARTIFACT_METADATA_BYTES + 1)},
        )


def test_atomic_store_separates_immutable_creation_and_pointer_cas(tmp_path):
    store = AtomicFileStore(tmp_path.resolve())
    immutable = store.create_immutable_bytes("media/image.bin", b"image-v1")
    assert store.current_digest("media/image.bin") == immutable.content_sha256
    with pytest.raises(FileExistsError):
        store.create_immutable_bytes("media/image.bin", b"image-v2")
    assert store.read_bytes("media/image.bin") == b"image-v1"

    first = store.create_pointer_json(
        "heads/sample.json",
        {"previous": None, "revision": 1},
        revision_field="revision",
        previous_digest_field="previous",
    )
    second = store.replace_pointer_json(
        "heads/sample.json",
        {"previous": first.content_sha256, "revision": 2},
        expected_current_digest=first.content_sha256,
        expected_revision=1,
        revision_field="revision",
        previous_digest_field="previous",
    )
    with pytest.raises(AtomicStoreConflictError):
        store.replace_pointer_json(
            "heads/sample.json",
            {"previous": first.content_sha256, "revision": 2},
            expected_current_digest=first.content_sha256,
            expected_revision=1,
            revision_field="revision",
            previous_digest_field="previous",
        )
    assert store.current_digest("heads/sample.json") == second.content_sha256


def test_pointer_published_readback_validation_failure_restores_old_pointer(tmp_path):
    store = AtomicFileStore(tmp_path.resolve())
    first = store.create_pointer_json(
        "heads/sample.json",
        {"previous": None, "revision": 1},
        revision_field="revision",
        previous_digest_field="previous",
    )
    calls = 0

    def fail_only_after_publication(_raw: bytes) -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise ValueError("published readback rejected")

    with pytest.raises(ValueError, match="published readback rejected"):
        store.replace_pointer_json(
            "heads/sample.json",
            {"previous": first.content_sha256, "revision": 2},
            expected_current_digest=first.content_sha256,
            expected_revision=1,
            revision_field="revision",
            previous_digest_field="previous",
            validator=fail_only_after_publication,
        )
    assert calls == 3
    assert store.current_digest("heads/sample.json") == first.content_sha256
    assert json.loads(store.read_bytes("heads/sample.json")) == {
        "previous": None,
        "revision": 1,
    }


def test_pointer_rollback_failure_preserves_last_known_good_backup(
    tmp_path,
    monkeypatch,
):
    store = AtomicFileStore(tmp_path.resolve())
    first = store.create_pointer_json(
        "heads/sample.json",
        {"previous": None, "revision": 1},
        revision_field="revision",
        previous_digest_field="previous",
    )
    original_replace = PinnedDirectory.replace_from
    replace_calls = 0
    validation_calls = 0

    def fail_rollback_replace(self, source, source_name, target_name):
        nonlocal replace_calls
        replace_calls += 1
        if replace_calls == 2:
            raise OSError("injected rollback failure")
        return original_replace(self, source, source_name, target_name)

    def reject_after_publication(_raw: bytes) -> None:
        nonlocal validation_calls
        validation_calls += 1
        if validation_calls == 3:
            raise ValueError("reject published pointer")

    monkeypatch.setattr(PinnedDirectory, "replace_from", fail_rollback_replace)

    with pytest.raises(AtomicStoreRollbackError) as captured:
        store.replace_pointer_json(
            "heads/sample.json",
            {"previous": first.content_sha256, "revision": 2},
            expected_current_digest=first.content_sha256,
            expected_revision=1,
            revision_field="revision",
            previous_digest_field="previous",
            validator=reject_after_publication,
        )

    recovery_path = captured.value.recovery_path
    assert recovery_path is not None
    assert recovery_path.is_file()
    assert "backup-" in recovery_path.name
    assert "sha256:" + hashlib.sha256(recovery_path.read_bytes()).hexdigest() == (
        first.content_sha256
    )


def test_learning_storage_vertical_publishes_truth_and_heads_under_project_lock(
    tmp_path,
):
    fixtures = _fixtures()
    project_root = (tmp_path / "learning-project").resolve()
    project_root.mkdir()
    store = AtomicFileStore(project_root)
    metadata = ProjectLockMetadata(
        project_id="project:learning-fixture",
        pid=1234,
        process_started_at="2026-08-23T10:00:00Z",
        nonce="lock:learning-fixture",
        app_version="1.0.0",
    )

    with ProjectWriterLock(project_root, metadata):
        media = store.create_immutable_bytes(
            "datasets/fixture/media/image-001.bin",
            b"fixture-image-bytes",
            media_type="application/octet-stream",
            file_ext="bin",
            producer="learning_data.import",
        )
        ontology = store.create_immutable_bytes(
            "datasets/fixture/ontology/revision-1.json",
            canonical_json_bytes({"classes": ["class:cat"], "revision": 1}),
            media_type="application/json",
            file_ext="json",
            producer="learning_data.ontology",
        )

        annotation = deepcopy(fixtures["annotation_revision"])
        annotation["ontology_revision_digest"] = ontology.content_sha256
        annotation["source_media_sha256"] = media.content_sha256
        annotation["annotations"][0]["geometry"]["source"][
            "content_sha256"
        ] = media.content_sha256
        revision_ref = "datasets/fixture/annotations/sample-001/revision-1.json"
        revision = store.create_immutable_bytes(
            revision_ref,
            canonical_json_bytes(annotation),
            media_type="application/json",
            file_ext="json",
            producer="learning_data.annotations",
            validator=_json_validator(require_valid_annotation_revision),
        )

        head = deepcopy(fixtures["annotation_head"])
        head["revision_ref"] = revision_ref
        head["revision_digest"] = revision.content_sha256
        head["ontology_revision_digest"] = ontology.content_sha256
        head_ref = "datasets/fixture/annotations/sample-001/head.json"
        first_head = store.create_pointer_json(
            head_ref,
            head,
            revision_field="head_revision",
            previous_digest_field="previous_head_digest",
            validator=_json_validator(require_valid_annotation_head),
            producer="learning_data.annotations",
        )

        annotation_two = deepcopy(annotation)
        annotation_two["revision"] = 2
        annotation_two["parent_revision_ref"] = revision_ref
        annotation_two["parent_revision_digest"] = revision.content_sha256
        annotation_two["transaction"]["transaction_id"] = (
            "transaction:annotation-002"
        )
        annotation_two["transaction"]["command_id"] = "command:approve-002"
        annotation_two["created_at"] = "2026-08-23T10:06:00Z"
        revision_two_ref = (
            "datasets/fixture/annotations/sample-001/revision-2.json"
        )
        revision_two = store.create_immutable_bytes(
            revision_two_ref,
            canonical_json_bytes(annotation_two),
            media_type="application/json",
            file_ext="json",
            producer="learning_data.annotations",
            validator=_json_validator(require_valid_annotation_revision),
        )
        head_two = deepcopy(head)
        head_two["head_revision"] = 2
        head_two["revision_ref"] = revision_two_ref
        head_two["revision_digest"] = revision_two.content_sha256
        head_two["previous_head_digest"] = first_head.content_sha256
        head_two["transaction_id"] = "transaction:annotation-002"
        head_two["updated_at"] = "2026-08-23T10:06:00Z"
        second_head = store.replace_pointer_json(
            head_ref,
            head_two,
            expected_current_digest=first_head.content_sha256,
            expected_revision=1,
            revision_field="head_revision",
            previous_digest_field="previous_head_digest",
            validator=_json_validator(require_valid_annotation_head),
            producer="learning_data.annotations",
        )

        version = deepcopy(fixtures["dataset_version"])
        version["ontology_digest"] = ontology.content_sha256
        support_fields = {
            "sample_index": ("sample_index_ref", "sample_index_digest"),
            "annotation_index": ("annotation_index_ref", "annotation_index_digest"),
            "media_manifest": ("media_manifest_ref", "media_manifest_digest"),
            "split": ("split_ref", "split_digest"),
            "dataset_card": ("dataset_card_ref", "dataset_card_digest"),
            "quality_report": ("quality_report_ref", "quality_report_digest"),
            "source_provenance": (
                "source_provenance_ref",
                "source_provenance_digest",
            ),
        }
        for kind, (ref_field, digest_field) in support_fields.items():
            supporting = store.create_immutable_bytes(
                version[ref_field],
                canonical_json_bytes(
                    {
                        "kind": kind,
                        "media": media.to_mapping() if kind == "media_manifest" else [],
                    }
                ),
                media_type="application/json",
                file_ext="json",
                producer="learning_data.versioning",
            )
            version[digest_field] = supporting.content_sha256
        version_ref = "datasets/fixture/versions/version-001/manifest.json"
        version_record = store.create_immutable_bytes(
            version_ref,
            canonical_json_bytes(version),
            media_type="application/json",
            file_ext="json",
            producer="learning_data.versioning",
            validator=_json_validator(require_valid_dataset_version),
        )

        dataset_root = store.create_immutable_bytes(
            "datasets/fixture/root.json",
            canonical_json_bytes({"dataset_id": "dataset:fixture", "revision": 1}),
            media_type="application/json",
            file_ext="json",
            producer="learning_data.catalog",
        )
        catalog = deepcopy(fixtures["dataset_catalog"])
        entry = catalog["datasets"][0]
        entry["dataset_root_ref"] = dataset_root.artifact_ref
        entry["dataset_root_digest"] = dataset_root.content_sha256
        entry["draft_head_ref"] = head_ref
        entry["draft_head_digest"] = second_head.content_sha256
        entry["latest_version_ref"] = version_ref
        entry["latest_version_digest"] = version_record.content_sha256
        catalog_record = store.create_pointer_json(
            "datasets/catalog.json",
            catalog,
            revision_field="revision",
            previous_digest_field="parent_catalog_digest",
            validator=_json_validator(require_valid_dataset_catalog),
            producer="learning_data.catalog",
        )

        require_valid_annotation_head(json.loads(store.read_bytes(head_ref)))
        require_valid_dataset_version(json.loads(store.read_bytes(version_ref)))
        require_valid_dataset_catalog(
            json.loads(store.read_bytes("datasets/catalog.json"))
        )
        assert store.current_digest(head_ref) == second_head.content_sha256
        assert store.current_digest(version_ref) == version_record.content_sha256
        assert store.current_digest("datasets/catalog.json") == (
            catalog_record.content_sha256
        )


def test_project_writer_lock_blocks_second_process_and_crash_releases(tmp_path):
    project_root = (tmp_path / "project").resolve()
    project_root.mkdir()
    ready = project_root / "child-ready"
    repo_root = Path.cwd().resolve()
    script = r"""
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from project_core import ProjectLockMetadata, ProjectWriterLock
root = Path(sys.argv[1])
metadata = ProjectLockMetadata(
    project_id='project:subprocess',
    pid=4321,
    process_started_at='2026-08-23T10:00:00Z',
    nonce='lock:child',
    app_version='1.0.0',
)
with ProjectWriterLock(root, metadata):
    (root / 'child-ready').write_text('ready', encoding='utf-8')
    time.sleep(30)
"""
    child = subprocess.Popen(
        [sys.executable, "-I", "-c", script, str(project_root), str(repo_root)]
    )
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.is_file(), f"lock child exited with {child.poll()}"

        contender = ProjectWriterLock(
            project_root,
            ProjectLockMetadata(
                project_id="project:subprocess",
                pid=4321,
                process_started_at="2026-08-23T10:00:00Z",
                nonce="lock:parent-contender",
                app_version="1.0.0",
            ),
        )
        with pytest.raises(LockUnavailableError):
            contender.acquire()

        child.terminate()
        child.wait(timeout=10)
        parent_metadata = ProjectLockMetadata(
            project_id="project:subprocess",
            pid=4321,
            process_started_at="2026-08-23T10:00:00Z",
            nonce="lock:parent-owner",
            app_version="1.0.0",
        )
        # Windows may release byte-range locks a few scheduler ticks after a
        # forcibly terminated process has been reaped.  The production lock
        # supports a bounded wait, so exercise eventual crash release without
        # turning this into a timing-sensitive fail-fast assertion.
        with ProjectWriterLock(
            project_root,
            parent_metadata,
            timeout_seconds=2.0,
        ) as acquired:
            assert acquired.is_held
            assert read_lock_metadata(acquired.path)["nonce"] == "lock:parent-owner"
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)


def test_project_writer_lock_rejects_root_reached_through_ancestor_alias(tmp_path):
    project_root = (tmp_path / "project").resolve()
    project_root.mkdir()
    alias_parent = tmp_path / "alias-parent"
    try:
        alias_parent.symlink_to(tmp_path, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlink creation is unavailable: {exc}")

    metadata = ProjectLockMetadata(
        project_id="project:alias-rejected",
        pid=os.getpid(),
        process_started_at="2026-08-23T10:00:00Z",
        nonce="lock:alias-rejected",
        app_version="1.0.0",
    )
    with pytest.raises(ValueError, match="path alias or link"):
        ProjectWriterLock(alias_parent / project_root.name, metadata)


def test_project_lock_contender_command_uses_shipped_internal_mode_when_packaged(
    tmp_path,
):
    root = tmp_path.resolve()
    assert _project_lock_contender_command(
        root,
        executable="Screph.exe",
        packaged=True,
    ) == (
        "Screph.exe",
        "--internal-project-lock-probe",
        str(root),
    )
    assert _project_lock_contender_command(
        root,
        executable="python.exe",
        packaged=False,
    ) == (
        "python.exe",
        "-m",
        "project_core.lock_probe_helper",
        str(root),
    )


def test_main_internal_lock_probe_contends_before_gui_bootstrap(tmp_path):
    project_root = (tmp_path / "project").resolve()
    project_root.mkdir()
    owner = ProjectLockMetadata(
        project_id="project:main-lock-probe",
        pid=os.getpid(),
        process_started_at="2026-08-23T10:00:00Z",
        nonce="lock:main-owner",
        app_version="1.0.0",
    )
    with ProjectWriterLock(project_root, owner):
        contender = subprocess.run(
            [
                sys.executable,
                "main.py",
                "--internal-project-lock-probe",
                str(project_root),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    assert contender.returncode == 23, contender.stderr


def test_filesystem_probe_confirms_real_local_primitives_and_cleans_up(tmp_path):
    probe_parent = tmp_path.parent
    preexisting_probe_roots = set(probe_parent.glob(".screph-fs-probe-*"))
    result = probe_project_filesystem(tmp_path.resolve())
    assert result.kind is FilesystemKind.LOCAL
    assert result.supported_for_edit is True
    assert result.lock_contention_confirmed is True
    assert result.path_budget_confirmed is True
    assert result.immutable_create_confirmed is True
    assert result.atomic_replace_confirmed is True
    assert result.read_back_confirmed is True
    assert set(probe_parent.glob(".screph-fs-probe-*")) == preexisting_probe_roots

    # Project lock files are persistent authorities. The preflight must never
    # unlink and recreate one after releasing it, because that would permit two
    # processes to lock different inodes for the same project path.
    lock_path = project_lock_path(tmp_path.resolve())
    before = lock_path.stat(follow_symlinks=False)
    owner = ProjectLockMetadata(
        project_id="project:post-probe-owner",
        pid=os.getpid(),
        process_started_at="2026-08-23T10:00:00Z",
        nonce="lock:post-probe-owner",
        app_version="1.0.0",
    )
    with ProjectWriterLock(tmp_path.resolve(), owner):
        while_held = lock_path.stat(follow_symlinks=False)
        assert (while_held.st_dev, while_held.st_ino) == (before.st_dev, before.st_ino)
    after = lock_path.stat(follow_symlinks=False)
    assert (after.st_dev, after.st_ino) == (before.st_dev, before.st_ino)


def test_pointer_cas_allows_exactly_one_subprocess_winner(tmp_path):
    root = (tmp_path / "store").resolve()
    store = AtomicFileStore(root)
    first = store.create_pointer_json(
        "heads/sample.json",
        {"previous": None, "revision": 1, "winner": "none"},
        revision_field="revision",
        previous_digest_field="previous",
    )
    start = tmp_path / "start"
    child_code = r'''
from pathlib import Path
import sys
import time

from project_core import AtomicFileStore, AtomicStoreConflictError

root = Path(sys.argv[1])
start = Path(sys.argv[2])
expected = sys.argv[3]
winner = sys.argv[4]
deadline = time.monotonic() + 10
while not start.exists() and time.monotonic() < deadline:
    time.sleep(0.01)
if not start.exists():
    print("timeout")
    raise SystemExit(2)
store = AtomicFileStore(root)
try:
    store.replace_pointer_json(
        "heads/sample.json",
        {"previous": expected, "revision": 2, "winner": winner},
        expected_current_digest=expected,
        expected_revision=1,
        revision_field="revision",
        previous_digest_field="previous",
    )
except AtomicStoreConflictError:
    print("conflict")
else:
    print("ok")
'''
    children = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                child_code,
                str(root),
                str(start),
                first.content_sha256,
                winner,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for winner in ("alpha", "beta")
    ]
    start.write_text("go", encoding="utf-8")
    results = []
    for child in children:
        stdout, stderr = child.communicate(timeout=20)
        assert child.returncode == 0, stderr
        results.append(stdout.strip())

    assert sorted(results) == ["conflict", "ok"]
    payload = json.loads(store.read_bytes("heads/sample.json").decode("utf-8"))
    assert payload["revision"] == 2
    assert payload["winner"] in {"alpha", "beta"}


def test_project_path_service_uses_neutral_runtime_root(tmp_path):
    service = ProjectPathService(tmp_path.resolve())
    assert service.managed_projects_root == tmp_path.resolve() / "projects"
    assert service.autosave_root == tmp_path.resolve() / "projects" / "autosave"


def test_frozen_project_export_never_publishes_partial_owner_contributions(tmp_path):
    destination = tmp_path / "snapshot"

    def selector_contribution(context):
        catalog = context.artifacts.write_json(
            "snapshot/selector/markup.json",
            {"format": "test.selector-snapshot"},
            producer="test.frozen_snapshot",
        )
        return ProjectModuleSnapshotContribution(
            module_id="selector.markup",
            module_contract_version="1.0.0",
            owner_id="screen_selector",
            artifact_ref=catalog.artifact_ref,
            content_sha256=catalog.content_sha256,
            materiality="material",
            observed_at=context.created_at,
            observed_generation={"revision": 1},
        )

    def failing_contribution(context):
        context.artifacts.write_bytes(
            "snapshot/datasets/unpublished.bin",
            b"partial",
            producer="test.frozen_snapshot",
        )
        raise RuntimeError("dataset owner failed")

    with pytest.raises(RuntimeError, match="dataset owner failed"):
        export_frozen_project_snapshot(
            destination,
            project_id="project:frozen-failure-test",
            module_freezers=(selector_contribution, failing_contribution),
        )

    assert not destination.exists()
    assert not tuple(tmp_path.glob(".snapshot-*"))
