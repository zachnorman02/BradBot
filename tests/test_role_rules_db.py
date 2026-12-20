"""database.save_role_rule against a real, freshly migrated schema:
creating, editing (old row disabled), switching back to an earlier version
(re-enabled, not duplicated), "no change" saves, and labels that clash.

Needs a scratch Postgres (BRADBOT_PG_TESTS=1, DB_DIALECT=postgres).
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

pytestmark = pytest.mark.skipif(
    os.getenv('BRADBOT_PG_TESTS') != '1' or os.getenv('DB_DIALECT') != 'postgres',
    reason='needs a scratch Postgres (BRADBOT_PG_TESTS=1, DB_DIALECT=postgres)')

SCHEMA = 'rules_app'
G = 1


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv('DB_SCHEMA', SCHEMA)
    from database import Database
    d = Database()
    d.execute_query(f'DROP SCHEMA IF EXISTS {SCHEMA} CASCADE', fetch=False)
    r = subprocess.run([sys.executable, 'scripts/migrate.py', 'migrate'], cwd=ROOT,
                       env=dict(os.environ, DB_SCHEMA=SCHEMA), capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    yield d
    d.execute_query(f'DROP SCHEMA IF EXISTS {SCHEMA} CASCADE', fetch=False)


def active(d):
    return d.get_role_rules(G)


def test_create_multi_trigger_rule_round_trips(db):
    r = db.save_role_rule(G, "lvl 1/lvl 3 -lvl 0", [11, 13], [], [100])
    assert r["action"] == "created"
    [rule] = active(db)
    assert rule['trigger_role_ids'] == [11, 13] and rule['trigger_role_id'] == 11
    assert rule['roles_to_remove'] == [100] and rule['match_all'] is False and rule['undo_when_unmatched'] is False


def test_edit_disables_old_row_and_switching_back_reenables_it(db):
    first = db.save_role_rule(G, "v +lvl 0", [5], [100], [])
    second = db.save_role_rule(G, "v +lvl 0 -unv", [5], [100], [200], replaces_rule_id=first["id"])
    assert second["action"] == "created" and [r['id'] for r in active(db)] == [second["id"]]
    back = db.save_role_rule(G, "v +lvl 0", [5], [100], [], replaces_rule_id=second["id"])
    assert back == {"action": "reenabled", "id": first["id"]}
    assert [r['id'] for r in active(db)] == [first["id"]]
    assert len(db.get_role_rules(G, enabled_only=False)) == 2  # no duplicate row


def test_saving_the_same_rule_is_unchanged(db):
    first = db.save_role_rule(G, "x", [5, 6], [7], [], match_all=True)
    # trigger order doesn't matter
    assert db.save_role_rule(G, "x", [6, 5], [7], [], match_all=True, replaces_rule_id=first["id"]) == \
        {"action": "unchanged", "id": first["id"]}


def test_options_are_part_of_what_a_rule_is(db):
    a = db.save_role_rule(G, "x", [5, 6], [7], [])
    b = db.save_role_rule(G, "x", [5, 6], [7], [], match_all=True, replaces_rule_id=a["id"])
    assert b["action"] == "created"
    [rule] = active(db)
    assert rule['match_all'] is True
    assert rule['rule_name'] == f"x #{b['id']}"  # label clashed with the disabled row


def test_meaningless_options_are_dropped(db):
    db.save_role_rule(G, "x", [5], [], [9], match_all=True, undo_when_unmatched=True)
    [rule] = active(db)
    assert rule['match_all'] is False and rule['undo_when_unmatched'] is False


def test_new_rule_does_not_disable_other_rules_with_the_same_trigger(db):
    db.save_role_rule(G, "a", [5], [100], [])
    db.save_role_rule(G, "b", [5, 6], [101], [], match_all=True)
    assert len(active(db)) == 2


def test_remove_by_id(db):
    r = db.save_role_rule(G, "a", [5], [100], [])
    db.remove_role_rule_by_id(G, r["id"])
    assert active(db) == []


def test_combining_production_like_rules_changes_nothing_for_members(db):
    import itertools
    from utils.role_rules import combinable_groups, plan_role_changes
    VERIFIED, UNVERIFIED, LVL0, BITCH = 1, 2, 3, 4
    levels = [11, 13, 15, 20, 35, 60, 85, 110]
    db.save_role_rule(G, "Bitch Boy", [BITCH], [], [UNVERIFIED])
    for lv in levels:
        db.save_role_rule(G, f"Lvl{lv}", [lv], [], [LVL0])
    db.save_role_rule(G, "Verified", [VERIFIED], [LVL0], [UNVERIFIED])
    before = active(db)
    assert len(before) == 10

    groups = combinable_groups(before)
    assert len(groups) == 1 and len(groups[0]["rules"]) == 8
    for g in groups:
        db.combine_role_rules(G, "lvl -lvl 0", g["rules"])
    after = active(db)
    assert len(after) == 3
    combined = next(r for r in after if r['rule_name'] == "lvl -lvl 0")
    assert sorted(combined['trigger_role_ids']) == levels and combined['roles_to_remove'] == [LVL0]

    roles = [VERIFIED, UNVERIFIED, LVL0, BITCH, 11, 60, 110]
    for n in range(len(roles) + 1):
        for member in itertools.combinations(roles, n):
            a, b = plan_role_changes(before, member), plan_role_changes(after, member)
            assert (a.to_add, a.to_remove) == (b.to_add, b.to_remove), member

    assert combinable_groups(after) == []     # nothing left to combine


def test_conditional_role_overrides_query_runs(db):
    """The LIKE pattern's % must be escaped for psycopg2; unescaped, this
    raised IndexError and broke /permissions conditional list's details
    and bulk_check."""
    db.set_conditional_role_override(G, 20, 7, True)
    db.set_conditional_role_override(G, 21, 7, False)
    db.set_conditional_role_override(G, 22, 8, True)
    assert [o['user_id'] for o in db.get_conditional_role_overrides(G, 7)] == [20]
    assert {(o['user_id'], o['role_id']) for o in db.get_conditional_role_overrides(G)} == {(20, 7), (22, 8)}
