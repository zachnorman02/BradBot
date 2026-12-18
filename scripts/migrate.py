"""
Database migrations for BradBot.

How the schema gets built:

  - An EMPTY schema is created straight from scripts/baseline_schema.sql:
    production's actual structure, captured from its catalog (not replayed
    from history). That baseline's version is recorded as applied.
  - An EXISTING schema just gets whatever migrations in MIGRATIONS it
    hasn't recorded yet.

The old per-feature migrations (001-043) were folded into the baseline;
they're in git history if they're ever needed. MIGRATIONS only holds
steps that some live database still needs:

  - 044 brings a database at migration 035 (production, as of Dec 2026)
    up to the baseline. Once production has recorded 044, it can be
    deleted too.
  - Future migrations go after it, numbered 045+.

When the baseline is moved forward (schema_tools.py dump-ddl, see the
header of baseline_schema.sql), delete every migration it now covers.
"""
import os
import re
import sys
import time

# Add parent directory to path so we can import database module
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import db

BASELINE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'baseline_schema.sql')


class Migration:
    """One schema change. Write up() so it's safe to re-run (check before
    changing), and keep each statement a single DDL (Aurora DSQL runs every
    DDL in its own transaction)."""

    def __init__(self, version: str, description: str):
        self.version = version
        self.description = description

    def up(self):
        raise NotImplementedError


# --------------------------------------------------------------------------
# Baseline
# --------------------------------------------------------------------------

def load_baseline():
    """(version, [statements]) from baseline_schema.sql."""
    version = None
    body = []
    with open(BASELINE_FILE) as f:
        for line in f:
            if line.startswith('-- baseline-version:'):
                version = line.split(':', 1)[1].strip()
            elif not line.startswith('--'):
                body.append(line)
    if not version:
        raise RuntimeError(f"{BASELINE_FILE} has no '-- baseline-version:' line")
    statements = [s.strip() for s in ''.join(body).split(';') if s.strip()]
    return version, statements


def baseline_statement(kind: str, name: str) -> str:
    """The baseline's CREATE TABLE for table `name` (kind='table') or
    CREATE INDEX for index `name` (kind='index')."""
    _, statements = load_baseline()
    pattern = {
        'table': rf'^CREATE TABLE app\.{re.escape(name)} \(',
        'index': rf'^CREATE (UNIQUE )?INDEX ASYNC IF NOT EXISTS {re.escape(name)} ON ',
    }[kind]
    for statement in statements:
        if re.match(pattern, statement):
            return statement
    raise KeyError(f"baseline has no {kind} {name!r}")


def apply_baseline():
    version, statements = load_baseline()
    print(f"📦 Empty schema: creating it from the baseline (production's structure as of {version})...")
    for statement in statements:
        if 'INDEX ASYNC' in statement:
            create_index(statement)
        else:
            run(statement)
    db.execute_query(
        "INSERT INTO app.schema_migrations (version, description) VALUES (%s, %s)",
        (version, 'Baseline (scripts/baseline_schema.sql)'), fetch=False)
    tables = sum(1 for s in statements if s.startswith('CREATE TABLE'))
    print(f"   ✅ Created {tables} tables from the baseline")


# --------------------------------------------------------------------------
# Helpers for migrations
# --------------------------------------------------------------------------

# Aurora DSQL uses optimistic concurrency: a statement can fail with
# SQLSTATE 40001 (OC000/OC001) if something else touched the same objects,
# e.g. right after an async index build updates the catalog. Retrying the
# same statement is the documented fix.
RETRY_ATTEMPTS = 4


def run(statement: str, params: tuple = None, fetch: bool = False):
    """Run one statement, retrying DSQL concurrency conflicts. fetch=True
    returns its rows, or None if it produced no result set."""
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            if fetch:
                return db.execute_optional(statement, params)
            return db.execute_query(statement, params, fetch=False)
        except Exception as e:
            if getattr(e, 'pgcode', None) != '40001' or attempt == RETRY_ATTEMPTS:
                raise
            wait = 2 ** attempt
            print(f"   ↻ concurrency conflict, retrying in {wait}s ({str(e).strip().splitlines()[0]})")
            time.sleep(wait)


