"""Readable projections and navigation derived from immutable delivery inputs."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any
from ..contracts import GenerationManifest
from ..errors import InvalidContractError
from ..readable_documents import READABLE_DOCUMENT_ROLE, render_json_markdown
from ..snapshot.publisher import MAX_CANONICAL_BYTES, MAX_RESOURCE_BYTES
from ..cv_resources import CV_AGENT_INSTRUCTIONS, CV_SOURCE_ROLES
from ..project_cv_runtime_guide import PROJECT_CV_RUNTIME_GUIDE_ROLE
from .delivery_resources import DeliveryResource, MAX_TASK_BYTES, MAX_MANIFEST_BYTES, MAX_INDEX_BYTES
from .bundle_io import _read_bounded_regular, _atomic_write

def _readable_sources(
    resources: list[dict[str, Any]],
    *, include_canonical: bool = True,
) -> dict[str, tuple[str, int]]:
    sources = {
        "task.json": ("task.json", MAX_TASK_BYTES),
        "canonical.json": ("canonical.json", MAX_CANONICAL_BYTES),
        "agent_index.json": ("agent_index.json", MAX_INDEX_BYTES),
        "generation_manifest.json": ("generation_manifest.json", MAX_MANIFEST_BYTES),
    }
    if not include_canonical:
        sources.pop("canonical.json")
    for resource in resources:
        if resource["semantic_role"] == READABLE_DOCUMENT_ROLE:
            continue
        if resource["path_ref"].startswith("sources/"):
            continue
        media_type = resource["media_type"].split(";", 1)[0].strip().lower()
        if media_type == "application/json" or media_type.endswith("+json"):
            sources[resource["path_ref"]] = (
                resource["semantic_role"],
                MAX_RESOURCE_BYTES,
            )
    return sources


def _readable_document(
    root: Path,
    source_ref: str,
    title_key: str,
    limit: int,
    startup_refs: list[str],
) -> DeliveryResource:
    source_bytes = _read_bounded_regular(
        root / source_ref,
        limit=limit,
        label="human-readable source",
    )
    data = render_json_markdown(
        source_bytes,
        source_ref=source_ref,
        title_key=title_key,
        max_bytes=MAX_RESOURCE_BYTES,
    )
    availability = "on_demand"
    return DeliveryResource.from_bytes(
        data=data,
        semantic_role=READABLE_DOCUMENT_ROLE,
        media_type="text/markdown",
        entity_kind="document",
        entity_id=source_ref,
        original_name=Path(source_ref).with_suffix(".md").name,
        availability=availability,
        necessity="optional",
    )


def _materialize_readable_documents(
    root: Path,
    resources: list[dict[str, Any]],
    startup_refs: list[str],
    *, include_canonical: bool = True,
) -> None:
    navigation = [
        "# START_HERE",
        "",
        "Человекочитаемые копии сохраняют все непустые данные JSON. Точные структуры и пустые значения доступны в исходных JSON.",
        "",
    ]
    for source_ref, (title_key, limit) in _readable_sources(resources, include_canonical=include_canonical).items():
        document = _readable_document(
            root,
            source_ref,
            title_key,
            limit,
            startup_refs,
        )
        path_ref = f"resources/{document.resource_id}.md"
        _atomic_write(root / path_ref, document.data)
        resources.append(
            {
                "resource_id": document.resource_id,
                "semantic_role": document.semantic_role,
                "media_type": document.media_type,
                "availability": document.availability,
                "necessity": document.necessity,
                "path_ref": path_ref,
                "sha256_bytes": document.sha256_bytes,
                "size_bytes": document.size_bytes,
            }
        )
        if document.availability == "startup":
            startup_refs.append(path_ref)
        navigation.append(
            f"- [{title_key}](./{document.resource_id}.md) · [JSON](../{source_ref})"
        )
    from ..runtime_environment import RUNTIME_ENVIRONMENT_ROLE
    environments = [item for item in resources if item["semantic_role"] == RUNTIME_ENVIRONMENT_ROLE]
    for item in environments:
        navigation.append(f"- [Выбранные host/CV интерпретаторы](../{item['path_ref']}) · {item['sha256_bytes']}")
    code_resources = [item for item in resources if item["semantic_role"] in CV_SOURCE_ROLES]
    runtime_guides = [item for item in resources if item["semantic_role"] == PROJECT_CV_RUNTIME_GUIDE_ROLE]
    if runtime_guides:
        navigation.extend(["", "## CV: публичный runtime API", ""])
        for item in runtime_guides:
            navigation.append(f"- [evaluate_project_cv: вызов, результат, координаты и среда](../{item['path_ref']}) · {item['sha256_bytes']}")
    if code_resources:
        frozen = GenerationManifest.from_dict(json.loads(_read_bounded_regular(
            root / "generation_manifest.json", limit=MAX_MANIFEST_BYTES, label="generation manifest"
        )))
        names = {item.resource_id: item.source_ref["entity_id"] for item in frozen.resources}
        navigation.extend(["", "## CV: supplied code", "", CV_AGENT_INSTRUCTIONS, ""])
        for item in code_resources:
            name = names[item["resource_id"]]
            navigation.append(f"- [{name}](../{item['path_ref']}) · {item['sha256_bytes']}")
    navigation.extend(
        [
            "",
            "Рабочие файлы находятся в корне рабочей области. Цель, целевые файлы и права записи указаны в задаче; готовность и команды запуска — в документе окружения, если оно подготовлено.",
            "",
            "Изображения остаются в пакете. Если просмотр недоступен, используйте текст, существующие описания и пути; визуальные выводы помечайте как непроверенные.",
            "",
        ]
    )
    entry = DeliveryResource.from_bytes(
        data="\n".join(navigation).encode("utf-8"),
        semantic_role="project_navigation",
        media_type="text/markdown",
        entity_kind="document",
        entity_id="start_here",
        original_name="START_HERE.md",
        availability="startup",
        necessity="required",
    )
    ref = f"resources/{entry.resource_id}.md"
    _atomic_write(root / ref, entry.data)
    resources.append(
        {
            "resource_id": entry.resource_id,
            "semantic_role": entry.semantic_role,
            "media_type": entry.media_type,
            "availability": entry.availability,
            "necessity": entry.necessity,
            "path_ref": ref,
            "sha256_bytes": entry.sha256_bytes,
            "size_bytes": entry.size_bytes,
        }
    )
    startup_refs.append(ref)


def _validate_readable_documents(
    root: Path,
    resources: list[dict[str, Any]],
    startup_refs: list[str],
) -> None:
    # The public guide is a publisher-owned resource, not editable project text
    # or a projection inferred from the current installation's guide version.
    frozen = GenerationManifest.from_dict(json.loads(_read_bounded_regular(
        root / "generation_manifest.json", limit=MAX_MANIFEST_BYTES, label="generation manifest"
    )))
    expected_guides = {item.resource_id: item for item in frozen.resources
                       if item.semantic_role == PROJECT_CV_RUNTIME_GUIDE_ROLE}
    actual_guides = [item for item in resources if item["semantic_role"] == PROJECT_CV_RUNTIME_GUIDE_ROLE]
    if len(actual_guides) != len(expected_guides):
        raise InvalidContractError("public CV runtime guide set differs from generation")
    for actual in actual_guides:
        expected = expected_guides.get(actual["resource_id"])
        if (expected is None or actual["sha256_bytes"] != expected.sha256_bytes
                or actual["size_bytes"] != expected.size_bytes
                or actual["media_type"] != expected.media_type
                or actual["necessity"] != expected.necessity
                or actual["availability"] != expected.availability
                or actual["path_ref"] != f"resources/{expected.resource_id}.md"
                or actual["path_ref"] not in startup_refs):
            raise InvalidContractError("public CV runtime guide differs from generation")
    actual = {
        resource["path_ref"]: resource
        for resource in resources
        if resource["semantic_role"] == READABLE_DOCUMENT_ROLE
    }
    expected_refs = set()
    for source, (title_key, limit) in _readable_sources(resources,
            include_canonical="canonical" not in frozen.project_files["refs"]).items():
        expected = _readable_document(root, source, title_key, limit, startup_refs)
        ref = f"resources/{expected.resource_id}.md"
        expected_refs.add(ref)
        document = actual.get(ref)
        if (
            document is None
            or document["resource_id"] != expected.resource_id
            or document["sha256_bytes"] != expected.sha256_bytes
            or document["size_bytes"] != expected.size_bytes
            or document["media_type"] != "text/markdown"
            or document["necessity"] != "optional"
            or document["availability"] != expected.availability
        ):
            raise InvalidContractError(
                "human-readable document differs from its JSON source"
            )
    if set(actual) != expected_refs:
        raise InvalidContractError(
            "human-readable document set differs from JSON sources"
        )
