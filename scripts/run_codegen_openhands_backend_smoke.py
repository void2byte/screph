from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ide_interaction.codegen.agent_core import run_openhands_backend_execute_smoke


def main(argv: list[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    cancel_on_event = "--cancel-on-event" in args
    result = run_openhands_backend_execute_smoke(cancel_on_event=cancel_on_event)
    print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
