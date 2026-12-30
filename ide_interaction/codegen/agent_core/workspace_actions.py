from __future__ import annotations

import logging
import shutil
import tempfile
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from llm.core.adapters.codegen import build_codegen_secret_reader, get_codegen_status

from ..target_files import (
    resolve_codegen_primary_target_path,
    resolve_codegen_target_profile,
)
from .contracts import (
    CodegenActiveDocument,
    CodegenChatRequest,
    CodegenCurrentFileContext,
    CodegenUnsavedBufferContext,
    normalize_chat_result,
)
from .factory import create_chat_backend
from .request_context import build_attachment_contexts
from .runtime_paths import codegen_temp_root
from ..session_runtime import (
    conversation_id_for_session,
    ensure_current_process_codegen_session,
)
from screph_process.messages import translate


logger = logging.getLogger(__name__)


def _persistent_request_fields(status: dict, workspace_root: Path | None) -> dict[str, object]:
    session = ensure_current_process_codegen_session()
    backend = str(status.get("backend") or "openhands")
    profile_id = str(status.get("profile_id") or "")
    return {
        "session_id": session.session_id,
        "conversation_id": conversation_id_for_session(session.session_id + ":workspace-actions",
            backend=backend, profile_id=profile_id, workspace_root=workspace_root),
        "preferred_backend": backend,
        "selected_profile_id": profile_id,
        "selected_model_id": str(status.get("model") or ""),
        "persistence_dir": session.conversations_dir,
        "action_request_store_path": session.action_requests_dir,
    }


@dataclass(frozen=True)
class CodegenWorkspaceActionResult:
    success: bool
    message: str
    code: str = ""
    details: str = ""
    file_path: Path | None = None
    runtime_backend: str = "openhands"
    validation_failed: bool = False
    error_info: dict[str, Any] = field(default_factory=dict)
    failed_code: str = ""


@dataclass(frozen=True)
class _WorkspaceFileState:
    exists: bool
    text: str = ""


def _read_secret(key: str, default: str = "") -> str:
    try:
        from utils.secrets_config import get_secret

        value = get_secret(key, default)
        return value if value is not None else default
    except Exception:
        import os

        return os.getenv(key, default)


def get_codegen_llm_status(*, settings_manager, preferred_backend: str = "") -> dict[str, Any]:
    read_codegen_secret = build_codegen_secret_reader(_read_secret)
    return get_codegen_status(
        read_codegen_secret,
        settings_manager=settings_manager,
        preferred_backend=preferred_backend,
    )


def _resolve_workspace_root(
    *,
    project_json: Path | None,
    output_dir: Path | None,
) -> Path | None:
    if output_dir is not None:
        return output_dir
    if project_json is not None:
        return project_json.parent
    return None


def _format_workspace_path(path: Path | None, workspace_root: Path | None) -> str:
    if path is None:
        return ""
    if workspace_root is not None:
        try:
            return path.resolve().relative_to(workspace_root.resolve()).as_posix()
        except Exception:
            pass
    try:
        return path.as_posix()
    except Exception:
        return str(path)


def _is_path_within_workspace(path: Path | None, workspace_root: Path | None) -> bool:
    if path is None or workspace_root is None:
        return False
    try:
        path.resolve().relative_to(workspace_root.resolve())
        return True
    except Exception:
        return False


