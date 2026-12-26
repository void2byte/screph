"""Host-side release publisher and read-only stream. SSH authenticates existing Windows owners."""

from __future__ import annotations

import argparse
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Timer
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from .feed import BLOCK, INDEXES, MAX_INDEX, canonical, check, checksum, publish, signing_key, verify_release, write

MODULE = Path(__file__).parent
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REMOTE = r"%LOCALAPPDATA%\Screph\RuntimeUpdates"
CONFIRMED = ("current", "installed", "identical")


def respond(root, node, reader, writer):
    index = root / "current.json"
    raw = index.read_bytes() if index.exists() else b"null"
    allowed = {}
    if raw != b"null":
        public = (root / "public.hex").read_text("ascii")
        release = verify_release(raw, public)
        allowed = {r["sha256"]: r["size"] for r in release["parts"].values()}
    started = False
    while True:
        line = reader.readline(MAX_INDEX + 1)
        check(line.endswith(b"\n") and len(line) <= MAX_INDEX, "missing_request")
        req = json.loads(line)
        if "result" in req:
            check(isinstance(req["result"], dict), "response")
            return req["result"]
        if not started:
            check(req == {"poll": node}, "wrong_node")
            started = True
            writer.write(raw + b"\n")
        else:
            check(set(req) == {"get", "offset"} and req["get"] in allowed, "unknown_package")
            ref, offset = req["get"], req["offset"]
            check(type(offset) is int and 0 <= offset < allowed[ref], "offset")
            with (root / "blobs" / ref).open("rb") as stream:
                stream.seek(offset)
                writer.write(canonical(dict(size=allowed[ref] - offset)) + b"\n")
                while block := stream.read(BLOCK):
                    writer.write(block)
        writer.flush()


