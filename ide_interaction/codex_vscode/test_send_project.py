from pathlib import Path
from typing import Any, Optional

from .codex_vscode_launcher import CodexVSCodeInteraction
from ide_interaction.test_send_project import (
    TEST_DOCUMENT_NAME,
    TEST_DOCUMENT_TEXT,
    TEST_PROJECT_DIR_NAME,
    TEST_PROMPT_TEXT,
    IdeTestProject as CodexTestProject,
    IdeTestSendResult as CodexTestSendResult,
    create_ide_test_project,
    default_ide_test_project_dir,
    send_ide_test_document_and_text,
)


def default_codex_test_project_dir() -> Path:
    return default_ide_test_project_dir("codex_vscode")


def create_codex_test_project(project_dir: Optional[Path] = None) -> CodexTestProject:
    return create_ide_test_project("codex_vscode", project_dir)


def send_codex_test_document_and_text(
    settings_manager: Any = None,
    *,
    project_dir: Optional[Path] = None,
    interaction: Optional[CodexVSCodeInteraction] = None,
) -> CodexTestSendResult:
    return send_ide_test_document_and_text(
        "codex_vscode",
        settings_manager,
        project_dir=project_dir,
        backend=interaction
        or CodexVSCodeInteraction(settings_manager=settings_manager),
    )
