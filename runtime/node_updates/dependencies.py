"""Host checks for the CPython 3.12 Windows packages actually delivered to the node."""

from email.parser import BytesHeaderParser
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
from zipfile import ZipFile

from .feed import BLOCK, INDEXES, check, filename

ZENOH_PIN = Path(__file__).resolve().parents[2] / "requirements/runtime_zenoh.sha256"


def _name(value):
    return re.sub(r"[-_.]+", "-", value).lower()


def package_versions(package):
    """Read the archive's installed distributions, never the publisher's environment."""
    versions = {}
    with ZipFile(package) as archive:
        for member in archive.infolist():
            path = member.filename
            if not path.endswith(".dist-info/METADATA"):
                continue
            check(path.count("/") == 1 and member.file_size <= 1024**2, "package_metadata")
            headers = BytesHeaderParser().parsebytes(archive.read(member))
            name, version = _name(headers.get("Name", "")), headers.get("Version", "")
            check(name and version and _name(path.split("/")[0]) == _name(f"{name}-{version}.dist-info"),
                  "package_metadata")
            check(name not in versions, f"duplicate_package:{name}")
            versions[name] = version
    return versions


def _requirements(artifacts):
    for kind, index in INDEXES.items():
        if kind in artifacts:
            with ZipFile(artifacts[kind]) as archive:
                requirements = json.loads(archive.read(index))["requires"]
            check(isinstance(requirements, list), "requirements")
            for requirement in requirements:
                # The Windows probe checks every entry, including sys_platform == "win32".
                spec = re.fullmatch(r"([\w.-]+)(==|>=)([^\s;]+)", requirement.split(";")[0].strip())
                check(spec, "requirement")
                name, op, version = spec.groups()
                yield kind, _name(name), op, version


def _numbers(value):
    match = re.match(r"\d+(?:\.\d+)*", value)
    check(match, "package_version")
    return tuple(map(int, match[0].split(".")))


def verify_packages(artifacts):
    """Apply the same version rules as WindowsServices.validate to every kit before signing."""
    check("packages" in artifacts, "missing_dependencies")
    versions = package_versions(artifacts["packages"])
    for kind, name, op, wanted in _requirements(artifacts):
        found = versions.get(name)
        check(found and (found == wanted if op == "==" else _numbers(found) >= _numbers(wanted)),
              f"dependency_mismatch:{kind}:{name}{op}{wanted}:found={found or 'missing'}")
    return versions


def prepare_packages(artifacts, output, wheelhouse):
    """Replace only the private transport wheel when its pinned version changed."""
    wanted = {v for _, name, op, v in _requirements(artifacts) if name == "eclipse-zenoh" and op == "=="}
    check(len(wanted) <= 1, "conflicting_zenoh_versions")
    package = artifacts["packages"]
    current = package_versions(package).get("eclipse-zenoh")
    if not wanted or current in wanted:
        return package
    version, = wanted
    # A new native build needs independent qualification and a new digest.
    digest, wheel_name = ZENOH_PIN.read_text("ascii").split()
    check(wheel_name == f"eclipse_zenoh-{version}-cp311-abi3-win_amd64.whl" and filename(wheel_name) == [wheel_name],
          f"unqualified_wheel:eclipse-zenoh=={version}")
    if wheelhouse is None:
        check(os.environ.get("LOCALAPPDATA"), "wheelhouse_required")
        wheelhouse = Path(os.environ["LOCALAPPDATA"]) / "Screph/Runtime/wheelhouse"
    wheel = wheelhouse / wheel_name
    check(wheel.is_file(), f"missing_wheel:{wheel_name}")
    data = wheel.read_bytes()
    check(sha256(data).hexdigest() == digest, f"wheel_hash:{wheel_name}")
    with ZipFile(package) as previous, ZipFile(BytesIO(data)) as new, ZipFile(output, "x") as result:
        for member in previous.infolist():
            if member.filename.startswith(("zenoh/", f"eclipse_zenoh-{current}.dist-info/")):
                continue
            with previous.open(member) as src, result.open(member, "w") as dst:
                shutil.copyfileobj(src, dst, BLOCK)
        for member in new.infolist():
            check(member.filename.startswith(("zenoh/", f"eclipse_zenoh-{version}.dist-info/")), "wheel_layout")
            result.writestr(member, new.read(member))
    verify_packages(dict(artifacts, packages=output))
    return output
