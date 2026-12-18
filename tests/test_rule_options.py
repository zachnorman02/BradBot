"""Multi-trigger auto-role rules: any vs. all matching, the undo option,
plain-English descriptions, and the configure form / preview flow.

Existing production rules (one trigger, no options) must behave exactly as
before; tests/test_role_rules_plan.py covers those.
"""
import asyncio
import os
import sys
import types

import discord

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils.role_rules import describe_rule, group_rules_by_effect, plan_role_changes  # noqa: E402

VERIFIED, LVL5, IMAGES, LVL0, DONOR, DONOR_CHAT = 1, 5, 7, 3, 20, 21


def rule(name, triggers, add=(), remove=(), match_all=False, undo=False, rid=None):
    return {"id": rid or hash(name) % 1000, "rule_name": name, "trigger_role_id": triggers[0],
            "trigger_role_ids": list(triggers), "roles_to_add": list(add), "roles_to_remove": list(remove),
            "match_all": match_all, "undo_when_unmatched": undo}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# --- matching -------------------------------------------------------------------

def test_any_matches_one_trigger():
    r = rule("lvl", [11, 13], remove=[LVL0])
    assert plan_role_changes([r], {13, LVL0}).to_remove == {LVL0}


def test_all_needs_every_trigger():
    r = rule("images", [VERIFIED, LVL5], add=[IMAGES], match_all=True)
    assert plan_role_changes([r], {VERIFIED}).empty
    assert plan_role_changes([r], {VERIFIED, LVL5}).to_add == {IMAGES}


def test_remove_still_wins_across_rules():
    rules = [rule("a", [VERIFIED], add=[LVL0]), rule("b", [11, 13], remove=[LVL0])]
    plan = plan_role_changes(rules, {VERIFIED, 13})
    assert plan.to_add == set() and plan.to_remove == set()          # doesn't have lvl 0: nothing to do
    assert plan_role_changes(rules, {VERIFIED, 13, LVL0}).to_remove == {LVL0}


# --- undo -----------------------------------------------------------------------

def test_undo_takes_added_role_back_when_no_longer_matching():
    r = rule("donor", [DONOR], add=[DONOR_CHAT], undo=True)
    assert plan_role_changes([r], {DONOR}).to_add == {DONOR_CHAT}
    plan = plan_role_changes([r], {DONOR_CHAT})
    assert plan.to_remove == {DONOR_CHAT} and plan.reason[DONOR_CHAT] == "donor"


def test_without_undo_added_role_stays():
    r = rule("donor", [DONOR], add=[DONOR_CHAT])
    assert plan_role_changes([r], {DONOR_CHAT}).empty


def test_undo_does_not_remove_a_role_another_matching_rule_adds():
    rules = [rule("donor", [DONOR], add=[DONOR_CHAT], undo=True),
             rule("verified", [VERIFIED], add=[DONOR_CHAT])]
    assert plan_role_changes(rules, {VERIFIED, DONOR_CHAT}).empty


def test_undo_on_all_rule_when_one_trigger_is_lost():
    r = rule("images", [VERIFIED, LVL5], add=[IMAGES], match_all=True, undo=True)
    assert plan_role_changes([r], {VERIFIED, IMAGES}).to_remove == {IMAGES}


# --- grouping ---------------------------------------------------------------------

def test_all_and_undo_rules_are_never_merged():
    rules = [rule("a", [11], remove=[LVL0]), rule("b", [13], remove=[LVL0]),
             rule("c", [VERIFIED, LVL5], remove=[LVL0], match_all=True),
             rule("d", [15], remove=[LVL0]), rule("e", [DONOR], add=[DONOR_CHAT], undo=True),
             rule("f", [VERIFIED], add=[DONOR_CHAT])]
    groups = group_rules_by_effect(rules)
    assert [g["names"] for g in groups] == [["a", "b", "d"], ["c"], ["e"], ["f"]]
    assert groups[0]["triggers"] == [11, 13, 15]


# --- English ----------------------------------------------------------------------

NAMES = {VERIFIED: "verified", LVL5: "lvl 5", IMAGES: "Images", LVL0: "lvl 0", 11: "lvl 1", 13: "lvl 3",
         DONOR: "Donor", DONOR_CHAT: "Donor chat", 2: "unverified"}


def say(*a, **k):
    return describe_rule(*a, name=NAMES.get, **k)


def test_descriptions_read_naturally():
    assert say([11], [], [LVL0]) == "When a member has lvl 1: remove lvl 0."
    assert say([11, 13], [], [LVL0]) == "When a member has any of lvl 1 or lvl 3: remove lvl 0."
    assert say([VERIFIED], [LVL0], [2]) == "When a member has verified: add lvl 0 and remove unverified."
    assert say([VERIFIED, LVL5], [IMAGES], [], match_all=True, undo=True) == (
        "When a member has all of verified and lvl 5: add Images. "
        "If they later stop having all of them, take Images away again.")
    assert say([DONOR], [DONOR_CHAT], [], undo=True) == (
        "When a member has Donor: add Donor chat. If they later lose that role, take Donor chat away again.")
    assert say([11, 13, VERIFIED], [], [LVL0]).startswith("When a member has any of lvl 1, lvl 3 or verified")


