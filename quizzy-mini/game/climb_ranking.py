"""Persist climb results and rank equal times at the displayed precision."""

from dataclasses import dataclass
from pathlib import Path
import sqlite3

from config import GAME_DURATION


@dataclass(frozen=True)
class RankedClimb:
    rank: int
    team: str
    seconds: int
    correct_answers: int


RANKED_CLIMBS = """
    WITH results AS (
        SELECT id, team, milliseconds / 1000 AS seconds, correct_answers
        FROM climbs
    ),
    ranked AS (
        SELECT *, RANK() OVER (ORDER BY seconds, correct_answers DESC) AS rank
        FROM results
    )
"""


class ClimbRanking:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS climbs (
                    id INTEGER PRIMARY KEY,
                    team TEXT NOT NULL,
                    milliseconds INTEGER NOT NULL,
                    correct_answers INTEGER NOT NULL DEFAULT 5
                )
            """)
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(climbs)")}
            if "correct_answers" not in columns:
                # Older versions recorded only completed climbs, all with five correct answers.
                self.db.execute("ALTER TABLE climbs ADD COLUMN correct_answers INTEGER NOT NULL DEFAULT 5")

    def record(self, team: str, seconds: float, correct_answers: int) -> int:
        milliseconds = int(min(seconds, GAME_DURATION) * 1000)
        with self.db:
            row = self.db.execute(
                "INSERT INTO climbs(team, milliseconds, correct_answers) VALUES (?, ?, ?)",
                (team, milliseconds, correct_answers),
            )
            rank, = self.db.execute(RANKED_CLIMBS + "SELECT rank FROM ranked WHERE id = ?",
                                    (row.lastrowid,)).fetchone()
        return rank

    def top(self, limit=-1):
        rows = self.db.execute(RANKED_CLIMBS + """
            SELECT rank, team, seconds, correct_answers
            FROM ranked ORDER BY rank, id LIMIT ?
        """, (limit,))
        return [RankedClimb(*row) for row in rows]

    def clear(self):
        with self.db:
            self.db.execute("DELETE FROM climbs")

    def close(self):
        self.db.close()
