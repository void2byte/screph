from __future__ import annotations

from ui_common import notifications

import ast
import hashlib
import json
import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog

from utils.project_localization import project_text, validate_project_language

from . import project_save_flow_service

if TYPE_CHECKING:
    from screen_selector.selector.actions import MainWindowActionHandler

logger = logging.getLogger(__name__)

_MAIN_SOURCE_MAP_VERSION = "screph.generated_main_source_map.v1"


def _scope_program_window_binding(lines: list[str]) -> None:
    """All generated actions share one startup selection and cleanup scope."""
    tree = ast.parse("\n".join(lines))
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "run_automation")
    first_statement = function.body[0]
    start = first_statement.lineno - 1
    if (isinstance(first_statement, ast.Expr)
            and isinstance(first_statement.value, ast.Constant)
            and isinstance(first_statement.value.value, str)):
        start = first_statement.end_lineno
    stop = function.end_lineno
    lines[start:stop] = [
        "    with open_project_window_binding(PROJECT_PATH) as window_binding:",
        *("    " + line if line else "" for line in lines[start:stop]),
    ]


def _utf16_column(line: str, character_offset: int) -> int:
    """Return the 1-based Monaco column for a Python character offset."""
    return len(line[:character_offset].encode("utf-16-le")) // 2 + 1


def _line_range(line_number: int, line: str) -> dict[str, dict[str, int]]:
    return {
        "start": {"line": line_number, "column": 1},
        "end": {"line": line_number, "column": _utf16_column(line, len(line))},
    }


