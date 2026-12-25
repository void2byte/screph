"""Pull releases over an authenticated binary stream from the designated host."""

import json
from pathlib import Path
import subprocess
import sys
import traceback

from .feed import BLOCK, MAX_INDEX, canonical, check, checksum, write
from .transaction import Installation, directory
from .windows import WindowsServices


def request(reader, writer, message):
    writer.write(canonical(message) + b"\n")
    writer.flush()
    reply = reader.readline(MAX_INDEX + 1)
    check(reply.endswith(b"\n") and len(reply) <= MAX_INDEX, "missing_reply")
    return reply


def authenticate(body, public, base):
    # The verifier exits before the package containing cryptography can be renamed.
    program = ("import sys; sys.path.insert(0,sys.argv[1]); "
               "from runtime.node_updates.feed import verify_release; "
               "verify_release(sys.stdin.buffer.read(),sys.argv[2])")
    result = subprocess.run([sys.executable, "-B", "-E", "-s", "-c", program, str(base), public],
                            input=body, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
    check(result.returncode == 0, "signature")
    return json.loads(body)["release"]


def download(cache, part, reader, writer):
    ref = part["sha256"]
    path = cache / ref
    if path.exists() and checksum(path) == ref:
        return path
    tmp = path.with_suffix(".partial")
    offset = tmp.stat().st_size if tmp.exists() and tmp.stat().st_size < part["size"] else 0
    data = json.loads(request(reader, writer, dict(get=ref, offset=offset)))
    remaining = part["size"] - offset
    check(data == {"size": remaining}, "length")
    with tmp.open("ab" if offset else "wb") as stream:
        while remaining:
            piece = reader.read(min(remaining, BLOCK))
            check(piece, "interrupted")
            stream.write(piece)
            remaining -= len(piece)
    if checksum(tmp) != ref:
        tmp.unlink()
        raise ValueError("update.hash")
    tmp.replace(path)
    return path


def ensure_driver(installed, manifest, fetch, home):
    """Use the input library's own signed MSI policy. Don't reinstall on a transient probe failure."""
    probe = ("from screph_input.windows_native.faker_input import probe_faker_input_standard_stack; "
             "import sys; q=probe_faker_input_standard_stack(); "
             "sys.exit(0 if q.ready else 3 if q.control_path else 4)")
    rc = subprocess.run([str(installed / "python.exe"), "-E", "-s", "-B", "-c", probe],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45).returncode
    if rc == 0:
        return "present"
    if rc != 4:
        return "probe_unavailable"
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall") as keys:
        for i in range(winreg.QueryInfoKey(keys)[0]):
            try:
                with winreg.OpenKey(keys, winreg.EnumKey(keys, i)) as candidate:
                    label = winreg.QueryValueEx(candidate, "DisplayName")[0]
                    if "fakerinput" in label.casefold():
                        return "installed_unavailable"
            except FileNotFoundError:
                continue
    part = manifest["parts"].get("faker_input")
    if part is None:
        return "missing"
    marker = home / "driver-request.json"
    if marker.is_file() and json.loads(marker.read_bytes()).get("package") == part["sha256"]:
        return "setup_pending"
    package = fetch(part)
    msi = home / ("FakerInput-" + part["sha256"] + ".msi")
    if not msi.exists():
        write(msi, package.read_bytes())
    check(checksum(msi) == part["sha256"], "msi_changed")
    write(home / "driver-request.json", canonical(dict(package=part["sha256"])))
    script = ("from screph_input.windows_native.faker_input import FakerInputDeploymentManager; "
              "import sys; result = FakerInputDeploymentManager(package_path=sys.argv[1]).install_if_needed(); "
              "sys.exit(0 if result.ready else 10 if result.reboot_required else 1)")
    result = subprocess.run([str(installed / "python.exe"), "-E", "-s", "-B", "-c", script, str(msi)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
    return {0: "ready", 10: "reboot_required"}.get(result.returncode, "setup_pending")


def poll(base, reader, writer, *, activate, driver_only=False):
    config = json.loads((base / "enrollment.json").read_bytes())
    node = config["node"]
    raw = request(reader, writer, dict(poll=node))
    if raw.strip() == b"null":
        return {"feed": "empty"}
    manifest = authenticate(raw, config["public"], base)
    cache = base / "blobs"
    cache.mkdir(exist_ok=True)
    directory(cache)

    def fetch(part):
        return download(cache, part, reader, writer)

    results = dict(generation=manifest["generation"])
    for kind, relative in config["installations"].items():
        if kind not in manifest["parts"]:
            continue
        root = (base.parent / relative).resolve(strict=True)
        check(root.parent.parent == base.parent and root.parent.name == kind.capitalize() + "Runtime", "root")
        if driver_only:
            if kind == "window" and config.get("backend") == "faker_input":
                results["driver"] = ensure_driver(directory(root / "node"), manifest, fetch, base)
            continue
        if kind == "window" and not any((root / d / "access.bin").is_file() for d in ("fixed-pair", "owner")):
            results[kind] = "pairing_required"
            break
        services = WindowsServices(root, kind, node, base / "runtime/node_updates/services.py")
        kit = Installation(root, kind, services)
        results[kind] = kit.update(manifest, fetch, activate=activate)
        if results[kind] == "busy":
            break
        if (kind == "window" and activate and config.get("backend") == "faker_input"
                and results[kind] != "current"):
            results["driver"] = ensure_driver(kit.node, manifest, fetch, base)
    return results


def main():
    home = directory(Path(__file__).resolve().parents[2])
    try:
        result = poll(home, sys.stdin.buffer, sys.stdout.buffer, activate=sys.argv[-1] == "apply",
                      driver_only=sys.argv[-1] == "driver")
    except Exception as exc:
        (home / "last-error.log").write_text(traceback.format_exc(), "utf8")
        reason = str(exc) if isinstance(exc, ValueError) and str(exc).startswith("update.") else type(exc).__name__
        result = {"error": reason}
    write(home / "last.json", canonical(result))
    sys.stdout.buffer.write(canonical(dict(result=result)) + b"\n")
    sys.stdout.buffer.flush()
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
