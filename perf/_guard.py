"""Safety check shared by the NFR-07 scripts: they write or drop things, so they
run only on a local PostgreSQL database whose name contains "perf"."""
from psycopg.conninfo import conninfo_to_dict

from db import get_database_url

LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}


def require_local_perf_db() -> None:
    """Exit before connecting unless DATABASE_URL points at a local '*perf*' database."""
    info = conninfo_to_dict(get_database_url())
    host = str(info.get("host") or "")
    dbname = str(info.get("dbname") or "")
    if host not in LOCAL_HOSTS and not host.startswith("/"):
        raise SystemExit(f"Refusing to run on host '{host}': use a local PostgreSQL database.")
    if "perf" not in dbname:
        raise SystemExit(f"Refusing to run on database '{dbname}': use a local database whose name "
                         "contains 'perf' (for example brotatos_perf).")
