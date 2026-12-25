"""Regressions for the modular source dependency check entrypoint."""

from importlib import metadata

from packaging.requirements import Requirement

from scripts.check_missing_deps import dependency_issues, read_requirements


def test_recursive_relative_includes_and_cycle_do_not_become_package_names(tmp_path):
    root = tmp_path / "requirements.txt"
    folder = tmp_path / "requirements"
    folder.mkdir()
    root.write_text("-r requirements/base.txt\n", encoding="utf-8")
    (folder / "base.txt").write_text(
        "Pillow==12.3.0\n--requirement=../requirements.txt\n", encoding="utf-8",
    )
    assert [str(item) for item in read_requirements([root])] == ["Pillow==12.3.0"]


def test_distribution_names_markers_and_mismatched_pins_are_checked(monkeypatch):
    looked_up = []

    def version(name):
        looked_up.append(name)
        if name == "missing-project":
            raise metadata.PackageNotFoundError(name)
        return "12.3.0"

    monkeypatch.setattr("scripts.check_missing_deps.metadata.version", version)
    issues = dependency_issues([
        Requirement("Pillow==12.3.0"),
        Requirement("Pillow==10.2.0"),
        Requirement('unused-project; python_version < "2"'),
        Requirement("missing-project>=1"),
    ])
    assert looked_up == ["Pillow", "Pillow", "missing-project"]
    assert issues == [
        "version mismatch: Pillow==10.2.0; installed 12.3.0",
        "missing: missing-project>=1",
    ]
