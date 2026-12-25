from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


def _load_audit_module():
    path = Path("scripts/audit_lazy_public_imports.py").resolve()
    spec = importlib.util.spec_from_file_location("audit_lazy_public_imports", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_lazy_package(root: Path) -> None:
    package = root / "feature"
    package.mkdir()
    (package / "__init__.py").write_text(
        """from importlib import import_module
_EXPORTS = {"Service": (".service", "Service")}
def __getattr__(name):
    module_name, attribute_name = _EXPORTS[name]
    return getattr(import_module(module_name, __name__), attribute_name)
""",
        encoding="utf-8",
    )
    (package / "service.py").write_text("class Service: pass\n", encoding="utf-8")


def test_audit_rejects_internal_symbol_import_from_lazy_package(tmp_path):
    module = _load_audit_module()
    _write_lazy_package(tmp_path)
    (tmp_path / "consumer.py").write_text(
        "from feature import Service\n",
        encoding="utf-8",
    )

    payload = module.audit(tmp_path, source_paths=(".",))

    assert payload["status"] == "fail"
    assert payload["violations"] == [
        {
            "path": "consumer.py",
            "line": 1,
            "package": "feature",
            "symbols": ("Service",),
        }
    ]


def test_audit_accepts_direct_concrete_module_import(tmp_path):
    module = _load_audit_module()
    _write_lazy_package(tmp_path)
    (tmp_path / "consumer.py").write_text(
        "from feature.service import Service\n",
        encoding="utf-8",
    )

    payload = module.audit(tmp_path, source_paths=(".",))

    assert payload["status"] == "pass"
    assert payload["violations"] == []


@pytest.mark.parametrize("map_name", ["_EXPORTS", "_EXPORT_MODULES", "_ADAPTER_EXPORTS"])
@pytest.mark.parametrize("statement", ["from . import Service, Settings", "from . import *"])
def test_audit_detects_relative_imports_from_composed_export_maps(tmp_path, map_name, statement):
    module = _load_audit_module()
    _write_lazy_package(tmp_path)
    (tmp_path / "feature" / "__init__.py").write_text(
        f'''{map_name}: dict = {{
    "Service": resolve_target(),
    **dict.fromkeys(("Settings", "Options"), ".settings"),
}}
def __getattr__(name):
    return import_module({map_name}.get(name), __name__)
''',
        encoding="utf-8",
    )
    (tmp_path / "feature" / "consumer.py").write_text(statement + "\n", encoding="utf-8")

    payload = module.audit(tmp_path, source_paths=(".",))

    assert payload["status"] == "fail"
    assert payload["parse_errors"] == []
    assert payload["violations"] == [{
        "path": "feature/consumer.py", "line": 1, "package": "feature",
        "symbols": ("*",) if statement.endswith("*") else ("Service", "Settings"),
    }]


def test_audit_rejects_an_unreadable_export_map_instead_of_ignoring_it(tmp_path):
    module = _load_audit_module()
    _write_lazy_package(tmp_path)
    (tmp_path / "feature" / "__init__.py").write_text(
        '''_EXPORTS = {**discover_exports()}
def __getattr__(name):
    return import_module(_EXPORTS[name])
''',
        encoding="utf-8",
    )

    payload = module.audit(tmp_path, source_paths=(".",))

    assert payload["status"] == "fail"
    assert len(payload["parse_errors"]) == 1
    assert payload["parse_errors"][0]["path"] == "feature/__init__.py"
    assert "Lazy export map" in payload["parse_errors"][0]["error"]


def test_audit_accepts_a_real_submodule_import_and_static_lazy_imports(tmp_path):
    module = _load_audit_module()
    _write_lazy_package(tmp_path)
    (tmp_path / "consumer.py").write_text(
        "from feature import service\nfrom static_feature import Service\n", encoding="utf-8"
    )
    static_package = tmp_path / "static_feature"
    static_package.mkdir()
    (static_package / "__init__.py").write_text(
        '''def __getattr__(name):
    from feature.service import Service
    return Service
''',
        encoding="utf-8",
    )

    assert module.audit(tmp_path, source_paths=(".",))["status"] == "pass"


def test_production_imports_use_concrete_modules():
    module = _load_audit_module()

    payload = module.audit(Path(__file__).resolve().parents[1])

    assert payload["parse_errors"] == []
    assert payload["violations"] == []
    assert payload["status"] == "pass"
