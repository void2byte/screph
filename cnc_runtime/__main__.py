"""Identical entry for standalone and the Industrial process host."""
if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    try:
        from runtime.program_changes.startup import activate_worker
    except ModuleNotFoundError:
        pass  # an exported CNC Runtime has no received changes
    else:
        activate_worker()

from .entry import main

if __name__ == "__main__":
    raise SystemExit(main())
