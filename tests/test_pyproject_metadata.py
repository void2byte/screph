from __future__ import annotations

import pytest
import setuptools.build_meta as build_meta


def _metadata(tmp_path) -> str:
    name = build_meta.prepare_metadata_for_build_wheel(str(tmp_path))
    return (tmp_path / name / "METADATA").read_text(encoding="utf-8", errors="replace")


def test_pyproject_metadata_exposes_layered_runtime_and_extras(tmp_path):
    metadata_text = _metadata(tmp_path)

    assert "Name: Screph" in metadata_text
    assert "Requires-Python: >=3.12" in metadata_text
    assert "License-Expression: AGPL-3.0-only" in metadata_text

    assert "Requires-Dist: PySide6==6.6.3.1" in metadata_text
    assert "Requires-Dist: networkx==3.6.1" in metadata_text
    assert "Requires-Dist: xxhash>=3.6.0" in metadata_text
    assert "Requires-Dist: litellm==1.100.1" in metadata_text
    assert "Requires-Dist: paramiko" not in metadata_text
    assert "Requires-Dist: Django" not in metadata_text

    assert 'Provides-Extra: private-codegen' in metadata_text
    assert 'Requires-Dist: openhands-sdk==1.47.0; extra == "private-codegen"' in metadata_text
    assert 'Requires-Dist: lmnr==0.7.62; extra == "private-codegen"' in metadata_text
    assert 'Provides-Extra: dev' in metadata_text
    assert 'Requires-Dist: pytest>=7.0.0; extra == "dev"' in metadata_text
    assert 'Provides-Extra: build' in metadata_text


@pytest.mark.build_tooling
def test_pyproject_metadata_pins_the_build_extra(tmp_path):
    assert 'Requires-Dist: nuitka==2.8.9; extra == "build"' in _metadata(tmp_path)
