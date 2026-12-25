"""Standalone entry point for the single Screph Code IDE surface."""

from __future__ import annotations

from .gui_entry import launch_codegen_gui


def main() -> int:
    return int(launch_codegen_gui())


if __name__ == "__main__":
    raise SystemExit(main())
