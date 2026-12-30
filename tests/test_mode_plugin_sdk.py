import ast
from hashlib import sha256
import json
from zipfile import ZipFile

import pytest

from scripts.dev.export_mode_plugin_sdk import export_sdk


def test_exported_region_schema_is_the_owner_contract():
    from mode_plugins.contract import describe_api
    from screen_selector.selector.application.region_proposal_schema import REGION_INPUT_SCHEMA, REGIONS_SCHEMA
    contract = describe_api()
    assert contract["schemas"]["region"] == REGION_INPUT_SCHEMA
    assert contract["schemas"]["regions"] == REGIONS_SCHEMA
    contract["schemas"]["region"]["properties"]["name"]["maxLength"] = 999
    assert REGION_INPUT_SCHEMA["properties"]["name"]["maxLength"] == 160


def test_sdk_export_has_only_public_contract_and_no_internal_owner_imports(tmp_path):
    path = tmp_path / "sdk.zip"
    receipt = export_sdk(path)
    assert receipt["sha256"] == sha256(path.read_bytes()).hexdigest()
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert set(archive.namelist()) == {*manifest["files"], "manifest.json"}
        for name, expected in manifest["files"].items():
            data = archive.read(name)
            assert sha256(data).hexdigest() == expected["sha256"]
            if name.endswith((".py", ".pyi")):
                tree = ast.parse(data)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        assert not (node.module or "").startswith(("screen_selector", "ui_common", "runtime"))
        assert json.loads(archive.read("api-contract.json"))["contract_revision"] == 3
        assert manifest["contract_revision"] == 3
        assert "class CVResultsPort" in archive.read("typing/mode_plugins/api.pyi").decode()
        from mode_plugins.jobs import __all__ as public_jobs
        jobs = ast.parse(archive.read("typing/mode_plugins/jobs.pyi"))
        assert {node.name for node in jobs.body if isinstance(node, ast.ClassDef)} == set(public_jobs)
    with pytest.raises(FileExistsError):
        export_sdk(path)
