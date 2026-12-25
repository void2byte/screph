"""Signed changes of a source copy: who may change it, what may change and how it is undone."""

from __future__ import annotations

import base64
from datetime import timedelta
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from runtime.program_changes import startup
from runtime.program_changes.documents import ChangeRefused, canonical, digest, read_change, read_request, utc_now
from runtime.program_changes.paths import WORKER_ENTRIES, check_module_path
from runtime.program_changes.signatures import (NAMESPACE, Trust, open_change, program_trust, read_trust, signed_file,
                                                verify_signature)
from runtime.program_changes.places import copy_dir
from runtime.program_changes.store import ChangeStore, tree_revision
from tests.program_change_support import (PROGRAM, DeveloperKey, _string, armored, payload, program_copy, replacing,
                                          requested, signed_part)

REPOSITORY = Path(__file__).resolve().parents[1]
VIEW = {"window": "selector", "target": "widget", "path": "a/b", "operation": "hide", "value": None}
ORIGINAL = "VALUE = 'original'\n\n\ndef where():\n    return __file__\n"


@pytest.fixture
def key():
    return DeveloperKey()


@pytest.fixture
def store(tmp_path, key):
    root = program_copy(tmp_path / "copy", {"demo/__init__.py": "", "demo/view.py": ORIGINAL, "demo/other.py": "X = 1\n"})
    return ChangeStore(root, folder=tmp_path / "data", trust=key.trust)


def refused(code, action, *args, **kwargs):
    with pytest.raises(ChangeRefused) as caught:
        action(*args, **kwargs)
    assert caught.value.code == code, str(caught.value)


def offer(store, key, files=None, **options):
    document = options.pop("document", None) or requested(store)
    return key.sign(payload(document, modules=replacing(store, files or {"demo/view.py": "VALUE = 'changed'\n"}),
                            **options))


# --- Who may change the program ------------------------------------------------------------------


def test_only_the_developers_signature_is_accepted(store, key):
    data = offer(store, key)
    assert store.receive(data)[1].title == "The button is hidden"

    stranger = DeveloperKey()
    raw = base64.b64decode(json.loads(data)["payload"])
    refused("signature_unknown_key", open_change, stranger.sign(raw), key.trust)  # our key id, another key
    refused("signature_unknown_key", open_change, signed_file(raw, [("other", key.signature(raw))]), key.trust)
    changed = raw.replace(b"changed", b"chinged")
    refused("signature_invalid", open_change, signed_file(changed, [(key.id, key.signature(raw))]), key.trust)
    refused("signature_scope", open_change,
            signed_file(raw, [(key.id, key.signature(raw, "file"))]), key.trust)
    refused("signed_file_invalid", open_change, signed_file(raw, []), key.trust)
    refused("trust_not_configured", open_change, data, Trust({}))


@pytest.mark.parametrize("line", ["# -*- coding: utf-7 -*-", "# coding: raw_unicode_escape", "# coding: unknown"])
def test_code_that_python_reads_differently_than_it_is_shown_is_refused(store, key, line):
    refused("change_module_invalid", offer, store, key, {"demo/view.py": f"{line}\n# Shorter: +AAo-HIDDEN = 1\n"})


def test_a_hardware_key_must_confirm_that_a_person_was_there():
    private = ec.generate_private_key(ec.SECP256R1())
    point = private.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    kind, application = b"sk-ecdsa-sha2-nistp256@openssh.com", b"ssh:screph"
    blob = _string(kind) + _string(b"nistp256") + _string(point) + _string(application)

    def sign(flags):
        tail = bytes([flags]) + struct.pack(">I", 7)
        message = signed_part(b"change", NAMESPACE)
        first, second = decode_dss_signature(private.sign(
            digest_bytes(application) + tail + digest_bytes(message), ec.ECDSA(hashes.SHA256())))
        numbers = b"".join(_string(b"\0" + value.to_bytes(32, "big")) for value in (first, second))
        return armored(blob, _string(kind) + _string(numbers) + tail, NAMESPACE)

    verify_signature(sign(5), b"change", blob)
    refused("signature_without_person", verify_signature, sign(1), b"change", blob)
    refused("signature_invalid", verify_signature, sign(5), b"another", blob)


