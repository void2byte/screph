import ast
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys
from zipfile import ZipFile

from jsonschema import ValidationError
import pytest

from scripts.dev.cdk_api_inventory import ApiInventory, ContractSourceError
from scripts.dev.export_screph_cdk import MODULES, ROOT, build_members, export_cdk, load_contracts


def test_inventory_reads_lazy_exports_without_execution_or_function_bodies(tmp_path):
    package = tmp_path / "unimportable_cdk_fixture"
    package.mkdir()
    (package / "__init__.py").write_text('''
raise RuntimeError("IMPORT_MUST_NOT_EXECUTE")
__all__ = ["A", "B", "C", "function"]
_EXPORTS = {"function": (".owner", "function")}
def __getattr__(name):
    if name == "A":
        from .owner import Record as A
        return A
    elif name in {"B", "C"}:
        from .owner import Record, function
        return {"B": Record, "C": function}[name]
    raise AttributeError(name)
''', encoding="utf-8")
    (package / "owner.py").write_text('''
from dataclasses import dataclass, field
raise RuntimeError("OWNER_MUST_NOT_EXECUTE")
@dataclass(frozen=True, kw_only=True)
class Record:
    value: str
    factory: object = field(default_factory=lambda: "HIDDEN_LAMBDA_BODY")
    def call(self, value: str, *, enabled: bool = True) -> str:
        raise RuntimeError("HIDDEN_METHOD_BODY")
def function(value: str, *, callback=lambda: "HIDDEN_DEFAULT_BODY") -> str:
    raise RuntimeError("HIDDEN_FUNCTION_BODY")
''', encoding="utf-8")
    result = ApiInventory(tmp_path).build([{
        "id": "fixture", "python_exports": [{"module": package.name,
        "selector": "__all__", "audience": "library_only"}],
    }])
    declarations = {item["name"]: item for item in result["symbols"]}
    assert set(declarations) == {"A", "B", "C", "function"}
    assert declarations["A"]["constructor_kind"] == "dataclass_declaration"
    assert declarations["A"]["decorators"] == ["dataclass(frozen=True, kw_only=True)"]
    assert declarations["A"]["methods"][0]["signature"] == "call(self, value: str, *, enabled: bool=True) -> str"
    assert "OMITTED_COMPUTED_DEFAULT" in declarations["function"]["signature"]
    assert "HIDDEN_" not in json.dumps(result)
    assert not any(name.startswith(package.name) for name in sys.modules)


def test_inventory_rejects_unresolved_or_cyclic_contract_names(tmp_path):
    (tmp_path / "fixture.py").write_text(
        '__all__ = ["missing"]\na = b\nb = a\n', encoding="utf-8")
    inventory = ApiInventory(tmp_path)
    with pytest.raises(ContractSourceError, match="not found"):
        inventory.resolve("fixture", "missing")
    with pytest.raises(ContractSourceError, match="Cyclic"):
        inventory.resolve("fixture", "a")


