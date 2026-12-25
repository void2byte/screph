"""Run the authored GUI with dependencies but no Screph installation hooks.

This is verification orchestration, not part of the industrial application.
The enclosing Test Lab Runtime Workbench owns this process and its child tree.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig


def verify(program, output):
    program = program.resolve(strict=True)
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    base = Path(sys.base_prefix) / ("python.exe" if os.name == "nt" else "bin/python3")
    if not base.is_file():
        raise RuntimeError("The explicit base Python interpreter is unavailable")
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith("SCREPH_") and k not in {"PYTHONHOME", "PYTHONPATH"}}
    # PYTHONPATH does not execute .pth files: dependencies stay available, while
    # the repository's editable-install finder is never installed in the child.
    environment.update(PYTHONPATH=sysconfig.get_path("purelib"), PYTHONNOUSERSITE="1",
                       OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    probe = subprocess.run([str(base), "-s", "-c",
        "import importlib.util,json,cv2,numpy,PySide6; "
        "print(json.dumps({n:importlib.util.find_spec(n) is not None "
        "for n in ('automation_runtime','screen_selector','ide_interaction')}))"],
        cwd=program, env=environment, capture_output=True, text=True, timeout=15)
    if probe.returncode:
        raise RuntimeError("Standalone dependency probe failed: " + probe.stderr[-2000:])
    available = json.loads(probe.stdout)
    if any(available.values()):
        raise RuntimeError("The standalone test can still import Screph: " + str(available))
    gui = output.with_name(output.stem + "-gui.json")
    result = subprocess.run([str(base), "-s", "-B", "main.py", "--smoke-batch", "--output", str(gui)],
                            cwd=program, env=environment, capture_output=True, timeout=100)
    document = json.loads(gui.read_text(encoding="utf-8")) if gui.is_file() else {}
    passed = result.returncode == 0 and document.get("passed") is True
    report = {"passed": passed, "interpreter": str(base), "screph_modules_available": available,
              "site_hook_policy": "base Python; dependencies directory only; user site disabled",
              "exit_code": result.returncode, "gui_report": str(gui),
              "stderr": result.stderr.decode("utf-8", errors="replace")[-3000:]}
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("program", type=Path)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    raise SystemExit(verify(arguments.program, arguments.output))
