"""generate_role_rule_name: the display label derived from a rule's roles.
Saving and re-enabling rules is tested against Postgres in
tests/test_role_rules_db.py.
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands.permissions.helpers import generate_role_rule_name


def _role(name):
    return SimpleNamespace(name=name)


def test_generate_role_rule_name_includes_trigger_and_both_lists():
    trigger = _role("Verified")
    add = [_role("lvl 0")]
    remove = [_role("Unverified")]
    name = generate_role_rule_name(trigger, add, remove)
    assert name == "Verified +lvl 0 -Unverified"


def test_generate_role_rule_name_omits_empty_lists():
    trigger = _role("Verified")
    assert generate_role_rule_name(trigger, [], []) == "Verified"
    assert generate_role_rule_name(trigger, [_role("A")], []) == "Verified +A"
    assert generate_role_rule_name(trigger, [], [_role("B")]) == "Verified -B"


def test_generate_role_rule_name_truncates_to_100_chars():
    trigger = _role("Trigger")
    many_roles = [_role(f"VeryLongRoleName{i}") for i in range(10)]
    name = generate_role_rule_name(trigger, many_roles, [])
    assert len(name) <= 100
    assert name.endswith("...")


def test_generate_role_rule_name_multi_trigger_and_options():
    a, b, c = _role("lvl 1"), _role("lvl 3"), _role("lvl 0")
    assert generate_role_rule_name([a, b], [], [c]) == "lvl 1/lvl 3 -lvl 0"
    assert generate_role_rule_name([a, b], [c], [], match_all=True, undo=True) == "lvl 1&lvl 3 +lvl 0 (undo)"
    # "all" means nothing with one trigger, and undo nothing without adds
    assert generate_role_rule_name([a], [], [c], match_all=True, undo=True) == "lvl 1 -lvl 0"