def _build_workspace_change_error_info(
    *,
    raw_text: str,
    target_display_name: str,
    primary_filename: str,
) -> dict[str, Any]:
    stripped = str(raw_text or "").strip()
    errors: list[str] = []
    warnings: list[str] = []
    suggestions: list[str] = []

    if not stripped:
        errors.append(translate(
            "CodeIntegrationMessages",
            "Ответ OpenHands пустой и целевой workspace file не был изменен.",
        ))
    else:
        errors.append(
            translate(
                "CodeIntegrationMessages",
                "OpenHands вернул текст, но не изменил целевой workspace file.",
            )
        )
        warnings.append(
            translate(
                "CodeIntegrationMessages",
                "Целевой профиль сейчас определен как {target_display_name} "
                "({primary_filename}).",
            ).format(target_display_name=target_display_name, primary_filename=primary_filename)
        )

    suggestions.extend(
        [
            translate(
                "CodeIntegrationMessages",
                "Уточните, какой именно файл агент должен создать или изменить.",
            ),
            translate(
                "CodeIntegrationMessages",
                "Попросите OpenHands работать через Screph workspace tools и сохранить "
                "итог в workspace.",
            ),
            translate(
                "CodeIntegrationMessages",
                "Если нужен только один файл, явно укажите это в сообщении.",
            ),
        ]
    )
    return {
        "source": "workspace_change_validator",
        "error": translate("CodeIntegrationMessages", "OpenHands не изменил workspace file."),
        "errors": errors,
        "warnings": warnings,
        "suggestions": suggestions,
    }


def _collect_attachment_paths(
    *,
    project_json: Path | None,
    include_project_json: bool,
    guide_paths: Iterable[Path],
    include_guides: bool,
    workspace_root: Path | None,
    extra_attachment_paths: Iterable[Path] | None = None,
) -> tuple[Path, ...]:
    attachments: list[Path] = []
    seen: set[str] = set()

    def add(path: Path | None) -> None:
        if path is None:
            return
        key = str(path)
        if key in seen:
            return
        seen.add(key)
        attachments.append(path)

    if include_project_json and project_json is not None and project_json.exists():
        if not _is_path_within_workspace(project_json, workspace_root):
            add(project_json)

    if include_guides:
        for item in guide_paths:
            try:
                path = Path(item)
            except Exception:
                continue
            if not path.exists():
                continue
            add(path)

    for item in list(extra_attachment_paths or ()):
        try:
            path = Path(item)
        except Exception:
            continue
        if not path.exists():
            continue
        add(path)

    return tuple(attachments)


def _build_generation_task_message(
    *,
    user_message: str,
    project_json: Path,
    target_path: Path,
    workspace_root: Path | None,
    include_project_json: bool,
    include_guides: bool,
    guide_paths: Iterable[Path],
) -> str:
    rel_project_json = _format_workspace_path(project_json, workspace_root)
    rel_target = _format_workspace_path(target_path, workspace_root) or target_path.name
    lines = [
        "You are the Screph Code build worker running inside the workspace.",
        f"Primary target file: `{rel_target}`.",
        "Use workspace tools to create or update files directly.",
        "Prefer a concise final summary instead of pasting the full file in the final message.",
    ]
    if include_project_json:
        if _is_path_within_workspace(project_json, workspace_root):
            lines.append(f"Read the project spec file `{rel_project_json}` before editing.")
        else:
            lines.append("Read the attached project spec before editing.")
    else:
        lines.append("Project spec is optional; inspect it only if needed.")
    if include_guides:
        guide_values = [str(_format_workspace_path(Path(item), workspace_root)) for item in guide_paths]
        guide_values = [item for item in guide_values if item.strip()]
        if guide_values:
            lines.append("Relevant guide files: " + ", ".join(guide_values))
        else:
            lines.append("Relevant guide files may be attached if they are outside the workspace.")
    else:
        lines.append("Guide files are optional; inspect them only if needed.")
    lines.extend(
        [
            "Keep the final code runnable.",
            "If the task can be solved in a single primary file, avoid touching unrelated files.",
            "User request:",
            str(user_message or "").strip(),
        ]
    )
    return "\n".join(lines).strip()


