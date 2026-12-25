#!/bin/bash
# Starts Screph in production mode with the Python environment of this copy,
# even if another one is active in the shell.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

for python in .venv/Scripts/python.exe .venv/bin/python .venv-portable/bin/python; do
    if [ -x "$python" ]; then
        exec "$python" main.py --mode prod "$@"
    fi
done

echo "The Python environment of this copy is missing. Run setup.cmd on Windows or" >&2
echo "python3.12 scripts/portable_source.py setup on Linux and macOS first." >&2
exit 1