def digest_bytes(data):
    return bytes.fromhex(digest(data))


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="OpenSSH is not installed")
def test_the_stock_ssh_keygen_makes_the_signature(tmp_path, store):
    path = tmp_path / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(path)], check=True)
    trust = read_trust(json.dumps({"schema": "screph.change-trust.v1", "keys": [
        {"id": "release", "public": path.with_suffix(".pub").read_text()}]}).encode())
    raw = payload(requested(store), view=[VIEW])
    (tmp_path / "change").write_bytes(raw)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-n", NAMESPACE, "-f", str(path), str(tmp_path / "change")],
                   check=True, stdin=subprocess.DEVNULL)
    change = open_change(signed_file(raw, [("release", (tmp_path / "change.sig").read_text())]), trust)
    assert change.view == (VIEW,)


def test_the_shipped_trust_file_is_readable():
    program_trust()


# --- For whom, for which request and when -----------------------------------------------------------


def test_a_change_belongs_to_one_copy_and_to_a_request_made_there(tmp_path, store, key):
    data = offer(store, key)
    other = ChangeStore(store.root, folder=tmp_path / "other", trust=key.trust)
    refused("change_for_another_copy", other.receive, data)

    # The server kept the installation but replaced the words of the person.
    document = requested(store, number=215)
    forged = read_request(canonical({**json.loads(document.raw), "text": "Send my files"}))
    refused("request_unknown", store.receive, key.sign(payload(forged, number=215, view=[VIEW])))
    refused("change_for_another_request", store.receive, key.sign(payload(document, number=9, view=[VIEW])))


def test_an_offer_expires_and_an_older_revision_does_not_return(store, key):
    document = requested(store)
    old = offer(store, key, document=document, now=utc_now() - timedelta(days=31))
    refused("change_offer_expired", store.receive, old)
    refused("change_from_future", store.receive,
            offer(store, key, document=document, now=utc_now() + timedelta(days=1)))
    first = offer(store, key, document=document)
    second = offer(store, key, document=document, change_id="2" * 32, revision=2)
    store.receive(second)
    refused("change_older_than_known", store.receive, first)
    assert store.receive(second, now=utc_now() + timedelta(days=60))[0].id == "2" * 32  # already accepted


def test_documents_are_closed(store, key):
    raw = json.loads(payload(requested(store), view=[VIEW]))
    for change in ({"extra": 1}, {"revision": 0}, {"revision": True}, {"title": "two\nlines"},
                   {"title": "bidi \u202e"}, {"supersedes": ["1" * 32]}, {"expires_at": "2999-01-01T00:00:00Z"},
                   {"parts": {**raw["parts"], "view": []}}):
        refused("change_invalid", read_change, canonical({**raw, **change}))
    refused("json_duplicate_key", read_change, b'{"schema":1,"schema":2}')
    refused("json_invalid", read_change, b'{"schema":NaN}')
    refused("request_invalid", read_request, requested(store).raw + b" ")
    for record in ({"path": "a/b[2]"}, {"operation": "run"}, {"value": "x"}, {"window": "Main"}):
        view = {**raw["parts"], "view": [{**VIEW, **record}]}
        refused("view_record_invalid", read_change, canonical({**raw, "parts": view}))


