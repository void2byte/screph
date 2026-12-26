"""Network-free exercises for the same publisher, authenticated pull and transactional switch."""

from hashlib import sha256
import io
import json
from pathlib import Path
from zipfile import ZipFile

from cryptography.exceptions import InvalidSignature
import pytest

from runtime.node_updates.client import download
from runtime.node_updates.feed import canonical, checksum, publish, signing_key, unpack, verify_release, verify_kit
from runtime.node_updates.host import respond
from runtime.node_updates.transaction import Installation


class Services:
    busy = False
    fail = False
    starts = 0

    def stop(self, *, recovering):
        return not self.busy

    def validate(self, stage):
        verify_kit(stage, "window", exact=True)

    def start(self):
        self.starts += 1
        if self.fail:
            self.fail = False
            raise RuntimeError("cold start")


def kit(root, version, *, requires=(), kind="window"):
    archive = root / (version + ".zip")
    name = "runtime/host_execution/" + ("window_service.py" if kind == "window" else "process_node.py")
    payload = version.encode()
    doc = dict(schema=f"screph.{kind}.windows.17", requires=requires, files={name: sha256(payload).hexdigest()})
    with ZipFile(archive, "x") as z:
        z.writestr(name, payload)
        z.writestr(kind + "-node.json", canonical(doc))
    return archive


def packages(path, versions):
    with ZipFile(path, "x") as z:
        for name, version in versions.items():
            directory = f"{name.replace('-', '_')}-{version}.dist-info"
            z.writestr(f"{directory}/METADATA", f"Name: {name}\nVersion: {version}\n")
            if name == "eclipse-zenoh":
                z.writestr("zenoh/zenoh.pyd", version.encode())
                z.writestr(f"{directory}/licenses/NOTICE.md", "notice")
    return path


@pytest.fixture
def feed(tmp_path):
    root, client = tmp_path / "host", tmp_path / "installation"
    root.mkdir()
    client.mkdir()
    key = signing_key(root, generate=True)
    (root / "public.hex").write_text(key.public_key().public_bytes_raw().hex(), "ascii")
    dest = client / "node"
    unpack(kit(root, "first"), dest, "window")
    (dest / "observations").mkdir()
    (dest / "observations" / "unchanged").write_bytes(b"untouched")
    (dest / "python312._pth").write_bytes(b"existing installation")
    deps = root / "deps.zip"
    with ZipFile(deps, "x") as z:
        z.writestr("example/__init__.py", b"dependency")
    info = publish(root, {"window": kit(root, "second"), "packages": deps})
    return root, Installation(client, "window", Services()), info


def test_publication_is_signed_and_tampering_is_rejected(feed):
    host, _, index = feed
    public = (host / "public.hex").read_text()
    raw = (host / "current.json").read_bytes()
    assert verify_release(raw, public) == index
    with pytest.raises(InvalidSignature):
        verify_release(raw.replace(b'"generation":1', b'"generation":2'), public)
    assert publish(host, dict(window=host / "second.zip", packages=host / "deps.zip")) == index


def test_pull_resumes_and_does_not_transfer_an_unchanged_blob(feed):
    host, installation, index = feed
    part = index["parts"]["window"]
    ref = part["sha256"]
    source = (host / "blobs" / ref).read_bytes()
    requests = [dict(poll="example"), dict(get=ref, offset=4), dict(result={"installed": True})]
    reply = io.BytesIO()
    assert respond(host, "example", io.BytesIO(b"".join(canonical(r)+b"\n" for r in requests)), reply)["installed"]
    reply.seek(0)
    assert json.loads(reply.readline())["release"] == index
    cache = installation.base
    (cache / (ref + ".partial")).write_bytes(source[:4])
    log = io.BytesIO()
    assert download(cache, part, reply, log).read_bytes() == source
    assert json.loads(log.getvalue()) == requests[1]
    assert download(cache, part, None, None).read_bytes() == source
    with pytest.raises(ValueError, match="unknown_package"):
        respond(host, "example", io.BytesIO(b'{"poll":"example"}\n{"get":"../signing.bin","offset":0}\n'), io.BytesIO())


