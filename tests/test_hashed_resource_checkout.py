"""Check real Git checkout bytes against their existing resource owners."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
DEMO = Path("screen_selector/cv/demo_assets")
QUALITY = (
    "quality_synthetic",
    "quality_synthetic_pinhole",
    "quality_synthetic_scene_boundary",
)


def _git(root: Path, *args: str, **kwargs) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *args], stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, check=True, timeout=90, **kwargs,
    ).stdout


def _json(path: Path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def _resources():
    records = []
    catalog = _json(DEMO / "manifest.json")
    for record in catalog["licenses"] + catalog["images"]:
        records.append(((DEMO / record["relative_path"]).as_posix(),
                        record["size_bytes"], record["sha256"]))
    notices = Path("third_party_notices/icon_motion")
    sources = _json(notices / "sources.json")["files"]
    for repository, filename in (
        ("itshover/itshover", "itshover-LICENSE.txt"),
        ("pqoqubbw/icons", "pqoqubbw-LICENSE.txt"),
        ("shinyorg/controls", "shiny-controls-LICENSE.txt"),
    ):
        (record,) = (
            r for r in sources if r["repository"] == repository and r["path"] == "LICENSE"
        )
        records.append(((notices / filename).as_posix(), record["bytes"], record["sha256"]))
    for name in QUALITY:
        directory = Path("tests/cv_fixtures") / name
        # These two documents have canonical-byte owners, not independent file hashes.
        records.extend(((str(directory / filename).replace("\\", "/"), None, None)
                        for filename in ("manifest.json", "corpus.json")))
        for case in _json(directory / "corpus.json")["cases"]:
            for role in ("source", "ground_truth"):
                records.append(((directory / case[role + "_artifact_ref"]).as_posix(),
                                None, case[role + "_digest"].removeprefix("sha256:")))
    baseline = Path("tools/ui_asset_review/baseline")
    if (ROOT / baseline / "inventory.json").is_file():
        # The icon review tool is absent from the open-source copy.
        path = "assets/icons/universal_mode.svg"
        (record,) = (r for r in _json(baseline / "inventory.json")["assets"]
                     if r.get("kind") == "file" and r.get("path") == path)
        records.append(((baseline / path).as_posix(), record["bytes"], record["sha256"]))
    assert len({r[0] for r in records}) == len(records)
    return tuple(sorted(records))


RESOURCES = _resources()
TEXT_PATHS = tuple(
    path for path, _, _ in RESOURCES
    if not path.startswith((DEMO / "images").as_posix() + "/")
)


@pytest.fixture(scope="module")
def evidence():
    records = []
    yield records
    output = os.environ.get("SCREPH_CHECKOUT_EVIDENCE")
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def blobs():
    # One real Git batch; no text decoding or clean/smudge filters on the blobs.
    requests = "".join("HEAD:" + path + "\n" for path, _, _ in RESOURCES).encode("utf-8")
    stream = io.BytesIO(_git(ROOT, "cat-file", "--batch", input=requests))
    result = {}
    for path, size, digest in RESOURCES:
        sha, kind, length = stream.readline().decode("ascii").split()
        assert kind == "blob"
        data = stream.read(int(length))
        assert stream.read(1) == b"\n"
        assert hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False).hexdigest() == sha
        if size is not None:
            assert len(data) == size, path
        if digest is not None:
            assert hashlib.sha256(data).hexdigest() == digest, path
        result[path] = (sha, data)
    assert stream.read() == b""
    return result


@pytest.fixture
def checkout_tmp_path(tmp_path_factory):
    # Keep the disposable full-repository clone shallow on Windows. Several
    # tracked project artifacts already use long paths, so nesting this under
    # pytest's per-test directory can exceed Git for Windows' default limit.
    return tmp_path_factory.mktemp("git")


def _verify(root, path, blobs, evidence, scenario):
    sha, committed = blobs[path]
    data = (root / path).read_bytes()
    actual_sha = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False).hexdigest()
    evidence.append({"scenario": scenario, "path": path, "git_blob_sha": sha,
                     "working_blob_sha": actual_sha, "size_bytes": len(data),
                     "sha256": hashlib.sha256(data).hexdigest(), "matches": data == committed})
    assert data == committed and actual_sha == sha, (scenario, path)


@pytest.mark.parametrize("path,size,digest", RESOURCES, ids=[r[0] for r in RESOURCES])
def test_current_checkout_keeps_pinned_bytes(path, size, digest, blobs, evidence):
    _verify(ROOT, path, blobs, evidence, "actions-checkout")


def _clone(tmp_path, autocrlf, eol):
    destination = tmp_path / "checkout"
    _git(tmp_path, "clone", "--shared", "--no-checkout", "--", str(ROOT), str(destination))
    # Fixture paths exceed legacy Win32 MAX_PATH; keep the disposable checkout
    # usable without changing the EOL settings under test.
    _git(destination, "config", "core.longpaths", "true")
    _git(destination, "config", "core.autocrlf", autocrlf)
    _git(destination, "config", "core.eol", eol)
    return destination


@pytest.mark.parametrize("autocrlf,eol", [("true", "crlf"), ("input", "lf"), ("false", "crlf"), ("false", "lf")])
def test_fresh_git_checkout_ignores_eol_preferences_for_pins(checkout_tmp_path, autocrlf, eol, blobs, evidence):
    clone = _clone(checkout_tmp_path, autocrlf, eol)
    _git(clone, "checkout", "--detach", "HEAD")
    for path, _, _ in RESOURCES:
        _verify(clone, path, blobs, evidence, f"fresh:{autocrlf}:{eol}")
    # Ordinary source text is not turned into binary or given a repository-wide rule.
    assert _git(clone, "check-attr", "text", "diff", "--", "README.md").splitlines() == [
        b"README.md: text: unspecified", b"README.md: diff: unspecified"]
    if autocrlf == "true":
        assert b"\r\n" in (clone / "README.md").read_bytes()


def test_target_attributes_disable_only_eol_conversion():
    result = _git(ROOT, "check-attr", "-z", "text", "diff", "merge", "--", *TEXT_PATHS).split(b"\0")
    assert result.pop() == b""
    actual = {(path.decode(), attr.decode()): value.decode()
              for path, attr, value in zip(result[::3], result[1::3], result[2::3])}
    for path in TEXT_PATHS:
        assert actual[path, "text"] == "unset", path
        assert actual[path, "diff"] == "unspecified", path
        assert actual[path, "merge"] == "unspecified", path


def test_existing_crlf_checkout_can_be_refreshed_without_other_edits(checkout_tmp_path, blobs, evidence):
    clone = _clone(checkout_tmp_path, "true", "crlf")
    head = _git(clone, "rev-parse", "HEAD").decode().strip()
    # Real resource tree, but before the attributes arrive. Only the throwaway
    # clone's index/history is changed; no source files or remote refs are changed.
    _git(clone, "read-tree", head)
    _git(clone, "update-index", "--force-remove", ".gitattributes")
    old_tree = _git(clone, "write-tree").decode().strip()
    old_commit = _git(clone, "-c", "user.name=Checkout regression",
                      "-c", "user.email=checkout@example.invalid", "commit-tree", old_tree,
                      input=b"Attribute-free resource tree\n").decode().strip()
    # Populate the initially empty worktree; force is limited to this disposable clone.
    _git(clone, "checkout", "--force", "--detach", old_commit)
    before = {path: (clone / path).read_bytes() for path in TEXT_PATHS}
    assert all(before[path] != blobs[path][1] and before[path].replace(b"\r\n", b"\n") == blobs[path][1]
               for path in TEXT_PATHS)
    unrelated = clone / "README.md"
    local_edit = unrelated.read_bytes() + b"\r\nLocal change must survive.\r\n"
    unrelated.write_bytes(local_edit)
    sentinel = clone / "untracked-user-note.txt"
    sentinel.write_bytes(b"keep me\r\n")
    _git(clone, "checkout", "--detach", head)
    still_stale = [path for path in TEXT_PATHS if (clone / path).read_bytes() != blobs[path][1]]
    evidence.append({"scenario": "existing-checkout-before-refresh", "still_stale": still_stale})
    index_tree = _git(clone, "write-tree")
    # Never use reset --hard or renormalize the whole tree. These are known
    # unmodified/EOL-only test assets; the user procedure requires the same check.
    # Moving verified EOL-only copies aside also defeats a cached clean stat entry.
    backup = checkout_tmp_path / "pre-refresh-backup"
    for path in TEXT_PATHS:
        saved = backup / path
        saved.parent.mkdir(parents=True, exist_ok=True)
        (clone / path).rename(saved)
    _git(clone, "restore", "--source=HEAD", "--worktree", "--", *TEXT_PATHS)
    for path in TEXT_PATHS:
        _verify(clone, path, blobs, evidence, "existing-checkout-restored")
        assert (backup / path).read_bytes() == before[path]
    assert _git(clone, "write-tree") == index_tree
    assert unrelated.read_bytes() == local_edit
    assert sentinel.read_bytes() == b"keep me\r\n"
