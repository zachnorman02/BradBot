"""Unit tests for the conditional-role "Queued/Eligible" count fix:

1. database.get_conditional_role_eligible_users / get_user_conditional_role_
   eligibilities no longer filter on a column ('eligible') that Migration022
   actually dropped from app.conditional_role_eligibility years ago --
   every call to either was silently raising and getting swallowed by a
   bare except (the config-list embed) or left uncaught (list_eligible).
2. build_conditional_role_configs_embed now splits that count into
   ready-vs-deferred instead of one opaque number, since a deferred
   member is a row in the same table as a ready one, distinguished only
   by its notes text.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import db
import commands.permissions.helpers as helpers


def test_get_conditional_role_eligible_users_sql_has_no_stale_eligible_filter():
    captured = {}

    def fake_execute_query(query, params=None, **kwargs):
        captured["query"] = query
        return []

    with patch.object(db, "execute_query", side_effect=fake_execute_query):
        db.get_conditional_role_eligible_users(1, 2)
    assert "eligible = TRUE" not in captured["query"]
    assert "eligible" not in captured["query"].replace("app.conditional_role_eligibility", "")


def test_get_user_conditional_role_eligibilities_sql_has_no_stale_eligible_filter():
    captured = {}

    def fake_execute_query(query, params=None, **kwargs):
        captured["query"] = query
        return []

    with patch.object(db, "execute_query", side_effect=fake_execute_query):
        db.get_user_conditional_role_eligibilities(1, 2)
    assert "eligible = TRUE" not in captured["query"]


def _guild(role_name="SomeRole"):
    role = SimpleNamespace(id=10, name=role_name, mention="<@&10>")
    return SimpleNamespace(id=1, get_role=lambda rid: role if rid == 10 else None)


def _config():
    return {"role_id": 10, "role_name": "SomeRole", "blocking_role_ids": [], "deferral_role_ids": []}


def test_embed_splits_ready_vs_deferred_counts():
    rows = [
        {"notes": None},
        {"notes": "Assigned directly by admin"},
        {"notes": "Deferred: has deferral role(s): Pending"},
    ]
    guild = _guild()
    with patch.object(helpers.db, "get_all_conditional_role_configs", return_value=[_config()]), \
         patch.object(helpers.db, "get_conditional_role_eligible_users", return_value=rows):
        embed = helpers.build_conditional_role_configs_embed(guild)

    value = embed.fields[0].value
    assert "Queued/Eligible:** 3 (2 ready, 1 deferred)" in value


def test_embed_handles_zero_eligible_cleanly():
    guild = _guild()
    with patch.object(helpers.db, "get_all_conditional_role_configs", return_value=[_config()]), \
         patch.object(helpers.db, "get_conditional_role_eligible_users", return_value=[]):
        embed = helpers.build_conditional_role_configs_embed(guild)

    assert "Queued/Eligible:** 0 (0 ready, 0 deferred)" in embed.fields[0].value


def test_embed_falls_back_to_zero_on_db_error_without_crashing():
    guild = _guild()
    with patch.object(helpers.db, "get_all_conditional_role_configs", return_value=[_config()]), \
         patch.object(helpers.db, "get_conditional_role_eligible_users", side_effect=Exception("boom")):
        embed = helpers.build_conditional_role_configs_embed(guild)

    assert "Queued/Eligible:** 0 (0 ready, 0 deferred)" in embed.fields[0].value