def test_idle_switch_preserves_data_and_never_uses_an_older_release(feed):
    root, owner, info = feed
    before = checksum(owner.node / "window-node.json")

    def get(row):
        return root / "blobs" / row["sha256"]

    assert owner.update(info, get, activate=False) == "staged"
    owner.services.busy = True
    assert owner.update(info, get, activate=True) == "busy"
    assert checksum(owner.node / "window-node.json") == before
    owner.services.busy = False
    assert owner.update(info, get, activate=True) == "installed"
    assert owner.update(info, None, activate=True) == "current"
    assert owner.services.starts == 1
    assert (owner.node / "packages/example/__init__.py").read_bytes() == b"dependency"
    assert (owner.node / "python312._pth").read_bytes() == b"existing installation"
    assert (owner.node / "observations/unchanged").read_bytes() == b"untouched"
    with pytest.raises(ValueError, match="downgrade"):
        owner.update(dict(info, generation=0), get, activate=True)


def test_failed_new_service_rolls_back_libraries_and_dependency_set(feed):
    host, owner, info = feed
    old = checksum(owner.node / "window-node.json")
    owner.services.fail = True
    with pytest.raises(RuntimeError, match="cold start"):
        owner.update(info, lambda r: host / "blobs" / r["sha256"], activate=True)
    assert owner.services.starts == 2
    assert not owner.transaction.exists() and not owner.state.exists()
    assert checksum(owner.node / "window-node.json") == old
    assert not (owner.node / "packages").exists()


@pytest.mark.parametrize("name", ["../credentials", "/global", r"folder\..\file", "C:/file", "dev/CON", "a/file:stream"])
def test_unpack_never_writes_external_files(tmp_path, name):
    file = tmp_path / "bad.zip"
    with ZipFile(file, "x") as z:
        z.writestr(name, "bad")
    with pytest.raises(ValueError, match="member_name"):
        unpack(file, tmp_path / "output", "packages")
    assert not (tmp_path / "output").exists()


def test_check_does_not_stop_a_service_or_roll_back_an_interrupted_change(feed):
    host, owner, info = feed
    owner.transaction.write_bytes(b"{}")
    assert owner.update(info, None, activate=False) == "interrupted"
    assert owner.transaction.is_file() and owner.services.starts == 0


def test_inherit_slot_acl_and_update_the_native_dlls_as_one_unit(feed):
    host, owner, info = feed
    deps = host / "native.zip"
    library = "pywintypes312.dll"
    with ZipFile(deps, "x") as z:
        z.writestr("pywin32_system32/" + library, b"new")
    (owner.node / library).write_bytes(b"original")
    release = publish(host, dict(window=host / "second.zip", packages=deps))

    def get(row):
        return host / "blobs" / row["sha256"]

    owner.services.fail = True
    with pytest.raises(RuntimeError, match="cold start"):
        owner.update(release, get, activate=True)
    assert (owner.node / library).read_bytes() == b"original"
    assert owner.update(release, get, activate=True) == "installed"
    assert (owner.node / library).read_bytes() == b"new"
    if __import__("os").name == "nt":
        import win32security
        acl = win32security.GetFileSecurity(str(owner.node / "runtime"), win32security.DACL_SECURITY_INFORMATION)
        assert not acl.GetSecurityDescriptorControl()[0] & 0x1000  # SE_DACL_PROTECTED


@pytest.mark.parametrize("found", ["existing", "standard", "path", "missing"])
def test_python_is_transferred_only_to_a_machine_without_a_compatible_installation(feed, monkeypatch, found):
    from runtime.node_updates import host as updater
    host, owner, info = feed
    installer = host / "installer.exe"
    installer.write_bytes(b"installer")
    publish(host, dict(window=host / "second.zip", packages=host / "deps.zip", python=installer))
    sent = []
    replies = iter([found.encode(), b"installed"])
    monkeypatch.setattr(updater, "command", lambda *args, **kwargs: next(replies))

    def send(node, config, file, *, suffix):
        sent.append((file.read_bytes(), suffix))
        return "RuntimeTransfer-" + "0" * 32 + suffix

    monkeypatch.setattr(updater, "send_file", send)
    config = dict(installations=dict(window="WindowRuntime/test"))
    answer = updater.ensure_python(host, "test", config)
    assert answer == ("installed" if found == "missing" else found)
    assert sent == ([(b"installer", ".exe")] if found == "missing" else [])


