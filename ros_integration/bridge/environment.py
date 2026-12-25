"""Prepare only the explicitly selected ROS child's process environment.

RoboStack's native Windows layout needs its Library prefix and DLL directory.
This is a bounded layout adaptation, not activation or runtime discovery.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import sys


def _ros_environment_value(library: Path, filename: str, name: str, pattern: str) -> str | None:
    """Read one known literal DSV assignment; never interpret shell commands."""
    try:
        with (library / "share" / "ros_environment" / "environment" / filename).open("rb") as stream:
            data = stream.read(1025)
        if len(data) > 1024:
            return None
        lines = data.decode("utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    if len(lines) != 1:
        return None
    fields = lines[0].split(";")
    if len(fields) != 3 or fields[:2] != ["set", name]:
        return None
    return fields[2] if re.fullmatch(pattern, fields[2]) else None


def build_child_environment(
    python_executable: str | os.PathLike[str], *, domain_id: int | None = None,
) -> dict[str, str]:
    """Copy the parent environment and prepare a recognized Windows ROS prefix.

    All other Python layouts inherit the prepared caller environment unchanged,
    apart from an explicitly supplied ROS domain. RMW selection is inherited.
    No script runs, package is installed, or ambient installation is searched.
    """
    if domain_id is not None and (type(domain_id) is not int or not 0 <= domain_id <= 232):
        raise ValueError("domain_id must be between 0 and 232")
    environment = os.environ.copy()
    if domain_id is not None:
        environment["ROS_DOMAIN_ID"] = str(domain_id)
    if sys.platform != "win32":
        return environment
    executable = Path(python_executable)
    prefix = executable.parent
    library = prefix / "Library"
    marker = library / "share" / "ament_index" / "resource_index" / "packages" / "rclpy"
    if (not executable.is_absolute() or executable.name.lower() != "python.exe"
            or not executable.is_file() or not (prefix / "conda-meta").is_dir()
            or not marker.is_file()):
        return environment
    environment["AMENT_PREFIX_PATH"] = str(library)
    inherited_path = environment.get("PATH", "")
    environment["PATH"] = str(library / "bin") + (";" + inherited_path if inherited_path else "")
    environment.pop("PYTHONHOME", None)
    environment.pop("PYTHONPATH", None)
    environment["PYTHONNOUSERSITE"] = "1"
    for filename, name, pattern in (
        ("1.ros_distro.dsv", "ROS_DISTRO", r"[a-z][a-z0-9_]{0,31}"),
        ("1.ros_version.dsv", "ROS_VERSION", r"2"),
    ):
        value = _ros_environment_value(library, filename, name, pattern)
        if value is not None:
            environment[name] = value
    return environment
