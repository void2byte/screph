"""``python -m screph_client HOST PORT``: one status line of the recognition server as JSON."""
from __future__ import annotations

import json
import sys
import time


def main(argv=None) -> int:
    from .contracts import RecognitionConfigurationError, RecognitionError
    from .keys import read_shared_key
    from .recognition import RecognitionClient

    argv = sys.argv[1:] if argv is None else argv
    try:
        client = RecognitionClient(argv[0], int(argv[1]), read_shared_key())
        started = time.perf_counter()
        status = client.status()
        recognition = status.get("recognition") if type(status.get("recognition")) is dict else {}
        print(json.dumps({"ok": True, "backends": status.get("backends"), "device": status.get("device"),
                          "projects": [row.get("name") for row in recognition.get("projects") or []],
                          "encodings": recognition.get("encodings"),
                          "round_trip_ms": round((time.perf_counter() - started) * 1000, 1)}))
    except (RecognitionError, RecognitionConfigurationError, OSError, ValueError, IndexError) as error:
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"[:300]}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
