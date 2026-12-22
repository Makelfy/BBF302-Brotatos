"""NFR-07 scripts: run only on a local database named *perf*, and never leave the
NFR-07 indexes dropped when a measurement fails."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import run_sql

from perf import measure_nfr07

ROOT = Path(__file__).resolve().parent.parent
REMOTE = "postgresql://someone:secret@ep-example.eu-central-1.aws.neon.tech/brotatos_perf"


def run_module(module: str, url: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, DATABASE_URL=url)
    return subprocess.run([sys.executable, "-m", module], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("module", ["perf.scale_nfr07", "perf.measure_nfr07"])
def test_perf_scripts_refuse_remote_host(module):
    result = run_module(module, REMOTE)
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "Refusing" in output and "local" in output
    assert "secret" not in output


@pytest.mark.parametrize("module", ["perf.scale_nfr07", "perf.measure_nfr07"])
def test_perf_scripts_refuse_local_db_without_perf_in_name(module):
    result = run_module(module, os.environ["DATABASE_URL"])  # the local brotatos_test database
    assert result.returncode != 0
    assert "Refusing" in result.stdout + result.stderr


def test_indexes_restored_when_measurement_fails(monkeypatch):
    def boom():
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(measure_nfr07, "measure_all", boom)
    with pytest.raises(RuntimeError):
        measure_nfr07.measure_without_indexes()
    names = {r[0] for r in run_sql("SELECT indexname FROM pg_indexes WHERE tablename = 'event'")}
    assert set(measure_nfr07.NFR07_INDEXES) <= names
