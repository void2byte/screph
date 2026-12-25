"""Build a verified, private copy; never modify the native Save workspace."""
import hashlib
import os
from pathlib import Path
import subprocess


def build_package(python, source, destination, identity, domain_id):
    from ros_integration.bridge.environment import build_child_environment
    destination.mkdir(parents=True, exist_ok=False)
    for name, digest in identity["files"].items():
        data = (source / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Package changed before build: " + name)
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    receipt = (source / "ROS_PACKAGE.json").read_bytes()
    if hashlib.sha256(receipt).hexdigest() != identity["export_manifest_sha256"]:
        raise ValueError("Package receipt changed before build")
    (destination / "ROS_PACKAGE.json").write_bytes(receipt)
    env = build_child_environment(python, domain_id=domain_id)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["PATH"] = str(python.parent / "Scripts") + os.pathsep + env.get("PATH", "")
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with (destination / "colcon-build.log").open("w", encoding="utf-8") as log:
        result = subprocess.run([str(python), "-c", "from colcon_core.command import main;raise SystemExit(main())",
            "build", "--merge-install", "--packages-select", identity["package_name"]],
            cwd=destination, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=90, **options)
    if result.returncode:
        raise RuntimeError("Generated package colcon build failed; see colcon-build.log")
    return {"tool": "colcon build", "exit_code": result.returncode,
            "export_manifest_sha256": identity["export_manifest_sha256"]}
