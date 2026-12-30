"""Export a finite, source-independent agent SDK without installed plugins."""
from __future__ import annotations

import argparse
import ast
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]


def _stub(path: Path, *, classes=None, class_sources=()) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for source in class_sources:
        owner = ast.parse(source.read_text(encoding="utf-8"))
        tree.body.extend(node for node in owner.body if isinstance(node, ast.ClassDef))
    if classes is not None:
        tree.body = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
                     or isinstance(node, ast.ClassDef) and node.name in classes]
    class Signatures(ast.NodeTransformer):
        def visit_FunctionDef(self, node):
            node.body = [ast.Expr(ast.Constant(Ellipsis))]
            return node
    return ast.unparse(ast.fix_missing_locations(Signatures().visit(tree))) + "\n"


def export_sdk(output: Path) -> dict:
    from mode_plugins.contract import describe_api
    output = output.resolve()
    if output.exists():
        raise FileExistsError(output)
    document = ROOT / "docs" / "plugins"
    members = {name: (document / name).read_bytes() for name in (
        "AGENTS.md", "GUIDE.md", "example/pyproject.toml", "example/example_plugin.py",
    )}
    members["api-contract.json"] = (json.dumps(describe_api(), ensure_ascii=False, indent=2) + "\n").encode()
    members["typing/mode_plugins/api.pyi"] = _stub(ROOT / "mode_plugins/api.py").encode()
    members["typing/application_plugins/api.pyi"] = _stub(ROOT / "application_plugins/api.py").encode()
    members["typing/mode_plugins/platforms.pyi"] = _stub(
        ROOT / "mode_plugins/platforms.py", classes={"PlatformSpec"}).encode()
    members["typing/mode_plugins/jobs.pyi"] = _stub(
        ROOT / "runtime/qt_jobs.py", class_sources=(ROOT / "runtime/job_interruption.py",), classes={
            "JobErrorCode", "JobStatus", "JobRequest", "JobError", "JobResult", "JobCancelled",
            "JobDeadlineExceeded", "CancellationToken", "JobResource", "QtJobController",
        }).encode()
    jobs = members["typing/mode_plugins/jobs.pyi"].decode()
    jobs = "\n".join(line for line in jobs.splitlines()
                     if not line.startswith(("from ui_common.", "from shiboken6", "from PySide6.QtGui",
                                             "from runtime.job_interruption import ")))
    jobs = jobs.replace("execute: JobExecute", "execute: Callable[[JobRequest, CancellationToken], Any]")
    members["typing/mode_plugins/jobs.pyi"] = (jobs + "\n").encode()
    # Finite passive runtime helper used by external recognition adapters.
    # This is a documented subset, not a stub for every automation API.
    members["typing/automation_runtime/__init__.pyi"] = _stub(
        ROOT / "automation_runtime/image_matching.py").encode()
    manifest = {"format_version": 1, "api_version": 1, "contract_revision": describe_api()["contract_revision"],
                "files": {name: {"sha256": sha256(data).hexdigest(), "bytes": len(data)}
                          for name, data in sorted(members.items())}}
    members["manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x", ZIP_DEFLATED) as archive:
        for name, data in sorted(members.items()):
            archive.writestr(name, data)
    return {"path": str(output), "sha256": sha256(output.read_bytes()).hexdigest(),
            "files": len(members), "bytes": output.stat().st_size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    print(json.dumps(export_sdk(args.output), ensure_ascii=False))


if __name__ == "__main__":
    main()
