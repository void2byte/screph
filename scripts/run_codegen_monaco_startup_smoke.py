from __future__ import annotations

import json
import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))


def main(argv: list[str] | None = None) -> int:
    _args = list(argv or sys.argv[1:])

    from ide_interaction.codegen.editor_host import run_monaco_editor_startup_smoke

    result = run_monaco_editor_startup_smoke()
    print(json.dumps(result.as_dict(), ensure_ascii=False))

    if result.editor_type != "MonacoEditorWidget":
        return 2
    return 0


if __name__ == "__main__":
    code = int(main())
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(code)
