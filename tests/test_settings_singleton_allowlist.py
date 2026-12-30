import ast
from pathlib import Path

ACTIVE_SOURCE_ROOTS = (
    Path("ai_agent"),
    Path("auth"),
    Path("auth_core"),
    Path("automation_runtime"),
    Path("gui"),
    Path("ide_interaction"),
    Path("llm"),
    Path("optional_features"),
    Path("runtime"),
    Path("screen_selector"),
    Path("settings_core"),
    Path("settings_modules"),
    Path("utils"),
    Path("vision"),
    Path("voice_control"),
    Path("main.py"),
    Path("i18n/translation_manager.py"),
)

EXCLUDED_DIR_NAMES = {
    "__pycache__",
    "tests",
    "public_commit_candidate",
}

ALLOWED_SETTINGS_SINGLETON_CALLS = {
    "automation_runtime/manager_gui/automation_manager/main.py",
    "automation_runtime/recognition_hardware.py",  # measurement CLI and server subprocess
    "automation_runtime/recognition_lan_server.py",  # recognition server process
    "gui/app.py",
    "gui/llm_settings_bootstrap.py",
    "gui/main_window.py",
    "ide_interaction/codegen/cli.py",
    "ide_interaction/codegen/examples.py",
    "ide_interaction/codegen/gui_entry.py",
    "ide_interaction/codegen/main.py",
    "ide_interaction/window_commander/window_commander.py",
    "runtime/startup/diagnostics.py",
    "runtime/startup/modes.py",
    "runtime/dependencies/cli.py",
    "screen_selector/selector/app.py",
    "screen_selector/tray/app.py",
    "settings_modules/process_settings.py",  # saved work without a window, consumers below
    "voice_control/ui/speech_recognition_gui.py",  # standalone voice composition root
}

ALLOWED_SETTINGS_MANAGER_IMPORTS = set(ALLOWED_SETTINGS_SINGLETON_CALLS)

# Saved steps that also run in a process without any settings composition.
ALLOWED_PROCESS_SETTINGS_CONSUMERS = {
    "runtime/ml/sequence_environment.py",
    "screen_selector/cv/methods/text_ocr/settings_access.py",
}


def _active_source_files() -> list[Path]:
    result: list[Path] = []
    for root in ACTIVE_SOURCE_ROOTS:
        if root.is_file():
            if root.suffix == ".py":
                result.append(root)
            continue
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            if EXCLUDED_DIR_NAMES.intersection(path.parts):
                continue
            result.append(path)
    return sorted(result)


def _rel(path: Path) -> str:
    return path.as_posix()


def _parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def _settings_singleton_call_lines(tree: ast.AST) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "instance":
            continue
        value = func.value
        if isinstance(value, ast.Name) and value.id == "SettingsManager":
            lines.append(int(getattr(node, "lineno", 0)))
    return lines


def _settings_manager_import_lines(tree: ast.AST) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.module != "settings_modules.settings_manager":
            continue
        if any(alias.name == "SettingsManager" for alias in node.names):
            lines.append(int(getattr(node, "lineno", 0)))
    return lines


def test_settings_manager_singleton_calls_are_root_entrypoints_only():
    unexpected: list[str] = []
    for path in _active_source_files():
        tree = _parse(path)
        lines = _settings_singleton_call_lines(tree)
        rel = _rel(path)
        if lines and rel not in ALLOWED_SETTINGS_SINGLETON_CALLS:
            unexpected.append(f"{rel}:{','.join(str(line) for line in lines)}")

    assert unexpected == []


def test_settings_manager_imports_are_root_entrypoints_only():
    unexpected: list[str] = []
    for path in _active_source_files():
        tree = _parse(path)
        lines = _settings_manager_import_lines(tree)
        rel = _rel(path)
        if lines and rel not in ALLOWED_SETTINGS_MANAGER_IMPORTS:
            unexpected.append(f"{rel}:{','.join(str(line) for line in lines)}")

    assert unexpected == []


def test_process_settings_serve_only_saved_work_without_a_window():
    consumers = {
        _rel(path)
        for path in _active_source_files()
        if _rel(path) != "settings_modules/process_settings.py"
        and "process_settings_manager" in path.read_text(encoding="utf-8-sig")
    }

    assert consumers == ALLOWED_PROCESS_SETTINGS_CONSUMERS


def test_public_commit_candidate_is_not_active_source_for_settings_guards():
    scanned = {_rel(path) for path in _active_source_files()}

    assert not any(path.startswith("public_commit_candidate/") for path in scanned)
    assert Path("public_commit_candidate") not in ACTIVE_SOURCE_ROOTS
