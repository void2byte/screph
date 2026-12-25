"""Check declared distributions in the modular source requirements graph."""

from __future__ import annotations

import argparse
from importlib import metadata
from pathlib import Path
from typing import Iterable

from packaging.requirements import Requirement


REPO_ROOT = Path(__file__).resolve().parents[1]


def read_requirements(paths: Iterable[Path]) -> list[Requirement]:
    """Resolve relative requirement includes once, including cyclic graphs."""
    pending = [path.resolve() for path in paths]
    seen: set[Path] = set()
    requirements: list[Requirement] = []
    while pending:
        path = pending.pop(0)
        if path in seen:
            continue
        seen.add(path)
        content = path.read_text(encoding="utf-8-sig").replace("\\\n", " ")
        for raw_line in content.splitlines():
            line = raw_line.split(" #", 1)[0].strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("--requirement="):
                include = line.partition("=")[2]
            elif line.startswith("--requirement "):
                include = line.split(maxsplit=1)[1]
            elif line.startswith("-r"):
                include = line[2:].strip()
            else:
                include = ""
            if include:
                pending.append((path.parent / include).resolve())
                continue
            if line.startswith("-"):
                raise ValueError(f"Unsupported requirements directive: {path}: {line}")
            requirements.append(Requirement(line.split(" --hash=", 1)[0]))
    return requirements


def dependency_issues(requirements: Iterable[Requirement]) -> list[str]:
    """Use distribution metadata; import names and package names can differ."""
    issues = []
    for requirement in requirements:
        if requirement.marker and not requirement.marker.evaluate():
            continue
        try:
            installed = metadata.version(requirement.name)
        except metadata.PackageNotFoundError:
            issues.append(f"missing: {requirement}")
            continue
        if requirement.specifier and installed not in requirement.specifier:
            issues.append(f"version mismatch: {requirement}; installed {installed}")
    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--requirements", type=Path, action="append",
        help="Requirement entrypoint (repeat for optional stacks).",
    )
    args = parser.parse_args(argv)
    requirements = read_requirements(args.requirements or [REPO_ROOT / "requirements.txt"])
    issues = dependency_issues(requirements)
    for issue in issues:
        print(issue)
    print(f"Checked {len(requirements)} declared requirements; {len(issues)} issues.")
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