def test_driver_is_not_downloaded_when_usable(tmp_path, monkeypatch):
    from runtime.node_updates import client
    from types import SimpleNamespace
    monkeypatch.setattr(client.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    assert client.ensure_driver(tmp_path, {}, None, tmp_path) == "present"


def test_application_holds_the_client_until_finished(feed, monkeypatch):
    from runtime.filesystem.locking import exclusive_file_lock
    from runtime.program.clients import Client
    from runtime.node_updates import host as updater
    from types import SimpleNamespace
    root, owner, info = feed
    monkeypatch.setattr(Client, "resolve", lambda node: SimpleNamespace(directory=root))
    monkeypatch.setattr(updater, "exchange", lambda root, node, config, action: action)
    with exclusive_file_lock(root / "scenario.lock"):
        assert updater._apply(root, "example", {}) == {"state": "busy"}
    assert updater._apply(root, "example", {}) == "apply"


def test_release_builds_both_kits_and_keeps_signed_dependencies(feed):
    from runtime.node_updates.host import build_release
    host, owner, initial = feed
    versions = {"eclipse-zenoh": "1.10.2+screph.4", "numpy": "1.26.4", "xxhash": "3.8.1",
                "zstandard": "0.25.0", "cryptography": "50.0.0", "pywin32": "312",
                "Pillow": "12.3.0", "hidapi": "0.15.0", "defusedxml": "0.7.1"}
    initial = publish(host, dict(window=host / "second.zip", packages=packages(host / "full.zip", versions)))
    changed = build_release(host)
    assert changed["parts"]["packages"] == initial["parts"]["packages"]
    assert set(changed["parts"]) == {"window", "process", "packages"}
    assert build_release(host) == changed


@pytest.mark.parametrize("role,requirement", [
    ("window", "eclipse-zenoh==1.10.2+screph.4"), ("process", "cryptography>=42"),
    ("process", 'pywin32==312; sys_platform == "win32"'),
])
def test_publisher_rejects_mismatch_before_advancing_the_feed(feed, role, requirement):
    host, _, _ = feed
    old = (host / "current.json").read_bytes()
    deps = packages(host / "stale.zip", {"eclipse-zenoh": "1.10.2+screph.3", "cryptography": "41.0"})
    artifacts = dict(window=host / "second.zip", packages=deps)
    artifacts[role] = kit(host, "bad", requires=[requirement], kind=role)
    with pytest.raises(ValueError, match="update.dependency_mismatch:" + role):
        publish(host, artifacts)
    assert (host / "current.json").read_bytes() == old


def test_only_the_qualified_wheel_can_replace_zenoh(feed, monkeypatch):
    from runtime.node_updates import dependencies
    host, _, _ = feed
    wanted = "1.10.2+screph.4"
    wheel = packages(host / f"eclipse_zenoh-{wanted}-cp311-abi3-win_amd64.whl", {"eclipse-zenoh": wanted})
    pin = host / "wheel.sha256"
    monkeypatch.setattr(dependencies, "ZENOH_PIN", pin)
    pin.write_text(f"{checksum(wheel)}  {wheel.name}", "ascii")
    deps = packages(host / "stale.zip", {"eclipse-zenoh": "1.10.2+screph.3", "other": "1"})
    window = kit(host, "next", requires=["eclipse-zenoh==" + wanted, "other>=1"])
    artifacts = dict(window=window, packages=deps)
    output = host / "prepared.zip"
    with pytest.raises(ValueError, match="missing_wheel"):
        dependencies.prepare_packages(artifacts, output, host / "missing")
    assert dependencies.prepare_packages(artifacts, output, host) == output
    with ZipFile(output) as z:
        assert z.read("zenoh/zenoh.pyd") == wanted.encode()
        assert z.read("other-1.dist-info/METADATA") == b"Name: other\nVersion: 1\n"
        assert any(p.endswith("/licenses/NOTICE.md") for p in z.namelist())
        assert all("screph.3" not in p for p in z.namelist())
    assert dependencies.package_versions(deps)["eclipse-zenoh"].endswith(".3")
    wheel.write_bytes(b"wrong wheel")
    with pytest.raises(ValueError, match="wheel_hash"):
        dependencies.prepare_packages(artifacts, host / "other.zip", host)
    assert not (host / "other.zip").exists()


def test_local_status_preserves_last_confirmed_generation_without_applying(feed, monkeypatch):
    from runtime.node_updates import host as updater
    host, _, release = feed
    roles = {"window": "WindowRuntime/test"}
    (host / "nodes.json").write_bytes(canonical({"example": dict(installations=roles)}))
    replies = iter([dict(window="current", generation=release["generation"]), dict(state="busy"),
                    dict(error="update.missing_request"), dict(window="staged", generation=2)])
    monkeypatch.setattr(updater, "_apply", lambda *_: next(replies))
    assert updater.status(host, [])["nodes"]["example"]["state"] == "unconfirmed"
    for state in ("current", "busy", "no_reply", "staged"):
        updater.sync(host, "apply", [])
        row = updater.status(host, [])["nodes"]["example"]
        assert row["state"] == state and row["last_confirmed_generation"] == release["generation"]
    with pytest.raises(ValueError, match="unknown_node"):
        updater.status(host, ["other"])



def test_launch_waits_for_update_but_does_not_queue_behind_another_app(feed, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from runtime.filesystem.locking import exclusive_file_lock
    from runtime.program.clients import Client

    root, owner, initial = feed
    client = Client("0" * 32, "example", ())
    monkeypatch.setattr(Client, "directory", property(lambda self: root))
    started = Event()

    def launch():
        started.set()
        return client.hold_for_launch(lambda directory: directory == root)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with exclusive_file_lock(root / "runtime-switch.lock"):
            future = pool.submit(launch)
            assert started.wait(timeout=3)
            with pytest.raises(TimeoutError):
                future.result(timeout=.15)
        assert future.result(timeout=3)
    assert not client.hold_for_launch(lambda directory: False)


@pytest.mark.skipif(__import__("os").name != "nt", reason="the node side runs Windows PowerShell")
@pytest.mark.parametrize("case", ["received", "corrupted", "name_taken", "folder_taken"])
def test_transfer_goes_through_sftp_and_claims_only_a_new_verified_name(tmp_path, monkeypatch, case):
    import os
    import shutil
    import subprocess
    from types import SimpleNamespace
    from runtime.node_updates import host as updater

    profile, source = tmp_path / "profile", tmp_path / "out" / "blob"
    profile.mkdir()
    source.parent.mkdir()
    payload = os.urandom(300 * 1024)
    source.write_bytes(payload)
    token = "1" * 32
    monkeypatch.setattr(updater, "uuid4", lambda: SimpleNamespace(hex=token))
    existing = {"name_taken": profile / f"RuntimeTransfer-{token}.bin",
                "folder_taken": profile / f"RuntimeTransfer-{token}.part" / "kept"}.get(case)
    if existing:
        existing.parent.mkdir(exist_ok=True)
        existing.write_bytes(b"kept")

    def node(args, **kwargs):
        if Path(args[0]).name == "sftp.exe":
            # The SFTP subsystem: mkdir refuses an existing path; put writes below the user's profile.
            for verb, *paths in (line.split() for line in kwargs["input"].decode("ascii").splitlines()):
                if verb == "mkdir":
                    try:
                        (profile / paths[0]).mkdir()
                    except FileExistsError:
                        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"")
                else:
                    assert verb == "put"
                    shutil.copyfile(Path(kwargs["cwd"]) / paths[0], profile / paths[1])
                    if case == "corrupted":
                        (profile / paths[1]).write_bytes(payload[:108544])
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        assert Path(args[0]).name == "ssh.exe" and "input" not in kwargs  # no file bytes on a remote stdin
        script = args[-1].split("-EncodedCommand ")[1]
        return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
                              env=dict(os.environ, USERPROFILE=str(profile)))

    def transfers():
        # PowerShell may create AppData in a fresh profile; only the transfer's own entries matter.
        return sorted(p.relative_to(profile) for p in profile.glob("RuntimeTransfer-*")) + sorted(
            p.relative_to(profile) for p in profile.glob("RuntimeTransfer-*/*"))

    monkeypatch.setattr(updater, "subprocess", SimpleNamespace(run=node))
    if case == "received":
        name = updater.send_file("example", {}, source, suffix=".bin")
        assert transfers() == [Path(name)] and (profile / name).read_bytes() == payload
        return
    with pytest.raises(ValueError, match="update.(transfer_failed|bootstrap_failed)"):
        updater.send_file("example", {}, source, suffix=".bin")
    assert transfers() == ([existing.parent.relative_to(profile), existing.relative_to(profile)]
                           if case == "folder_taken" else [existing.relative_to(profile)] if existing else [])
    assert existing is None or existing.read_bytes() == b"kept"
