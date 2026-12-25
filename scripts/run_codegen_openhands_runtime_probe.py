from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ide_interaction.codegen.agent_core import probe_openhands_runtime


def main() -> int:
    probe = probe_openhands_runtime(try_import=True)
    payload = {
        "runtime_source": str(getattr(probe.layout, "source", "") or "unknown"),
        "runtime_repo_root": str(probe.layout.repo_root),
        "vendored_repo_root": str(probe.layout.repo_root),
        "source_roots": [str(path) for path in probe.layout.source_roots],
        "runtime_source_present": probe.layout.present,
        "vendored_sdk_present": probe.layout.present,
        "missing_required_imports": list(probe.missing_required_imports),
        "missing_optional_imports": list(probe.missing_optional_imports),
        "import_error": probe.import_error,
        "runtime_ready": probe.runtime_ready,
        "reasons": list(probe.reasons),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
