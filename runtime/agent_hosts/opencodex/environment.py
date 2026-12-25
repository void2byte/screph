"""Child-only paths and environment; never import a user's CLI accounts."""

import os
from pathlib import Path


def isolated_environment(root, runtime):
    root, runtime = Path(root).resolve(), Path(runtime).resolve()
    allowed = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    profile = root / "profile"
    for path in (profile, profile / "AppData/Roaming", profile / "AppData/Local", root / "tmp", root / "codex-isolation"):
        path.mkdir(parents=True, exist_ok=True)
    env.update({"HOME": str(profile), "USERPROFILE": str(profile),
                "APPDATA": str(profile / "AppData/Roaming"), "LOCALAPPDATA": str(profile / "AppData/Local"),
                "TEMP": str(root / "tmp"), "TMP": str(root / "tmp"),
                "PATH": os.pathsep.join((str(runtime), str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"))),
                "OPENCODEX_HOME": str(root / "proxy"), "CODEX_HOME": str(root / "codex-isolation"),
                "CLAUDE_CONFIG_DIR": str(profile / ".claude"), "OPENCODEX_CODEX_SHIM_AUTO_RESTORE": "0"})
    return env
