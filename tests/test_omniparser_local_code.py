import os
import sys

import pytest

from vision.omniparser.local_florence import LocalFlorenceCode


def _write_code(root, label):
    root.mkdir(parents=True, exist_ok=True)
    (root / "configuration_florence2.py").write_text(
        f"class Florence2Config:\n    label = {label!r}\n", encoding="utf-8",
    )
    (root / "modeling_florence2.py").write_text(
        "from .configuration_florence2 import Florence2Config\n"
        "class Florence2ForConditionalGeneration:\n    label = Florence2Config.label\n",
        encoding="utf-8",
    )
    (root / "processing_florence2.py").write_text("class Florence2Processor: pass\n", encoding="utf-8")


def test_local_florence_isolates_relative_imports_and_reads_replaced_source(tmp_path):
    first_root, second_root = tmp_path / "one" / "caption", tmp_path / "two" / "caption"
    _write_code(first_root, "first")
    _write_code(second_root, "other")
    before = {name for name in sys.modules if name.startswith("_screph_florence_")}
    handles = []
    try:
        handles = [LocalFlorenceCode(first_root), LocalFlorenceCode(second_root)]
        assert [item.model_class.label for item in handles] == ["first", "other"]
        assert handles[0].model_class.__module__ != handles[1].model_class.__module__
        source = first_root / "configuration_florence2.py"
        stat = source.stat()
        source.write_text(source.read_text(encoding="utf-8").replace("first", "newer"), encoding="utf-8")
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        handles.append(LocalFlorenceCode(first_root))
        assert handles[-1].model_class.label == "newer"
        assert handles[0].model_class.label == "first"
    finally:
        for handle in handles:
            handle.close()
    assert {name for name in sys.modules if name.startswith("_screph_florence_")} == before


def test_local_florence_import_failure_removes_partial_package(tmp_path):
    _write_code(tmp_path, "fixture")
    (tmp_path / "processing_florence2.py").write_text("raise RuntimeError('bad processor')\n", encoding="utf-8")
    before = set(sys.modules)
    with pytest.raises(RuntimeError, match="bad processor"):
        LocalFlorenceCode(tmp_path)
    assert not any(name.startswith("_screph_florence_") for name in set(sys.modules) - before)