def _generated_main_source_map(content: str, project_path: Path, entity_ids: Iterable[str]) -> bytes:
    """Build anchors only for the generated TARGETS projection and its read loop."""
    project = json.loads(project_path.read_bytes())
    project_id = project.get("project_info", {}).get("project_id")
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError("Generated main.py source map requires a saved project ID")
    lines = content.splitlines()
    element_uuids = {str(row.get("id", "")): str(row.get("uuid_val", ""))
                     for row in project.get("gui_elements", ()) if isinstance(row, dict)}
    target_rows: dict[str, tuple[int, str]] = {}
    read_line = next(((number, line) for number, line in enumerate(lines, 1)
                      if "elements.get(target_id)" in line), None)
    for entity_id in entity_ids:
        marker = f"    ({entity_id!r}, "
        row = next(((number, line) for number, line in enumerate(lines, 1) if line.startswith(marker)), None)
        if row is None:
            raise ValueError(f"Generated main.py is missing target row for {entity_id!r}")
        target_rows[entity_id] = row
    anchors = []
    for entity_id in sorted(target_rows):
        number, line = target_rows[entity_id]
        anchors.append({"entity_ref": f"gui_elements:{entity_id}", "role": "definition",
                        "element_uuid": element_uuids.get(entity_id, ""),
                        "range": _line_range(number, line)})
        if read_line is not None:
            number, line = read_line
            anchors.append({"entity_ref": f"gui_elements:{entity_id}", "role": "read",
                            "element_uuid": element_uuids.get(entity_id, ""),
                            "range": _line_range(number, line)})
    return json.dumps({
        "json_role": "screph_generated_main_source_map",
        "schema_version": _MAIN_SOURCE_MAP_VERSION,
        "project_id": project_id,
        "project_file": project_path.name,
        "document": {"path": "main.py", "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()},
        "anchors": anchors,
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"


def copy_guide(
    project_dir: str,
    guide_path: str,
    output_name: str | None = None,
) -> None:
    """Copies the guide file into the project folder."""
    if not os.path.exists(guide_path):
        raise FileNotFoundError(QCoreApplication.translate(
            "SelectorMessages",
            "Гайд не найден: {guide_path}",
        ).format(guide_path=guide_path))

    destination_name = str(output_name or os.path.basename(guide_path)).strip()
    if not destination_name or Path(destination_name).name != destination_name:
        raise ValueError(QCoreApplication.translate(
            "SelectorMessages",
            "Некорректное имя guide-файла: {output_name!r}",
        ).format(output_name=output_name))
    destination = Path(project_dir) / destination_name
    shutil.copy2(guide_path, destination)
    logger.info("Guide copied: %s", destination_name)


def generate_pyautogui_main_py(
    handler: "MainWindowActionHandler",
    project_dir: str,
    project_name: str,
    language_code: str,
) -> str | None:
    language = validate_project_language(language_code)
    element_prefix = project_text(language, "script_element_prefix")
    main_py_path = os.path.join(project_dir, "main.py")
    code_lines = [
        "#!/usr/bin/env python3",
        "# -*- coding: utf-8 -*-",
        repr(
            project_text(language, "script_pyautogui_title")
            + "\n"
            + project_text(language, "script_project").format(project_name=project_name)
        ),
        "",
        "from pathlib import Path",
        "import time",
        "import random",
        "import pyautogui",
        "from automation_runtime import load_project_elements, open_project_window_binding",
        "",
        f"PROJECT_PATH = Path(__file__).with_name({project_name + '.json'!r})",
        "TARGETS = [",
    ]
    elements = tuple(_iter_region_elements(handler))
    for element in elements:
        code_lines.append(
            f"    ({str(getattr(element, 'id', ''))!r}, "
            f"{_element_display_name(element, prefix=element_prefix)!r}),"
        )
    code_lines.extend(
        [
            "]",
            "",
            f"# {project_text(language, 'script_pyautogui_settings')}",
            "pyautogui.PAUSE = 0.5",
            (
                "pyautogui.FAILSAFE = True  # "
                + project_text(language, "script_pyautogui_failsafe")
            ),
            "",
            "",
            "def click_in_area(x, y, width, height, button='left'):",
            f'    """{project_text(language, "script_random_click_doc")}"""',
            "    if width <= 0 or height <= 0:",
            (
                "        raise ValueError(f"
                + repr(project_text(language, "script_invalid_area"))
                + ")"
            ),
            "    click_x = x + random.randrange(width)",
            "    click_y = y + random.randrange(height)",
            "    pyautogui.click(click_x, click_y, button=button)",
            "    return (click_x, click_y)",
            "",
            "",
            "def run_automation():",
            f"    print({project_text(language, 'script_automation_start')!r})",
            "    elements = {str(item.id): item for item in load_project_elements(PROJECT_PATH, window_binding=window_binding)}",
            "",
            "    for target_id, name in TARGETS:",
            "        element = elements.get(target_id)",
            "        if element is None:",
            (
                "            raise RuntimeError(f"
                + repr(project_text(language, "script_missing_element"))
                + ")"
            ),
            f"        print(f{project_text(language, 'script_click')!r})",
            "        click_in_area(*element.area)",
            "        time.sleep(0.5)",
            "",
            f"    print({project_text(language, 'script_automation_complete')!r})",
            "",
            "",
            "if __name__ == '__main__':",
            "    run_automation()",
        ]
    )
    _scope_program_window_binding(code_lines)
    _include_cv_functions(code_lines, Path(project_dir) / (project_name + ".json"))
    return _write_text_file(
        main_py_path,
        code_lines,
        success_log=QCoreApplication.translate(
            "SelectorMessages",
            "Сгенерирован main.py (PyAutoGUI): %s",
        ),
        error_log=QCoreApplication.translate(
            "SelectorMessages",
            "Ошибка при генерации main.py (PyAutoGUI): %s",
        ),
        source_map_project_path=Path(project_dir) / (project_name + ".json"),
        source_map_entity_ids=tuple(str(getattr(element, "id", "")) for element in elements),
    )


def generate_project_main_py(
    handler: "MainWindowActionHandler",
    project_dir: str,
    project_name: str,
    language_code: str,
) -> str | None:
    language = validate_project_language(language_code)
    element_prefix = project_text(language, "script_element_prefix")
    main_py_path = os.path.join(project_dir, "main.py")
    code_lines = [
        "from pathlib import Path",
        "from automation_runtime import click_in_area, load_project_elements, open_project_window_binding",
        "import time",
        "",
        f"PROJECT_NAME = {project_name!r}",
        "",
        f"PROJECT_PATH = Path(__file__).with_name({project_name + '.json'!r})",
        "TARGETS = [",
    ]
    elements = tuple(_iter_region_elements(handler))
    for element in elements:
        code_lines.append(
            f"    ({str(getattr(element, 'id', ''))!r}, "
            f"{_element_display_name(element, prefix=element_prefix)!r}),"
        )
    code_lines.extend(
        [
            "]",
            "",
            "def run_automation():",
            f"    print({project_text(language, 'script_automation_start')!r})",
            "    elements = {str(item.id): item for item in load_project_elements(PROJECT_PATH, window_binding=window_binding)}",
            "",
            "    for target_id, name in TARGETS:",
            "        element = elements.get(target_id)",
            "        if element is None:",
            (
                "            raise RuntimeError(f"
                + repr(project_text(language, "script_missing_element"))
                + ")"
            ),
            f"        print(f{project_text(language, 'script_click')!r})",
            "        click_in_area(element.area)",
            "        time.sleep(0.5)",
            "",
            f"    print({project_text(language, 'script_automation_complete')!r})",
            "",
            "if __name__ == '__main__':",
            "    run_automation()",
        ]
    )
    _scope_program_window_binding(code_lines)
    _include_cv_functions(code_lines, Path(project_dir) / (project_name + ".json"))
    return _write_text_file(
        main_py_path,
        code_lines,
        success_log=QCoreApplication.translate("SelectorMessages", "Сгенерирован main.py: %s"),
        error_log=QCoreApplication.translate("SelectorMessages", "Ошибка при генерации main.py: %s"),
        source_map_project_path=Path(project_dir) / (project_name + ".json"),
        source_map_entity_ids=tuple(str(getattr(element, "id", "")) for element in elements),
    )


def export_to_script(
    handler: "MainWindowActionHandler", default_project_dir: str
) -> None:
    """Exports the project elements to a standalone Python script."""
    if not handler.main_window_ref.selection_manager.get_all_elements_flat():
        notifications.information(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectScriptService", "Нечего экспортировать"),
            QCoreApplication.translate(
                "ProjectScriptService", "Нет элементов для экспорта."
            ),
        )
        return

    current_project_path = str(
        getattr(
            handler.main_window_ref.canvas_controller, "current_project_file_path", ""
        )
        or ""
    )
    if not current_project_path or not os.path.exists(current_project_path):
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectScriptService", "Ошибка экспорта"),
            QCoreApplication.translate(
                "ProjectScriptService",
                "Перед экспортом скрипта сохраните проект. Экспорт использует "
                "сохраненный JSON, чтобы пересчитать координаты в экранные пиксели.",
            ),
        )
        return

    initial_dir = (
        project_save_flow_service.get_current_project_base_dir(handler)
        or default_project_dir
    )
    file_path, _ = QFileDialog.getSaveFileName(
        handler.main_window_ref,
        QCoreApplication.translate("ProjectScriptService", "Экспорт в Python-скрипт"),
        initial_dir,
        QCoreApplication.translate(
            "ProjectScriptService", "Файлы Python (*.py);;Все файлы (*)"
        ),
    )
    if not file_path:
        return

    language = validate_project_language(
        project_save_flow_service._selected_ui_language(handler)
    )
    element_prefix = project_text(language, "script_element_prefix")
    project_name = os.path.splitext(os.path.basename(file_path))[0]
    code_lines = [
        "#!/usr/bin/env python3",
        "# -*- coding: utf-8 -*-",
        repr(
            project_text(language, "script_automation_title").format(
                project_name=project_name
            )
        ),
        "",
        "from pathlib import Path",
        "import time",
        "import sys",
        "",
        f"# {project_text(language, 'script_import_runtime')}",
        "try:",
        "    from automation_runtime import click_in_area, load_project_elements, open_project_window_binding",
        "except ImportError:",
        f"    print({project_text(language, 'script_runtime_unavailable')!r})",
        "    sys.exit(1)",
        "",
        f"PROJECT_PATH = Path({str(Path(current_project_path))!r})",
        "TARGETS = [",
    ]
    for element in _iter_region_elements(handler):
        code_lines.append(
            f"    ({str(getattr(element, 'id', ''))!r}, "
            f"{_element_display_name(element, prefix=element_prefix)!r}),"
        )
    code_lines.extend(
        [
            "]",
            "",
            "",
            "def run_automation():",
            (
                "    "
                + repr(
                    project_text(language, "script_main_doc").format(
                        project_name=project_name
                    )
                )
            ),
            f"    print({project_text(language, 'script_automation_start')!r})",
            "    elements = {str(item.id): item for item in load_project_elements(PROJECT_PATH, window_binding=window_binding)}",
            "",
        ]
    )
    for element in _iter_region_elements(handler):
        element_id = str(getattr(element, "id", ""))
        name = _element_display_name(
            element,
            prefix=element_prefix,
        )
        annotation = getattr(element, "annotation", "") or ""
        if annotation:
            code_lines.extend(f"    # {line}" for line in str(annotation).splitlines())
        code_lines.append(f"    element = elements.get({element_id!r})")
        code_lines.append("    if element is None:")
        code_lines.append(
            "        raise RuntimeError("
            + repr(
                project_text(language, "script_missing_element").format(
                    target_id=element_id
                )
            )
            + ")"
        )
        code_lines.append(
            "    print("
            + repr(project_text(language, "script_click").format(name=name))
            + ")"
        )
        code_lines.append("    click_in_area(element.area)")
        code_lines.append("    time.sleep(0.5)")
        code_lines.append("")

    code_lines.extend(
        [
            f"    print({project_text(language, 'script_automation_success')!r})",
            "",
            "",
            "if __name__ == '__main__':",
            "    run_automation()",
            "",
        ]
    )

    _scope_program_window_binding(code_lines)
    try:
        from screen_selector.selector.persistence.project_location import resolve_project_location

        cv_source_path = resolve_project_location(current_project_path).canonical_path
        if not project_save_flow_service._cv_delivery_matches_live_project(handler, str(cv_source_path)):
            raise ValueError(QCoreApplication.translate(
                "SelectorMessages",
                "Сохраните проект после изменения режима передачи CV.",
            ))
        cv_assets = _include_cv_functions(
            code_lines, cv_source_path, export_path=Path(file_path),
        )
        from screen_selector.cv.code_export import materialize_code_files

        script = Path(file_path).absolute()
        script_text = "\n".join(code_lines) + "\n"
        ast.parse(script_text)
        materialize_code_files(
            {**cv_assets, script.name: script_text.encode("utf-8")},
            workspace_root=script.parent,
            owner_id="selector.script_export:" + script.name,
            publish_last=(script.name,),
        )
    except (OSError, ValueError, RuntimeError) as exc:
        notifications.critical(
            handler.main_window_ref,
            QCoreApplication.translate("ProjectScriptService", "Ошибка экспорта CV"),
            str(exc),
        )
        return
    exported_path = str(script)
    handler.last_exported_script_path = exported_path
    handler.main_window_ref.update_status_bar(
        project_text(language, "status_script_exported").format(path=exported_path)
    )
    notifications.information(
        handler.main_window_ref,
        QCoreApplication.translate("ProjectScriptService", "Экспорт завершен"),
        QCoreApplication.translate(
            "ProjectScriptService", "Скрипт сохранен:\n{}"
        ).format(exported_path),
    )


def _include_cv_functions(
    lines: list[str], source_path: Path, *, export_path: Path | None = None,
) -> dict[str, bytes]:
    """Expose the supplied functions without inventing recognition actions.

    Existing coordinate click scripts retain their action semantics. Code agents
    and users can invoke run_cv with an explicit subject and source image.
    """
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile
    from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery

    if not source_path.is_file():
        raise FileNotFoundError("CV script generation requires the saved canonical project")
    with source_path.open("rb") as stream:
        data = stream.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        raise ValueError("Project exceeds the CV script input budget")
    profile = project_cv_delivery_profile(json.loads(data))
    assets: dict[str, bytes] = {}
    start_marker = "# Screph CV delivery: begin"
    end_marker = "# Screph CV delivery: end"
    if start_marker in lines:
        start = lines.index(start_marker)
        if end_marker not in lines[start:]:
            raise ValueError("Incomplete generated CV delivery block")
        del lines[start:lines.index(end_marker, start) + 1]
    body = [start_marker, f"CV_DELIVERY_MODE = {profile.mode!r}", ""]
    if profile.mode == "code":
        delivery = load_cv_project_delivery(source_path)
        if export_path is not None:
            assets_name = export_path.stem + "_cv"
            assets = {f"{assets_name}/{name}": data for name, data in delivery.read_source_files().items()}
            body.extend([
                "import sys",
                f"sys.path.insert(0, str(Path(__file__).with_name({assets_name!r})))", "",
            ])
        if delivery.index["subjects"]:
            body.extend([
                "from cv_methods import CV_METHODS", "",
                "def run_cv(subject_id, source_image):",
                '    """Run supplied CV source; image geometry and channels follow its manifest."""',
                "    return CV_METHODS[subject_id](source_image)", "",
            ])
        else:
            body.extend(["CV_METHODS = {}", ""])
    body.append(end_marker)
    body.append("")
    # Insert before constants/actions, after Python's imports and module docstring.
    position = next(i for i, line in enumerate(lines) if line.startswith("PROJECT_PATH = "))
    lines[position:position] = body
    return assets


def refresh_saved_script_cv_delivery(source_path: Path) -> None:
    """Update the generated source script when only project output settings change."""
    script = source_path.with_name("main.py")
    if not script.exists():
        return
    from screen_selector.selector.persistence.cv_code_delivery import safe_delivery_path

    safe_delivery_path(source_path.parent, "main.py")
    before = script.read_bytes()
    if len(before) > 4 * 1024 * 1024:
        raise ValueError("Generated script exceeds the CV update budget")
    lines = before.decode("utf-8").splitlines()
    _include_cv_functions(lines, source_path)
    text = "\n".join(lines) + "\n"
    ast.parse(text)
    project = json.loads(source_path.read_bytes())
    entity_ids = tuple(
        str(item.get("id", "")) for item in project.get("gui_elements", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    )
    _publish_generated_main(script, text, source_path, entity_ids, expected_before=before)


def _iter_region_elements(
    handler: "MainWindowActionHandler",
) -> Iterable[object]:
    for element in handler.main_window_ref.selection_manager.get_all_elements_flat():
        if getattr(element, "geometry_v1", None) is not None:
            yield element


def _element_display_name(element: object, *, prefix: str) -> str:
    return (
        getattr(element, "name", "")
        or getattr(element, "label", "")
        or f"{prefix}_{getattr(element, 'id', 'unknown')}"
    )


def _write_text_file(
    output_path: str,
    lines: list[str],
    *,
    success_log: str,
    error_log: str,
    source_map_project_path: Path | None = None,
    source_map_entity_ids: Iterable[str] = (),
) -> str | None:
    try:
        content = "\n".join(lines) + "\n"
        ast.parse(content, filename=output_path)
        target = Path(output_path)
        if source_map_project_path is None:
            raise ValueError("Generated main.py source map needs its saved project")
        _publish_generated_main(target, content, source_map_project_path, tuple(source_map_entity_ids))
        logger.info(success_log, output_path)
        return output_path
    except Exception as e:
        logger.error(error_log, e, exc_info=True)
        return None


def _publish_generated_main(
    target: Path,
    content: str,
    project_path: Path,
    entity_ids: tuple[str, ...],
    *,
    expected_before: bytes | None = None,
) -> None:
    """Publish generated main.py and its digest-bound map under one workspace guard."""
    if target.is_symlink() or target.is_junction():
        raise ValueError(f"Unsafe generated script path: {target}")
    source_map = _generated_main_source_map(content, project_path, entity_ids)
    sidecar = target.parent / ".screph" / "source_maps" / f"{target.name}.json"
    if sidecar.is_symlink() or sidecar.is_junction():
        raise ValueError(f"Unsafe generated source map path: {sidecar}")
    from ide_interaction.codegen.workspace_entry import guard_codegen_workspace_writes

    before_main = target.read_bytes() if target.exists() else None
    if expected_before is not None and before_main != expected_before:
        raise ValueError("Generated script changed during CV delivery update")
    before_sidecar = sidecar.read_bytes() if sidecar.exists() else None
    main_temp = target.with_name(f".script-{uuid.uuid4().hex}.tmp")
    map_temp = sidecar.with_name(f".source-map-{uuid.uuid4().hex}.tmp")
    with guard_codegen_workspace_writes((target, sidecar)):
        if (target.read_bytes() if target.exists() else None) != before_main:
            raise ValueError("Generated script changed before source-map publication")
        if (sidecar.read_bytes() if sidecar.exists() else None) != before_sidecar:
            raise ValueError("Generated source map changed before publication")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            sidecar.parent.mkdir(parents=True, exist_ok=True)
            main_temp.write_bytes(content.encode("utf-8"))
            map_temp.write_bytes(source_map)
            main_temp.replace(target)
            map_temp.replace(sidecar)
        except Exception:
            # A failed paired publication must not leave an unrelated map bound
            # to the current generated document.
            if before_main is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(before_main)
            if before_sidecar is None:
                sidecar.unlink(missing_ok=True)
            else:
                sidecar.write_bytes(before_sidecar)
            raise
        finally:
            main_temp.unlink(missing_ok=True)
            map_temp.unlink(missing_ok=True)
