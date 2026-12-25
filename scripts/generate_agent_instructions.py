"""Compile localized common rules and profile additions into shipped instructions."""
from __future__ import annotations

import argparse
from pathlib import Path


def render_instructions(root: Path):
    source = root / "assets/agent_instruction_sources"
    for profile in sorted((source / "profiles").glob("*.md")):
        language = profile.stem.rsplit(".", 1)[1]
        header, addition = profile.read_text(encoding="utf-8").split("\n", 1)
        common = (source / f"common.{language}.md").read_text(encoding="utf-8")
        yield f"AGENT_INSTRUCTIONS.{profile.name}", header + "\n\n" + common + addition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    stale = []
    count = 0
    for name, text in render_instructions(root):
        count += 1
        if len(text.encode("utf-8")) > 8192:
            raise ValueError(f"Instruction size limit exceeded: {name}")
        target = root / "assets/agent_instructions" / name
        if args.check:
            if not target.exists() or target.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            target.write_bytes(text.encode("utf-8"))
    if count != 21 or stale:
        raise SystemExit(f"Instruction inputs/outputs differ: {count} profiles; {stale}")
    print(f"{count} instruction profiles {'verified' if args.check else 'generated'}")


if __name__ == "__main__":
    main()
