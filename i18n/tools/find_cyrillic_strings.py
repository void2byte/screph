import os
import re
import ast
import sys
from typing import List, Tuple


def has_cyrillic(text):
    return bool(re.search(r"[\u0400-\u04FF]", text))


def is_likely_gui_string(line, string_value):
    gui_patterns = [
        r"\.setText\(",
        r"\.setWindowTitle\(",
        r"\.setPlaceholderText\(",
        r"QMessageBox\.",
        r"QLabel\(",
        r"QPushButton\(",
        r"\.setToolTip\(",
        r"\.setTitle\(",
        r"\.addItem\(",
        r"\.addItems\(",
        r"\.setItemText\(",
        r"QAction\(",
        r"QMenu\(",
        r"\.setStatusTip\(",
        r"\.setWhatsThis\(",
        r"QCheckBox\(",
        r"QRadioButton\(",
        r"QGroupBox\(",
        r"\.setHtml\(",
        r"\.setPlainText\(",
        r"\.setTabText\(",
        r"\.addTab\(",
        r"\.setTabToolTip\(",
        r"QToolTip\.showText\(",
        r"\.showMessage\(",
        r"\.setHorizontalHeaderLabels\(",
        r"\.setVerticalHeaderLabels\(",
        r"QTreeWidgetItem\(",
        r"QTableWidgetItem\(",
        r"\.setLabelText\(",
        r"\.addAction\(",
        # Добавьте больше паттернов для GUI элементов, если нужно
    ]
    return any(re.search(pattern, line) for pattern in gui_patterns)


def set_parents(node, parent=None):
    node.parent = parent
    for child in ast.iter_child_nodes(node):
        set_parents(child, node)


def is_internationalized(node):
    if not hasattr(node, "parent"):
        return False
    parent = node.parent
    while parent:
        if isinstance(parent, ast.Call):
            func = parent.func
            if (isinstance(func, ast.Name) and func.id == "tr") or (
                isinstance(func, ast.Attribute) and func.attr == "tr"
            ):
                return True
        parent = getattr(parent, "parent", None)
    return False


def has_relevant_imports(tree):
    relevant_modules = {
        "QtWidgets",
        "QtGui",
        "QtCore",
        "QApplication",
        "QMainWindow",
        "QDialog",
    }  # Основные Qt модули для GUI
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("PySide6.") or alias.name in relevant_modules:
                    return True
        elif isinstance(node, ast.ImportFrom):
            if node.module and (
                node.module.startswith("PySide6") or node.module in relevant_modules
            ):
                return True
    return False


def find_cyrillic_strings_in_file(file_path: str) -> List[Tuple[int, str, str]]:
    """Ищет кириллические строки в GUI-контексте и возвращает список (line_num, string_value, line)."""
    results: List[Tuple[int, str, str]] = []
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        tree = ast.parse(content)

        # Проверяем наличие релевантных импортов (PySide6/Qt)
        if not has_relevant_imports(tree):
            return results

        set_parents(tree)

        lines = content.splitlines()

        for node in ast.walk(tree):
            # Пропускаем docstrings
            if (
                isinstance(node, ast.Expr)
                and isinstance(getattr(node, "value", None), ast.Constant)
                and isinstance(node.value.value, str)
            ):
                continue

            # Обычные строковые литералы
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                string_value = node.value
                if not has_cyrillic(string_value):
                    continue
                if is_internationalized(node):
                    continue
                line_num = getattr(node, "lineno", None)
                if not line_num:
                    continue
                line = lines[line_num - 1].strip() if 0 < line_num <= len(lines) else ""

                lower_line = line.lower()
                if (
                    "log" in lower_line
                    or "print" in lower_line
                    or "exception" in lower_line
                    or "error" in lower_line
                ):
                    continue

                if is_likely_gui_string(line, string_value):
                    results.append((line_num, string_value, line))

            # F-строки (JoinedStr)
            elif isinstance(node, ast.JoinedStr):
                # Берем текст строки исходника, если однострочная
                if not (
                    hasattr(node, "lineno")
                    and hasattr(node, "end_lineno")
                    and node.lineno == node.end_lineno
                ):
                    continue
                line_num = node.lineno
                line_full = lines[line_num - 1] if 0 < line_num <= len(lines) else ""
                start_col = getattr(node, "col_offset", None)
                end_col = getattr(node, "end_col_offset", None)
                if start_col is None or end_col is None:
                    continue
                literal_slice = line_full[start_col:end_col]
                if not has_cyrillic(literal_slice):
                    continue
                if is_internationalized(node):
                    continue
                line = line_full.strip()
                lower_line = line.lower()
                if (
                    "log" in lower_line
                    or "print" in lower_line
                    or "exception" in lower_line
                    or "error" in lower_line
                ):
                    continue
                if is_likely_gui_string(line, literal_slice):
                    results.append((line_num, literal_slice, line))

    except (SyntaxError, ValueError) as e:
        print(f"Ошибка парсинга {file_path}: {e}")
    except Exception as e:
        print(f"Ошибка обработки {file_path}: {e}")

    return results


def main(root_dir: str):
    """Сканирует проект, находит строки и пишет отчет рядом со скриптом."""
    excluded_dirs = ["venv", "Lib", "site-packages", "__pycache__", ".git"]

    # Итоговые результаты: список записей (file_path, line_num, string_value, context_line)
    all_results: List[Tuple[str, int, str, str]] = []

    for subdir, _, files in os.walk(root_dir):
        if any(excl in subdir for excl in excluded_dirs):
            continue
        for file in files:
            if not file.endswith(".py"):
                continue
            file_path = os.path.join(subdir, file)
            file_results = find_cyrillic_strings_in_file(file_path)
            for line_num, string_value, line in file_results:
                all_results.append((file_path, line_num, string_value, line))

    # Путь к отчету рядом со скриптом
    script_dir = os.path.dirname(__file__)
    report_path = os.path.join(script_dir, "cyrillic_strings_output.txt")

    try:
        with open(report_path, "w", encoding="utf-8") as rf:
            rf.write("# Отчет о найденных кириллических GUI-строках\n")
            rf.write(
                "# Формат: <путь_к_файлу>:<номер_строки>: <строка> (context: <исходная_строка_кода>)\n\n"
            )
            for path, line_num, string_value, line in sorted(all_results):
                rf.write(f"{path}:{line_num}: {string_value} (context: {line})\n")
        print(f"Отчет сохранен: {report_path}")
    except Exception as e:
        print(f"Не удалось записать отчет {report_path}: {e}")


if __name__ == "__main__":
    # Поддержка опционального пути сканирования:
    # python find_cyrillic_strings.py [path_to_scan]
    default_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    scan_root = sys.argv[1] if len(sys.argv) >= 2 else default_root
    main(scan_root)

# Использование: python find_cyrillic_strings.py [optional_path]
# Если optional_path указан, сканирует только эту папку.
# Скрипт ищет кириллические строки в Python файлах,
# исключая уже интернационализированные (в tr()), комментарии, docstrings, логи и т.д.,
# фокусируясь на GUI элементах.