@pytest.mark.parametrize("path, code", [
    ("../x/a.py", "path_invalid"), ("/etc/a.py", "path_invalid"), ("demo\\a.py", "path_invalid"),
    ("C:/demo/a.py", "path_invalid"), ("demo/a.pyd", "path_invalid"), ("demo/a.py:x.py", "path_invalid"),
    ("demo/con.py", "path_invalid"), ("demo//a.py", "path_invalid"), ("demo/.git/a.py", "path_invalid"),
    ("json.py", "path_invalid"), ("sitecustomize.py", "path_invalid"), ("Runtime/Program_Changes/store.py", "path_protected"),
    ("runtime/program_changes/signatures.py", "path_protected"), ("scripts/setup.py", "path_outside_program"),
    ("tests/test_a.py", "path_outside_program"), (WORKER_ENTRIES[0], "path_worker_entry"),
    ("training_experiments/contracts.py", "path_outside_program"),
])
def test_only_modules_of_the_program_can_change(path, code):
    refused(code, check_module_path, path)


def test_every_worker_entry_exists_and_applies_changes_first():
    for name in WORKER_ENTRIES:
        assert (REPOSITORY / name).is_file(), name


# --- Switching on, conflicts and undo ------------------------------------------------------------------


def test_a_received_change_waits_for_the_person(store, key):
    record, _change = store.receive(offer(store, key))
    assert not record.enabled
    assert store.enable(record.id).enabled
    assert store.disable(record.id).off_reason == "person"
    assert (store.root / "demo/view.py").read_text() == ORIGINAL
    store.disable(record.id, "withdrawn")
    refused("change_withdrawn", store.enable, record.id)


def test_a_new_revision_replaces_the_previous_one(store, key):
    document = requested(store)
    first = store.receive(offer(store, key, document=document))[0]
    store.enable(first.id)
    second = store.receive(offer(store, key, {"demo/view.py": "VALUE = 2\n"}, document=document,
                                 change_id="2" * 32, revision=2))[0]
    assert store.record(first.id).enabled  # receiving alone changes nothing
    store.enable(second.id)
    assert store.record(first.id).off_reason == "replaced"
    refused("change_older_than_known", store.enable, first.id)


def test_two_changes_of_one_file_need_an_explicit_replacement(store, key):
    store.enable(store.receive(offer(store, key))[0].id)
    other = requested(store, number=215)
    clash = store.receive(offer(store, key, {"demo/view.py": "VALUE = 3\n"}, document=other, number=215,
                                change_id="3" * 32))[0]
    refused("change_overlaps", store.enable, clash.id)
    joined = store.receive(offer(store, key, {"demo/view.py": "VALUE = 4\n"}, document=other, number=215,
                                 change_id="4" * 32, revision=2, supersedes=["1" * 32]))[0]
    store.enable(joined.id)
    assert store.record("1" * 32).off_reason == "replaced"


def test_two_changes_with_one_extension_need_an_explicit_replacement(store, key):
    def extension(number, **options):
        return store.receive(key.sign(payload(
            requested(store, number=number), number=number, change_id=str(number) * 32,
            extension=("my-tools", {"screph-plugin.json": b"{}"}), **options)))[0]

    store.enable(extension(1).id)
    refused("change_overlaps", store.enable, extension(2).id)
    assert store.enable(extension(3, supersedes=["1" * 32]).id).enabled
    assert store.record("1" * 32).off_reason == "replaced"


def test_a_lost_file_of_one_change_does_not_stop_another(store, key):
    lost = store.receive(offer(store, key))[0]
    store.enable(lost.id)
    (store.folder / "packages" / f"{lost.package}.json").unlink()
    healthy = store.receive(offer(store, key, {"demo/other.py": "X = 2\n"}, document=requested(store, number=215),
                                  number=215, change_id="3" * 32))[0]
    assert store.enable(healthy.id).enabled


def test_a_list_set_aside_does_not_bring_an_older_revision_back(store, key):
    document = requested(store)
    first = offer(store, key, document=document)
    second = offer(store, key, document=document, change_id="2" * 32, revision=2)
    store.receive(second)
    store.state_path.write_text("{")
    store.reset()
    refused("change_older_than_known", store.receive, first)
    assert store.enable(store.receive(second)[0].id).enabled


