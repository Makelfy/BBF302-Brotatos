"""The test suite must skip cleanly without DATABASE_URL and must refuse to run
against a database that is not on this machine (for example the shared Neon one)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_pytest(env_url: str | None) -> subprocess.CompletedProcess:
    # empty instead of missing: otherwise python-dotenv would read the address from .env
    env = {**os.environ, "DATABASE_URL": env_url or ""}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_nfr07_indexes.py", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )


def test_without_database_url_tests_are_skipped():
    result = run_pytest(None)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipped" in result.stdout


def test_remote_database_is_refused():
    result = run_pytest("postgresql://someone:secret@ep-example.eu-central-1.aws.neon.tech/neondb")
    assert result.returncode != 0
    assert "Refusing" in result.stdout + result.stderr
    assert "secret" not in result.stdout + result.stderr
