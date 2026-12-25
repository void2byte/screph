"""Owner-selected execution environment, frozen per delivery rather than generation."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from .adapters.delivery_resources import DeliveryResource
from .snapshot.publisher import CanonicalProjectRevision

RUNTIME_ENVIRONMENT_ROLE = "project_runtime_environment"
RUNTIME_ENVIRONMENT_SCHEMA = "screph.project-runtime-environment.v1"


def build_runtime_environment_resource(*, canonical, published, workspace, settings_manager):
    revision = CanonicalProjectRevision.capture(Path(canonical))
    if (revision.project_id != published.manifest.project_id
            or revision.sha256_bytes != published.manifest.canonical["sha256_bytes"]):
        raise ValueError("Runtime environment source differs from publication")
    from screen_selector.selector.persistence.project_location import safe_project_path
    source = safe_project_path(canonical)
    from .verification import verification_python_command
    from runtime.dependencies import RuntimeDependencyService

    def selected(component):
        try:
            command = (verification_python_command(workspace, settings_manager)
                       if component == "script.runtime" else RuntimeDependencyService(
                           settings_manager=settings_manager).python_command_for_component(component))
            if len(command) != 1:
                raise ValueError("Runtime must resolve to one interpreter")
            executable = Path(command[0]).expanduser().absolute()
            if not executable.is_file():
                raise ValueError("Selected interpreter is unavailable")
            return {"status": "ready", "component": component, "python_executable": str(executable)}
        except Exception:
            return {"status": "unavailable", "component": component,
                    "code": "selected_runtime_unavailable"}

    from .project_cv_runtime_guide import has_saved_project_cv_binding
    from screen_selector.selector.persistence.project_python_environment_adapter import load_project_python_environment
    from .adapters.bundle_io import _read_bounded_regular
    environment = load_project_python_environment(source.parent)
    protected_dependencies = []
    if environment is not None:
        files = [environment.contract_path, *(environment.project_root / name
                 for name in environment.payload.get("integrity", {})
                 if name in {"pyproject.toml", "requirements.txt", "uv.toml", "uv.lock"})]
        for path in files:
            path = safe_project_path(path)
            data = _read_bounded_regular(path, limit=4 * 1024 * 1024, label="source dependency contract")
            protected_dependencies.append({"path": str(path), "sha256_bytes": "sha256:" + sha256(data).hexdigest(),
                                           "size_bytes": len(data)})
    payload = {
        "schema": RUNTIME_ENVIRONMENT_SCHEMA,
        "project_id": revision.project_id,
        "generation_id": published.manifest.generation_id,
        "manifest_sha256_bytes": published.manifest_sha256_bytes,
        "source_canonical": {"path": str(source), "sha256_bytes": revision.sha256_bytes},
        "source_dependency_contracts": protected_dependencies,
        "host_program": selected("script.runtime"),
        "cv_worker": (selected("cv.runtime") if has_saved_project_cv_binding(revision.payload)
                      else {"status": "not_required", "component": "cv.runtime"}),
    }
    return DeliveryResource.from_bytes(
        data=(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(),
        semantic_role=RUNTIME_ENVIRONMENT_ROLE, media_type="application/json",
        entity_kind="project", entity_id=revision.project_id,
        original_name="PROJECT_RUNTIME_ENVIRONMENT.json", availability="startup", necessity="required")