# --- form and preview -------------------------------------------------------------

class Role(discord.Object):  # what RoleSelect defaults accept
    def __init__(self, rid):
        super().__init__(id=rid, type=discord.Role)
        self.name = NAMES.get(rid, f"r{rid}")
        self.mention = f"<@&{rid}>"


class Guild:
    id = 9

    def get_role(self, rid):
        return Role(rid) if rid in NAMES else None


def _components(modal):
    return [c.to_component_dict() for c in modal.children]


def test_new_rule_form_has_four_parts_and_edit_form_shows_current_rule():
    from commands.permissions.modals import AutomationRuleModal

    async def build():
        new = AutomationRuleModal(Guild())
        edit = AutomationRuleModal(Guild(), editing=rule("x", [11, 13], remove=[LVL0], rid=4))
        return new, edit
    new, edit = run(build())
    assert len(new.children) == 4 and len(edit.children) == 5  # Discord allows 5
    assert "Right now:" in edit.children[0].content and "any of **lvl 1** or **lvl 3**" in edit.children[0].content
    _components(new), _components(edit)
    # editing prefills triggers and the options
    assert [r.id for r in edit.triggers.component.default_values] == [11, 13]


def test_options_prefill_from_the_rule():
    from commands.permissions.modals import AutomationRuleModal, OPTION_ALL, OPTION_UNDO

    async def build():
        return AutomationRuleModal(Guild(), draft=rule("x", [VERIFIED, LVL5], add=[IMAGES], match_all=True,
                                                         undo=True))
    m = run(build())
    assert {o.value for o in m.options.component.options if o.default} == {OPTION_ALL, OPTION_UNDO}


def test_problems_are_caught_before_saving():
    from commands.permissions.modals import rule_draft_problem
    base = {"trigger_role_ids": [11], "roles_to_add": [], "roles_to_remove": [], "match_all": False,
            "undo_when_unmatched": False}
    assert "at least one role" in rule_draft_problem(base, Guild())
    assert "both Add and Remove" in rule_draft_problem(dict(base, roles_to_add=[LVL0], roles_to_remove=[LVL0]), Guild())
    assert "undo itself" in rule_draft_problem(dict(base, roles_to_remove=[11]), Guild())
    assert rule_draft_problem(dict(base, roles_to_remove=[LVL0]), Guild()) is None


class Response:
    def __init__(self):
        self.sent, self.edited, self.modal = [], [], None

    async def send_message(self, content=None, **kw):
        self.sent.append((content, kw))

    async def edit_message(self, **kw):
        self.edited.append(kw)

    async def send_modal(self, modal):
        self.modal = modal


def test_preview_save_and_edit(monkeypatch):
    from commands.permissions import modals
    saved = []
    monkeypatch.setattr(modals.db, "save_role_rule",
                        lambda *a, **k: saved.append((a, k)) or {"action": "created", "id": 7})
    editing = rule("old", [11], remove=[LVL0], rid=4)
    draft = {"trigger_role_ids": [11, 13], "roles_to_add": [], "roles_to_remove": [LVL0],
             "match_all": False, "undo_when_unmatched": False}

    text = modals.rule_preview_text(Guild(), draft, editing)
    assert "any of <@&11> or <@&13>: remove <@&3>" in text and "Replacing" in text and "until you press Save" in text

    async def flow():
        view = modals.RulePreviewView(Guild(), editing, draft)
        it = types.SimpleNamespace(response=Response())
        await view.edit.callback(it)                 # Edit reopens the form with the draft
        assert isinstance(it.response.modal, modals.AutomationRuleModal)
        assert [r.id for r in it.response.modal.triggers.component.default_values] == [11, 13]
        await view.save.callback(it)
        return it
    it = run(flow())
    (args, kwargs), = saved
    assert args[0] == 9 and args[1] == "lvl 1/lvl 3 -lvl 0" and args[2] == [11, 13]
    assert kwargs["replaces_rule_id"] == 4
    assert "Saved" in it.response.edited[0]["content"]


def test_invalid_draft_offers_edit_but_not_save():
    from commands.permissions import modals

    async def build():
        return modals.RulePreviewView(Guild(), None, {}, can_save=False)
    view = run(build())
    assert view.save not in view.children and view.edit in view.children


# --- configure command --------------------------------------------------------

def _configure(monkeypatch, rules, trigger=None):
    from commands.permissions import automation_commands as ac
    monkeypatch.setattr(ac.db, "connection_pool", object())
    monkeypatch.setattr(ac.db, "get_role_rules", lambda gid, *a, **k: rules)
    it = types.SimpleNamespace(guild=Guild(), response=Response())
    group = ac.PermissionsAutomationGroup()
    run(group.configure.callback(group, it, trigger))
    return it.response


def test_configure_with_no_rules_opens_an_empty_form(monkeypatch):
    resp = _configure(monkeypatch, [])
    assert resp.modal and resp.modal.editing is None