def _build_edit_task_message(
    *,
    edit_message: str,
    project_json: Path,
    target_path: Path,
    workspace_root: Path | None,
    include_project_json: bool,
    include_guides: bool,
    guide_paths: Iterable[Path],
    dry_run: bool,
) -> str:
    rel_project_json = _format_workspace_path(project_json, workspace_root)
    rel_target = _format_workspace_path(target_path, workspace_root) or target_path.name
    lines = [
        "You are the Screph Code edit worker running inside the workspace.",
        f"Edit the primary target file `{rel_target}`.",
        "The current workspace file already contains the latest editor buffer state when available.",
        "Use workspace tools to edit files directly.",
        "Prefer a concise final summary instead of pasting the full file in the final message.",
    ]
    if dry_run:
        lines.append(
            "This is a preview workspace copy. Make the intended edits there without assuming the real workspace changed."
        )
    if include_project_json:
        if _is_path_within_workspace(project_json, workspace_root):
            lines.append(f"Read the project spec file `{rel_project_json}` before editing.")
        else:
            lines.append("Read the attached project spec before editing.")
    else:
        lines.append("Project spec is optional; inspect it only if needed.")
    if include_guides:
        guide_values = [str(_format_workspace_path(Path(item), workspace_root)) for item in guide_paths]
        guide_values = [item for item in guide_values if item.strip()]
        if guide_values:
            lines.append("Relevant guide files: " + ", ".join(guide_values))
        else:
            lines.append("Relevant guide files may be attached if they are outside the workspace.")
    else:
        lines.append("Guide files are optional; inspect them only if needed.")
    lines.extend(
        [
            "Keep the edited file runnable.",
            "User request:",
            str(edit_message or "").strip(),
        ]
    )
    return "\n".join(lines).strip()