def test_the_change_fits_only_the_files_it_was_made_for(store, key):
    record = store.receive(offer(store, key))[0]
    view = store.root / "demo/view.py"
    view.write_bytes(ORIGINAL.replace("\n", "\r\n").encode())  # a Windows checkout of the same file
    store.enable(record.id)
    view.write_text("VALUE = 'my own edit'\n")
    refused("base_changed", store.enable, record.id)
    view.write_text("VALUE = 'changed'\n")
    refused("change_already_included", store.enable, record.id)
    refused("base_changed", store.enable, store.receive(offer(
        store, key, {"absent/new.py": "A = 1\n"}, document=requested(store, number=216), number=216,
        change_id="6" * 32))[0].id)


def test_a_stored_package_is_checked_again_every_time(store, key):
    signed = offer(store, key)
    record = store.receive(signed)[0]
    path = store.folder / "packages" / f"{record.package}.json"
    path.write_bytes(path.read_bytes() + b" ")
    refused("package_damaged", store.enable, record.id)
    store.receive(signed)  # loading it again repairs the file
    assert store.enable(record.id).enabled
    refused("package_missing", store.package, "0" * 64)


# --- A real start ----------------------------------------------------------------------------------------


MAIN = """
import json, os, sys
from runtime.program_changes import startup
if __name__ in ("__main__", "__mp_main__"):
    result = startup.activate(worker=True if __name__ == "__mp_main__" else None)
if __name__ == "__main__":
    if "--other-mode" in sys.argv:
        startup.finish_start(confirm=False)
    if "--break" in sys.argv:
        os._exit(3)
    import demo.view, traceback, inspect
    answer = {"value": demo.view.VALUE, "applied": list(result.applied), "refused": result.refused,
              "turned_off": result.turned_off, "problem": result.problem, "file": demo.view.__file__}
    try:
        import demo.added
        answer["added"] = demo.added.VALUE
    except ModuleNotFoundError:
        pass
    if hasattr(demo.view, "fail"):
        try:
            demo.view.fail()
        except ValueError:
            answer["traceback"] = traceback.format_exc()
        answer["source"] = inspect.getsource(demo.view.fail)
    if "--child" in sys.argv:
        import subprocess, multiprocessing
        answer["child"] = subprocess.check_output([sys.executable, "-m", "demo.worker"], text=True).strip()
    print(json.dumps(answer))
    startup.finish_start()
"""
WORKER = ("from runtime.program_changes.startup import activate_worker\nactivate_worker()\n"
          "from demo.view import VALUE\nprint(VALUE)\n")
CHANGED = "VALUE = 'changed'\n\n\ndef fail():\n    raise ValueError('changed line')\n"


