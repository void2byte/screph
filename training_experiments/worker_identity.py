"""Exact installed identity of the first-party ML worker distribution."""

from __future__ import annotations

import argparse
from importlib import metadata
from pathlib import Path
import sys

from project_core import canonical_json_bytes, sha256_bytes

WORKER_IDENTITY_FORMAT = "screph.ml-worker-identity.v1"
WORKER_DISTRIBUTION_NAME = "Screph-ML-Workers"


def installed_worker_identity(module_path: str | Path) -> tuple[str, str, bool]:
    try:
        distribution = metadata.distribution(WORKER_DISTRIBUTION_NAME)
    except metadata.PackageNotFoundError:
        return "", "", False
    record = distribution.read_text("RECORD")
    record_digest = sha256_bytes(record.encode("utf-8")) if record else ""
    requested = Path(module_path).resolve(strict=False)
    source_installed = any(
        Path(distribution.locate_file(item)).resolve(strict=False) == requested
        for item in (distribution.files or ())
    )
    return str(distribution.version or ""), record_digest, source_installed


def worker_identity_document() -> dict[str, object]:
    import training_experiments.distributed_classification as worker_module

    version, record_digest, source_installed = installed_worker_identity(
        str(worker_module.__file__ or "")
    )
    return {
        "format": WORKER_IDENTITY_FORMAT,
        "distribution": WORKER_DISTRIBUTION_NAME,
        "version": version,
        "record_digest": record_digest,
        "source_installed": source_installed,
    }


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="Screph ML worker identity").parse_args(argv)
    sys.stdout.buffer.write(canonical_json_bytes(worker_identity_document()) + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "WORKER_DISTRIBUTION_NAME",
    "WORKER_IDENTITY_FORMAT",
    "installed_worker_identity",
    "main",
    "worker_identity_document",
]
