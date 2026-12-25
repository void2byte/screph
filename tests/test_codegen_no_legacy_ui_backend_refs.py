from pathlib import Path


FORBIDDEN_SNIPPETS = (
    "create_codegen_agent_for_project",
    "load_project_spec_from_any_format",
    "from ..module import",
    "from ...module import",
    "_format_attachments_for_prompt",
    "patch_contract",
    "_apply_builder_patches",
    "_normalize_builder_patches_payload",
    "_extract_before_after_from_unified_diff",
    "build_user_prompt",
    "pack_chat_context",
    "build_chat_context",
    "_extract_generated_code",
    "_looks_like_python_code",
    "write_text(failed_code",
    "write_text(proposed_code",
    "Принять как есть",
)

DELETED_LEGACY_CORE_FILES = (
    Path("ide_interaction/codegen/module.py"),
    Path("ide_interaction/codegen/builder_tools.py"),
    Path("ide_interaction/codegen/prompt_templates.py"),
    Path("ide_interaction/codegen/validation.py"),
    Path("ide_interaction/codegen/cli.py"),
    Path("ide_interaction/codegen/examples.py"),
    Path("ide_interaction/codegen/llm_integration.py"),
    Path("ide_interaction/codegen/utils.py"),
    Path("ide_interaction/codegen/test_new_features.py"),
    Path(
        "ide_interaction/codegen/gui/codegen_widget_parts/"
        "generation_feedback_mixin.py"
    ),
    Path("ide_interaction/codegen/gui/codegen_widget_parts/agent_plan_mixin.py"),
    Path("ide_interaction/codegen/gui/codegen_widget_parts/agent_steps_mixin.py"),
    Path("ide_interaction/codegen/gui/chat/context_builder.py"),
)

FORBIDDEN_LEGACY_EDITOR_SNIPPETS = (
    "QPlainTextEdit",
    "create_code_editor",
    "fallback logger",
    "inert fallback",
    "future Monaco",
    "not wired into the UI",
    "right_dock_tabs",
    "_right_builder_tab_index",
    "_right_project_tab_index",
    "codegen_settings_btn",
    "chat_agent_settings_btn",
)

ACTIVE_EDITOR_SURFACES = (
    Path("ide_interaction/codegen/gui/ui_generation_tab.py"),
    Path("ide_interaction/codegen/editor_host/base.py"),
    Path("ide_interaction/codegen/editor_host/monaco_bridge.py"),
    Path("ide_interaction/codegen/editor_host/monaco_widget.py"),
    Path("ide_interaction/codegen/editor_host/monaco_assets/README.md"),
    Path("ide_interaction/codegen/editor_host/monaco_frontend/README.md"),
)


def test_codegen_gui_and_agent_core_do_not_reference_legacy_module_directly():
    roots = (
        Path("ide_interaction/codegen/gui"),
        Path("ide_interaction/codegen/agent_core"),
    )
    offenders: list[str] = []

    for root in roots:
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for snippet in FORBIDDEN_SNIPPETS:
                if snippet in text:
                    offenders.append(f"{path}: {snippet}")

    assert offenders == []


def test_codegen_legacy_core_files_are_removed():
    assert [path for path in DELETED_LEGACY_CORE_FILES if path.exists()] == []


def test_codegen_active_editor_surfaces_do_not_keep_qt_editor_fallbacks():
    offenders: list[str] = []

    for path in ACTIVE_EDITOR_SURFACES:
        text = path.read_text(encoding="utf-8")
        for snippet in FORBIDDEN_LEGACY_EDITOR_SNIPPETS:
            if snippet in text:
                offenders.append(f"{path}: {snippet}")

    assert offenders == []