def openssh(tool, node, config):
    check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}", node), "alias")
    tools = Path(os.environ["SystemRoot"]) / "System32/OpenSSH"
    args = [str(tools / tool), "-q", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3"]
    if config.get("config"):
        args += ["-F", config["config"]]
    return args


def link(node, config):
    return openssh("ssh.exe", node, config) + ["-T", node]


def command(node, config, script, *, timeout=120):
    encoded = b64encode(("$ProgressPreference='SilentlyContinue'\n$ErrorActionPreference='Stop'\n" +
                         script).encode("utf-16le")).decode("ascii")
    proc = subprocess.run(link(node, config) + ["powershell.exe -NoProfile -NonInteractive -EncodedCommand " + encoded],
                          capture_output=True, timeout=timeout, creationflags=HIDDEN)
    if proc.returncode:
        # Do not log paths, credentials, SSH arguments or the remote shell environment.
        raise ValueError("update.bootstrap_failed")
    return proc.stdout.strip()


def send_file(node, config, file, *, suffix=None):
    """Upload through the node's SFTP subsystem, then claim a new name in the user's profile.

    Never stream a file through a remote PowerShell's stdin: Win32-OpenSSH hands the command overlapped
    pipes, and Windows PowerShell's synchronous reads stall after about 106 KB without an error.
    SFTP ``mkdir`` fails on an existing path, so the upload lands only in a folder this call created.
    The node accepts the file only with the expected size and SHA-256 and never replaces an existing one.
    """
    suffix = suffix or file.suffix
    check(re.fullmatch(r"\.[a-z0-9]{1,6}", suffix), "file_type")
    check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", file.name), "file_name")
    token = uuid4().hex
    name = "RuntimeTransfer-" + token + suffix
    folder = "RuntimeTransfer-" + token + ".part"
    size, digest = file.stat().st_size, checksum(file)
    batch = f"mkdir {folder}\nput {file.name} {folder}/{name}\n".encode("ascii")
    proc = subprocess.run(openssh("sftp.exe", node, config) + ["-b", "-", node], input=batch, cwd=file.parent,
                          capture_output=True, timeout=240, creationflags=HIDDEN)
    if proc.returncode:
        # Do not log paths, credentials, SSH arguments or the remote shell environment.
        raise ValueError("update.transfer_failed")
    answer = command(node, config, rf"""
$part=Join-Path $env:USERPROFILE '{folder}'
$file=Join-Path $part '{name}'
if ((Get-Item -LiteralPath $part -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {{ throw 'indirect folder' }}
try {{
    if ((Get-Item -LiteralPath $file -Force).Length -ne {size}) {{ throw 'size' }}
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ine '{digest}') {{ throw 'hash' }}
    [IO.File]::Move($file, (Join-Path $env:USERPROFILE '{name}'))
}} finally {{
    if (Test-Path -LiteralPath $file) {{ Remove-Item -LiteralPath $file -Force }}
    Remove-Item -LiteralPath $part -Force
}}
'received'
""")
    check(answer == b"received", "transfer")
    return name


def ensure_python(root, node, config):
    """Select the local interpreter first. Transfer an installer only if none is suitable."""
    slot = config["installations"]["window"]
    check(re.fullmatch(r"WindowRuntime/[a-zA-Z0-9_-]+", slot), "slot")
    script = "& {\n" + (MODULE / "python.ps1").read_text("utf8") + "\n} -Slot '" + slot + "'"
    result = command(node, config, script)
    if result != b"missing":
        check(result in {b"path", b"existing", b"standard"}, "invalid_python")
        return result.decode("ascii")
    public = (root / "public.hex").read_text("ascii")
    verified = verify_release((root / "current.json").read_bytes(), public)
    part = verified["parts"]["python"]
    file = root / "blobs" / part["sha256"]
    check(checksum(file) == part["sha256"], "installer_changed")
    name = send_file(node, config, file, suffix=".exe")
    answer = command(node, config, script + f" -Installer '{name}' -Digest '{part['sha256']}'", timeout=600)
    check(answer == b"installed", "python_setup")
    return "installed"


def install_poller(root, node, config):
    """One-time bootstrap, pinned to this host's key. Never changes an owner's pairing."""
    public = (root / "public.hex").read_text("ascii")
    check(set(config["installations"]) <= set(INDEXES) and "window" in config["installations"], "roles")
    for kind, relative in config["installations"].items():
        check(re.fullmatch(kind.capitalize() + r"Runtime/[a-zA-Z0-9_-]+", relative), "slot")
    selected = ensure_python(root, node, config)
    info = dict(public=public, node=node, backend=config["backend"], installations=config["installations"])
    with tempfile.TemporaryDirectory(dir=root) as temp:
        file = Path(temp) / "poller.zip"
        with ZipFile(file, "x", ZIP_DEFLATED) as z:
            z.writestr("enrollment.json", canonical(info))
            z.writestr("runtime/__init__.py", "")
            for name in ("__init__.py", "client.py", "bootstrap.py", "feed.py", "transaction.py", "windows.py", "services.py"):
                z.write(MODULE / name, "runtime/node_updates/" + name)
        checksum_ = checksum(file)
        name = send_file(node, config, file)
    uploaded = command(node, config, rf"""
$zip = Join-Path $env:USERPROFILE '{name}'
if ((Get-FileHash -LiteralPath $zip).Hash -ine '{checksum_}') {{throw 'hash'}}
$root = Join-Path $env:LOCALAPPDATA 'Screph'
$base = Join-Path $root 'RuntimeUpdates'
if (Test-Path -LiteralPath $base) {{
    $entry = Get-Item -LiteralPath $base
    if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        !(Test-Path -LiteralPath "$base\enrollment.json") -or
        (Get-Content -LiteralPath "$base\enrollment.json" -Raw | ConvertFrom-Json).public -cne '{public}') {{
        throw 'another installation'
    }}
}}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$stage = Join-Path $root ('RuntimePoll-' + [guid]::NewGuid().ToString('N'))
[IO.Compression.ZipFile]::ExtractToDirectory($zip,$stage)
if (Test-Path -LiteralPath $base) {{
    $backup = Join-Path $root ('RuntimePrior-' + [guid]::NewGuid().ToString('N'))
    if ((Split-Path -Parent $backup) -ine $root -or (Split-Path -Parent $base) -ine $root) {{throw 'path'}}
    Move-Item -LiteralPath $base -Destination $backup
}}
try {{
    if ((Split-Path -Parent $stage) -ine $root -or (Split-Path -Parent $base) -ine $root) {{throw 'path'}}
    Move-Item -LiteralPath $stage -Destination $base
    if ($backup -and (Test-Path -LiteralPath "$backup\blobs")) {{
        $cache = Join-Path $backup 'blobs'
        if ((Get-Item -LiteralPath $cache).Attributes -band [IO.FileAttributes]::ReparsePoint) {{ throw 'indirect cache' }}
        if ([IO.Path]::GetDirectoryName($cache) -ine $backup) {{throw 'cache'}}
        Move-Item -LiteralPath $cache -Destination $base
    }}
    if ($backup -and (Test-Path -LiteralPath "$backup\driver-request.json")) {{
        Copy-Item -LiteralPath "$backup\driver-request.json" -Destination $base
    }}
}} catch {{
    if ($backup -and !(Test-Path -LiteralPath $base)) {{Move-Item -LiteralPath $backup -Destination $base}}
    throw
}}
Remove-Item -LiteralPath $zip
'installed'
""")
    if uploaded == b"installed" and selected != "existing":
        provision(root, node, config, public)
        return b"pairing_required"
    return uploaded


def provision(root, node, config, public):
    """Use a suitable standard or PATH Python to create the first isolated kit."""
    raw = root / "current.json"
    manifest = verify_release(raw.read_bytes(), public)
    digest = checksum(raw)
    slot = config["installations"]["window"]
    check(re.fullmatch(r"WindowRuntime/[a-zA-Z0-9_-]+", slot), "slot")
    transfers = {"release.json": raw}
    for key in ("window", "packages"):
        ref = manifest["parts"][key]["sha256"]
        path = root / "blobs" / ref
        check(checksum(path) == ref, "dependency_changed")
        transfers["blobs/" + ref] = path
    for target, path in transfers.items():
        name = send_file(node, config, path, suffix=".bin")
        command(node, config, rf"""
$base=Join-Path $env:LOCALAPPDATA 'Screph\RuntimeUpdates'
$from=Join-Path $env:USERPROFILE '{name}'
$folder=Join-Path $base 'blobs'
[IO.Directory]::CreateDirectory($folder) | Out-Null
if ((Get-Item -LiteralPath $folder).Attributes -band [IO.FileAttributes]::ReparsePoint) {{ throw 'indirect folder' }}
$to=[IO.Path]::GetFullPath((Join-Path $base '{target}'))
if ([IO.Path]::GetDirectoryName($to) -notin @($folder,$base)) {{ throw 'target' }}
if ((Get-FileHash -LiteralPath $from).Hash -ine '{checksum(path)}') {{ throw 'hash' }}
if (Test-Path -LiteralPath $to) {{
    if ((Get-FileHash -LiteralPath $to).Hash -ine '{checksum(path)}') {{ throw 'existing file changed' }}
    Remove-Item -LiteralPath $from
}} else {{ Move-Item -LiteralPath $from -Destination $to }}
""")
    select = (MODULE / "python.ps1").read_text("utf8")
    command(node, config, rf"""
$python = & {{
{select}
}} -Slot '{slot}' -Executable
$homeDir=Join-Path $env:LOCALAPPDATA 'Screph\RuntimeUpdates'
& $python -B -I -c "import sys; sys.path.insert(0,sys.argv.pop(1)); from runtime.node_updates.bootstrap import provision; from pathlib import Path; provision(Path(sys.path[0]),sys.argv[1])" $homeDir '{digest}'
if ($LASTEXITCODE -ne 0) {{ throw 'initial setup' }}
""", timeout=480)


def exchange(root, node, config, action):
    check(action in ("driver", "stage", "apply"), "action")
    slot = config["installations"]["window"]
    check(re.fullmatch(r"WindowRuntime/[a-zA-Z0-9_-]+", slot), "slot")
    slot = slot.replace("/", "\\")
    executable = rf"%LOCALAPPDATA%\Screph\{slot}\node\python.exe"
    code = "import sys; sys.path.insert(0,r'" + REMOTE + "'); from runtime.node_updates.client import main; sys.exit(main())"
    launch = rf'"{executable}" -E -s -B -c "{code}" {action}'
    with subprocess.Popen(link(node, config) + [launch], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=HIDDEN) as proc:
        timer = Timer(900, proc.kill)
        timer.start()
        try:
            result = respond(root, node, proc.stdout, proc.stdin)
            if proc.wait(timeout=15) and "error" not in result:
                raise ValueError("update.exit")
            return result
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def _confirmed(row, config):
    """A staged or incomplete reply must never count as a finished switch."""
    if "error" not in row and all(row.get(role) in CONFIRMED for role in config["installations"]):
        return row.get("generation")


def _apply(root, node, config):
    from runtime.filesystem.locking import exclusive_file_lock
    from runtime.program.clients import Client

    # A running application keeps the client. Never preempt it for an update.
    lock = Client.resolve(node).directory / "scenario.lock"
    with exclusive_file_lock(root / (node + ".sync")):
        old = root / (node + ".json")
        if old.exists() and (root / "current.json").exists():
            previous = json.loads(old.read_bytes())
            desired = json.loads((root / "current.json").read_bytes())["release"]["generation"]
            if _confirmed(previous, config) == desired:
                return exchange(root, node, config, "stage")
        try:
            with exclusive_file_lock(lock.with_name("runtime-switch.lock")), exclusive_file_lock(lock):
                return exchange(root, node, config, "apply")
        except (PermissionError, BlockingIOError):
            return {"state": "busy"}


def status(root, selected):
    """Inspect the signed feed and the last poll of each node locally, without opening SSH."""
    from .dependencies import verify_packages

    release = verify_release((root / "current.json").read_bytes(), (root / "public.hex").read_text("ascii"))
    artifacts = {}
    for kind, part in release["parts"].items():
        if kind in (*INDEXES, "packages"):
            path = root / "blobs" / part["sha256"]
            check(checksum(path) == part["sha256"], "blob_corrupted")
            artifacts[kind] = path
    fleet = json.loads((root / "nodes.json").read_bytes())
    check(not set(selected) - set(fleet), "unknown_node")
    nodes = {}
    for node in selected or fleet:
        path = root / (node + ".json")
        row = json.loads(path.read_bytes()) if path.exists() else {}
        if row:
            row["checked_at"] = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
        roles = fleet[node]["installations"]
        last = _confirmed(row, fleet[node])
        if last:
            row["last_confirmed_generation"] = last
            state = "current" if last == release["generation"] else "outdated"
        elif "error" in row:
            state = "no_reply" if row["error"] == "update.missing_request" else "error"
        else:
            state = row.get("state") or next((row[role] for role in roles if role in row and row[role] not in CONFIRMED),
                                             "unconfirmed")
        nodes[node] = dict(row, state=state, roles=list(roles))
    return dict(generation=release["generation"], packages=verify_packages(artifacts), nodes=nodes)


def sync(root, action, selected):
    fleet = json.loads((root / "nodes.json").read_bytes())
    check(not set(selected) - set(fleet), "unknown_node")

    def one(node):
        try:
            if action == "python":
                result = {"python": ensure_python(root, node, fleet[node])}
            elif action == "apply":
                result = _apply(root, node, fleet[node])
            elif action == "enroll":
                state = install_poller(root, node, fleet[node])
                check(state in (b"installed", b"pairing_required"), "enroll")
                result = {"agent": state.decode("ascii")}
                if state == b"pairing_required" and fleet[node]["backend"] == "faker_input":
                    result.update(exchange(root, node, fleet[node], "driver"))
            else:
                result = exchange(root, node, fleet[node], action)
        except Exception as error:
            result = {"error": str(error) if isinstance(error, ValueError) and str(error).startswith("update.")
                      else type(error).__name__}
        path = root / (node + ".json")
        if not _confirmed(result, fleet[node]) and path.is_file():
            previous = json.loads(path.read_bytes())
            last = _confirmed(previous, fleet[node]) or previous.get("last_confirmed_generation")
            if last:
                result["last_confirmed_generation"] = last
        write(path, canonical(result))
        return node, result

    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(pool.map(one, selected or fleet))


def build_release(root, *, wheelhouse=None):
    """Build both kits together and use only qualified offline dependencies."""
    from scripts.dev.build_executor_node import build, build_process
    from .dependencies import prepare_packages
    from .feed import unpack, verify_kit

    public = (root / "public.hex").read_text("ascii")
    previous = verify_release((root / "current.json").read_bytes(), public)
    artifacts = {}
    for kind, part in previous["parts"].items():
        if kind not in INDEXES:
            path = root / "blobs" / part["sha256"]
            check(checksum(path) == part["sha256"], "dependency_changed")
            artifacts[kind] = path
    check("packages" in artifacts, "missing_dependencies")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for kind, builder in (("window", lambda dest: build(dest, window=True)), ("process", build_process)):
            file = Path(tmp) / (kind + ".zip")
            builder(file)
            target = Path(tmp) / kind
            unpack(file, target, kind)
            verify_kit(target, kind, exact=True)
            imports = "window_service, window_console, window_device, bridge" if kind == "window" else "process_node"
            probe = ("import sys; sys.path.insert(0,sys.argv[1]); from runtime.host_execution import " + imports)
            subprocess.run([sys.executable, "-B", "-I", "-c", probe, str(target)], check=True,
                           cwd=tmp, timeout=120)
            artifacts[kind] = file
        artifacts["packages"] = prepare_packages(artifacts, Path(tmp) / "packages.zip", wheelhouse)
        return publish(root, artifacts)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, required=True)
    actions = cli.add_subparsers(dest="action", required=True)
    actions.add_parser("init")
    actions.add_parser("schedule")
    actions.add_parser("release").add_argument("--wheelhouse", type=Path)
    release = actions.add_parser("publish")
    for part in (*INDEXES, "packages", "python", "faker_input"):
        release.add_argument("--" + part.replace("_", "-"), type=Path, required=part in ("window", "packages"))
    for name in ("python", "enroll", "stage", "apply", "status"):
        actions.add_parser(name).add_argument("nodes", nargs="*")
    args = cli.parse_args(argv)
    root = args.root.resolve()
    if args.action == "init":
        key = signing_key(root, generate=True)
        write(root / "public.hex", key.public_key().public_bytes_raw().hex().encode("ascii"))
        return 0
    if args.action == "schedule":
        from .schedule import schedule
        print(schedule(root))
        return 0
    if args.action == "release":
        print(json.dumps(build_release(root, wheelhouse=args.wheelhouse)))
        return 0
    if args.action == "publish":
        artifacts = {k: v for k, v in vars(args).items() if k not in ("action", "root") and v}
        print(json.dumps(publish(root, artifacts)))
        return 0
    if args.action == "status":
        print(json.dumps(status(root, args.nodes)))
        return 0
    report = sync(root, args.action, args.nodes)
    print(json.dumps(report))
    return int(any("error" in row for row in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