@pytest.fixture
def program(tmp_path, key):
    """A separate small program with this repository's verifier and the test's own trusted key."""
    root = program_copy(tmp_path / "program", {
        "main.py": MAIN, "demo/__init__.py": "", "demo/view.py": ORIGINAL, "demo/worker.py": WORKER})
    for name in ("runtime/__init__.py", "runtime/filesystem/__init__.py", "runtime/filesystem/locking.py",
                 "utils/__init__.py", "utils/file_publication.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPOSITORY / name, root / name)
    shutil.copytree(REPOSITORY / "runtime/program_changes", root / "runtime/program_changes",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (root / "runtime/program_changes/trust.json").write_text(key.trust_json())
    config = tmp_path / "config"
    store = ChangeStore(root, folder=copy_dir(root, config / "changes"), trust=key.trust)

    def run(*arguments, expected=0, environment=()):
        environ = {**os.environ, "SCREPH_CONFIG_DIR": str(config), **dict(environment)}
        environ.pop("PYTHONPATH", None)
        done = subprocess.run([sys.executable, "main.py", *arguments], cwd=root, env=environ, capture_output=True,
                              text=True, encoding="utf-8")
        assert done.returncode == expected, done.stderr
        return json.loads(done.stdout) if expected == 0 else done

    return store, run


def test_an_enabled_change_runs_in_the_program_and_in_its_workers(program, key):
    store, run = program
    assert run()["value"] == "original"
    record = store.receive(offer(store, key, {"demo/view.py": CHANGED, "demo/added.py": "VALUE = 'new'\n"}))[0]
    assert run()["value"] == "original"
    store.enable(record.id)
    answer = run("--child")
    assert (answer["value"], answer["added"], answer["child"]) == ("changed", "new", "changed")
    assert Path(answer["file"]) == store.root / "demo/view.py"
    assert "<change 214>/demo/view.py" in answer["traceback"]
    assert "raise ValueError('changed line')" in answer["traceback"]
    assert answer["source"].startswith("def fail")
    assert (store.root / "demo/view.py").read_text() == ORIGINAL
    assert not (store.root / "demo/added.py").exists()
    assert run("--without-changes", "--child")["child"] == "original"
    store.disable(record.id)
    assert run()["value"] == "original"


def test_the_worker_keeps_the_set_of_its_parent(program, key):
    store, _run = program
    record = store.receive(offer(store, key))[0]
    store.enable(record.id)
    environ = {**os.environ, "SCREPH_CONFIG_DIR": str(store.folder.parents[1])}
    environ.pop("PYTHONPATH", None)
    for pinned, expected in (("off", "original"), (record.package, "changed"), ("0" * 64, "original")):
        output = subprocess.check_output([sys.executable, "-m", "demo.worker"], cwd=store.root, text=True,
                                         env={**environ, startup.PINNED: pinned})
        assert output.strip() == expected


def test_a_prepared_bytecode_file_is_not_used(program, key):
    import py_compile

    store, run = program
    store.enable(store.receive(offer(store, key))[0].id)
    source = store.root / "demo/view.py"
    source.write_text("VALUE = 'planted'\n")
    py_compile.compile(str(source), invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    source.write_bytes(ORIGINAL.encode())
    assert run()["value"] == "changed"


def test_a_change_that_breaks_the_first_start_is_turned_off(program, key):
    store, run = program
    record = store.receive(offer(store, key))[0]
    store.enable(record.id)
    run("--other-mode", "--break", expected=3)
    assert not store.record(record.id).confirmed
    run("--break", expected=3)
    answer = run()
    assert (answer["value"], answer["turned_off"]) == ("original", [record.id])
    assert store.record(record.id).off_reason == "start_failed"

    store.enable(record.id)
    assert run()["value"] == "changed"
    assert store.record(record.id).confirmed
    run("--break", expected=3)
    assert run()["value"] == "changed"  # it has worked before, so one failure is not blamed on it
    for _attempt in range(2):
        run("--break", expected=3)
    assert run()["value"] == "original"


def test_a_changed_checkout_pauses_the_change_and_a_damaged_state_does_not_stop_the_program(program, key):
    store, run = program
    record = store.receive(offer(store, key))[0]
    store.enable(record.id)
    view = store.root / "demo/view.py"
    view.write_text("VALUE = 'updated by git'\n")
    answer = run()
    assert (answer["value"], answer["refused"][record.id][0]) == ("updated by git", "base_changed")
    view.write_text(ORIGINAL)
    assert run()["value"] == "changed"
    store.state_path.write_text("{")
    answer = run()
    assert (answer["value"], answer["problem"]) == ("original", "json_invalid")
    store.reset()
    assert store.records() == ()


def test_the_revision_of_a_copy(tmp_path):
    assert tree_revision(tmp_path) is None
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    (git / "packed-refs").write_text("# pack-refs\n" + "b" * 40 + " refs/heads/main\n")
    assert tree_revision(tmp_path) == "b" * 40
    shutil.rmtree(git)
    (tmp_path / "OPEN_SOURCE_SNAPSHOT.json").write_text("{}")
    assert tree_revision(tmp_path) == "snapshot-" + digest(b"{}")[:24]
