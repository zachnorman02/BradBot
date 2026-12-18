"""What auto-role rules want a member's roles to be.

A rule says: a member with any of `trigger_role_ids` (or all of them, with
`match_all`) gets `roles_to_add` and loses `roles_to_remove`. With
`undo_when_unmatched`, the roles it adds are taken away again once the
member no longer matches, unless another matching rule adds them too. Rules can disagree. The Verified rule adds "lvl 0" while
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


def triggers_of(rule: dict) -> list:
    return rule.get('trigger_role_ids') or [rule['trigger_role_id']]


def rule_matches(rule: dict, have: set) -> bool:
    triggers = triggers_of(rule)
    if rule.get('match_all'):
        return all(t in have for t in triggers)
    return any(t in have for t in triggers)


def plan_role_changes(rules: list, member_role_ids) -> RolePlan:
    """Changes that bring a member's roles in line with every rule they
    match, with removals winning over additions. Undo only takes away a
    role that no matching rule wants the member to have."""
    have = set(member_role_ids)
    matched = [r for r in rules if rule_matches(r, have)]
    matched_ids = {id(r) for r in matched}

    plan = RolePlan()
    removed_by = {}
    for rule in matched:
        for rid in rule['roles_to_remove']:
            removed_by.setdefault(rid, rule['rule_name'])

    wanted = {}
    for rule in matched:
        for rid in rule['roles_to_add']:
            if rid not in removed_by:
                wanted.setdefault(rid, rule['rule_name'])

    for rule in rules:
        if rule.get('undo_when_unmatched') and id(rule) not in matched_ids:
            for rid in rule['roles_to_add']:
                if rid not in wanted:
                    removed_by.setdefault(rid, rule['rule_name'])

    for rid, rule_name in wanted.items():
        if rid not in have:
            plan.to_add.add(rid)
            plan.reason[rid] = rule_name
    for rid, rule_name in removed_by.items():
        if rid in have:
            plan.to_remove.add(rid)
            plan.reason[rid] = rule_name
    return plan


def group_rules_by_effect(rules: list[dict]) -> list[dict]:
    """Rules that do the same thing, grouped for display.

    A member matching any rule in a group gets the same changes, so showing
    the group as one "any of these triggers" entry loses nothing (e.g. the
    eight "lvl N -> remove lvl 0" rules read as one line). "All" rules and
    rules with undo are never merged: combining their triggers would change
    what they mean. Returns [{"names", "rules", "triggers", "add", "remove",
    "match_all", "undo"}] in first-seen order.
    """
    groups: dict = {}
    for rule in rules:
        add = tuple(sorted(set(rule.get('roles_to_add') or [])))
        remove = tuple(sorted(set(rule.get('roles_to_remove') or [])))
        special = rule.get('match_all') and len(triggers_of(rule)) > 1 or rule.get('undo_when_unmatched')
        key = ("rule", id(rule)) if special else ("any", add, remove)
        group = groups.setdefault(key, {"names": [], "rules": [], "triggers": [], "add": list(add),
                                        "remove": list(remove), "match_all": bool(rule.get('match_all')),
                                        "undo": bool(rule.get('undo_when_unmatched'))})
        group["names"].append(rule['rule_name'])
        group["rules"].append(rule)
        for t in triggers_of(rule):
            if t not in group["triggers"]:
                group["triggers"].append(t)
    return list(groups.values())


def _join(names: list, word: str) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + f" {word} " + names[-1]


def describe_rule(triggers, add, remove, match_all=False, undo=False, name=lambda rid: str(rid)) -> str:
    """One sentence saying what a rule does, e.g.
    "When a member has lvl 1 or lvl 3: remove lvl 0".
    `name` turns a role id into how it's shown (a name, or a mention)."""
    trigger_names = [name(t) for t in triggers]
    if len(trigger_names) == 1:
        when = f"When a member has {trigger_names[0]}"
    elif match_all:
        when = f"When a member has all of {_join(trigger_names, 'and')}"
    else:
        when = f"When a member has any of {_join(trigger_names, 'or')}"
    actions = []
    if add:
        actions.append(f"add {_join([name(r) for r in add], 'and')}")
    if remove:
        actions.append(f"remove {_join([name(r) for r in remove], 'and')}")
    sentence = f"{when}: {' and '.join(actions) or 'do nothing'}."
    if undo and add:
        lost = "lose that role" if len(trigger_names) == 1 else (
            "stop having all of them" if match_all else "have none of them")
        sentence += f" If they later {lost}, take {_join([name(r) for r in add], 'and')} away again."
    return sentence


def describe(rule: dict, name=lambda rid: str(rid)) -> str:
    return describe_rule(triggers_of(rule), rule['roles_to_add'], rule['roles_to_remove'],
                         rule.get('match_all'), rule.get('undo_when_unmatched'), name)


def is_plain(rule: dict) -> bool:
    """A rule that can be combined with others: matches any of its triggers
    and has no undo. Combining "all" or undo rules would change them."""
    special = rule.get('match_all') and len(triggers_of(rule)) > 1 or rule.get('undo_when_unmatched')
    return not special


def same_effect_rule(rules: list[dict], draft: dict, exclude_id=None):
    """An existing plain rule that adds and removes exactly what a plain
    draft does (so they belong in one rule), or None."""
    if not is_plain(draft):
        return None
    key = (sorted(set(draft['roles_to_add'])), sorted(set(draft['roles_to_remove'])))
    for rule in rules:
        if rule.get('id') != exclude_id and is_plain(rule) and \
                (sorted(set(rule['roles_to_add'])), sorted(set(rule['roles_to_remove']))) == key:
            return rule
    return None


def combinable_groups(rules: list[dict]) -> list[dict]:
    """Groups of 2+ plain rules with the same effect (see group_rules_by_effect)."""
    return [g for g in group_rules_by_effect(rules) if len(g["rules"]) > 1]


def combined_triggers(*rules_or_drafts) -> list:
    out = []
    for r in rules_or_drafts:
        for t in triggers_of(r):
            if t not in out:
                out.append(t)
    return out
