"""Report architecture hotspot trends without enforcing arbitrary size gates."""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

DEFAULT_PATHS = (
    "ai_agent/adapters/cv.py",
    "ai_agent/runtime.py",
    "screen_selector/selector/ui/info_panel/controllers/info_panel_controller.py",
    "ai_agent/adapters/capture.py",
    "screen_selector/capture/controller.py",
    "screen_selector/cv/auto_tune/ui.py",
)
BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.BoolOp,
    ast.IfExp,
    ast.Match,
)


@dataclass(frozen=True)
class HotspotMetrics:
    path: str
    lines: int
    functions: int
    functions_over_200_lines: int
    largest_function: str
    largest_function_lines: int
    approximate_branch_points: int


def inspect_file(root: Path, relative_path: str) -> HotspotMetrics:
    path = root / relative_path
    source = path.read_text(encoding="utf-8-sig")
    tree = ast.parse(source, filename=str(path))
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    lengths = [
        (int(node.end_lineno or node.lineno) - node.lineno + 1, node.name)
        for node in functions
    ]
    largest_length, largest_name = max(lengths, default=(0, "—"))
    return HotspotMetrics(
        path=relative_path.replace("\\", "/"),
        lines=len(source.splitlines()),
        functions=len(functions),
        functions_over_200_lines=sum(length > 200 for length, _ in lengths),
        largest_function=largest_name,
        largest_function_lines=largest_length,
        approximate_branch_points=sum(
            isinstance(node, BRANCH_NODES) for node in ast.walk(tree)
        ),
    )


def inspect_paths(root: Path, paths: Iterable[str]) -> list[HotspotMetrics]:
    return [inspect_file(root, path) for path in paths]


def render_markdown(metrics: Iterable[HotspotMetrics]) -> str:
    rows = list(metrics)
    output = [
        "| Файл | LOC | Функций | >200 строк | Крупнейшая функция | Ветвления* |",
        "|---|---:|---:|---:|---|---:|",
    ]
    output.extend(
        "| `{path}` | {lines} | {functions} | {large} | `{name}` ({name_lines}) | {branches} |".format(
            path=row.path,
            lines=row.lines,
            functions=row.functions,
            large=row.functions_over_200_lines,
            name=row.largest_function,
            name_lines=row.largest_function_lines,
            branches=row.approximate_branch_points,
        )
        for row in rows
    )
    output.append("")
    output.append(
        "\\* Ветвления — наблюдаемая AST-метрика (`if/for/while/try/bool/match`), "
        "не строгая cyclomatic complexity и не CI gate."
    )
    return "\n".join(output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", default=DEFAULT_PATHS)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Repository root.",
    )
    args = parser.parse_args()
    print(render_markdown(inspect_paths(args.root.resolve(), args.paths)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
