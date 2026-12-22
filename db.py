import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.types.datetime import TimestamptzLoader

load_dotenv()

# Turkey uses UTC+3 all year.
ISTANBUL = timezone(timedelta(hours=3))

TABLES_DIR = Path(__file__).resolve().parent / "sql" / "tables"

# Ordered by foreign-key dependencies so every referenced table exists first.
TABLE_ORDER = [
    "users.sql",
    "organizer_profile.sql",
    "category.sql",
    "venue.sql",
    "event.sql",
    "ticket_category.sql",
    "ticket_order.sql",
    "follow.sql",
    "favorite.sql",
    "ticket.sql",
]


def get_database_url() -> str:
    """Return DATABASE_URL from environment variables."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set.")
    return url


class IstanbulTimestampLoader(TimestamptzLoader):
    """Return every TIMESTAMPTZ value in Istanbul time.

    PostgreSQL stores the exact moment; psycopg returns it in the time zone of the
    database session. That is GMT on Neon (and its connection pooler ignores a time
    zone sent by the client), so pages showed times 3 hours early. Converting here
    fixes every page at once and gives the same result on every database."""

    def load(self, data) -> datetime:
        return super().load(data).astimezone(ISTANBUL)


def get_connection() -> psycopg.Connection:
    """Open a new psycopg3 connection using DATABASE_URL (times come back in Istanbul time)."""
    conn = psycopg.connect(get_database_url(), connect_timeout=10)
    conn.adapters.register_loader("timestamptz", IstanbulTimestampLoader)
    return conn


def init_db(strict: bool = False) -> tuple[list[str], list[str]]:
    """Execute table DDL scripts in dependency order inside a single transaction.

    Returns (applied, skipped) lists of filenames.
    """
    applied: list[str] = []
    skipped: list[str] = []

    with get_connection() as conn:
        with conn.cursor() as cur:
            for filename in TABLE_ORDER:
                path = TABLES_DIR / filename
                if not path.exists():
                    if strict:
                        raise FileNotFoundError(f"Missing table script: {path}")
                    skipped.append(filename)
                    continue
                cur.execute(path.read_text(encoding="utf-8"))
                applied.append(filename)

    return applied, skipped


if __name__ == "__main__":
    applied_files, skipped_files = init_db()
    print("Applied:", ", ".join(applied_files) or "none")
    if skipped_files:
        print("Skipped (not yet created):", ", ".join(skipped_files))