def _read_text_if_exists(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        if path.exists():
            return path.read_text(encoding="utf-8")
    except Exception:
        logger.exception("Failed to read Codegen workspace file: %s", path)
    return ""


def _capture_file_state(path: Path | None) -> _WorkspaceFileState:
    if path is None:
        return _WorkspaceFileState(exists=False)
    try:
        if path.exists():
            return _WorkspaceFileState(
                exists=True,
                text=path.read_text(encoding="utf-8"),
            )
    except Exception:
        logger.exception("Failed to capture Codegen workspace file state: %s", path)
    return _WorkspaceFileState(exists=False)


def _read_changed_text(path: Path | None, before: _WorkspaceFileState) -> str:
    text = _read_text_if_exists(path)
    if not text.strip():
        return ""
    if not before.exists:
        return text
    if text != before.text:
        return text
    return ""


def _prepare_preview_workspace(
    *,
    project_json: Path,
    output_dir: Path,
    target_file: Path | None,
    current_code: str,
) -> tuple[tempfile.TemporaryDirectory[str], Path, Path, Path | None, str]:
    temp_root_base = codegen_temp_root()
    temp_root_base.mkdir(parents=True, exist_ok=True)
    temp_dir = tempfile.TemporaryDirectory(
        prefix="screph_codegen_preview_",
        dir=str(temp_root_base),
    )
    temp_root = Path(temp_dir.name)
    temp_output_dir = temp_root / "workspace"
    temp_output_dir.mkdir(parents=True, exist_ok=True)

    if output_dir.exists():
        shutil.copytree(output_dir, temp_output_dir, dirs_exist_ok=True)

    if _is_path_within_workspace(project_json, output_dir):
        project_relative = project_json.resolve().relative_to(output_dir.resolve())
        temp_project_json = temp_output_dir / project_relative
    else:
        temp_project_json = temp_root / project_json.name
        if project_json.exists():
            temp_project_json.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(project_json, temp_project_json)

    temp_target_file: Path | None = None
    saved_text = ""
    if target_file is not None:
        if _is_path_within_workspace(target_file, output_dir):
            target_relative = target_file.resolve().relative_to(output_dir.resolve())
            temp_target_file = temp_output_dir / target_relative
        else:
            temp_target_file = temp_output_dir / target_file.name
        saved_text = _read_text_if_exists(temp_target_file)
        temp_target_file.parent.mkdir(parents=True, exist_ok=True)
        temp_target_file.write_text(str(current_code or ""), encoding="utf-8")

    return temp_dir, temp_project_json, temp_output_dir, temp_target_file, saved_text


def run_codegen_generation_action(
    *,
    settings_manager,
    project_json: Path,
    output_dir: Path,
    user_message: str,
    include_guides: bool,
    include_project_json: bool,
    extra_guide_paths: Iterable[Path] | None = None,
    extra_attachment_paths: Iterable[Path] | None = None,
    on_progress: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> CodegenWorkspaceActionResult:
    if should_stop is not None and should_stop():
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate("CodeIntegrationMessages", "Отменено пользователем"),
        )

    status = get_codegen_llm_status(settings_manager=settings_manager)
    if not status.get("available"):
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate(
                "CodeIntegrationMessages",
                "LLM недоступен: {details}",
            ).format(details=status.get('details')),
            details=str(status.get("details_full") or ""),
        )

    workspace_root = _resolve_workspace_root(project_json=project_json, output_dir=output_dir)
    guide_paths = tuple(Path(item) for item in list(extra_guide_paths or ()))
    attachment_extra_paths = tuple(Path(item) for item in list(extra_attachment_paths or ()))
    target_profile = resolve_codegen_target_profile(
        project_json_path=project_json,
        output_dir=output_dir,
        guide_paths=guide_paths,
    )
    target_path = resolve_codegen_primary_target_path(
        project_json_path=project_json,
        output_dir=output_dir,
        guide_paths=guide_paths,
    )
    if target_path is None:
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate(
                "CodeIntegrationMessages",
                "Не удалось определить целевой файл для генерации",
            ),
        )
    target_state_before = _capture_file_state(target_path)

    attachment_paths = _collect_attachment_paths(
        project_json=project_json,
        include_project_json=include_project_json,
        guide_paths=guide_paths,
        include_guides=include_guides,
        extra_attachment_paths=attachment_extra_paths,
        workspace_root=workspace_root,
    )
    request = CodegenChatRequest(
        system_prompt=(
            "You are the Screph Code build worker. "
            "Operate through workspace tools and keep the final response concise."
        ),
        user_message=_build_generation_task_message(
            user_message=user_message,
            project_json=project_json,
            target_path=target_path,
            workspace_root=workspace_root,
            include_project_json=include_project_json,
            include_guides=include_guides,
            guide_paths=guide_paths,
        ),
        mode="agent",
        project_json=project_json,
        output_dir=output_dir,
        workspace_root=workspace_root,
        current_folder=str(target_path.parent),
        attachment_paths=attachment_paths,
        attachment_contexts=build_attachment_contexts(
            attachment_paths=attachment_paths,
            workspace_root=workspace_root,
            stale_paths=(),
        ),
        context_source="structured_" + str(status.get("backend") or "openhands"),
        **_persistent_request_fields(status, workspace_root),
    )
    try:
        backend = create_chat_backend(
            project_json=project_json,
            output_dir=output_dir,
            settings_manager=settings_manager,
            preferred_backend=request.preferred_backend,
        )
        result = normalize_chat_result(
            backend.execute_chat(
                request=request,
                on_progress=on_progress,
                should_stop=should_stop,
            )
        )
    except Exception as exc:
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate("CodeIntegrationMessages", "Ошибка: {exc}").format(exc=exc),
            details=traceback.format_exc(),
        )

    if should_stop is not None and should_stop():
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate("CodeIntegrationMessages", "Отменено пользователем"),
        )

    runtime_backend = str(result.get("runtime_backend") or "openhands")
    if not result.get("success"):
        details = str(result.get("details") or "")
        return CodegenWorkspaceActionResult(
            success=False,
            message=(translate("CodeIntegrationMessages", "Отменено пользователем") if details.strip() == "Отменено пользователем" else translate(
                "CodeIntegrationMessages",
                "Ошибка: {details}",
            ).format(details=details)),
            details=str(result.get("details_full") or ""),
            runtime_backend=runtime_backend,
        )

    generated_code = _read_changed_text(target_path, target_state_before)
    response_text = str(result.get("text") or "")
    if not generated_code.strip():
        return CodegenWorkspaceActionResult(
            success=True,
            message=translate("CodeIntegrationMessages", "Требуется решение пользователя"),
            details=translate(
                "CodeIntegrationMessages",
                "OpenHands завершил задачу, но целевой файл не был создан или изменен.",
            ),
            validation_failed=True,
            error_info=_build_workspace_change_error_info(
                raw_text=response_text,
                target_display_name=str(target_profile.display_name or "Python"),
                primary_filename=str(target_profile.primary_filename or "main.py"),
            ),
            failed_code=response_text,
            runtime_backend=runtime_backend,
        )

    return CodegenWorkspaceActionResult(
        success=True,
        message=translate("CodeIntegrationMessages", "Код сгенерирован через OpenHands"),
        code=generated_code,
        file_path=target_path,
        runtime_backend=runtime_backend,
    )


