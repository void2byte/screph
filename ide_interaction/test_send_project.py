from __future__ import annotations

import inspect
import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from utils.app_paths import get_runtime_file

from ide_interaction.code_interaction import create_backend


logger = logging.getLogger(__name__)

TEST_DOCUMENT_TEXT = "тест\n"
TEST_PROMPT_TEXT = (
    "Тест отправки Screph в инструмент кода.\n\n"
    "Проверь два канала передачи:\n"
    "1. Текст этого сообщения дошел до инструмента.\n"
    "2. Тестовый документ содержит фразу: тест\n\n"
    "Если текст и документ видны, ответь: тест получен."
)
TEST_PROJECT_DIR_NAME = "send_test_project"
TEST_DOCUMENT_NAME = "screph_test_document.md"
TEST_PROJECT_JSON_NAME = "project.json"


@dataclass(frozen=True)
class IdeTestProject:
    mode: str
    project_dir: Path
    document_path: Path
    guide_path: Path
    project_json_path: Path


@dataclass(frozen=True)
class IdeTestSendResult:
    mode: str
    display_name: str
    project_dir: Path
    document_path: Path
    guide_path: Path
    project_json_path: Path
    request_path: Path
    method: str


def normalize_test_mode(mode: str) -> str:
    return str(mode or "").strip().lower() or "pearai"


def default_ide_test_project_dir(mode: str) -> Path:
    return get_runtime_file(
        "automation_runtime",
        "project",
        TEST_PROJECT_DIR_NAME,
    )


def build_test_prompt_with_document(project: IdeTestProject) -> str:
    return (
        TEST_PROMPT_TEXT
        + "\n\n"
        + f"Тестовый проект: {project.project_dir}\n"
        + f"Тестовый документ: {project.document_path}\n\n"
        + "Содержимое тестового документа:\n"
        + TEST_DOCUMENT_TEXT.rstrip()
    )


def _write_test_project_json(project: IdeTestProject) -> None:
    payload = {
        "$schema": (
            "https://screph.local/schemas/"
            "screph-project-0.3.0.schema.json"
        ),
        "json_role": "canonical_project",
        "schema_version": "0.3.0",
        "project_info": {
            "project_id": str(uuid.uuid4()),
            "name": "screph_send_test",
            "version": "2.0.0",
            "annotation_timestamp": "2026-07-25T00:00:00Z",
            "description": (
                "Проверка отправки текста и документа в инструмент кода"
            ),
        },
        "artifact_root": "project_artifacts",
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
        "metadata": {
            "test_mode": project.mode,
            "prompt_text": TEST_PROMPT_TEXT,
            "expected_phrase": "тест",
            "document_path": str(project.document_path),
        },
    }
    project.project_json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def create_ide_test_project(
    mode: str,
    project_dir: Optional[Path] = None,
) -> IdeTestProject:
    normalized_mode = normalize_test_mode(mode)
    target_dir = (
        Path(project_dir)
        if project_dir is not None
        else default_ide_test_project_dir(normalized_mode)
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    project = IdeTestProject(
        mode=normalized_mode,
        project_dir=target_dir,
        document_path=target_dir / TEST_DOCUMENT_NAME,
        guide_path=target_dir / TEST_DOCUMENT_NAME,
        project_json_path=target_dir / TEST_PROJECT_JSON_NAME,
    )
    project.document_path.write_text(TEST_DOCUMENT_TEXT, encoding="utf-8")
    _write_test_project_json(project)
    return project


def _call_prompt_sender(backend: Any, project: IdeTestProject) -> Optional[Path]:
    sender = getattr(backend, "send_prompt_message", None)
    if not callable(sender):
        return None

    prompt = build_test_prompt_with_document(project)
    kwargs: dict[str, Any] = {
        "kind": "test_document_and_text",
        "workspace": project.project_dir,
    }
    try:
        signature = inspect.signature(sender)
    except Exception:
        signature = None
    if signature is not None and "attachments" in signature.parameters:
        kwargs["attachments"] = [project.document_path]

    request_path = sender(prompt, **kwargs)
    if request_path is None:
        return None
    return Path(request_path)


def _call_context_sender(backend: Any, project: IdeTestProject) -> Optional[Path]:
    sender = getattr(backend, "send_context", None)
    if not callable(sender):
        return None
    request_path = sender(
        workspace=project.project_dir,
        project_json_path=project.project_json_path,
        guide_path=project.guide_path,
    )
    if request_path is None:
        return None
    return Path(request_path)


def send_ide_test_document_and_text(
    mode: str,
    settings_manager: Any = None,
    *,
    project_dir: Optional[Path] = None,
    backend: Any = None,
) -> IdeTestSendResult:
    normalized_mode = normalize_test_mode(mode)
    test_project = create_ide_test_project(normalized_mode, project_dir)
    target_backend = backend or create_backend(
        normalized_mode,
        settings_manager=settings_manager,
    )
    if target_backend is None:
        raise RuntimeError(
            f"Не удалось создать backend инструмента кода для mode={normalized_mode!r}"
        )
    if hasattr(target_backend, "is_enabled") and not target_backend.is_enabled():
        raise RuntimeError(
            "Инструмент кода отключен: "
            f"{getattr(target_backend, 'display_name', normalized_mode)}"
        )

    prompt_sender = getattr(target_backend, "send_prompt_message", None)
    context_sender = getattr(target_backend, "send_context", None)
    supports_prompt_sender = callable(prompt_sender)
    supports_context_sender = callable(context_sender)

    request_path = _call_prompt_sender(target_backend, test_project)
    method = "send_prompt_message"
    if request_path is None:
        request_path = _call_context_sender(target_backend, test_project)
        method = "send_context"

    if request_path is None:
        display_name = str(
            getattr(target_backend, "display_name", normalized_mode) or normalized_mode
        )
        if supports_prompt_sender or supports_context_sender:
            raise RuntimeError(
                f"{display_name} поддерживает тестовую отправку, но не вернул "
                "request path. См. предыдущие логи запуска/bridge; чаще всего "
                "это означает, что окно IDE не открылось или bridge отказался "
                "записать request."
            )
        raise RuntimeError(
            f"{display_name} не поддерживает тестовую отправку текста и документа"
        )

    logger.info(
        "Test send of the code tool prepared: mode=%s method=%s "
        "project=%s document=%s request=%s",
        normalized_mode,
        method,
        test_project.project_dir,
        test_project.document_path,
        request_path,
    )
    return IdeTestSendResult(
        mode=normalized_mode,
        display_name=str(
            getattr(target_backend, "display_name", normalized_mode) or normalized_mode
        ),
        project_dir=test_project.project_dir,
        document_path=test_project.document_path,
        guide_path=test_project.guide_path,
        project_json_path=test_project.project_json_path,
        request_path=request_path,
        method=method,
    )
