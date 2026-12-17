import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import scripts.migrate as migrate


def _fake_db(row_counts, existing=("starboard_posts", "starboard_boards")):
    executed = []

    def execute_query(query, params=None, fetch=True):
        executed.append(query.strip())
        if "information_schema.tables" in query:
            return [(1,)] if params[0] in existing else []
        if query.startswith("SELECT COUNT(*)"):
            table = query.split("app.")[1]
            return [(row_counts.get(table, 0),)]
        return None

    return execute_query, executed


def test_drops_empty_tables():
    fake, executed = _fake_db({})
    with patch.object(migrate.db, "execute_query", side_effect=fake):
        migrate.Migration042().up()
    drops = [q for q in executed if q.startswith("DROP TABLE")]
    assert drops == [
        "DROP TABLE IF EXISTS app.starboard_posts",
        "DROP TABLE IF EXISTS app.starboard_boards",
    ]


def test_refuses_to_drop_table_with_rows():
    fake, executed = _fake_db({"starboard_posts": 3})
    with patch.object(migrate.db, "execute_query", side_effect=fake):
        with pytest.raises(RuntimeError, match="starboard_posts"):
            migrate.Migration042().up()
    assert not any(q.startswith("DROP TABLE") for q in executed)


def test_skips_missing_tables():
    fake, executed = _fake_db({}, existing=())
    with patch.object(migrate.db, "execute_query", side_effect=fake):
        migrate.Migration042().up()
    assert not any(q.startswith("DROP TABLE") for q in executed)
