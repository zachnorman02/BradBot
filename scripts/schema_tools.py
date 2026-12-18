#!/usr/bin/env python3
"""Schema tools for the staging/production schema setup.

The bot's tables live in one Postgres schema, picked by DB_SCHEMA:
``app`` is production, ``app_staging`` is what branch deploys run against,
and ``app_backup`` is a safety copy of ``app`` taken right before staging
data is carried over into it. Works on Aurora DSQL and plain Postgres
(DB_DIALECT), using the same connection settings as the bot.

Commands (every write command needs --yes; --dry-run shows the plan):

  inspect SCHEMA                 Read-only summary of a schema's tables,
                                 keys and indexes (also checks the catalog
                                 queries this tool relies on work here).
  diff A B [--data]              Structure diff (tables, columns, types,
                                 keys, indexes); --data adds a per-row diff
                                 by primary key. Exit 0 = same, 1 = differs.
  copy SOURCE TARGET             Replace TARGET with a copy of SOURCE:
                                 drop TARGET's tables, recreate them from
                                 SOURCE's catalog, copy rows in batches,
                                 rebuild indexes. Refuses TARGET=app.
  carry-over                     Move staging data into production: checks
                                 the layouts match, backs up app into
                                 app_backup, syncs app to match staging
                                 batch by batch, verifies, and restores
                                 app from the backup if anything fails.
  restore                        Sync app back to app_backup.

Writes are batched to stay under DSQL's 3,000-rows-per-transaction limit,
which counts index entries too, so batch size shrinks with each table's
index count.

Exit codes: 0 ok, 1 differences found (diff), 2 usage/safety refusal,
3 carry-over skipped (nothing in app changed), 4 failed and app was
restored from backup, 5 failed and the restore failed too (app needs
attention).
"""
import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field

import psycopg2
from psycopg2 import sql
from psycopg2.extras import execute_values

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from database import Database  # noqa: E402

PRODUCTION = 'app'
MIGRATIONS_TABLE = 'schema_migrations'
# DSQL allows 3,000 modified rows per transaction, index entries included.
# Stay well under it.
ROW_BUDGET = 2500
SCHEMA_NAME_RE = re.compile(r'^[a-z_][a-z0-9_]*$')

EXIT_OK, EXIT_DIFF, EXIT_REFUSED, EXIT_SKIPPED, EXIT_RESTORED, EXIT_BROKEN = 0, 1, 2, 3, 4, 5


class Refused(Exception):
    """A safety check said no; nothing was changed."""


class Skipped(Exception):
    """Carry-over preconditions not met; nothing was changed."""


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

GITHUB = False


def info(msg):
    print(msg, flush=True)


def warn(msg):
    # On the deploy server this runs over ssh inside a GitHub Actions step;
    # the runner still turns ::warning:: lines on stdout into annotations.
    print(f"::warning::{msg}" if GITHUB else f"⚠️  {msg}", flush=True)


def error(msg):
    print(f"::error::{msg}" if GITHUB else f"❌ {msg}", flush=True)


# Called after every committed batch; tests replace it to inject failures.
def _after_batch(stage: str, table: str):
    pass


# --------------------------------------------------------------------------
# Connection
# --------------------------------------------------------------------------

class Conn:
    def __init__(self):
        self.db = Database()
        self.dialect = self.db.dialect
        self.raw = psycopg2.connect(**self.db.get_connection_params())
        self.raw.autocommit = False

    def _retrying(self, fn):
        """Aurora DSQL's optimistic concurrency can fail a statement with
        SQLSTATE 40001 (e.g. right after an async index build updates the
        catalog); retrying it is the documented fix."""
        for attempt in range(1, 5):
            try:
                return fn()
            except Exception as e:
                try:
                    self.raw.rollback()
                except Exception:
                    pass
                if getattr(e, 'pgcode', None) != '40001' or attempt == 4:
                    raise
                time.sleep(2 ** attempt)

    def query(self, q, params=None):
        def go():
            with self.raw.cursor() as cur:
                cur.execute(q, params)
                rows = cur.fetchall() if cur.description else None
            self.raw.commit()
            return rows
        return self._retrying(go)

    def ddl(self, q, params=None):
        """One DDL statement in its own transaction (DSQL requires it).
        Returns the first result row, if any (CREATE INDEX ASYNC returns a
        job id on DSQL)."""
        def go():
            with self.raw.cursor() as cur:
                cur.execute(q, params)
                row = cur.fetchone() if cur.description else None
            self.raw.commit()
            return row
        return self._retrying(go)

    def close(self):
        try:
            self.raw.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# Catalog
# --------------------------------------------------------------------------

@dataclass
class Column:
    name: str
    position: int
    data_type: str
    type_sql: str
    nullable: bool
    default: str = None


