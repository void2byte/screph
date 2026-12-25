"""Installed plugin authoring needs only the verified delivered CDK resource."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest

from application_plugins.cdk import _verified_members, export_for_agent

needs_cdk_archive = pytest.mark.skipif(
    not (Path(__file__).parents[1] / "application_plugins/resources/screph-cdk-v1.zip").is_file(),
    reason="the CDK archive is not built; run scripts/dev/export_screph_cdk.py")


@needs_cdk_archive
def test_installed_resource_exports_without_source_access_and_never_clobbers(tmp_path):
    target = tmp_path / "cdk"
    receipt = export_for_agent(target)
    archive = Path(receipt["archive"])
    assert sha256(archive.read_bytes()).hexdigest() == receipt["sha256"]
    contract = json.loads((target / "contract.json").read_text(encoding="utf-8"))
    assert contract["scope"] == "entire_application"
    assert len(contract["modules"]) == 18
    assert (target / "AGENTS.md").is_file()
    assert (target / "START_HERE.md").is_file()
    with pytest.raises(FileExistsError):
        export_for_agent(target)


def archive_bytes(members):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, content in members.items():
            info = ZipInfo(name)
            info.filename = name  # Windows ZipInfo otherwise normalizes a backslash.
            archive.writestr(info, content)
    return data.getvalue()


def test_integrity_rejects_changed_contract_before_extraction():
    original = b'{"format":"screph.application-cdk.v1"}'
    manifest = {"format": "screph.cdk.manifest.v1", "scope": "entire_application",
                "files": {"contract.json": {"bytes": len(original), "sha256": sha256(original).hexdigest()}}}
    with pytest.raises(ValueError, match="integrity_mismatch"):
        _verified_members(archive_bytes({"contract.json": b"{}", "manifest.json": json.dumps(manifest)}))


@pytest.mark.parametrize("name", ["../outside", "/absolute", "./contract.json", "a/../b", "a\\b",
                                 "C:escape", "a./file", "NUL.txt", "folder/COM1"])
def test_archive_rejects_noncanonical_or_windows_special_members(name):
    with pytest.raises(ValueError, match="invalid_member"):
        _verified_members(archive_bytes({name: "content"}))


def test_archive_rejects_case_collision_on_windows():
    with pytest.raises(ValueError, match="duplicate"):
        _verified_members(archive_bytes({"contract.json": "a", "Contract.json": "b"}))
