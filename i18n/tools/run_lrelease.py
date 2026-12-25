"""Compile and validate fresh Qt catalogs before replacing published files."""

from __future__ import annotations

from pathlib import Path
import os
import subprocess
import tempfile

import PySide6
from PySide6.QtCore import QCoreApplication, QTranslator

PROJECT_DIR = Path(__file__).resolve().parents[2]
LOCALES = ("ru_RU", "en_US", "zh_CN")


def compile_catalog(source: Path, target: Path, *, compiler: Path) -> None:
    # A fresh output avoids stale tails or partial replacement of a mapped QM.
    # Keep the candidate on the same volume for the final atomic replacement.
    with tempfile.NamedTemporaryFile(prefix=f".{target.stem}-", suffix=".qm",
                                     dir=target.parent, delete=False) as handle:
        candidate = Path(handle.name)
    try:
        result = subprocess.run(
            [str(compiler), str(source), "-qm", str(candidate)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        )
        translator = QTranslator()
        if not translator.load(str(candidate)):
            raise RuntimeError(f"Compiled Qt catalog is not loadable: {source}")
        del translator  # Release the candidate's memory mapping before replacement.
        os.replace(candidate, target)
        print(f"Compiled and verified {target.name}")
        if result.stdout.strip():
            print(result.stdout.strip())
    finally:
        candidate.unlink(missing_ok=True)


def main() -> int:
    tool_name = "lrelease.exe" if os.name == "nt" else "lrelease"
    compiler = Path(PySide6.__file__).resolve().with_name(tool_name)
    if not compiler.is_file():
        print(f"Qt translation compiler is missing: {compiler}")
        return 1
    app = QCoreApplication.instance() or QCoreApplication([])
    try:
        for locale in LOCALES:
            source = PROJECT_DIR / "i18n" / f"{locale}_auto.ts"
            if not source.is_file():
                raise FileNotFoundError(source)
            compile_catalog(source, source.with_suffix(".qm"), compiler=compiler)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Translation compilation failed: {exc}")
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stdout or "")
            print(exc.stderr or "")
        return 1
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
