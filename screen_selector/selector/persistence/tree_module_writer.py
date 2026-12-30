from __future__ import annotations

import copy
import hashlib
import json
import keyword
import logging
import re
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable

from jsonschema import Draft202012Validator, ValidationError

from project_core.paths import ArtifactPathError, ArtifactRefError, MAX_ARTIFACT_SEGMENT_LENGTH
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.serializers import (
    PROJECT_JSON_ROLE_TREE_MODULE,
)
from screen_selector.selector.persistence.tree_module_models import (
    TreeModuleError,
    TreeModuleValidationError,
    TreeModuleWriteError,
    TreeModuleWriteResult,
)
from screen_selector.selector.persistence.tree_module_files import TreeModuleFiles
from screph_process.messages import translate
from utils.file_publication import write_text_atomic

logger = logging.getLogger(__name__)

WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


class TreeModuleWriter:
    """Writes tree module payloads under the project artifact directory."""

    def __init__(
        self,
        *,
        project_json_path: str,
        artifact_root_ref: str,
    ) -> None:
        raw_project_path = str(project_json_path or "").strip()
        if not raw_project_path:
            raise TreeModuleWriteError("Project JSON path is required.")
        self.project_json_path = Path(raw_project_path).resolve()
        self.project_dir = self.project_json_path.parent
        self.artifact_root_ref = str(artifact_root_ref or "").strip()
        self.modules_root = self.project_dir / self.artifact_root_ref / "modules"

    def write(
        self,
        *,
        module_slug: str,
        payload: Dict[str, Any],
        files: TreeModuleFiles | None = None,
    ) -> TreeModuleWriteResult:
        if files is None:
            files = TreeModuleFiles(self.project_dir, self.artifact_root_ref)
        try:
            slug = sanitize_module_slug(module_slug)
            module_dir = self.modules_root / slug
            module_json_path = module_dir / "module.json"
            module_payload = copy.deepcopy(payload)
            self.validate_payload(module_payload)
            self._materialize_assets_if_needed(module_dir, module_payload, files)
            self.validate_payload(module_payload)
            files.write(module_json_path, self._json_text(module_payload).encode("utf-8"))
            self.validate_payload(
                json.loads(module_json_path.read_text(encoding="utf-8"))
            )
            module = dict(module_payload.get("module") or {})
            class_name = _python_class_name(str(module.get("class_name") or ""))
            class_file_path = module_dir / f"{class_name}.py"
            files.write(class_file_path, self._class_stub(class_name).encode("utf-8"))
            files.write(
                module_dir / "README.md",
                self._readme(module_payload, class_file_path.name).encode("utf-8"),
            )
            module_dir_ref = _rel_posix(module_dir, self.project_dir)
            module_json_ref = _rel_posix(module_json_path, self.project_dir)
            class_file_ref = _rel_posix(class_file_path, self.project_dir)
            registry_entry = {
                "module_id": str(module.get("id") or f"module_{uuid.uuid4().hex}"),
                "module_slug": slug,
                "root_element_id": str(module.get("root_element_id") or ""),
                "module_dir": module_dir_ref,
                "module_json_ref": module_json_ref,
                "class_name": str(module.get("class_name") or ""),
                "class_file_ref": class_file_ref,
                "created_at": str(payload.get("created_at") or ""),
                "updated_at": str(module_payload.get("updated_at") or ""),
                "generator_version": "0.1.0",
                "source_project_sha256": str(
                    dict(payload.get("source_project") or {}).get("sha256") or ""
                ),
                "source_tree_hash": str(module.get("tree_hash") or ""),
                "freshness": "fresh",
                "last_validated_at": str(payload.get("updated_at") or ""),
                "asset_mode": str(
                    dict(module_payload.get("slice_policy") or {}).get("asset_mode")
                    or "refs_only"
                ),
                "last_error": None,
                "name": str(module.get("name") or ""),
                "description": str(module.get("description") or ""),
            }
            return TreeModuleWriteResult(
                ok=True,
                module_id=registry_entry["module_id"],
                module_slug=slug,
                module_json_path=str(module_json_path),
                module_json_ref=module_json_ref,
                module_dir_ref=module_dir_ref,
                class_file_path=str(class_file_path),
                class_file_ref=class_file_ref,
                registry_entry=registry_entry,
            )
        except Exception as exc:
            logger.exception("Tree module write failed")
            conflicts = files.rollback()
            details = dict(exc.details) if isinstance(exc, TreeModuleError) else {}
            if conflicts:
                details["rollback_conflicts"] = conflicts
            return TreeModuleWriteResult(
                ok=False,
                error=str(exc),
                user_message=(
                    exc.user_message if isinstance(exc, TreeModuleError)
                    else translate("SelectorMessages", "Не удалось записать модуль дерева.")
                ),
                details=details,
            )

    @classmethod
    def validate_payload(cls, payload: Dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            raise TreeModuleValidationError(
                "Tree module payload must be a JSON object.",
                user_message=translate(
                    "SelectorMessages",
                    "Модуль дерева имеет неверный JSON-формат.",
                ),
            )
        if payload.get("json_role") != PROJECT_JSON_ROLE_TREE_MODULE:
            raise TreeModuleValidationError(
                "Tree module payload has invalid json_role.",
                user_message=translate("SelectorMessages", "JSON модуля не имеет роль tree_module."),
            )
        class_name = str(dict(payload.get("module") or {}).get("class_name") or "")
        if not _is_valid_python_class_name(class_name):
            raise TreeModuleValidationError(
                f"Tree module class_name is not a valid Python class name: {class_name}",
                user_message=translate(
                    "SelectorMessages",
                    "Имя класса модуля не является допустимым Python-классом.",
                ),
                details={"class_name": class_name},
            )
        try:
            cls._schema_validator().validate(payload)
        except ValidationError as exc:
            raise TreeModuleValidationError(
                f"Tree module schema validation failed: {exc.message}",
                user_message=translate("SelectorMessages", "JSON модуля не прошел проверку схемы."),
                details={"schema_error": exc.message},
            ) from exc

    @staticmethod
    @lru_cache(maxsize=1)
    def _schema_validator() -> Draft202012Validator:
        schema_path = (
            Path(__file__).resolve().parents[3]
            / "schemas"
            / "screph-tree-module-0.1.0.schema.json"
        )
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        return Draft202012Validator(schema)

    @staticmethod
    def _json_text(payload: Dict[str, Any]) -> str:
        return json.dumps(
            payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False,
        ) + "\n"

    def _materialize_assets_if_needed(
        self,
        module_dir: Path,
        payload: Dict[str, Any],
        files: TreeModuleFiles,
    ) -> None:
        slice_policy = dict(payload.get("slice_policy") or {})
        asset_mode = str(slice_policy.get("asset_mode") or "refs_only")
        if asset_mode == "refs_only":
            return
        if asset_mode != "self_contained":
            raise TreeModuleWriteError(
                f"Unsupported tree module asset_mode: {asset_mode}",
                user_message=translate(
                    "SelectorMessages",
                    "Неподдерживаемый режим ассетов для модуля дерева.",
                ),
                details={"asset_mode": asset_mode},
            )
        assets = payload.get("assets")
        if assets in (None, []):
            payload["assets"] = []
            return
        if not isinstance(assets, list):
            raise TreeModuleWriteError(
                "Tree module assets must be a list.",
                user_message=translate(
                    "SelectorMessages",
                    "Список ассетов модуля имеет неверный формат.",
                ),
            )
        target_dir = module_dir / "assets"
        for index, asset in enumerate(assets):
            if not isinstance(asset, dict):
                raise TreeModuleWriteError(
                    f"Tree module asset entry is not an object: {index}",
                    user_message=translate(
                        "SelectorMessages",
                        "Один из ассетов модуля имеет неверный формат.",
                    ),
                    details={"asset_index": index},
                )
            source_path = self._resolve_project_asset_path(asset)
            data = source_path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            target_name = f"{digest[:12]}_{_safe_filename(source_path.name)}"
            target_path = target_dir / target_name[:MAX_ARTIFACT_SEGMENT_LENGTH]
            files.write(target_path, data)
            asset["self_contained"] = True
            asset["module_asset_ref"] = _rel_posix(target_path, self.project_dir)
            asset["module_asset_sha256"] = digest

    def _resolve_project_asset_path(self, asset: Dict[str, Any]) -> Path:
        raw_ref = str(
            asset.get("artifact_ref") or asset.get("ref") or asset.get("path") or ""
        ).strip()
        if not raw_ref:
            raise TreeModuleWriteError(
                "Tree module asset has no file reference.",
                user_message=translate("SelectorMessages", "У ассета модуля нет ссылки на файл."),
                details={"asset": dict(asset)},
            )
        candidate = Path(raw_ref)
        if not candidate.is_absolute():
            candidate = self.project_dir / candidate
        source_path = candidate.resolve()
        try:
            source_path.relative_to(self.project_dir.resolve())
        except ValueError as exc:
            raise TreeModuleWriteError(
                f"Tree module asset escapes project directory: {source_path}",
                user_message=translate(
                    "SelectorMessages",
                    "Ассет модуля выходит за пределы папки проекта.",
                ),
                details={"asset_ref": raw_ref},
            ) from exc
        if not source_path.exists() or not source_path.is_file():
            raise TreeModuleWriteError(
                f"Tree module asset file is missing: {source_path}",
                user_message=translate("SelectorMessages", "Файл ассета модуля не найден."),
                details={"asset_ref": raw_ref},
            )
        return source_path

    @staticmethod
    def _class_stub(class_name: str) -> str:
        return f'''from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class {class_name}:
    """Generated helper for a Screph tree module export."""

    module_json_name = "module.json"

    def __init__(self, module_dir: str | Path | None = None) -> None:
        if module_dir is None:
            module_dir = Path(__file__).resolve().parent
        self.module_dir = Path(module_dir)

    @property
    def module_json_path(self) -> Path:
        return self.module_dir / self.module_json_name

    def load(self) -> dict[str, Any]:
        return json.loads(self.module_json_path.read_text(encoding="utf-8"))

    def elements(self) -> list[dict[str, Any]]:
        payload = self.load()
        return [item for item in payload.get("elements", []) if isinstance(item, dict)]

    def relations(self) -> list[dict[str, Any]]:
        payload = self.load()
        return [item for item in payload.get("relations", []) if isinstance(item, dict)]

    def boundary_relations(self) -> list[dict[str, Any]]:
        payload = self.load()
        return [
            item
            for item in payload.get("boundary_relations", [])
            if isinstance(item, dict)
        ]
'''

    @staticmethod
    def _readme(
        payload: Dict[str, Any],
        class_file_name: str,
    ) -> str:
        module = dict(payload.get("module") or {})
        lines = [
            f"# {module.get('name') or module.get('class_name') or 'Tree Module'}",
            "",
            "Derived Screph tree module. Do not edit as a canonical project.",
            "",
            f"- Root element: `{module.get('root_element_id') or ''}`",
            f"- Class name: `{module.get('class_name') or ''}`",
            f"- Class file: `{class_file_name}`",
            f"- Tree hash: `{module.get('tree_hash') or ''}`",
            "",
        ]
        return "\n".join(lines)


def follow_copied_modules(
    entries: Iterable[Dict[str, Any]],
    *,
    store: ArtifactStore,
    earlier_root: str,
    root: str,
) -> list[Dict[str, Any]]:
    """Point modules at the materials folder their files were copied to.

    The first save of a project named in any language copies its modules to a
    Latin folder. A reference changes only when its file is in that folder; the
    module file repeats the references of the registry and changes with them.
    """

    def followed(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: followed(item) for key, item in value.items()}
        if isinstance(value, list):
            return [followed(item) for item in value]
        if value == earlier_root:
            return root
        if isinstance(value, str) and value.startswith(f"{earlier_root}/"):
            ref = value.removeprefix(f"{earlier_root}/")
            try:
                if store.resolve_ref(ref).exists():
                    return f"{root}/{ref}"
            except (ArtifactRefError, ArtifactPathError):
                logger.warning("Tree module names no portable file: %s", value)
        return value

    result: list[Dict[str, Any]] = []
    for entry in entries:
        current = followed(entry)
        module_ref = current.get("module_json_ref")
        if module_ref != entry.get("module_json_ref"):
            path = store.resolve_ref(module_ref.removeprefix(f"{root}/"))
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                # Opening the project reports such a module to the user.
                logger.warning("Tree module JSON cannot be decoded: %s", path)
            else:
                write_text_atomic(path, TreeModuleWriter._json_text(followed(payload)), overwrite=True)
        result.append(current)
    return result


def sanitize_module_slug(value: str) -> str:
    raw = str(value or "").strip().lower()
    raw = re.sub(r"[^a-z0-9_-]+", "-", raw)
    raw = re.sub(r"-+", "-", raw).strip("-_. ")
    if not raw:
        raise TreeModuleWriteError(
            "Tree module slug is empty.",
            user_message=translate("SelectorMessages", "Не удалось сформировать имя папки модуля."),
        )
    if raw in {".", ".."} or "/" in raw or "\\" in raw:
        raise TreeModuleWriteError(
            f"Invalid tree module slug: {raw}",
            user_message=translate(
                "SelectorMessages",
                "Имя папки модуля содержит недопустимый путь.",
            ),
        )
    if raw.upper() in WINDOWS_RESERVED_NAMES or raw.endswith(".") or raw.endswith(" "):
        raise TreeModuleWriteError(
            f"Reserved tree module slug: {raw}",
            user_message=translate("SelectorMessages", "Имя папки модуля зарезервировано Windows."),
        )
    return raw[:80].rstrip("-_")


def _python_class_name(value: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", str(value or ""))
    candidate = "".join(word[:1].upper() + word[1:] for word in words)
    if not candidate:
        candidate = "TreeModule"
    if candidate[0].isdigit():
        candidate = f"TreeModule{candidate}"
    if keyword.iskeyword(candidate) or candidate in {"None", "True", "False"}:
        candidate = f"{candidate}Module"
    return candidate


def _is_valid_python_class_name(value: str) -> bool:
    candidate = str(value or "")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", candidate):
        return False
    if keyword.iskeyword(candidate) or candidate in {"None", "True", "False"}:
        return False
    return True


def _safe_filename(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "asset"))
    name = name.strip("._ ")
    if not name:
        name = "asset"
    if name.upper() in WINDOWS_RESERVED_NAMES:
        name = f"{name}_asset"
    return name[:120]


def _rel_posix(path: Path, base: Path) -> str:
    return path.resolve().relative_to(base.resolve()).as_posix()
