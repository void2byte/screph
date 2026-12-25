"""Inventory validation must never execute package source."""
import hashlib
import json
from pathlib import Path

import pytest

from ide_interaction.codegen.industrial_package import (
    IndustrialPackageError, inspect_industrial_package, materialize_industrial_package,
)


def manifest(tmp_path):
    source=b"raise RuntimeError('must not execute')\n"
    (tmp_path/"main.py").write_bytes(source)
    (tmp_path/"requirements.txt").write_bytes(b"")
    doc={"schema":"screph.industrial-package.v1","identity":"test-package","title":"Test",
         "mode":"industrial","runtime":{"kind":"python","minimum_version":"3.11","requirements":"requirements.txt"},
         "entrypoint":"main.py","arguments":["--host-transport"],
         "files":{"main.py":hashlib.sha256(source).hexdigest(),"requirements.txt":hashlib.sha256(b"").hexdigest()}}
    path=tmp_path/"industrial-program.json"
    path.write_text(json.dumps(doc),encoding="utf-8")
    return path,doc


def test_snapshot_contains_exact_declared_bytes_only(tmp_path):
    path,_=manifest(tmp_path)
    (tmp_path/"unlisted.py").write_text("bad")
    package=inspect_industrial_package(path)
    entry=materialize_industrial_package(package,tmp_path/"snapshot")
    assert entry.read_bytes()==package.files["main.py"]
    assert not (entry.parent/"unlisted.py").exists()
    with pytest.raises(FileExistsError):
        materialize_industrial_package(package,tmp_path/"snapshot")


@pytest.mark.parametrize("mutation",["digest","missing","traversal","absolute","backslash","unknown","case","runtime","arguments"])
def test_invalid_manifest(tmp_path,mutation):
    path,doc=manifest(tmp_path)
    if mutation=="digest":(tmp_path/"main.py").write_bytes(b"changed")
    elif mutation=="missing":(tmp_path/"main.py").unlink()
    elif mutation=="traversal":doc["files"]["../escape.py"]="0"*64
    elif mutation=="absolute":doc["files"]["/escape.py"]="0"*64
    elif mutation=="backslash":doc["files"]["x\\escape.py"]="0"*64
    elif mutation=="unknown":doc["schema"]="future"
    elif mutation=="case":doc["files"]["MAIN.py"]=doc["files"]["main.py"]
    elif mutation=="runtime":doc["runtime"]["kind"]="shell"
    elif mutation=="arguments":doc["arguments"]="--demo"
    path.write_text(json.dumps(doc),encoding="utf-8")
    with pytest.raises(IndustrialPackageError):inspect_industrial_package(path)


def test_duplicate_keys(tmp_path):
    path,_=manifest(tmp_path)
    path.write_text('{"schema":1,"schema":2}',encoding="utf-8")
    with pytest.raises(IndustrialPackageError):inspect_industrial_package(path)
