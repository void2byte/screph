"""Build a deterministic structural benchmark for Agent Handoff v2 strategies.

This benchmark materializes local bundles only.  It does not start an IDE,
submit a model turn, or claim outcome quality.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff, verification
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.readable_documents import _escape

STRATEGIES = (
    "minimal_contract",
    "indexed_bundle",
    "contextual_resources",
    "simplified_documents",
)


class _DefaultSettings:
    def get_setting(self, _key, default=None, expected_type=None):
        if expected_type and default is not None:
            return expected_type(default)
        return default


def _no_script_runtime(*_args: object) -> tuple[str, ...]:
    """The sizes must not depend on the runtimes installed on this computer."""
    raise RuntimeError("not selected in the benchmark")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_payload(
    fixture: dict[str, Any],
    *,
    project_id: str,
    image_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    count = int(fixture["element_count"])
    relation_count = int(fixture["relation_count"])
    elements = [
        {
            "id": f"element-{index:04d}",
            "name": f"Control {index}",
            "element_type": "container" if index == 0 else "button",
            "description_human": f"Fixture control {index}",
            "parent_id": "" if index == 0 else "element-0000",
            "children_ids": (
                [f"element-{child:04d}" for child in range(1, count)]
                if index == 0
                else []
            ),
            "bounding_box": {
                "x1": index * 2,
                "y1": index * 2,
                "width": 20,
                "height": 10,
            },
            "geometry": {
                "schema_version": "screph.geometry.v1",
                "type": "rect",
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
                "bbox": {
                    "x": index * 2,
                    "y": index * 2,
                    "w": 20,
                    "h": 10,
                },
                "closed": True,
                "geometry_revision": 0,
                "source": {"revision": "benchmark-fixture-v1"},
            },
        }
        for index in range(count)
    ]
    edges = [
        {
            "id": f"edge-{index:04d}",
            "source": {"kind": "element", "id": f"element-{index:04d}"},
            "target": {
                "kind": "element",
                "id": f"element-{index + 1:04d}",
            },
            "edge_type": "hierarchy",
            "description": "Benchmark hierarchy edge",
        }
        for index in range(min(relation_count, max(0, count - 1)))
    ]
    return {
        "$schema": ("https://screph.local/schemas/screph-project-0.3.0.schema.json"),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": project_id,
            "name": str(fixture["fixture_id"]),
            "version": "2.0.0",
            "annotation_timestamp": "2026-07-26T00:00:00Z",
        },
        "artifact_root": f"{fixture['fixture_id']}_artifacts",
        "coordinate_contract": {
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
        },
        "canvas_object_state": {
            "hidden_ids": {"element": [], "feature": [], "edge": []},
            "locked_objects": [],
        },
        "canvas_layer_state": {
            "layers": [
                {"id": name, "visible": True, "opacity": 1.0}
                for name in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        },
        "save_profile": {
            "result_project": {
                "agent_documents": {
                    "enabled": True,
                    "use_for_agent_handoff": True,
                },
            }
        },
        "source_images": image_rows,
        "gui_elements": elements,
        "image_features": [],
        "markup_groups": [],
        "edges": edges,
    }


def _write_fixture(
    root: Path,
    fixture: dict[str, Any],
) -> tuple[Path, Path]:
    fixture_id = str(fixture["fixture_id"])
    image_rows: list[dict[str, Any]] = []
    for index in range(int(fixture["visual_resource_count"])):
        content = (
            b"\x89PNG\r\n\x1a\n"
            + fixture_id.encode("utf-8")
            + b":"
            + str(index).encode("ascii")
        )
        image = root / f"visual-{index}.png"
        image.write_bytes(content)
        image_rows.append(
            {
                "id": f"source-{index}",
                "role": "reference",
                "ref": image.name,
                "path": image.name,
                "mime": "image/png",
                "sha256": _sha256(content),
                "size_px": {"w": 1, "h": 1},
            }
        )
    project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"screph-benchmark:{fixture_id}"))
    canonical = root / "project.json"
    canonical.write_text(
        json.dumps(
            _canonical_payload(
                fixture,
                project_id=project_id,
                image_rows=image_rows,
            ),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    guide = root / "authoring-guide.md"
    guide.write_text(
        "# Benchmark guide\nBuild only the declared target and verify it.\n",
        encoding="utf-8",
    )
    return canonical, guide


def _portable_bytes(path: Path, host_files: tuple[Path, ...], workspace: Path) -> int:
    """Return the file size with the host's workspace path replaced by a fixed one."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return len(data)
    names = [(str(item), f"/workspace/{item.name}") for item in host_files]
    for host_path, name in (*names, (str(workspace), "/workspace")):
        for spell in (_escape, lambda value: json.dumps(value, ensure_ascii=False)[1:-1], str):
            text = text.replace(spell(host_path), spell(name))
    return len(text.encode("utf-8"))