@dataclass
class Table:
    name: str
    columns: list = field(default_factory=list)
    pk: list = field(default_factory=list)
    uniques: dict = field(default_factory=dict)   # constraint name -> [cols]
    indexes: dict = field(default_factory=dict)   # index name -> normalized def

    @property
    def column_names(self):
        return [c.name for c in self.columns]

    def layout(self):
        """What has to match for rows to move between two copies."""
        return (
            tuple((c.name, c.type_sql, c.nullable) for c in sorted(self.columns, key=lambda c: c.name)),
            tuple(self.pk),
            tuple(sorted(tuple(v) for v in self.uniques.values())),
        )

    def batch_size(self, factor=1):
        """Rows per transaction: each row also writes one entry per
        secondary index / unique constraint (PK is the table itself)."""
        per_row = 1 + factor * (len(self.indexes) + len(self.uniques))
        return max(1, ROW_BUDGET // per_row)


def _type_sql(dt, char_len, num_prec, num_scale):
    if dt == 'character varying':
        return f'varchar({char_len})' if char_len else 'varchar'
    if dt == 'character':
        return f'char({char_len})' if char_len else 'char'
    if dt == 'numeric' and num_prec is not None:
        return f'numeric({num_prec},{num_scale or 0})'
    if dt == 'timestamp without time zone':
        return 'timestamp'
    if dt == 'timestamp with time zone':
        return 'timestamptz'
    if dt in ('ARRAY', 'USER-DEFINED'):
        raise Refused(f"column type {dt} isn't supported by schema_tools")
    return dt


_INDEX_NORMALIZE = [
    (re.compile(r'\s+USING\s+\w+\s*', re.I), ' '),
    (re.compile(r'\bASYNC\s+', re.I), ''),
    (re.compile(r'\bIF\s+NOT\s+EXISTS\s+', re.I), ''),
    (re.compile(r'\s+'), ' '),
]


def _normalize_indexdef(indexdef, schema):
    d = indexdef.replace(f'{schema}.', '<schema>.').replace(f'"{schema}".', '<schema>.')
    for pattern, repl in _INDEX_NORMALIZE:
        d = pattern.sub(repl, d)
    return d.strip()


def load_schema(conn: Conn, schema: str) -> dict:
    tables = {}
    for (name,) in conn.query(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = %s AND table_type = 'BASE TABLE'", (schema,)):
        tables[name] = Table(name)

    for (tname, cname, pos, dt, clen, nprec, nscale, nullable, default) in conn.query(
            "SELECT table_name, column_name, ordinal_position, data_type, character_maximum_length, "
            "numeric_precision, numeric_scale, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = %s", (schema,)):
        if tname in tables:
            tables[tname].columns.append(Column(
                cname, pos, dt, _type_sql(dt, clen, nprec, nscale), nullable == 'YES', default))
    for t in tables.values():
        t.columns.sort(key=lambda c: c.position)

    constraint_names = set()
    keys = {}
    for (tname, cons, ctype, col, pos) in conn.query(
            "SELECT tc.table_name, tc.constraint_name, tc.constraint_type, kcu.column_name, kcu.ordinal_position "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "  ON kcu.constraint_schema = tc.constraint_schema "
            " AND kcu.constraint_name = tc.constraint_name "
            " AND kcu.table_name = tc.table_name "
            "WHERE tc.table_schema = %s AND tc.constraint_type IN ('PRIMARY KEY', 'UNIQUE')", (schema,)):
        constraint_names.add(cons)
        keys.setdefault((tname, cons, ctype), []).append((pos, col))
    for (tname, cons, ctype), cols in keys.items():
        if tname not in tables:
            continue
        cols = [c for _, c in sorted(cols)]
        if ctype == 'PRIMARY KEY':
            tables[tname].pk = cols
        else:
            tables[tname].uniques[cons] = cols

    for (tname, iname, idef) in conn.query(
            "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = %s", (schema,)):
        if tname in tables and iname not in constraint_names and not iname.endswith('_pkey'):
            tables[tname].indexes[iname] = _normalize_indexdef(idef, schema)
    return tables


# --------------------------------------------------------------------------
# Diff
# --------------------------------------------------------------------------

def structure_diff(a: dict, b: dict, a_name: str, b_name: str, ignore_indexes=False):
    """List of human-readable differences (empty = same)."""
    out = []
    for t in sorted(set(a) - set(b)):
        out.append(f"table {t}: only in {a_name}")
    for t in sorted(set(b) - set(a)):
        out.append(f"table {t}: only in {b_name}")
    for t in sorted(set(a) & set(b)):
        ta, tb = a[t], b[t]
        ca = {c.name: c for c in ta.columns}
        cb = {c.name: c for c in tb.columns}
        for c in sorted(set(ca) - set(cb)):
            out.append(f"{t}.{c}: only in {a_name} ({ca[c].type_sql})")
        for c in sorted(set(cb) - set(ca)):
            out.append(f"{t}.{c}: only in {b_name} ({cb[c].type_sql})")
        for c in sorted(set(ca) & set(cb)):
            x, y = ca[c], cb[c]
            if x.type_sql != y.type_sql:
                out.append(f"{t}.{c}: type {x.type_sql} in {a_name}, {y.type_sql} in {b_name}")
            if x.nullable != y.nullable:
                out.append(f"{t}.{c}: {'nullable' if x.nullable else 'NOT NULL'} in {a_name}, "
                           f"{'nullable' if y.nullable else 'NOT NULL'} in {b_name}")
            if (x.default or None) != (y.default or None):
                out.append(f"{t}.{c}: default {x.default!r} in {a_name}, {y.default!r} in {b_name}")
        if ta.pk != tb.pk:
            out.append(f"{t}: primary key {ta.pk} in {a_name}, {tb.pk} in {b_name}")
        ua = sorted(tuple(v) for v in ta.uniques.values())
        ub = sorted(tuple(v) for v in tb.uniques.values())
        if ua != ub:
            out.append(f"{t}: unique constraints {ua} in {a_name}, {ub} in {b_name}")
        if not ignore_indexes:
            ia, ib = set(ta.indexes.values()), set(tb.indexes.values())
            for d in sorted(ia - ib):
                out.append(f"{t}: index only in {a_name}: {d}")
            for d in sorted(ib - ia):
                out.append(f"{t}: index only in {b_name}: {d}")
    return out


def _hashable(v):
    if isinstance(v, memoryview):
        return bytes(v)
    return v


def read_rows(conn: Conn, schema: str, table: Table, columns=None):
    columns = columns or table.column_names
    q = sql.SQL("SELECT {} FROM {}.{}").format(
        sql.SQL(', ').join(map(sql.Identifier, columns)),
        sql.Identifier(schema), sql.Identifier(table.name))
    return [tuple(_hashable(v) for v in r) for r in conn.query(q)]


@dataclass
class TableDataDiff:
    table: str
    added: list = field(default_factory=list)     # rows only in source
    removed: list = field(default_factory=list)   # rows only in target
    changed: list = field(default_factory=list)   # source rows whose PK exists in target with other values
    keyed: bool = True

    @property
    def empty(self):
        return not (self.added or self.removed or self.changed)


def data_diff_table(conn, source, target, table: Table, columns=None) -> TableDataDiff:
    """Rows to add/remove/change in `target` to make it equal `source`."""
    columns = columns or table.column_names
    src = read_rows(conn, source, table, columns)
    dst = read_rows(conn, target, table, columns)
    d = TableDataDiff(table.name)
    if table.pk:
        idx = [columns.index(c) for c in table.pk]
        key = lambda r: tuple(r[i] for i in idx)  # noqa: E731
        s = {key(r): r for r in src}
        t = {key(r): r for r in dst}
        d.added = [s[k] for k in s.keys() - t.keys()]
        d.removed = [t[k] for k in t.keys() - s.keys()]
        d.changed = [s[k] for k in s.keys() & t.keys() if s[k] != t[k]]
    else:
        from collections import Counter
        d.keyed = False
        cs, ct = Counter(src), Counter(dst)
        d.added = list((cs - ct).elements())
        d.removed = list((ct - cs).elements())
    return d


# --------------------------------------------------------------------------
# Writes
# --------------------------------------------------------------------------

def _chunks(rows, n):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def _insert(conn, schema, table: Table, columns, rows, stage):
    if not rows:
        return
    q = sql.SQL("INSERT INTO {}.{} ({}) VALUES %s").format(
        sql.Identifier(schema), sql.Identifier(table.name),
        sql.SQL(', ').join(map(sql.Identifier, columns))).as_string(conn.raw)
    for chunk in _chunks(rows, table.batch_size()):
        try:
            with conn.raw.cursor() as cur:
                execute_values(cur, q, chunk, page_size=len(chunk))
            conn.raw.commit()
        except Exception:
            conn.raw.rollback()
            raise
        _after_batch(stage, table.name)


def _delete_by_key(conn, schema, table: Table, columns, rows, stage):
    if not rows:
        return
    if not table.pk:
        raise Refused(f"{schema}.{table.name} has no primary key; can't delete individual rows safely")
    idx = [columns.index(c) for c in table.pk]
    keys = [tuple(r[i] for i in idx) for r in rows]
    q = sql.SQL("DELETE FROM {}.{} WHERE ({}) IN (VALUES %s)").format(
        sql.Identifier(schema), sql.Identifier(table.name),
        sql.SQL(', ').join(map(sql.Identifier, table.pk))).as_string(conn.raw)
    for chunk in _chunks(keys, table.batch_size()):
        try:
            with conn.raw.cursor() as cur:
                execute_values(cur, q, chunk, page_size=len(chunk))
            conn.raw.commit()
        except Exception:
            conn.raw.rollback()
            raise
        _after_batch(stage, table.name)


def _update_by_key(conn, schema, table: Table, columns, rows, stage):
    if not rows:
        return
    non_key = [c for c in columns if c not in table.pk]
    if not non_key:
        return
    q = sql.SQL("UPDATE {}.{} SET {} WHERE {}").format(
        sql.Identifier(schema), sql.Identifier(table.name),
        sql.SQL(', ').join(sql.SQL("{} = %s").format(sql.Identifier(c)) for c in non_key),
        sql.SQL(' AND ').join(sql.SQL("{} = %s").format(sql.Identifier(c)) for c in table.pk))
    pos = {c: i for i, c in enumerate(columns)}
    params = [tuple(r[pos[c]] for c in non_key) + tuple(r[pos[c]] for c in table.pk) for r in rows]
    # An update rewrites each secondary-index entry (old out, new in).
    for chunk in _chunks(params, table.batch_size(factor=2)):
        try:
            with conn.raw.cursor() as cur:
                cur.executemany(q, chunk)
            conn.raw.commit()
        except Exception:
            conn.raw.rollback()
            raise
        _after_batch(stage, table.name)


def sync_table(conn, source, target, table: Table, stage='sync') -> TableDataDiff:
    """Make target.table's rows equal source.table's, touching only rows
    that differ. Returns what was changed."""
    columns = table.column_names
    d = data_diff_table(conn, source, target, table, columns)
    if table.pk:
        _delete_by_key(conn, target, table, columns, d.removed, stage)
        _update_by_key(conn, target, table, columns, d.changed, stage)
        _insert(conn, target, table, columns, d.added, stage)
    elif d.removed:
        # No key to target rows with: replace the whole table in one go if
        # it fits in a transaction, otherwise refuse.
        total = len(read_rows(conn, target, table, columns))
        if total > table.batch_size():
            raise Refused(f"{target}.{table.name} has no primary key and {total} rows; too big to replace safely")
        try:
            with conn.raw.cursor() as cur:
                cur.execute(sql.SQL("DELETE FROM {}.{}").format(sql.Identifier(target), sql.Identifier(table.name)))
            conn.raw.commit()
        except Exception:
            conn.raw.rollback()
            raise
        _insert(conn, target, table, columns, read_rows(conn, source, table, columns), stage)
    else:
        _insert(conn, target, table, columns, d.added, stage)
    return d


def _create_table_sql(schema, t: Table):
    parts = []
    for c in t.columns:
        if c.default and 'nextval(' in c.default:
            raise Refused(f"{t.name}.{c.name} uses a sequence default, which schema_tools can't copy")
        col = sql.SQL("{} {}").format(sql.Identifier(c.name), sql.SQL(c.type_sql))
        if c.default:
            col = sql.SQL("{} DEFAULT {}").format(col, sql.SQL(c.default))
        if not c.nullable:
            col = sql.SQL("{} NOT NULL").format(col)
        parts.append(col)
    if t.pk:
        parts.append(sql.SQL("PRIMARY KEY ({})").format(sql.SQL(', ').join(map(sql.Identifier, t.pk))))
    for cols in t.uniques.values():
        parts.append(sql.SQL("UNIQUE ({})").format(sql.SQL(', ').join(map(sql.Identifier, cols))))
    return sql.SQL("CREATE TABLE {}.{} ({})").format(
        sql.Identifier(schema), sql.Identifier(t.name), sql.SQL(', ').join(parts))


def _create_index_sql(conn, schema, name, normalized):
    """Rebuild CREATE INDEX from its normalized definition for `schema`."""
    m = re.match(r'^CREATE (UNIQUE )?INDEX (\S+) ON <schema>\.(.*)$', normalized, re.I)
    if not m:
        raise ValueError(f"can't parse index definition: {normalized}")
    unique, _, rest = m.groups()
    async_kw = 'ASYNC ' if conn.dialect == 'dsql' else ''
    return f'CREATE {unique or ""}INDEX {async_kw}IF NOT EXISTS {name} ON {schema}.{rest}'


def _wait_for_index_jobs(conn, job_ids, timeout=600):
    """Block until each async index build finishes (DSQL). A failed build
    is a warning: indexes don't change the data being copied."""
    if not job_ids:
        return
    deadline = time.monotonic() + timeout
    for job in job_ids:
        try:
            ok = conn.query("SELECT sys.wait_for_job(%s)", (job,))
            if ok and ok[0][0]:
                continue
            rows = conn.query("SELECT status, details FROM sys.jobs WHERE job_id = %s", (job,))
            warn(f"index build job {job} did not complete: {rows}")
            continue
        except Exception:
            conn.raw.rollback()
            # Fall back to polling sys.jobs.
            while time.monotonic() < deadline:
                try:
                    rows = conn.query("SELECT status FROM sys.jobs WHERE job_id = %s", (job,))
                except Exception as e:
                    warn(f"couldn't check index build {job}: {e}; it will finish in the background")
                    return
                status = (rows[0][0] if rows else 'completed').lower()
                if status in ('completed', 'succeeded'):
                    break
                if status in ('failed', 'cancelled'):
                    warn(f"index build job {job} {status}")
                    break
                time.sleep(3)
            else:
                warn(f"index build job {job} still running after {timeout}s; continuing")


def drop_all_tables(conn, schema):
    for (name,) in conn.query(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = %s AND table_type = 'BASE TABLE'", (schema,)):
        conn.ddl(sql.SQL("DROP TABLE {}.{}").format(sql.Identifier(schema), sql.Identifier(name)))


def table_counts(conn, schema, tables):
    out = {}
    for t in tables:
        q = sql.SQL("SELECT count(*) FROM {}.{}").format(sql.Identifier(schema), sql.Identifier(t))
        out[t] = conn.query(q)[0][0]
    return out


def grant_admin(conn, schema):
    """Copied tables are owned by the bot's role; give admin access too
    (see Database.grant_admin_access)."""
    try:
        if conn.query("SELECT 1 FROM pg_roles WHERE rolname = 'admin'"):
            conn.ddl(sql.SQL("GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA {} TO admin").format(sql.Identifier(schema)))
    except Exception as e:
        conn.raw.rollback()
        warn(f"couldn't grant admin access on {schema}: {e}")


def require_schemas(conn, *schemas):
    """Fail early, with the fix, if a schema doesn't exist or isn't usable.
    (On DSQL the bot's role can't create schemas; an admin has to.)"""
    for s in schemas:
        rows = conn.query("SELECT has_schema_privilege(%s, 'USAGE'), has_schema_privilege(%s, 'CREATE') "
                          "FROM pg_namespace WHERE nspname = %s", (s, s, s))
        if not rows or not all(rows[0]):
            problem = "doesn't exist" if not rows else "isn't usable by this role"
            raise Refused(f"schema {s!r} {problem}. As an admin, run: CREATE SCHEMA IF NOT EXISTS {s}; "
                          f'GRANT USAGE, CREATE ON SCHEMA {s} TO "{conn.db.user}";')


def copy_schema(conn, source, target, indexes=True, dry_run=False):
    """Replace target's tables with a copy of source's (structure + rows)."""
    if target == PRODUCTION:
        raise Refused(f"copy never writes to {PRODUCTION!r}; use carry-over or restore")
    if source == target:
        raise Refused("source and target are the same schema")
    require_schemas(conn, source, target)
    tables = load_schema(conn, source)
    if not tables:
        raise Refused(f"schema {source!r} has no tables (wrong name, or no access?)")
    existing = load_schema(conn, target)
    info(f"Copy {source} → {target}: {len(tables)} tables "
         f"(replacing {len(existing)} existing table(s) in {target})")
    if dry_run:
        for t in sorted(tables.values(), key=lambda t: t.name):
            info(f"  {t.name}: {len(t.columns)} columns, pk={t.pk}, "
                 f"{len(t.uniques)} unique, {len(t.indexes)} index(es), batch {t.batch_size()}")
        return

    drop_all_tables(conn, target)
    for t in tables.values():
        conn.ddl(_create_table_sql(target, t))
    counts = {}
    for t in sorted(tables.values(), key=lambda t: t.name):
        rows = read_rows(conn, source, t)
        _insert(conn, target, t, t.column_names, rows, 'copy')
        counts[t.name] = len(rows)
        if rows:
            info(f"  {t.name}: {len(rows)} row(s)")

    if indexes:
        # One at a time on DSQL: wait for each build before the next DDL.
        for t in tables.values():
            for name, normalized in t.indexes.items():
                try:
                    row = conn.ddl(_create_index_sql(conn, target, name, normalized))
                    if row and conn.dialect == 'dsql':
                        _wait_for_index_jobs(conn, [row[0]])
                except Exception as e:
                    warn(f"couldn't create index {name} on {target}.{t.name}: {e}")

    grant_admin(conn, target)
    after = table_counts(conn, target, tables)
    bad = {k: (counts[k], after[k]) for k in counts if counts[k] != after[k]}
    if bad:
        raise RuntimeError(f"row counts in {target} don't match {source} after copy: {bad}")
    info(f"✅ {target} is a copy of {source} ({sum(counts.values())} rows)")


def applied_migrations(conn, schema):
    try:
        return {r[0] for r in conn.query(
            sql.SQL("SELECT version FROM {}.{}").format(sql.Identifier(schema), sql.Identifier(MIGRATIONS_TABLE)))}
    except Exception:
        conn.raw.rollback()
        return None


def sync_schema(conn, source, target, tables, stage):
    """Make every table in `tables` in target match source."""
    summary = {}
    for t in sorted(tables.values(), key=lambda t: t.name):
        d = sync_table(conn, source, target, t, stage)
        summary[t.name] = (len(d.added), len(d.changed), len(d.removed))
    return summary


def verify_same_data(conn, source, target, tables):
    bad = []
    for t in tables.values():
        d = data_diff_table(conn, source, target, t)
        if not d.empty:
            bad.append(f"{t.name} (+{len(d.added)} ~{len(d.changed)} -{len(d.removed)})")
    return bad


def carry_over(conn, staging, prod=PRODUCTION, backup='app_backup', dry_run=False):
    for s in (staging, backup):
        if s == prod:
            raise Refused(f"{s!r} can't be the same schema as production")
    if staging == backup:
        raise Refused("staging and backup must be different schemas")

    require_schemas(conn, staging, prod, backup)
    st, pr = load_schema(conn, staging), load_schema(conn, prod)
    if not st:
        raise Skipped(f"{staging} has no tables; nothing to carry over")

    # 1. Layouts must match (indexes and defaults don't affect the rows).
    layout_problems = [d for d in structure_diff(st, pr, staging, prod, ignore_indexes=True)
                       if ': default ' not in d]
    if layout_problems:
        raise Skipped("table layouts differ between " f"{staging} and {prod}, so staging data can't be carried over: "
                      + '; '.join(layout_problems[:10]) + (' …' if len(layout_problems) > 10 else ''))

    # 2. Both must be at the same migration level; staging data written by
    #    a migration production doesn't have would be inconsistent.
    ms, mp = applied_migrations(conn, staging), applied_migrations(conn, prod)
    if ms != mp:
        only_s = sorted((ms or set()) - (mp or set()))
        only_p = sorted((mp or set()) - (ms or set()))
        raise Skipped(f"migrations differ (only in {staging}: {only_s or 'none'}; only in {prod}: {only_p or 'none'})")

    tables = {k: v for k, v in st.items() if k != MIGRATIONS_TABLE}
    preview = {}
    for t in sorted(tables.values(), key=lambda t: t.name):
        d = data_diff_table(conn, staging, prod, t)
        preview[t.name] = (len(d.added), len(d.changed), len(d.removed))
    changing = {k: v for k, v in preview.items() if any(v)}
    info(f"Carry-over {staging} → {prod}: {len(changing)} of {len(tables)} table(s) differ")
    for name, (a, c, r) in sorted(changing.items()):
        info(f"  {name}: +{a} added, ~{c} changed, -{r} removed")
    if dry_run or not changing:
        if not changing:
            info("✅ nothing to carry over; production already matches staging")
        return preview

    # 3. Backup production.
    info(f"Backing up {prod} → {backup} …")
    copy_schema(conn, prod, backup, indexes=False)

    # 4. Sync, restoring from the backup on any failure.
    try:
        sync_schema(conn, staging, prod, tables, 'carry-over')
        bad = verify_same_data(conn, staging, prod, tables)
        if bad:
            raise RuntimeError(f"verification failed after carry-over: {', '.join(bad)}")
    except Exception as e:
        error(f"carry-over failed partway: {e}. Restoring {prod} from {backup} …")
        try:
            conn.raw.rollback()
        except Exception:
            pass
        try:
            restore(conn, backup, prod, tables=tables)
        except Exception as e2:
            raise RestoreFailed(f"carry-over failed ({e}) AND restoring {prod} from {backup} failed ({e2}). "
                                f"{backup} still holds the pre-carry-over data; run "
                                f"`scripts/schema_tools.py restore --yes` once the cause is fixed.") from e2
        raise CarryOverFailed(f"carry-over failed ({e}); {prod} was restored from {backup} and verified") from e
    info(f"✅ carried {staging} over to {prod} and verified")
    return preview


class CarryOverFailed(Exception):
    pass


class RestoreFailed(Exception):
    pass


def restore(conn, backup='app_backup', prod=PRODUCTION, tables=None):
    bk = load_schema(conn, backup)
    if not bk:
        raise Refused(f"{backup} has no tables; nothing to restore from")
    pr = load_schema(conn, prod)
    tables = tables or {k: v for k, v in pr.items() if k != MIGRATIONS_TABLE}
    missing = [t for t in tables if t not in bk]
    if missing:
        raise Refused(f"{backup} is missing table(s) {missing}; it isn't a backup of this {prod}")
    problems = structure_diff({k: bk[k] for k in tables}, {k: pr[k] for k in tables}, backup, prod,
                              ignore_indexes=True)
    problems = [p for p in problems if ': default ' not in p]
    if problems:
        raise Refused(f"{backup} layout doesn't match {prod}: " + '; '.join(problems[:5]))
    sync_schema(conn, backup, prod, tables, 'restore')
    bad = verify_same_data(conn, backup, prod, tables)
    if bad:
        raise RuntimeError(f"{prod} still differs from {backup} after restore: {', '.join(bad)}")
    info(f"✅ {prod} restored from {backup} and verified")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _schema_arg(s):
    if not SCHEMA_NAME_RE.match(s):
        raise argparse.ArgumentTypeError(f"not a valid schema name: {s!r}")
    return s


# Postgres reserved words that can't be bare column names.
_RESERVED = {
    'all', 'analyse', 'analyze', 'and', 'any', 'array', 'as', 'asc', 'asymmetric', 'both', 'case', 'cast',
    'check', 'collate', 'column', 'constraint', 'create', 'current_date', 'current_role', 'current_time',
    'current_timestamp', 'current_user', 'default', 'deferrable', 'desc', 'distinct', 'do', 'else', 'end',
    'except', 'false', 'fetch', 'for', 'foreign', 'from', 'grant', 'group', 'having', 'in', 'initially',
    'intersect', 'into', 'lateral', 'leading', 'limit', 'localtime', 'localtimestamp', 'not', 'null',
    'offset', 'on', 'only', 'or', 'order', 'placing', 'primary', 'references', 'returning', 'select',
    'session_user', 'some', 'symmetric', 'table', 'then', 'to', 'trailing', 'true', 'union', 'unique',
    'user', 'using', 'variadic', 'when', 'where', 'window', 'with',
}


def dump_ddl(conn, schema, as_schema=PRODUCTION):
    """CREATE statements that rebuild `schema`'s structure (no data),
    written against `as_schema`. Tables first, then secondary indexes
    (written ASYNC; the bot's Database turns that into a plain CREATE
    INDEX on Postgres)."""
    tables = load_schema(conn, schema)
    if not tables:
        raise Refused(f"schema {schema!r} has no tables")
    def ident(name):
        # Quote only when needed, so the file reads like hand-written SQL.
        return name if re.match(r'^[a-z_][a-z0-9_]*$', name) and name not in _RESERVED else f'"{name}"'

    out = []
    for t in sorted(tables.values(), key=lambda t: t.name):
        lines = []
        for c in t.columns:
            line = f"    {ident(c.name)} {c.type_sql.upper() if c.type_sql.islower() else c.type_sql}"
            if c.default:
                line += f" DEFAULT {c.default}"
            if not c.nullable and c.name not in t.pk:
                line += " NOT NULL"
            lines.append(line)
        if t.pk:
            lines.append(f"    PRIMARY KEY ({', '.join(map(ident, t.pk))})")
        for cols in t.uniques.values():
            lines.append(f"    UNIQUE ({', '.join(map(ident, cols))})")
        out.append(f"CREATE TABLE {as_schema}.{t.name} (\n" + ',\n'.join(lines) + "\n)")
    for t in sorted(tables.values(), key=lambda t: t.name):
        for name, normalized in sorted(t.indexes.items()):
            m = re.match(r'^CREATE (UNIQUE )?INDEX (\S+) ON <schema>\.(.*)$', normalized, re.I)
            out.append(f'CREATE {m.group(1) or ""}INDEX ASYNC IF NOT EXISTS {name} ON {as_schema}.{m.group(3)}')
    return out


def cmd_dump_ddl(conn, args):
    for stmt in dump_ddl(conn, args.schema):
        print(stmt + ';\n')
    return EXIT_OK


def cmd_inspect(conn, args):
    tables = load_schema(conn, args.schema)
    out = {
        'schema': args.schema,
        'dialect': conn.dialect,
        'tables': {t.name: {
            'columns': [[c.name, c.type_sql, c.nullable, c.default] for c in t.columns],
            'pk': t.pk, 'uniques': t.uniques, 'indexes': t.indexes, 'batch_size': t.batch_size(),
        } for t in sorted(tables.values(), key=lambda t: t.name)},
        'migrations': sorted(applied_migrations(conn, args.schema) or []),
    }
    print(json.dumps(out, indent=2, default=str))
    return EXIT_OK


def cmd_diff(conn, args):
    a, b = load_schema(conn, args.a), load_schema(conn, args.b)
    diffs = structure_diff(a, b, args.a, args.b)
    data = {}
    if args.data:
        for name in sorted(set(a) & set(b)):
            ta, tb = a[name], b[name]
            if ta.layout() != tb.layout():
                continue
            d = data_diff_table(conn, args.a, args.b, ta)
            if not d.empty:
                data[name] = d
    if args.markdown:
        print(f"### Schema diff: `{args.a}` vs `{args.b}`\n")
        if diffs:
            print("**Structure**\n")
            print('\n'.join(f"- {d}" for d in diffs) + '\n')
        else:
            print("Structure: identical.\n")
        if args.data:
            if data:
                print(f"**Data** (rows in `{args.a}` relative to `{args.b}`)\n")
                print(f"| table | only in {args.a} | changed | only in {args.b} |\n|---|---:|---:|---:|")
                for name, d in data.items():
                    print(f"| {name} | {len(d.added)} | {len(d.changed)} | {len(d.removed)} |")
                print()
            else:
                print("Data: identical in all tables with matching layouts.\n")
    else:
        for d in diffs:
            print(d)
        if not diffs:
            print(f"structure: {args.a} and {args.b} are identical")
        for name, d in data.items():
            print(f"data {name}: {len(d.added)} only in {args.a}, {len(d.changed)} changed, "
                  f"{len(d.removed)} only in {args.b}")
            if args.show_rows:
                for label, rows in (('+', d.added), ('~', d.changed), ('-', d.removed)):
                    for r in rows[:args.show_rows]:
                        print(f"   {label} {r}")
        if args.data and not data:
            print("data: identical in all tables with matching layouts")
    return EXIT_DIFF if (diffs or data) else EXIT_OK


def _require_yes(args):
    if not (args.yes or args.dry_run):
        raise Refused("this command writes to the database; pass --yes (or --dry-run to preview)")


def cmd_copy(conn, args):
    _require_yes(args)
    copy_schema(conn, args.source, args.target, indexes=not args.no_indexes, dry_run=args.dry_run)
    return EXIT_OK


def cmd_carry_over(conn, args):
    _require_yes(args)
    carry_over(conn, args.staging, args.prod, args.backup, dry_run=args.dry_run)
    return EXIT_OK


def cmd_restore(conn, args):
    _require_yes(args)
    if args.dry_run:
        bk = load_schema(conn, args.backup)
        tables = {k: v for k, v in bk.items() if k != MIGRATIONS_TABLE}
        for t in sorted(tables.values(), key=lambda t: t.name):
            d = data_diff_table(conn, args.backup, args.prod, t)
            if not d.empty:
                info(f"  {t.name}: +{len(d.added)} ~{len(d.changed)} -{len(d.removed)}")
        return EXIT_OK
    restore(conn, args.backup, args.prod)
    return EXIT_OK


def build_parser():
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--github', action='store_true', help='emit GitHub Actions ::warning::/::error:: annotations')
    sub = p.add_subparsers(dest='command', required=True)

    s = sub.add_parser('inspect', help='read-only summary of a schema')
    s.add_argument('schema', type=_schema_arg)
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser('dump-ddl', help="print CREATE statements for a schema's structure (read-only)")
    s.add_argument('schema', type=_schema_arg)
    s.set_defaults(func=cmd_dump_ddl)

    s = sub.add_parser('diff', help='compare two schemas (read-only)')
    s.add_argument('a', type=_schema_arg)
    s.add_argument('b', type=_schema_arg)
    s.add_argument('--data', action='store_true', help='also compare rows by primary key')
    s.add_argument('--show-rows', type=int, default=0, metavar='N', help='print up to N differing rows per kind')
    s.add_argument('--markdown', action='store_true', help='markdown output (for a GitHub run summary)')
    s.set_defaults(func=cmd_diff)

    s = sub.add_parser('copy', help='replace TARGET with a copy of SOURCE (never into app)')
    s.add_argument('source', type=_schema_arg)
    s.add_argument('target', type=_schema_arg)
    s.add_argument('--no-indexes', action='store_true')
    s.add_argument('--yes', action='store_true')
    s.add_argument('--dry-run', action='store_true')
    s.set_defaults(func=cmd_copy)

    s = sub.add_parser('carry-over', help='carry staging data over into production, with backup and auto-restore')
    s.add_argument('--staging', type=_schema_arg, default='app_staging')
    s.add_argument('--prod', type=_schema_arg, default=PRODUCTION)
    s.add_argument('--backup', type=_schema_arg, default='app_backup')
    s.add_argument('--yes', action='store_true')
    s.add_argument('--dry-run', action='store_true')
    s.set_defaults(func=cmd_carry_over)

    s = sub.add_parser('restore', help='make production match the backup again')
    s.add_argument('--backup', type=_schema_arg, default='app_backup')
    s.add_argument('--prod', type=_schema_arg, default=PRODUCTION)
    s.add_argument('--yes', action='store_true')
    s.add_argument('--dry-run', action='store_true')
    s.set_defaults(func=cmd_restore)
    return p


def main(argv=None):
    global GITHUB
    args = build_parser().parse_args(argv)
    GITHUB = args.github
    conn = Conn()
    try:
        return args.func(conn, args)
    except Refused as e:
        error(f"refused: {e}")
        return EXIT_REFUSED
    except Skipped as e:
        warn(f"carry-over skipped, production unchanged: {e}")
        return EXIT_SKIPPED
    except CarryOverFailed as e:
        error(str(e))
        return EXIT_RESTORED
    except RestoreFailed as e:
        error(str(e))
        return EXIT_BROKEN
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
