"""Calendar-day reported usage; estimates and reservations never enter this counter."""

from datetime import date
from contextlib import closing
from pathlib import Path
import sqlite3


class TokenDay:
    """ModelBudget serializes calls; SQLite also serializes separate Lab processes."""

    def __init__(self, path: Path | None = None, *, today=None):
        self.path = Path(path) if path is not None else None
        self.today = today or date.today
        self._day = ""
        self._tokens = 0

    def observe(self, row, previous_total):
        delta = max(0, row["total_tokens"] - previous_total)
        if delta:
            self._read_add(delta)

    def snapshot(self):
        day, tokens = self._read_add(0)
        return dict(date=day, tokens=tokens)

    def _read_add(self, delta):
        if self.path is None:
            day = self.today().isoformat()
            if self._day != day:
                self._day, self._tokens = day, 0
            self._tokens += delta
            return day, self._tokens
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A transaction prevents lost increments across concurrent managed sessions.
        # Retain only today's aggregate, without prompts, IDs or provider details.
        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, tokens INTEGER NOT NULL)")
            if not delta:
                day = self.today().isoformat()
                row = connection.execute("SELECT tokens FROM usage WHERE day = ?", (day,)).fetchone()
                if row is not None:
                    return day, row[0]
            connection.execute("BEGIN IMMEDIATE")
            # Resolve the date only after acquiring the writer lock: a writer
            # delayed over midnight must not delete the new day's usage.
            day = self.today().isoformat()
            connection.execute("DELETE FROM usage WHERE day != ?", (day,))
            connection.execute(
                "INSERT INTO usage(day, tokens) VALUES (?, ?) "
                "ON CONFLICT(day) DO UPDATE SET tokens = tokens + excluded.tokens",
                (day, delta),
            )
            tokens = connection.execute("SELECT tokens FROM usage WHERE day = ?", (day,)).fetchone()[0]
        return day, tokens
