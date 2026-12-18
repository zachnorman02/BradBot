"""What auto-role rules want a member's roles to be.

A rule says: a member with `trigger_role_id` gets `roles_to_add` and loses
`roles_to_remove`. Rules can disagree. The Verified rule adds "lvl 0" while
each level rule removes it, so a verified member who has levelled up gets
"add lvl 0" from one rule and "remove lvl 0" from another.

Precedence: if any rule that applies to the member removes a role, no rule
adds it ("remove wins"). That settles the level case without knowing what
any role is called. A rule's own add list never overrides another rule's
remove list, in either order.

Pure functions over role ids, so the rule engine, the daily sweep and
/permissions automation check_all all agree on one answer.
"""
from dataclasses import dataclass, field


@dataclass
class RolePlan:
    to_add: set = field(default_factory=set)      # role ids the member should gain
    to_remove: set = field(default_factory=set)   # role ids the member should lose
    reason: dict = field(default_factory=dict)    # role id -> name of a rule responsible

    @property
    def empty(self) -> bool:
        return not (self.to_add or self.to_remove)


def plan_role_changes(rules: list, member_role_ids) -> RolePlan:
    """Changes that bring a member's roles in line with every rule whose
    trigger they have, with removals winning over additions."""
    have = set(member_role_ids)
    triggered = [r for r in rules if r['trigger_role_id'] in have]

    plan = RolePlan()
    removed_by = {}
    for rule in triggered:
        for rid in rule['roles_to_remove']:
            removed_by.setdefault(rid, rule['rule_name'])

    wanted = {}
    for rule in triggered:
        for rid in rule['roles_to_add']:
            if rid not in removed_by:
                wanted.setdefault(rid, rule['rule_name'])

    for rid, rule_name in wanted.items():
        if rid not in have:
            plan.to_add.add(rid)
            plan.reason[rid] = rule_name
    for rid, rule_name in removed_by.items():
        if rid in have:
            plan.to_remove.add(rid)
            plan.reason[rid] = rule_name
    return plan