def create_index(statement: str):
    """Create an index and, on Aurora DSQL, wait for its async build to
    finish before going on, so the next DDL doesn't collide with the
    catalog update at the end of the build. Raises if the build fails."""
    if db.dialect != 'dsql':
        run(statement)
        return
    rows = run(statement, fetch=True)
    job_id = rows[0][0] if rows else None
    if not job_id:
        return  # IF NOT EXISTS matched: nothing was built
    ok = run("SELECT sys.wait_for_job(%s)", (job_id,), fetch=True)
    if not (ok and ok[0][0]):
        details = run("SELECT status, details FROM sys.jobs WHERE job_id = %s", (job_id,), fetch=True)
        raise RuntimeError(f"index build job {job_id} failed: {details}")

def table_exists(table: str) -> bool:
    return bool(db.execute_query(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = 'app' AND table_name = %s",
        (table,)))


def column_exists(table: str, column: str) -> bool:
    return bool(db.execute_query(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = 'app' AND table_name = %s AND column_name = %s",
        (table, column)))


def index_exists(name: str) -> bool:
    return bool(db.execute_query(
        "SELECT 1 FROM pg_indexes WHERE schemaname = 'app' AND indexname = %s", (name,)))


def add_column(table: str, column: str, col_type: str):
    """Add a column if it's missing. No DEFAULT: Aurora DSQL rejects one in
    ALTER TABLE ADD COLUMN, so backfill separately if needed."""
    if not column_exists(table, column):
        print(f"   📋 Adding app.{table}.{column}")
        run(f"ALTER TABLE app.{table} ADD COLUMN {column} {col_type}")


def create_table_from_baseline(table: str):
    """Create a table exactly as the baseline defines it, if it's missing."""
    if not table_exists(table):
        print(f"   📋 Creating app.{table}")
        run(baseline_statement('table', table))


def create_index_from_baseline(name: str):
    if not index_exists(name):
        print(f"   📋 Creating index {name}")
        create_index(baseline_statement('index', name))


def drop_table(table: str, allow_rows: bool = False):
    """Drop a table if it exists. Unless allow_rows, refuse (and fail the
    migration) if it still has rows, rather than silently deleting data."""
    if not table_exists(table):
        return
    if not allow_rows:
        rows = db.execute_query(f"SELECT COUNT(*) FROM app.{table}")[0][0]
        if rows:
            raise RuntimeError(f"app.{table} still has {rows} row(s); refusing to drop it")
    print(f"   📋 Dropping app.{table}")
    run(f"DROP TABLE app.{table}")


# --------------------------------------------------------------------------
# Migrations
# --------------------------------------------------------------------------

class Migration044(Migration):
    """Bring a database at migration 035 (production) up to the baseline.

    Replaces the old 036-044, which production never ran. Every step checks
    first, so it's safe on a database that already has some of them (e.g. a
    local one that ran the old migrations). New tables and indexes are
    created from the baseline's own statements, so they come out identical.
    tests/test_baseline.py checks that production's 035 structure plus this
    equals the baseline exactly.
    """

    def __init__(self):
        super().__init__("044", "Bring a migration-035 database up to the baseline")

    def up(self):
        # Removed features: counting penalties (now scheduled_roles),
        # message edit/delete logging, starboard.
        drop_table("counting_penalties")
        drop_table("message_audit_logs", allow_rows=True)  # logging data, deliberately discarded
        drop_table("starboard_posts")
        drop_table("starboard_boards")

        # role_rules.enabled: configure disables superseded rules instead of
        # overwriting them; existing rules are all active.
        add_column("role_rules", "enabled", "BOOLEAN")
        run("UPDATE app.role_rules SET enabled = TRUE WHERE enabled IS NULL")

        # role_rules with several trigger roles and two options. trigger_role_ids
        # is backfilled from trigger_role_id, which is kept and always holds
        # the first trigger, so code that only knows trigger_role_id still
        # sees a valid rule. match_all: needs every trigger, not just one.
        # undo_when_unmatched: added roles are taken back once the member no
        # longer matches. Existing rules: one trigger, match any, no undo.
        add_column("role_rules", "trigger_role_ids", "TEXT")
        add_column("role_rules", "match_all", "BOOLEAN")
        add_column("role_rules", "undo_when_unmatched", "BOOLEAN")
        run("UPDATE app.role_rules SET trigger_role_ids = CAST(trigger_role_id AS TEXT) "
            "WHERE trigger_role_ids IS NULL OR trigger_role_ids = ''")
        run("UPDATE app.role_rules SET match_all = FALSE WHERE match_all IS NULL")
        run("UPDATE app.role_rules SET undo_when_unmatched = FALSE WHERE undo_when_unmatched IS NULL")

        # Rules agreement persisted per user (with left_at for members who
        # left), departure role snapshots, and the sticky-role allow-list.
        create_table_from_baseline("rules_agreement_log")
        add_column("rules_agreement_log", "left_at", "TIMESTAMP")
        create_table_from_baseline("member_departure_roles")
        create_table_from_baseline("verify_sticky_roles")

        # Indexes: DSQL never supported the old partial reminder/timer
        # indexes, and production never got the task_logs ones. The last
        # three serve queries run on a timer against tables that only grow:
        # due scheduled role changes (every 30s), polls past their close time
        # (every 60s), and the unfiltered "latest task logs" view.
        for name in ("idx_reminders_pending", "idx_timers_active"):
            if index_exists(name):
                print(f"   📋 Dropping partial index {name}")
                run(f"DROP INDEX app.{name}")
        for name in ("idx_reminders_due", "idx_timers_due", "idx_task_logs_task_name",
                     "idx_task_logs_guild", "idx_task_logs_status", "idx_task_logs_started",
                     "idx_scheduled_roles_due", "idx_polls_due"):
            create_index_from_baseline(name)
        print("   ✅ Up to the baseline")


