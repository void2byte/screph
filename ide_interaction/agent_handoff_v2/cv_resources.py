"""CV delivery roles and frozen-bundle completeness checks shared by adapters."""

from __future__ import annotations

import hashlib
import json

from .errors import InvalidContractError


CV_INDEX_ROLE = "cv_code_delivery_index"
CV_SOURCE_ROLES = frozenset({"cv_method_code", "cv_code_manifest", "cv_code_resource", "cv_dependencies"})
CV_DELIVERY_ROLES = CV_SOURCE_ROLES | {CV_INDEX_ROLE}
MAX_CV_RESOURCE_BYTES = 64 * 1024 * 1024


def cv_resource_availability(item) -> str | None:
    """Required delivery is separate from putting all source text in the prompt."""
    if item.semantic_role in CV_DELIVERY_ROLES:
        if item.necessity != "required":
            raise InvalidContractError("CV source delivery cannot be optional")
        return "startup" if item.semantic_role == CV_INDEX_ROLE else "on_demand"
    return None


def validate_frozen_cv_delivery(*, canonical_bytes, generation_resources, resources, read_resource) -> None:
    """Reject missing, extra, stale or retyped source resources before dispatch.

    Uses the frozen generation and exact index, never an installation path or a
    current project re-read. All transports therefore retain identical semantics.
    """
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile

    canonical = json.loads(canonical_bytes)
    mode = project_cv_delivery_profile(canonical).mode
    selected = [item for item in resources if item["semantic_role"] in CV_DELIVERY_ROLES]
    frozen = [item for item in generation_resources if item.semantic_role in CV_DELIVERY_ROLES]
    if mode != "code":
        if selected or frozen:
            raise InvalidContractError("Parameter-mode delivery contains active CV code resources")
        return
    by_id = {item["resource_id"]: item for item in selected}
    if set(by_id) != {item.resource_id for item in frozen}:
        raise InvalidContractError("CV delivery does not contain every frozen source resource")
    indexes = [item for item in frozen if item.semantic_role == CV_INDEX_ROLE]
    if len(indexes) != 1:
        raise InvalidContractError("Code-mode delivery requires one complete CV index")
    for item in frozen:
        actual = by_id[item.resource_id]
        expected_kind = "binary" if item.semantic_role == "cv_dependencies" else "document"
        if (item.kind != expected_kind or actual["necessity"] != "required"
                or actual["semantic_role"] != item.semantic_role
                or actual["media_type"] != item.media_type
                or actual["sha256_bytes"] != item.sha256_bytes
                or actual["size_bytes"] != item.size_bytes
                or actual["availability"] != cv_resource_availability(item)):
            raise InvalidContractError("CV source resource differs from its frozen descriptor")
    index_descriptor = indexes[0]
    if index_descriptor.media_type != "application/json":
        raise InvalidContractError("CV delivery index is not JSON")
    index_bytes = read_resource(by_id[index_descriptor.resource_id])
    if (len(index_bytes) != index_descriptor.size_bytes
            or "sha256:" + hashlib.sha256(index_bytes).hexdigest() != index_descriptor.sha256_bytes):
        raise InvalidContractError("CV delivery index changed while validating")
    try:
        index = json.loads(index_bytes)
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidContractError("CV delivery index must be UTF-8 JSON") from exc
    if not isinstance(index, dict):
        raise InvalidContractError("CV delivery index must be an object")
    if (index.get("schema_version") != "screph.cv_code_delivery.v1"
            or index.get("json_role") != CV_INDEX_ROLE
            or index.get("mode") != "code" or index.get("coverage") != "complete"
            or index.get("canonical_sha256") != hashlib.sha256(canonical_bytes).hexdigest()
            or index.get("profile") != project_cv_delivery_profile(canonical).to_dict()
            or index.get("project_id") != canonical.get("project_info", {}).get("project_id")
            or not isinstance(index.get("requirements"), list)
            or not isinstance(index.get("subjects"), list)
            or not isinstance(index.get("files"), list)):
        raise InvalidContractError("CV delivery index belongs to another project revision or profile")
    source_by_target = {
        item.source_ref["entity_id"]: item for item in frozen
        if item.semantic_role in CV_SOURCE_ROLES and item.source_ref["entity_kind"] == "cv_code_file"
    }
    targets = [item.get("target_ref") for item in index["files"]]
    if (len(targets) != len(set(targets)) or set(targets) != set(source_by_target)
            or len(source_by_target) + 1 != len(frozen)):
        raise InvalidContractError("CV source file inventory is incomplete or ambiguous")
    for declared in index["files"]:
        actual = source_by_target[declared["target_ref"]]
        if (actual.sha256_bytes != "sha256:" + declared["sha256"]
                or actual.size_bytes != declared["size_bytes"]
                or actual.media_type != declared["media_type"]
                or actual.semantic_role != declared["semantic_role"]):
            raise InvalidContractError("CV source bytes differ from the delivery index")


CV_AGENT_INSTRUCTIONS = (
    "В режиме CV «Код» найди в cv_code_delivery_index используемые subjects и изучи "
    "их публичные entrypoint, входы, выходы, ROI и зависимости. Исполнимая реализация и helpers "
    "обязательно поставляются как исходники либо нативные зависимости с provenance и требованиями ABI; "
    "их не нужно целиком читать для вызова готового API: "
    "открывай реализацию только для диагностики или изменения. on_demand означает "
    "доступность по необходимости, а не отсутствие файла. Используй target_ref как путь "
    "рабочего CV-пакета. Если нужна immutable-копия, сопоставь его с source_ref.entity_id "
    "в generation_manifest и resource_id/path_ref в transport. Host уже проверил "
    "целостность поставки; не повторяй полный аудит архивов для вызова готового API. "
    "Подключай поставленные entrypoints и объявленные dependencies; не восстанавливай "
    "алгоритм по параметрам. Отсутствующий файл или неготовая среда — явное препятствие. "
    "Immutable delivery/archive не редактируй. Изменения допустимы только в рабочей копии "
    "с соблюдением write_policy, hashes и dirty-buffer guards. Перед утверждением о "
    "готовности выполни разрешённые проверки конечного кода; not_verified не означает "
    "эквивалентность исходной CV-схеме. Сохранение проекта само по себе не разрешает запуск кода."
)
