import os
import re
import sys
from pathlib import Path

CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")

# Match single-line string literals with optional prefixes (r, f, u, b in any case)
# Handles escapes within the string content and avoids crossing quotes.
DOUBLE_QUOTE_RE = re.compile(
    r"(?P<prefix>(?:[rRbBuUfF]{0,3}))\"(?P<content>(?:[^\"\\]|\\.)*)\""
)
SINGLE_QUOTE_RE = re.compile(
    r"(?P<prefix>(?:[rRbBuUfF]{0,3}))'(?P<content>(?:[^'\\]|\\.)*)'"
)


def parse_report_line(line: str):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    # Example:
    # C:\...\account_widget.py:103: Вход через устройство (context: self.device_group = QGroupBox("Вход через устройство"))
    m = re.match(
        r"^(?P<path>[A-Za-z]:\\.*?):(?P<line>\d+):\s+(?P<text>.*?)(?:\s+\(context:\s*(?P<context>.*)\))?$",
        line,
    )
    if not m:
        return None
    file_path = m.group("path")
    try:
        line_no = int(m.group("line"))
    except ValueError:
        return None
    text = m.group("text") or ""
    context = m.group("context") or ""
    return file_path, line_no, text, context


def _find_next_match(line: str, start_idx: int):
    """Find the earliest next string literal match starting at start_idx."""
    m1 = DOUBLE_QUOTE_RE.search(line, start_idx)
    m2 = SINGLE_QUOTE_RE.search(line, start_idx)
    if m1 and m2:
        return m1 if m1.start() < m2.start() else m2
    return m1 or m2


def _already_wrapped(preceding: str) -> bool:
    # If immediate preceding trimmed segment ends with 'self.tr(', consider the token already wrapped.
    pre = preceding.rstrip()
    return pre.endswith("self.tr(")


def wrap_strings_in_line(line: str) -> str:
    # Skip triple-quoted lines entirely to avoid docstrings / multi-line HTML mishaps.
    if '"""' in line or "'''" in line:
        return line

    out_parts = []
    idx = 0
    changed = False

    while True:
        m = _find_next_match(line, idx)
        if not m:
            out_parts.append(line[idx:])
            break

        start, end = m.start(), m.end()
        out_parts.append(line[idx:start])

        prefix = m.group("prefix") or ""
        content = m.group("content") or ""
        raw_token = line[start:end]

        if CYRILLIC_RE.search(content) and not _already_wrapped(line[:start]):
            # Wrap entire literal (including prefix) into self.tr(...)
            out_parts.append(f"self.tr({raw_token})")
            changed = True
        else:
            out_parts.append(raw_token)

        idx = end

    return "".join(out_parts) if changed else line


def process_file(file_path: Path, target_lines: set[int]):
    try:
        text = file_path.read_text(encoding="utf-8")
    except Exception:
        return False, []

    lines = text.splitlines(keepends=True)
    changed_lines: list[int] = []

    for line_no in sorted(target_lines):
        idx = line_no - 1
        if idx < 0 or idx >= len(lines):
            continue
        original = lines[idx]
        wrapped = wrap_strings_in_line(original)
        if wrapped != original:
            lines[idx] = wrapped
            changed_lines.append(line_no)

    if changed_lines:
        new_text = "".join(lines)
        try:
            file_path.write_text(new_text, encoding="utf-8")
            return True, changed_lines
        except Exception:
            return False, []
    return False, []


def main():
    # Default report path is next to this script.
    script_dir = Path(__file__).parent
    default_report = script_dir / "cyrillic_strings_output.txt"
    report_path = Path(sys.argv[1]) if len(sys.argv) > 1 else default_report

    if not report_path.exists():
        print(f"Report file not found: {report_path}")
        sys.exit(1)

    # Aggregate targets by file and line, deduplicating repeats.
    targets: dict[Path, set[int]] = {}
    with report_path.open("r", encoding="utf-8") as f:
        for raw_line in f:
            parsed = parse_report_line(raw_line)
            if not parsed:
                continue
            file_path_str, line_no, _text, _ctx = parsed
            file_path = Path(file_path_str)
            if file_path.suffix != ".py":
                continue
            s = targets.setdefault(file_path, set())
            s.add(line_no)

    if not targets:
        print("No Python targets found in report. Nothing to do.")
        return

    summary_lines = []
    changed_files = 0
    total_changes = 0

    for fp, line_set in sorted(targets.items(), key=lambda kv: str(kv[0]).lower()):
        ok, changed = process_file(fp, line_set)
        if ok and changed:
            changed_files += 1
            total_changes += len(changed)
            summary_lines.append(f"{fp}: changed lines {', '.join(map(str, changed))}")

    summary_path = script_dir / "apply_tr_changes.txt"
    with summary_path.open("w", encoding="utf-8") as sf:
        sf.write("# Summary of tr-wrapping changes\n")
        sf.write(
            f"# Files changed: {changed_files}, total lines changed: {total_changes}\n\n"
        )
        for line in summary_lines:
            sf.write(line + "\n")

    print(f"Done. Files changed: {changed_files}, lines changed: {total_changes}")
    print(f"Details: {summary_path}")


if __name__ == "__main__":
    main()
