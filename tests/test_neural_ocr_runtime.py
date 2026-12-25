"""Admission of the optional isolated OCR environment."""

from runtime.dependencies.artifacts import artifact_requirements_for_component
from runtime.dependencies.manifest import default_runtime_dependency_manifest
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET, managed_pack_target


def test_neural_ocr_runtime_is_optional_and_has_an_independent_environment():
    manifest = default_runtime_dependency_manifest()
    neural = manifest.component("ocr.neural.runtime")
    assert neural.default_settings["enabled"] is False
    assert neural.local_path_parts == (
        "deps", "venvs", "ocr-neural-py312", "Scripts", "python.exe",
    )
    assert neural.local_path_parts != manifest.component("cv.runtime").local_path_parts
    assert neural.local_path_parts != manifest.component("script.runtime").local_path_parts
    assert "global" not in neural.allowed_sources
    assert "install_global" not in neural.allowed_sources
    assert {"rapidocr", "onnxruntime"}.issubset(neural.required_imports)
    assert neural.available_sources("linux") == ("skip",)


def test_neural_ocr_artifacts_use_the_existing_cpu_hash_locked_pack():
    component = default_runtime_dependency_manifest().component("ocr.neural.runtime")
    requirement = artifact_requirements_for_component(component)
    assert requirement.wheelhouse_path_parts == (
        "dependencies", "wheelhouse", "ocr.neural.runtime",
    )
    assert requirement.lockfile_path_parts == (
        "dependencies", "locks", "ocr.neural.runtime.lock.txt",
    )
    assert requirement.pack_target == WINDOWS_CPYTHON_312_CPU_TARGET
    assert managed_pack_target("ocr.neural.runtime", platform_name="linux") is None
