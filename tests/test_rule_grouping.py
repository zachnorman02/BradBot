"""automation list groups rules with identical effects into one entry."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils.role_rules import group_rules_by_effect  # noqa: E402

LVL0, UNVERIFIED, VERIFIED, BITCH_BOY = 100, 200, 300, 400
LEVELS = {"Lvl1": 1, "Lvl3": 3, "Lvl5": 5, "Lvl10": 10, "Lvl25": 25, "Lvl50": 50, "Lvl75": 75, "Lvl100": 99}

PROD_LIKE = (
    [{"rule_name": "Bitch Boy", "trigger_role_id": BITCH_BOY, "roles_to_add": [], "roles_to_remove": [UNVERIFIED]}]
    + [{"rule_name": n, "trigger_role_id": rid, "roles_to_add": [], "roles_to_remove": [LVL0]} for n, rid in LEVELS.items()]
    + [{"rule_name": "Verified", "trigger_role_id": VERIFIED, "roles_to_add": [LVL0], "roles_to_remove": [UNVERIFIED]}]
)


def test_level_rules_collapse_into_one_group():
    groups = group_rules_by_effect(PROD_LIKE)
    assert len(groups) == 3
    bitch, levels, verified = groups
    assert bitch["names"] == ["Bitch Boy"]
    assert levels["names"] == list(LEVELS) and levels["triggers"] == list(LEVELS.values())
    assert levels["remove"] == [LVL0] and levels["add"] == []
    assert verified["add"] == [LVL0] and verified["remove"] == [UNVERIFIED]


def test_role_order_in_a_rule_does_not_split_groups():
    rules = [{"rule_name": "a", "trigger_role_id": 1, "roles_to_add": [5, 6], "roles_to_remove": []},
             {"rule_name": "b", "trigger_role_id": 2, "roles_to_add": [6, 5], "roles_to_remove": []}]
    assert len(group_rules_by_effect(rules)) == 1


def test_same_removes_but_different_adds_stay_separate():
    rules = [{"rule_name": "a", "trigger_role_id": 1, "roles_to_add": [], "roles_to_remove": [9]},
             {"rule_name": "b", "trigger_role_id": 2, "roles_to_add": [5], "roles_to_remove": [9]}]
    assert len(group_rules_by_effect(rules)) == 2