def test_configure_shows_new_rule_plus_existing(monkeypatch):
    rules = [rule("a", [11], remove=[LVL0], rid=1), rule("b", [VERIFIED], add=[LVL0], rid=2)]
    resp = _configure(monkeypatch, rules)
    view = resp.sent[0][1]["view"]
    assert [o.value for o in view.select.options] == ["new", "1", "2"]
    assert view.select.options[1].description == "When a member has lvl 1: remove lvl 0."


def test_configure_with_a_trigger_role_jumps_to_its_only_rule(monkeypatch):
    rules = [rule("a", [11, 13], remove=[LVL0], rid=1), rule("b", [VERIFIED], add=[LVL0], rid=2)]
    resp = _configure(monkeypatch, rules, trigger=Role(13))
    assert resp.modal.editing["id"] == 1


def test_configure_with_an_unused_trigger_role_starts_a_rule_with_it(monkeypatch):
    resp = _configure(monkeypatch, [rule("b", [VERIFIED], add=[LVL0], rid=2)], trigger=Role(DONOR))
    assert resp.modal.editing is None
    assert [r.id for r in resp.modal.triggers.component.default_values] == [DONOR]


# --- combining ----------------------------------------------------------------

def test_saving_a_rule_that_matches_an_existing_one_offers_to_combine(monkeypatch):
    from commands.permissions import modals
    existing = rule("lvl", [11, 13], remove=[LVL0], rid=1)
    monkeypatch.setattr(modals.db, "get_role_rules", lambda gid, *a, **k: [existing])
    calls = []
    monkeypatch.setattr(modals.db, "combine_role_rules",
                        lambda *a, **k: calls.append((a, k)) or {"action": "created", "id": 2})

    async def flow():
        m = modals.AutomationRuleModal(Guild())
        m.draft = lambda: {"trigger_role_ids": [VERIFIED], "roles_to_add": [], "roles_to_remove": [LVL0],
                           "match_all": False, "undo_when_unmatched": False}
        it = types.SimpleNamespace(response=Response())
        await m.on_submit(it)
        content, kw = it.response.sent[0]
        assert "already does this" in content and "any of <@&11>, <@&13> or <@&1>" in content
        view = kw["view"]
        await view.save.callback(it)
        return it
    it = run(flow())
    (args, kwargs), = calls
    assert args[2] == [existing] and kwargs["extra_triggers"] == [VERIFIED]
    assert "Combined with `lvl`" in it.response.edited[0]["content"]


def test_all_or_undo_rules_are_not_offered_for_combining(monkeypatch):
    from utils.role_rules import same_effect_rule
    existing = rule("lvl", [11], remove=[LVL0], rid=1)
    draft = {"trigger_role_ids": [VERIFIED, LVL5], "roles_to_add": [], "roles_to_remove": [LVL0],
             "match_all": True, "undo_when_unmatched": False}
    assert same_effect_rule([existing], draft) is None
    assert same_effect_rule([existing], dict(draft, match_all=False)) is existing
    # editing a rule never offers to combine it with itself
    assert same_effect_rule([existing], dict(draft, match_all=False), exclude_id=1) is None


def test_list_offers_combine_only_when_there_is_something_to_combine(monkeypatch):
    from commands.permissions import automation_commands as ac

    class Followup:
        def __init__(self):
            self.sent = []

        async def send(self, **kw):
            self.sent.append(kw)

    def run_list(rules):
        monkeypatch.setattr(ac.db, "get_role_rules", lambda gid, *a, **k: rules)
        resp = types.SimpleNamespace(defer=lambda **k: asyncio.sleep(0))
        it = types.SimpleNamespace(guild=Guild(), response=resp, followup=Followup())
        group = ac.PermissionsAutomationGroup()
        run(group.list_rules.callback(group, it))
        return it.followup.sent

    two = [rule("a", [11], remove=[LVL0], rid=1), rule("b", [13], remove=[LVL0], rid=2)]
    assert isinstance(run_list(two)[-1].get("view"), ac.CombineRulesView)
    assert "view" not in run_list(two[:1])[-1]


def test_combine_button_previews_then_combines(monkeypatch):
    from commands.permissions import automation_commands as ac
    rules = [rule("a", [11], remove=[LVL0], rid=1), rule("b", [13], remove=[LVL0], rid=2),
             rule("v", [VERIFIED], add=[LVL0], rid=3)]
    monkeypatch.setattr(ac.db, "get_role_rules", lambda gid, *a, **k: rules)
    combined = []
    monkeypatch.setattr(ac.db, "combine_role_rules", lambda gid, name, rs: combined.append((name, rs)))

    async def flow():
        it = types.SimpleNamespace(guild=Guild(), response=Response())
        await ac.CombineRulesView().start.callback(it)
        content, kw = it.response.sent[0]
        assert "Combine 2 rules into 1" in content and "any of <@&11> or <@&13>: remove <@&3>" in content
        await kw["view"].confirm.callback(it)
        return it
    it = run(flow())
    (name, rs), = combined
    assert name == "lvl 1/lvl 3 -lvl 0" and [r["id"] for r in rs] == [1, 2]
    assert "Combined 2 rules into 1" in it.response.edited[0]["content"]