def _bundle_sizes(
    bundle: Any, host_files: tuple[Path, ...], workspace: Path
) -> tuple[Callable[[Path], int], Callable[[dict[str, Any]], int]]:
    """Return portable sizes of a bundle file and of a declared resource."""

    def resource_size(item: dict[str, Any]) -> int:
        path = bundle.root / item["path_ref"]
        declared = int(item["size_bytes"])
        return _portable_bytes(path, host_files, workspace) if path.is_file() else declared

    # The transport declares the sizes of the other files, digits included.
    digits = sum(
        len(str(resource_size(item))) - len(str(item["size_bytes"]))
        for item in bundle.transport["resources"]
    )

    def file_size(path: Path) -> int:
        size = _portable_bytes(path, host_files, workspace)
        return size + digits if path == bundle.transport_path else size

    return file_size, resource_size


def _measure_fixture(fixture: dict[str, Any]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="screph-handoff-benchmark-") as raw:
        fixture_root = Path(raw)
        canonical, guide = _write_fixture(fixture_root, fixture)
        variants: list[dict[str, Any]] = []
        for strategy in STRATEGIES:
            workspace = fixture_root / strategy
            workspace.mkdir()
            workspace_project = workspace / "project.json"
            workspace_project.write_bytes(canonical.read_bytes())
            workspace_guide = workspace / guide.name
            workspace_guide.write_bytes(guide.read_bytes())
            for image in fixture_root.glob("visual-*.png"):
                (workspace / image.name).write_bytes(image.read_bytes())
            with patch.object(
                verification, "verification_python_command", _no_script_runtime
            ):
                preparation = prepare_agent_handoff(
                    workspace=workspace,
                    canonical_project_path=workspace_project,
                    guide_paths=(workspace_guide,),
                    adapter_profile_id="generic_manual_bundle",
                    objective=str(fixture["task"]),
                    projection_strategy_id=(
                        None if strategy == "simplified_documents" else strategy
                    ),
                    settings_manager=_DefaultSettings(),
                    control_store=ControlStore(workspace / "control.sqlite3"),
                )
            file_size, resource_size = _bundle_sizes(
                preparation.bundle, (workspace_project, workspace_guide), workspace
            )
            transport = preparation.bundle.transport
            if preparation.projection_strategy_id != strategy:
                raise RuntimeError(
                    f"Requested {strategy}, prepared "
                    f"{preparation.projection_strategy_id}"
                )
            resources = list(transport["resources"])
            startup_refs = set(transport["startup_attachment_refs"])
            startup_resource_bytes = sum(
                resource_size(item)
                for item in resources
                if str(item["path_ref"]) in startup_refs
            )
            startup_attachment_bytes = sum(
                file_size(path) for path in preparation.bundle.attachment_paths
            )
            startup_readable_bytes = sum(
                resource_size(item)
                for item in resources
                if item["semantic_role"] == "human_readable_document"
                and item["path_ref"] in startup_refs
            )
            variants.append(
                {
                    "strategy": strategy,
                    "status": "materialized",
                    "measurements": {
                        "attachment_count": len(preparation.bundle.attachment_paths),
                        "bundle_bytes": sum(
                            file_size(path)
                            for path in preparation.bundle.root.rglob("*")
                            if path.is_file()
                        ),
                        "eager_prompt_bytes": len(
                            preparation.composer_message.encode("utf-8")
                        ),
                        "startup_resource_count": sum(
                            1
                            for item in resources
                            if str(item["path_ref"]) in startup_refs
                        ),
                        "on_demand_resource_count": sum(
                            1
                            for item in resources
                            if str(item["path_ref"]) not in startup_refs
                        ),
                        "referenced_resource_bytes": sum(
                            resource_size(item) for item in resources
                        ),
                        "startup_resource_bytes": startup_resource_bytes,
                        "startup_attachment_bytes": startup_attachment_bytes,
                        "startup_readable_bytes": startup_readable_bytes,
                        "total_startup_bytes": startup_attachment_bytes
                        + len(preparation.composer_message.encode("utf-8")),
                    },
                }
            )
        return {
            "fixture_id": fixture["fixture_id"],
            "input": {
                "element_count": fixture["element_count"],
                "relation_count": fixture["relation_count"],
                "visual_resource_count": fixture["visual_resource_count"],
                "task_sha256_utf8": _sha256(str(fixture["task"]).encode("utf-8")),
            },
            "strategies": variants,
        }


def run(*, fixtures_path: Path, output_path: Path) -> dict[str, Any]:
    fixture_document = json.loads(fixtures_path.read_text(encoding="utf-8"))
    result = {
        "schema": "screph.agent_handoff_v2_strategy_structural.v1",
        "fixture_schema": fixture_document["schema"],
        "delivery_performed": False,
        "strategies": list(STRATEGIES),
        "production_default": "indexed_bundle",
        "fixtures": [
            _measure_fixture(dict(fixture)) for fixture in fixture_document["fixtures"]
        ],
        "outcome_baseline": {
            "status": "not_measured",
            "reason": (
                "Structural bytes are not a proxy for implementation quality. "
                "Outcome comparison requires isolated IDE/model runs."
            ),
        },
    }
    output_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=Path(__file__).with_name("fixtures.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).with_name("current_strategy_structural.json"),
    )
    args = parser.parse_args()
    run(
        fixtures_path=args.fixtures.resolve(),
        output_path=args.output.resolve(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