MIGRATIONS = [
    Migration044(),
]

# A non-empty schema must be at least this far along for MIGRATIONS to work.
OLDEST_SUPPORTED = "035"


# --------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------

def get_applied_migrations():
    try:
        return [r[0] for r in db.execute_query("SELECT version FROM app.schema_migrations ORDER BY version")]
    except Exception:
        return []


def _schema_is_empty():
    rows = db.execute_query("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'app'")
    return not rows or rows[0][0] == 0


def apply_migrations():
    print("🔄 Checking for pending migrations...")
    db.init_pool()

    if db.dialect == 'postgres':
        # On Aurora DSQL an admin creates schemas; locally we can.
        db.execute_query("CREATE SCHEMA IF NOT EXISTS app", fetch=False)

    if _schema_is_empty():
        apply_baseline()

    applied = get_applied_migrations()
    if not applied or max(applied) < OLDEST_SUPPORTED:
        raise RuntimeError(
            f"This schema is older than migration {OLDEST_SUPPORTED} (applied: {max(applied) if applied else 'none'}), "
            "which these migrations can't upgrade. For a local database, drop the schema and run this "
            "again to rebuild it from the baseline.")
    print(f"   Already applied: {len(applied)} migration(s), latest {max(applied)}")

    pending = [m for m in MIGRATIONS if m.version not in applied and m.version > max(applied)]
    for migration in pending:
        print(f"   Applying migration {migration.version}: {migration.description}")
        try:
            migration.up()
        except Exception as e:
            print(f"   ❌ Error applying migration {migration.version}: {e}")
            raise
        run(
            "INSERT INTO app.schema_migrations (version, description) VALUES (%s, %s)",
            (migration.version, migration.description))

    # Tables the bot creates are owned by it; admin (not a superuser on
    # DSQL) needs an explicit grant to see them.
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            if db.grant_admin_access():
                print("🔑 Granted admin access to all tables")
            break
        except Exception as e:
            if getattr(e, 'pgcode', None) == '40001' and attempt < RETRY_ATTEMPTS:
                time.sleep(2 ** attempt)
                continue
            print(f"   ⚠️ Could not grant admin access: {e}")
            break

    if pending:
        print(f"✅ Applied {len(pending)} migration(s) successfully")
    else:
        print("✅ Database is up to date")
    return len(pending)


def list_migrations():
    db.init_pool()
    applied = get_applied_migrations()
    baseline, _ = load_baseline()
    print(f"\nBaseline: {baseline}   Applied: {', '.join(applied) or 'none'}")
    for m in MIGRATIONS:
        status = "applied" if m.version in applied or (applied and m.version <= max(applied)) else "pending"
        print(f"  {m.version}  {status:<8} {m.description}")
    print()


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "migrate"
    if command == "list":
        list_migrations()
    elif command == "migrate":
        apply_migrations()
    else:
        print("Usage: python scripts/migrate.py [migrate|list]")
        sys.exit(2)
