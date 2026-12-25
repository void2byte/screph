"""Single entry point: catalog, GUI, batch execution or agent control."""

import argparse
import json
from pathlib import Path
import sys


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("catalog", "gui", "run", "control"))
    if not args or args[0] in ("-h", "--help"):
        parser.print_help()
        return 0
    command = parser.parse_args(args[:1]).command
    if command == "catalog":
        from .catalog import scenario_catalog
        from .plans import PROFILE_IDS, profile_scenarios

        print(json.dumps({"scenarios": [item.to_document() for item in scenario_catalog()],
                          "profiles": {key: list(profile_scenarios(key)) for key in PROFILE_IDS}}, ensure_ascii=True, indent=2))
        return 0
    if command == "run":
        from .batch import main as batch_main
        return batch_main(args[1:])
    if command == "control":
        from .agent_control import main as control_main
        return control_main(args[1:])
    gui = argparse.ArgumentParser(description="Open the live test control panel")
    gui.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    gui.add_argument("--session-root", type=Path)
    gui.add_argument("--control-file", type=Path)
    options = gui.parse_args(args[1:])
    from .window import run_application_test_lab

    return run_application_test_lab(project_root=options.project_root, session_root=options.session_root, control_file=options.control_file)


if __name__ == "__main__":
    raise SystemExit(main())
