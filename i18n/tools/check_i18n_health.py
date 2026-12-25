from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from defusedxml import ElementTree as ET

import pathspec

DEFAULT_EXCLUDES = (
    ".venv/",
    ".local/",
    ".git/",
    "__pycache__/",
    "tests/",
    "WebSite/",
    "i18n/tools/",
    "scripts/dev/",
    "tools/gource/upstream/",
    "public_commit_candidate/",
    ".tmp-py/",
    ".pytest_tmp/",
    "codegen_file_explorer_tmp/",
    "*_rc.py",
)


@dataclass(frozen=True)
class CatalogReference:
    context: str
    source: str
    file_path: str
    line: int
    extractor: str


@dataclass(frozen=True)
class DynamicTranslationWarning:
    file_path: str
    line: int
    message: str
    expression: str


def _literal_string(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _tr_call_mode(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name) and node.func.id == "tr":
        return "direct"
    if isinstance(node.func, ast.Attribute) and node.func.attr == "tr":
        if isinstance(node.func.value, ast.Name) and node.func.value.id == "self":
            return "direct"
        return "indirect"
    return None


def _is_qcore_translate_call(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    owner = node.func.value
    return isinstance(owner, ast.Name) and owner.id == "QCoreApplication" and node.func.attr == "translate"


def _is_message_helper_call(node: ast.Call) -> bool:
    """``translate("Ctx", "...")`` of ``screph_process.messages``: lupdate extracts it as well."""
    return isinstance(node.func, ast.Name) and node.func.id == "translate" and len(node.args) == 2


def _is_deferred_qt_source(node: ast.AST | None) -> bool:
    return isinstance(node, (ast.Name, ast.Attribute, ast.Subscript))


def _is_noop_call(node: ast.Call) -> bool:
    return _call_name(node.func) in {"QT_TRANSLATE_NOOP", "QT_TR_NOOP"}


_UI_FIRST_TEXT_ARGUMENT = {
    "setText",
    "setWindowTitle",
    "setPlaceholderText",
    "setToolTip",
    "setTitle",
    "addItem",
    "addItems",
    "setStatusTip",
    "setWhatsThis",
    "setHtml",
    "setPlainText",
    "setTabToolTip",
    "showMessage",
    "setHorizontalHeaderLabels",
    "setVerticalHeaderLabels",
    "setLabelText",
    "setInformativeText",
    "setDetailedText",
    "setHeaderLabel",
    "setHeaderLabels",
    "setAccessibleName",
    "setAccessibleDescription",
}
_UI_SECOND_TEXT_ARGUMENT = {"setItemText", "setTabText", "addTab"}
_UI_TEXT_CONSTRUCTORS = {
    "QLabel",
    "QPushButton",
    "QMenu",
    "QCheckBox",
    "QRadioButton",
    "QGroupBox",
    "QTableWidgetItem",
    "QTreeWidgetItem",
    "QListWidgetItem",
    "QStandardItem",
    "QCommandLinkButton",
    "QMessageBox",
}

_TECHNICAL_UI_LITERALS = {
    "Backspace", "Delete", "Enter", "Escape", "LiteLLM Proxy", "LPCM",
    "OggOpus", "OpenCV:", "OpenCV: ", "PyAV:", "PyAV: ", "Screph Code",
    "Space", "Tab", "DXcam:", "FPS:", "SITE_URL (HTTPS)", "admin/", "fps",
    "main-proxy", "ms", "openai/whisper-1", "sk-...", "v",
    "auto", "beta", "detect", "dev", "eng", "fast", "faster", "ffv1",
    "h264", "h265", "high", "latest", "libx264", "libx265", "lossless",
    "medium", "ok", "pose", "segment", "slow", "slower", "stable",
    "superfast", "ultrafast", "veryfast", "veryslow", "vp9", "yolov8n",
}
_TECHNICAL_KEY_PATTERN = re.compile(r"(?:Ctrl\+[A-Z]|F\d{1,2})\Z")
_TECHNICAL_ABBREVIATION_PATTERN = re.compile(
    r"[A-Z0-9][A-Z0-9 /:·.%+_{}\-–—]*\Z"
)
_TECHNICAL_AXIS_PATTERN = re.compile(
    r"[xywhrgba](?:[xywhrgba\s,:=·.%+\-–—°]*)\Z", re.I
)
_TECHNICAL_LANGUAGE_PATTERN = re.compile(r"[a-z]{2}(?:,\s*[a-z]{2})+\Z")
_TECHNICAL_NOTATION_WORDS = {
    "A", "CPU", "DXcam", "FPS", "H", "HEX", "N", "OpenCV", "PyAV",
    "RGB", "S", "SRC", "V", "fps", "h", "ms", "w", "x", "y",
}


def _attribute_owner_name(node: ast.Call) -> str | None:
    if not isinstance(node.func, ast.Attribute):
        return None
    owner = node.func.value
    if isinstance(owner, ast.Name):
        return owner.id
    return None


def _ui_text_arguments(node: ast.Call) -> tuple[ast.AST, ...]:
    call_name = _call_name(node.func)
    owner_name = _attribute_owner_name(node)
    if owner_name == "QMessageBox" and call_name in {
        "about",
        "critical",
        "information",
        "question",
        "warning",
    }:
        return tuple(node.args[index] for index in (1, 2) if len(node.args) > index)
    if owner_name == "QFileDialog" and call_name in {
        "getExistingDirectory",
        "getOpenFileName",
        "getOpenFileNames",
        "getSaveFileName",
    }:
        text_indexes = (1, 3) if call_name != "getExistingDirectory" else (1,)
        return tuple(node.args[index] for index in text_indexes if len(node.args) > index)
    if owner_name == "QInputDialog" and call_name in {
        "getDouble",
        "getInt",
        "getItem",
        "getMultiLineText",
        "getText",
    }:
        return tuple(node.args[index] for index in (1, 2) if len(node.args) > index)
    if call_name == "addRow" and node.args:
        return (node.args[0],) if isinstance(node.args[0], (ast.Constant, ast.JoinedStr)) else ()
    if call_name in _UI_FIRST_TEXT_ARGUMENT and node.args:
        return (node.args[0],)
    if call_name in _UI_SECOND_TEXT_ARGUMENT and len(node.args) > 1:
        return (node.args[1],)
    if call_name in _UI_TEXT_CONSTRUCTORS and node.args:
        return (node.args[0],)
    if call_name in {"addAction", "QAction"} and node.args:
        if isinstance(node.args[0], (ast.Constant, ast.JoinedStr)):
            return (node.args[0],)
        if len(node.args) > 1:
            return (node.args[1],)
    return ()


def _contains_untranslated_cyrillic(node: ast.AST) -> bool:
    if isinstance(node, ast.Call) and (
        _tr_call_mode(node) == "direct"
        or _is_qcore_translate_call(node)
        or _is_noop_call(node)
        or _call_name(node.func) == "translate"
    ):
        return False
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return any("\u0400" <= char <= "\u04ff" for char in node.value)
    return any(_contains_untranslated_cyrillic(child) for child in ast.iter_child_nodes(node))


def _is_technical_ui_literal(text: str) -> bool:
    stripped = text.strip()
    if not stripped or stripped in _TECHNICAL_UI_LITERALS:
        return True
    if stripped.startswith("<") or "://" in stripped or "\\" in stripped:
        return True
    if any(marker in stripped for marker in ("{timestamp}", "{index:", "(*.")):
        return True
    if stripped.startswith((".", "/")) or stripped.endswith(
        (".json", ".md", ".png", ".exe")
    ):
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?x", stripped):
        return True
    notation_words = set(re.findall(r"[A-Za-z]+", stripped))
    if notation_words and notation_words <= _TECHNICAL_NOTATION_WORDS:
        return True
    if "_" in stripped and " " not in stripped:
        return True
    return bool(
        _TECHNICAL_KEY_PATTERN.fullmatch(stripped)
        or _TECHNICAL_ABBREVIATION_PATTERN.fullmatch(stripped)
        or _TECHNICAL_AXIS_PATTERN.fullmatch(stripped)
        or _TECHNICAL_LANGUAGE_PATTERN.fullmatch(stripped)
    )


def _contains_untranslated_alphabetic(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        if (
            _tr_call_mode(node) == "direct"
            or _is_qcore_translate_call(node)
            or _is_noop_call(node)
            or _call_name(node.func) == "translate"
        ):
            return False
        if isinstance(node.func, ast.Attribute) and node.func.attr in {
            "format",
            "join",
        }:
            return _contains_untranslated_alphabetic(node.func.value)
        return False
    if isinstance(node, ast.JoinedStr):
        static_text = "".join(
            part.value
            for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        return bool(
            any(char.isalpha() for char in static_text)
            and not _is_technical_ui_literal(static_text)
        )
    if isinstance(node, ast.IfExp):
        return _contains_untranslated_alphabetic(
            node.body
        ) or _contains_untranslated_alphabetic(node.orelse)
    if isinstance(node, ast.BinOp):
        return _contains_untranslated_alphabetic(
            node.left
        ) or _contains_untranslated_alphabetic(node.right)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return any(_contains_untranslated_alphabetic(item) for item in node.elts)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value
        return (
            not any("\u0400" <= char <= "\u04ff" for char in text)
            and any(char.isalpha() for char in text)
            and not _is_technical_ui_literal(text)
        )
    return False


def _local_translation_wrappers(tree: ast.Module) -> dict[str, tuple[str, int]]:
    """Map functions and lambdas that pass an argument to ``translate`` to (context, argument index).

    ``lupdate`` puts texts of such calls into another context, so nobody notices
    that they have no translation.
    """

    constants = {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and _literal_string(node.value) is not None
    }

    def target_of(value: ast.AST | None, arguments: ast.arguments) -> tuple[str, int] | None:
        if isinstance(value, ast.IfExp):
            value = value.body
        if not isinstance(value, ast.Call) or len(value.args) < 2:
            return None
        if not (_is_qcore_translate_call(value) or _is_message_helper_call(value)):
            return None
        context, source = value.args[:2]
        names = [item.arg for item in arguments.args if item.arg not in {"self", "cls"}]
        if not isinstance(source, ast.Name) or source.id not in names:
            return None
        name = constants.get(context.id) if isinstance(context, ast.Name) else _literal_string(context)
        return (name, names.index(source.id)) if name else None

    wrappers: dict[str, tuple[str, int]] = {}
    for node in ast.walk(tree):
        target = None
        name = ""
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
            if isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                target = target_of(node.value.body, node.value.args)
        elif isinstance(node, ast.FunctionDef):
            name = node.name
            for item in ast.walk(node):
                if isinstance(item, ast.Return):
                    target = target or target_of(item.value, node.args)
        if target:
            wrappers[name] = target
    return wrappers


class TranslationUsageVisitor(ast.NodeVisitor):
    def __init__(
        self,
        source_text: str,
        file_path: str,
    ) -> None:
        self.source_text = source_text
        self.file_path = file_path
        self.entries: list[CatalogReference] = []
        self.warnings: list[DynamicTranslationWarning] = []
        self.wrappers: dict[str, tuple[str, int]] = {}
        self._class_stack: list[str] = []

    @property
    def current_context(self) -> str | None:
        return self._class_stack[-1] if self._class_stack else None

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if node.name == "_tr":
            self._warn(
                node,
                "Legacy _tr wrappers hide literals from lupdate; use self.tr(...) or QCoreApplication.translate('Context', ...) directly.",
            )
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        ui_arguments = _ui_text_arguments(node)
        if any(_contains_untranslated_cyrillic(arg) for arg in ui_arguments):
            self._warn(
                node,
                "Direct Cyrillic UI text bypasses Qt translation; wrap it with self.tr(...) or QCoreApplication.translate('Context', ...).",
            )
        elif any(_contains_untranslated_alphabetic(arg) for arg in ui_arguments):
            self._warn(
                node,
                "Direct alphabetic UI text bypasses Qt translation; wrap it with self.tr(...) or QCoreApplication.translate('Context', ...), or add a narrowly scoped technical-token exemption.",
            )
        tr_call_mode = _tr_call_mode(node)
        is_translate_call = _is_qcore_translate_call(node) or _is_message_helper_call(node)
        if _call_name(node.func) in self.wrappers and not is_translate_call:
            self._handle_wrapper_call(node)
        elif tr_call_mode == "direct":
            self._handle_tr_call(node)
        elif tr_call_mode == "indirect":
            self._warn(
                node,
                "Indirect object.tr() call has a dynamic Qt context; prefer self.tr(...) or QCoreApplication.translate('Context', ...).",
            )
        elif _is_qcore_translate_call(node):
            self._handle_qcore_translate_call(node)
        elif _is_message_helper_call(node):
            self._handle_message_helper_call(node)
        elif _is_noop_call(node):
            self._handle_noop_call(node)
        self.generic_visit(node)

    def _handle_tr_call(self, node: ast.Call) -> None:
        if not node.args:
            return
        literal = _literal_string(node.args[0])
        if literal is not None:
            if self.current_context is None:
                self._warn(
                    node,
                    "Module-level tr() call cannot be matched to a Qt context reliably.",
                )
                return
            self.entries.append(
                CatalogReference(
                    context=self.current_context,
                    source=literal,
                    file_path=self.file_path,
                    line=getattr(node, "lineno", 0),
                    extractor="tr",
                )
            )
            return
        self._warn(
            node,
            "Non-literal tr() call may be skipped by lupdate; use a literal string or QT_TRANSLATE_NOOP for deferred labels.",
        )

    def _handle_qcore_translate_call(self, node: ast.Call) -> None:
        if len(node.args) < 2:
            return
        context = _literal_string(node.args[0])
        source = _literal_string(node.args[1])
        if context is not None and source is not None:
            self.entries.append(
                CatalogReference(
                    context=context,
                    source=source,
                    file_path=self.file_path,
                    line=getattr(node, "lineno", 0),
                    extractor="QCoreApplication.translate",
                )
            )
            return
        if context is not None and _is_deferred_qt_source(node.args[1]):
            return
        self._warn(
            node,
            "QCoreApplication.translate() should use a literal context and either a literal source string or a deferred QT_TRANSLATE_NOOP label.",
        )

    def _handle_wrapper_call(self, node: ast.Call) -> None:
        context, index = self.wrappers[_call_name(node.func)]
        if len(node.args) <= index:
            return
        argument = node.args[index]
        options = [argument.body, argument.orelse] if isinstance(argument, ast.IfExp) else [argument]
        for option in options:
            source = _literal_string(option)
            if source:
                self.entries.append(
                    CatalogReference(
                        context=context,
                        source=source,
                        file_path=self.file_path,
                        line=getattr(node, "lineno", 0),
                        extractor="wrapper",
                    )
                )

    def _handle_message_helper_call(self, node: ast.Call) -> None:
        context = _literal_string(node.args[0])
        source = _literal_string(node.args[1])
        if context is None or source is None:
            return
        self.entries.append(
            CatalogReference(
                context=context,
                source=source,
                file_path=self.file_path,
                line=getattr(node, "lineno", 0),
                extractor="translate",
            )
        )

    def _handle_noop_call(self, node: ast.Call) -> None:
        call_name = _call_name(node.func)
        if call_name == "QT_TRANSLATE_NOOP":
            if len(node.args) < 2:
                return
            context = _literal_string(node.args[0])
            source = _literal_string(node.args[1])
        else:
            if not node.args:
                return
            context = self.current_context
            source = _literal_string(node.args[0])
        if context is not None and source is not None:
            self.entries.append(
                CatalogReference(
                    context=context,
                    source=source,
                    file_path=self.file_path,
                    line=getattr(node, "lineno", 0),
                    extractor=call_name or "noop",
                )
            )
            return
        self._warn(
            node,
            f"{call_name} requires literal source strings and a stable Qt context.",
        )

    def _warn(self, node: ast.AST, message: str) -> None:
        self.warnings.append(
            DynamicTranslationWarning(
                file_path=self.file_path,
                line=getattr(node, "lineno", 0),
                message=message,
                expression=ast.get_source_segment(self.source_text, node) or "",
            )
        )


def extract_translatable_entries(
    source_text: str, file_path: str
) -> tuple[list[CatalogReference], list[DynamicTranslationWarning]]:
    try:
        tree = ast.parse(source_text, filename=file_path)
    except SyntaxError as exc:
        return [], [
            DynamicTranslationWarning(
                file_path=file_path,
                line=getattr(exc, "lineno", 0) or 0,
                message=f"Unable to parse Python source: {exc.msg}",
                expression=(exc.text or "").strip(),
            )
        ]
    visitor = TranslationUsageVisitor(source_text, file_path)
    visitor.wrappers = _local_translation_wrappers(tree)
    visitor.visit(tree)
    return visitor.entries, visitor.warnings


def load_catalog_entries(ts_path: Path) -> set[tuple[str, str]]:
    root = ET.parse(ts_path).getroot()
    entries: set[tuple[str, str]] = set()
    for context_node in root.findall("context"):
        context_name = context_node.findtext("name")
        if not context_name:
            continue
        for message_node in context_node.findall("message"):
            source = message_node.findtext("source")
            if source is not None:
                entries.add((context_name, source))
    return entries


def find_missing_entries(
    references: Iterable[CatalogReference],
    catalog_entries: set[tuple[str, str]],
) -> list[CatalogReference]:
    missing: dict[tuple[str, str], CatalogReference] = {}
    for reference in references:
        key = (reference.context, reference.source)
        if key not in catalog_entries and key not in missing:
            missing[key] = reference
    return sorted(
        missing.values(),
        key=lambda item: (item.file_path, item.line, item.context, item.source),
    )


def _load_gitignore_spec(project_root: Path) -> pathspec.PathSpec:
    patterns: list[str] = []
    gitignore_path = project_root / ".gitignore"
    if gitignore_path.exists():
        patterns.extend(gitignore_path.read_text(encoding="utf-8").splitlines())
    patterns.extend(DEFAULT_EXCLUDES)
    return pathspec.PathSpec.from_lines("gitwildmatch", patterns)


def iter_python_sources(project_root: Path) -> Iterable[Path]:
    spec = _load_gitignore_spec(project_root)
    for root, dirs, files in os.walk(project_root, topdown=True):
        excluded_dirs: list[str] = []
        for directory in dirs:
            full_path = Path(root) / directory
            relative_path = full_path.relative_to(project_root).as_posix()
            if spec.match_file(relative_path + "/"):
                excluded_dirs.append(directory)
        for directory in excluded_dirs:
            dirs.remove(directory)

        for file_name in files:
            if not file_name.endswith(".py"):
                continue
            full_path = Path(root) / file_name
            relative_path = full_path.relative_to(project_root).as_posix()
            if spec.match_file(relative_path):
                continue
            yield full_path


def scan_project(
    project_root: Path,
) -> tuple[list[CatalogReference], list[DynamicTranslationWarning]]:
    references: list[CatalogReference] = []
    warnings: list[DynamicTranslationWarning] = []
    for file_path in iter_python_sources(project_root):
        try:
            source_text = file_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            warnings.append(
                DynamicTranslationWarning(
                    file_path=str(file_path.relative_to(project_root)),
                    line=0,
                    message="Unable to decode source file as UTF-8.",
                    expression="",
                )
            )
            continue
        file_references, file_warnings = extract_translatable_entries(
            source_text,
            str(file_path.relative_to(project_root)).replace("\\", "/"),
        )
        references.extend(file_references)
        warnings.extend(file_warnings)
    return references, warnings


def _print_issues(
    missing: list[CatalogReference],
    warnings: list[DynamicTranslationWarning],
) -> None:
    stdout_encoding = sys.stdout.encoding or "utf-8"

    def safe_text(text: str) -> str:
        return text.encode(stdout_encoding, errors="replace").decode(stdout_encoding)

    if missing:
        print(safe_text(f"Missing catalog entries: {len(missing)}"))
        for item in missing:
            print(
                safe_text(
                    f"  {item.file_path}:{item.line} [{item.context}] {item.source}"
                )
            )
    else:
        print("Missing catalog entries: 0")

    if warnings:
        print(safe_text(f"Dynamic translation warnings: {len(warnings)}"))
        for item in warnings:
            expression = f" | {item.expression}" if item.expression else ""
            print(
                safe_text(
                    f"  {item.file_path}:{item.line} {item.message}{expression}"
                )
            )
    else:
        print("Dynamic translation warnings: 0")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check whether translatable Python strings are present in the Qt catalog."
    )
    parser.add_argument(
        "--project-root",
        default=str(Path(__file__).resolve().parents[2]),
        help="Repository root to scan.",
    )
    parser.add_argument(
        "--ts",
        default=None,
        help="Path to the .ts file to validate. Defaults to i18n/en_US_auto.ts under the project root.",
    )
    parser.add_argument(
        "--fail-on-dynamic",
        action="store_true",
        help="Return a non-zero exit code when dynamic translation warnings are found.",
    )
    args = parser.parse_args()

    project_root = Path(args.project_root).resolve()
    ts_path = Path(args.ts).resolve() if args.ts else project_root / "i18n" / "en_US_auto.ts"

    references, warnings = scan_project(project_root)
    catalog_entries = load_catalog_entries(ts_path)
    missing = find_missing_entries(references, catalog_entries)
    _print_issues(missing, warnings)

    if missing:
        return 1
    if args.fail_on_dynamic and warnings:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
