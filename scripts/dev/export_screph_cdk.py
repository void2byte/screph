"""Build the application-wide, source-free Screph contract kit for coding agents."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.dev.cdk_api_inventory import ApiInventory

MODULES = (
    "extensions", "shell", "settings", "capture", "selector", "vision", "project",
    "automation", "agent", "code", "learning", "capabilities", "privacy", "accounts",
    "integrations", "delivery", "voice", "testing",
)
DOCUMENTS = ("AGENTS.md", "START_HERE.md", "WORKFLOWS.md", "COMPATIBILITY.md",
             "module-contract.schema.json", "extension-requirements.schema.json",
             "DATA_ACCESS_MAP.md", "DATA_ACCESS_MAP.json", "data-access-map.schema.json")
CONFORMANCE_FILES = (
    "screph-plugin.json", "README.md", "DATA_ACCESS.json",
    "conformance_plugin/__init__.py", "conformance_plugin/application.py",
    "conformance_plugin/code.py", "conformance_plugin/mode.py",
    "conformance_plugin/workspace.py", "conformance_plugin/common.py",
    "conformance_plugin/capabilities.py", "conformance_plugin/data.py",
)


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def load_contracts(root=ROOT):
    base = root / "docs/cdk"
    schema = json.loads((base / "module-contract.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    modules, seen = [], set()
    for identity in MODULES:
        contract = json.loads((base / "modules" / f"{identity}.json").read_text(encoding="utf-8"))
        validator.validate(contract)
        if contract["id"] != identity:
            raise ValueError(f"Module identity mismatch: {identity}")
        for operation in contract["operations"]:
            if operation["id"] in seen:
                raise ValueError(f"Duplicate operation: {operation['id']}")
            seen.add(operation["id"])
        if not (base / "modules" / f"{identity}.md").is_file():
            raise ValueError(f"Missing source-free guide: {identity}")
        modules.append(contract)
    extra = {p.stem for p in (base / "modules").glob("*.json")} - set(MODULES)
    if extra:
        raise ValueError(f"CDK module coverage is not registered: {sorted(extra)}")
    return modules


def _validate_links(members):
    from posixpath import normpath, dirname, join
    for name, content in members.items():
        if not name.endswith(".md"):
            continue
        for target in re.findall(r"\]\(([^)]+)\)", content.decode("utf-8")):
            target = target.strip("<>").split("#", 1)[0]
            if not target or "://" in target or target.startswith("mailto:"):
                continue
            resolved = normpath(join(dirname(name), target))
            if resolved not in members and not any(key.startswith(resolved.rstrip("/") + "/") for key in members):
                raise ValueError(f"Source-free CDK link is unresolved: {name}: {target}")


def _validate_data_map(base, members):
    catalog = json.loads(members["DATA_ACCESS_MAP.json"])
    schema = json.loads((base / "data-access-map.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(catalog)
    seen = set()
    for item in [*catalog["services"], *catalog["unavailable"]]:
        if item["id"] in seen:
            raise ValueError(f"Duplicate data access identity: {item['id']}")
        seen.add(item["id"])
        if item["module"] not in members:
            raise ValueError(f"Unresolved data access contract: {item['module']}")
        if item["access"] == "read_only" and any(
                operation["access"] != "read_only" for operation in item.get("operations", [])):
            raise ValueError(f"Read-only data exposes a mutation: {item['id']}")


def build_members(root=ROOT):
    contracts = load_contracts(root)
    base = root / "docs/cdk"
    members = {name: (base / name).read_bytes() for name in DOCUMENTS}
    for contract in contracts:
        identity = contract["id"]
        members[f"modules/{identity}.md"] = (base / "modules" / f"{identity}.md").read_bytes()
        members[f"modules/{identity}.json"] = _json(contract)
    _validate_data_map(base, members)
    for name in CONFORMANCE_FILES:
        members[f"examples/plugin-conformance/{name}"] = (
            root / "application_test_lab/fixtures/plugin_conformance" / name).read_bytes()
    inventory = ApiInventory(root).build(contracts)
    members["api-index.json"] = _json(inventory)
    # Declarative versioned schemas only. No project instances, settings or data.
    schema_files = sorted((root / "schemas").glob("*.schema.json"))
    for source in schema_files:
        parsed = json.loads(source.read_text(encoding="utf-8"))
        if "$schema" not in parsed:
            raise ValueError(f"Not a declarative schema: {source.name}")
        members[f"schemas/{source.name}"] = _json(parsed)
    # The earlier mode SDK is one component of the full application contract.
    from scripts.dev.export_mode_plugin_sdk import export_sdk
    with tempfile.TemporaryDirectory(prefix="screph-cdk-") as directory:
        path = Path(directory) / "mode.zip"
        export_sdk(path)
        with ZipFile(path) as archive:
            for name in archive.namelist():
                members[f"components/mode-plugins/{name}"] = archive.read(name)
    members["contract.json"] = _json({
        "format": "screph.application-cdk.v1", "contract_version": 1,
        "scope": "entire_application", "language": "en",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "authority": "A contract describes an interface; availability and authority belong to the running owner",
        "status_semantics": {
            "public_python": "Documented Python library call; application owner injection may still be required",
            "host_port": "Scoped service of an explicitly supplied live extension host",
            "leased_transport": "Existing transport with a current, revocable owner-issued session",
            "owner_spi": "Internal composition seam; not registered for external packages",
            "proposed": "Required future contract, not an implemented callable interface",
        },
        "modules": contracts,
        "python_api": {"file": "api-index.json", "symbols": len(inventory["symbols"])},
        "data_access_map": {"guide": "DATA_ACCESS_MAP.md", "catalog": "DATA_ACCESS_MAP.json",
                            "schema": "data-access-map.schema.json"},
        "conformance_example": "examples/plugin-conformance/README.md",
        "schemas": [f"schemas/{p.name}" for p in schema_files],
        "mode_plugin_component": "components/mode-plugins/api-contract.json",
        "installation": {"entry_point_group": "screph.mode_plugins",
                         "personal_manifest": "screph-plugin.json",
                         "personal_manifest_format": "screph.plugin.v1",
                         "host_kinds": ["application", "code", "mode", "workspace"],
                         "protected_roots": ["settings.main"],
                         "application_wide_plugin_root": "application_plugins",
                         "external_frozen_loading": "not_qualified"},
    })
    _validate_links(members)
    return members


def export_cdk(output: Path, *, root=ROOT):
    output = output.resolve()
    if output.exists():
        raise FileExistsError(output)
    members = build_members(root)
    manifest = {"format": "screph.cdk.manifest.v1", "scope": "entire_application",
                "files": {name: {"sha256": sha256(data).hexdigest(), "bytes": len(data)}
                          for name, data in sorted(members.items())}}
    members["manifest.json"] = _json(manifest)
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x", ZIP_DEFLATED) as archive:
        for name, content in sorted(members.items()):
            archive.writestr(name, content)
    api = json.loads(members["api-index.json"])
    return {"path": str(output), "sha256": sha256(output.read_bytes()).hexdigest(),
            "bytes": output.stat().st_size, "files": len(members),
            "modules": len(MODULES), "python_symbols": len(api["symbols"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = export_cdk(args.output) if args.output else {
        "status": "valid", "files": len(build_members()), "modules": len(MODULES)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