def run_codegen_edit_action(
    *,
    settings_manager,
    project_json: Path,
    output_dir: Path,
    current_code: str,
    edit_message: str,
    include_guides: bool,
    include_project_json: bool,
    extra_guide_paths: Iterable[Path] | None = None,
    extra_attachment_paths: Iterable[Path] | None = None,
    target_file: Path | None = None,
    dry_run: bool = False,
    on_progress: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> CodegenWorkspaceActionResult:
    if should_stop is not None and should_stop():
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate("CodeIntegrationMessages", "Отменено пользователем"),
        )

    status = get_codegen_llm_status(settings_manager=settings_manager)
    if not status.get("available"):
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate(
                "CodeIntegrationMessages",
                "LLM недоступен: {details}",
            ).format(details=status.get('details')),
            details=str(status.get("details_full") or ""),
        )

    guide_paths = tuple(Path(item) for item in list(extra_guide_paths or ()))
    attachment_extra_paths = tuple(Path(item) for item in list(extra_attachment_paths or ()))
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    action_project_json = project_json
    action_output_dir = output_dir
    action_target_file = target_file
    saved_text = ""
    target_profile = resolve_codegen_target_profile(
        project_json_path=project_json,
        output_dir=output_dir,
        current_file=target_file,
        guide_paths=guide_paths,
    )
    try:
        if dry_run:
            (
                temp_dir,
                action_project_json,
                action_output_dir,
                action_target_file,
                saved_text,
            ) = _prepare_preview_workspace(
                project_json=project_json,
                output_dir=output_dir,
                target_file=target_file,
                current_code=current_code,
            )
        workspace_root = _resolve_workspace_root(
            project_json=action_project_json,
            output_dir=action_output_dir,
        )
        if action_target_file is None:
            action_target_file = resolve_codegen_primary_target_path(
                project_json_path=action_project_json,
                output_dir=action_output_dir,
                current_file=target_file,
                guide_paths=guide_paths,
            )
        if action_target_file is None:
            return CodegenWorkspaceActionResult(
                success=False,
                message=translate(
                    "CodeIntegrationMessages",
                    "Не удалось определить целевой файл для правок",
                ),
            )
        target_state_before = _capture_file_state(action_target_file)

        if not dry_run:
            saved_text = _read_text_if_exists(action_target_file)
        attachment_paths = _collect_attachment_paths(
            project_json=project_json,
            include_project_json=include_project_json,
            guide_paths=guide_paths,
            include_guides=include_guides,
            extra_attachment_paths=attachment_extra_paths,
            workspace_root=workspace_root,
        )
        request = CodegenChatRequest(
            system_prompt=(
                "You are the Screph Code edit worker. "
                "Operate through workspace tools and keep the final response concise."
            ),
            user_message=_build_edit_task_message(
                edit_message=edit_message,
                project_json=project_json,
                target_path=action_target_file,
                workspace_root=workspace_root,
                include_project_json=include_project_json,
                include_guides=include_guides,
                guide_paths=guide_paths,
                dry_run=dry_run,
            ),
            mode="agent",
            project_json=action_project_json,
            output_dir=action_output_dir,
            workspace_root=workspace_root,
            current_folder=str(action_target_file.parent),
            active_document=CodegenActiveDocument(
                file_path=str(action_target_file),
                language=str(target_profile.code_fence or ""),
                dirty=bool(dry_run),
            ),
            current_file=CodegenCurrentFileContext(
                file_path=str(action_target_file),
                language=str(target_profile.code_fence or ""),
                exists_on_disk=bool(action_target_file.exists()),
            ),
            unsaved_buffer=CodegenUnsavedBufferContext(
                file_path=str(action_target_file),
                dirty=True,
                current_text=str(current_code or ""),
                saved_text=str(saved_text or ""),
            ),
            attachment_paths=attachment_paths,
            attachment_contexts=build_attachment_contexts(
                attachment_paths=attachment_paths,
                workspace_root=workspace_root,
                stale_paths=(),
            ),
            context_source="structured_" + str(status.get("backend") or "openhands"),
            current_code=str(current_code or ""),
            **_persistent_request_fields(status, workspace_root),
        )
        backend = create_chat_backend(
            project_json=action_project_json,
            output_dir=action_output_dir,
            settings_manager=settings_manager,
            preferred_backend=request.preferred_backend,
        )
        result = normalize_chat_result(
            backend.execute_chat(
                request=request,
                on_progress=on_progress,
                should_stop=should_stop,
            )
        )
        if should_stop is not None and should_stop():
            return CodegenWorkspaceActionResult(
                success=False,
                message=translate("CodeIntegrationMessages", "Отменено пользователем"),
            )

        runtime_backend = str(result.get("runtime_backend") or "openhands")
        if not result.get("success"):
            details = str(result.get("details") or "")
            return CodegenWorkspaceActionResult(
                success=False,
                message=(translate("CodeIntegrationMessages", "Отменено пользователем") if details.strip() == "Отменено пользователем" else translate(
                    "CodeIntegrationMessages",
                    "Ошибка: {details}",
                ).format(details=details)),
                details=str(result.get("details_full") or ""),
                runtime_backend=runtime_backend,
            )

        updated_code = _read_changed_text(action_target_file, target_state_before)
        response_text = str(result.get("text") or "")
        if not updated_code.strip():
            return CodegenWorkspaceActionResult(
                success=True,
                message=translate("CodeIntegrationMessages", "Требуется решение пользователя"),
                details=translate(
                    "CodeIntegrationMessages",
                    "OpenHands завершил задачу, но итоговый код не найден в workspace.",
                ),
                validation_failed=True,
                error_info=_build_workspace_change_error_info(
                    raw_text=response_text,
                    target_display_name=str(target_profile.display_name or "Python"),
                    primary_filename=str(target_profile.primary_filename or "main.py"),
                ),
                failed_code=response_text,
                runtime_backend=runtime_backend,
            )

        return CodegenWorkspaceActionResult(
            success=True,
            message=(translate(
                "CodeIntegrationMessages",
                "Preview правок подготовлен через OpenHands",
            ) if dry_run else translate(
                "CodeIntegrationMessages",
                "Правки внесены через OpenHands",
            )),
            code=updated_code,
            file_path=action_target_file,
            runtime_backend=runtime_backend,
        )
    except Exception as exc:
        return CodegenWorkspaceActionResult(
            success=False,
            message=translate("CodeIntegrationMessages", "Ошибка: {exc}").format(exc=exc),
            details=traceback.format_exc(),
        )
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()
