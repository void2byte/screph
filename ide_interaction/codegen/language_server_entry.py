from __future__ import annotations

import sys


def main() -> int:
    """Run the Python LSP server over stdio."""

    try:
        from pylsp.python_lsp import PythonLSPServer, start_io_lang_server
    except Exception as exc:
        raise RuntimeError(
            "python-lsp-server is required for the Screph Code Python LSP."
        ) from exc

    from .packaged_flake8 import configure_flake8_launcher

    configure_flake8_launcher()
    start_io_lang_server(
        sys.stdin.buffer,
        sys.stdout.buffer,
        False,
        PythonLSPServer,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