def test_application_cdk_archive_is_self_contained_and_preserves_existing_file(tmp_path):
    output = tmp_path / "cdk.zip"
    receipt = export_cdk(output)
    original = output.read_bytes()
    assert receipt["modules"] == 18
    assert receipt["sha256"] == sha256(original).hexdigest()
    with ZipFile(output) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        contract = json.loads(archive.read("contract.json"))
        assert {item["id"] for item in contract["modules"]} == set(MODULES)
        assert contract["scope"] == "entire_application"
        assert contract["installation"]["application_wide_plugin_root"] == "application_plugins"
        assert contract["installation"]["host_kinds"] == ["application", "code", "mode", "workspace"]
        assert contract["installation"]["protected_roots"] == ["settings.main"]
        data_map = json.loads(archive.read(contract["data_access_map"]["catalog"]))
        assert {"code.documents", "agent.workspace", "plugin.preferences"} <= {
            item["id"] for item in data_map["services"]}
        diagnostic_schema = json.loads(archive.read("schemas/screph-plugin-diagnostics-1.0.0.schema.json"))
        extensions = next(item for item in contract["modules"] if item["id"] == "extensions")
        diagnostic_operation = next(item for item in extensions["operations"]
                                    if item["id"] == "extensions.runtime_diagnostics")
        assert diagnostic_operation["outputs"]["$ref"] == diagnostic_schema["$id"]
        assert next(item for item in data_map["services"]
                    if item["id"] == "plugins.runtime_diagnostics")["access"] == "read_only"
        assert set(archive.namelist()) == {*manifest["files"], "manifest.json"}
        known_names = {path.name.encode() for path in ROOT.glob("screph_*") if path.is_dir()} | {
            b"screph_catalog", b"screph_cv", b"screph_automate", b"screph_call",
            b"screph_skills", b"screph_integration"}
        for name, expected in manifest["files"].items():
            data = archive.read(name)
            assert len(data) == expected["bytes"]
            assert sha256(data).hexdigest() == expected["sha256"]
            assert not Path(name).is_absolute() and ".." not in Path(name).parts
            # Only packages of this repository and names of the contract itself.
            assert set(re.findall(rb"\bscreph_[a-z]+", data)) <= known_names
            assert b"ScrephPlugins" not in data
            if name.endswith(".pyi"):
                for node in ast.walk(ast.parse(data)):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        assert len(node.body) == 1
                        assert isinstance(node.body[0], ast.Expr)
                        assert isinstance(node.body[0].value, ast.Constant)
                        assert node.body[0].value.value is Ellipsis
        api = json.loads(archive.read("api-index.json"))
        assert receipt["python_symbols"] == len(api["symbols"])
        assert any(item["contract"] == "voice" for item in api["symbols"])
        assert any(item["contract"] == "learning" for item in api["symbols"])
        assert contract["mode_plugin_component"] in archive.namelist()
    with pytest.raises(FileExistsError):
        export_cdk(output)
    assert output.read_bytes() == original


def test_contract_validation_rejects_unknown_status_and_duplicate_operations(tmp_path):
    base = tmp_path / "docs/cdk"
    shutil.copytree(ROOT / "docs/cdk", base)
    path = base / "modules/voice.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["operations"][0]["status"] = "automatically_authorized"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_contracts(tmp_path)
    document["operations"][0]["status"] = "public_python"
    first = json.loads((base / "modules/extensions.json").read_text(encoding="utf-8"))
    document["operations"][0]["id"] = first["operations"][0]["id"]
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate operation"):
        load_contracts(tmp_path)


def test_delivered_cdk_matches_current_owner_contracts():
    """Installed authoring must not silently give agents an obsolete API bundle."""
    path = ROOT / "application_plugins/resources/screph-cdk-v1.zip"
    if not path.is_file():
        pytest.skip("the CDK archive is not built; run scripts/dev/export_screph_cdk.py")
    expected = build_members()
    with ZipFile(path) as archive:
        assert set(archive.namelist()) == {*expected, "manifest.json"}
        for name, source in expected.items():
            delivered = archive.read(name)
            if name == "contract.json":
                current, bundled = json.loads(source), json.loads(delivered)
                current.pop("generated_at_utc")
                bundled.pop("generated_at_utc")
                assert bundled == current
            else:
                assert delivered == source, f"Regenerate the delivered CDK: {name}"


@pytest.mark.parametrize("corruption", ["duplicate", "missing_contract", "readonly_write"])
def test_export_rejects_invalid_data_access_map(tmp_path, corruption):
    base = tmp_path / "docs/cdk"
    shutil.copytree(ROOT / "docs/cdk", base)
    path = base / "DATA_ACCESS_MAP.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    if corruption == "duplicate":
        catalog["services"].append(catalog["services"][0])
    elif corruption == "missing_contract":
        catalog["services"][0]["module"] = "modules/missing.md"
    else:
        catalog["services"][0]["access"] = "read_only"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    with pytest.raises(ValueError):
        build_members(tmp_path)
