"""DSQL-only behaviour in scripts/migrate.py, with a fake database:
retrying optimistic-concurrency conflicts (SQLSTATE 40001) and waiting for
each async index build before the next statement."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

import migrate  # noqa: E402


class Conflict(Exception):
    pgcode = '40001'


class FakeDB:
    def __init__(self, dialect='dsql', conflicts=0, job='job123', job_ok=True):
        self.dialect = dialect
        self.conflicts = conflicts
        self.job = job
        self.job_ok = job_ok
        self.calls = []

    def execute_query(self, q, params=None, fetch=True):
        self.calls.append(('query', q, params))
        if self.conflicts:
            self.conflicts -= 1
            raise Conflict('OC001 change conflicts with another transaction')
        return []

    def execute_optional(self, q, params=None):
        self.calls.append(('optional', q, params))
        if q.startswith('CREATE INDEX ASYNC'):
            return [(self.job,)] if self.job else None
        if 'wait_for_job' in q:
            return [(self.job_ok,)]
        if 'sys.jobs' in q:
            return [('failed', 'duplicate key')]
        return None


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(migrate.time, 'sleep', lambda s: None)
    def install(**kw):
        db = FakeDB(**kw)
        monkeypatch.setattr(migrate, 'db', db)
        return db
    return install


def test_run_retries_concurrency_conflicts(fake):
    db = fake(conflicts=2)
    migrate.run("DROP TABLE app.x")
    assert [c[1] for c in db.calls] == ["DROP TABLE app.x"] * 3


def test_run_gives_up_after_attempts(fake):
    fake(conflicts=10)
    with pytest.raises(Conflict):
        migrate.run("DROP TABLE app.x")


def test_run_does_not_retry_other_errors(fake, monkeypatch):
    db = fake()
    def boom(*a, **k):
        db.calls.append(1)
        raise ValueError('syntax error')
    monkeypatch.setattr(db, 'execute_query', boom)
    with pytest.raises(ValueError):
        migrate.run("BAD")
    assert len(db.calls) == 1


def test_create_index_waits_for_its_job_on_dsql(fake):
    db = fake()
    migrate.create_index("CREATE INDEX ASYNC IF NOT EXISTS i ON app.t (a)")
    assert [c[1] for c in db.calls] == [
        "CREATE INDEX ASYNC IF NOT EXISTS i ON app.t (a)", "SELECT sys.wait_for_job(%s)"]
    assert db.calls[1][2] == ('job123',)


def test_create_index_raises_when_build_fails(fake):
    fake(job_ok=False)
    with pytest.raises(RuntimeError, match='job123 failed'):
        migrate.create_index("CREATE INDEX ASYNC IF NOT EXISTS i ON app.t (a)")


def test_create_index_existing_index_has_no_job(fake):
    db = fake(job=None)
    migrate.create_index("CREATE INDEX ASYNC IF NOT EXISTS i ON app.t (a)")
    assert len(db.calls) == 1


def test_create_index_on_postgres_does_not_wait(fake):
    db = fake(dialect='postgres')
    migrate.create_index("CREATE INDEX ASYNC IF NOT EXISTS i ON app.t (a)")
    assert [c[0] for c in db.calls] == ['query']
