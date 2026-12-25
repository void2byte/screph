"""Shared file ownership and transaction boundaries for Learning draft stores."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator


@contextmanager
def new_draft_database(path: Path) -> Iterator[sqlite3.Connection]:
    """Claim a new database exclusively; transfer its connection on success."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb"):
        pass
    connection = None
    try:
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=rw", uri=True, isolation_level=None
        )
        yield connection
    except BaseException:
        if connection is not None:
            connection.close()
        path.unlink(missing_ok=True)
        raise


@contextmanager
def draft_write_transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Keep each command atomic, including inside a larger draft operation."""

    nested = connection.in_transaction
    connection.execute(
        "SAVEPOINT screph_draft_command" if nested else "BEGIN IMMEDIATE"
    )
    try:
        yield
        if nested:
            connection.execute("RELEASE SAVEPOINT screph_draft_command")
        else:
            connection.commit()
    except BaseException:
        if nested:
            connection.execute("ROLLBACK TO SAVEPOINT screph_draft_command")
            connection.execute("RELEASE SAVEPOINT screph_draft_command")
        else:
            connection.rollback()
        raise
