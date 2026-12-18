"""Auto-role rules: the shared plan ("remove wins"), the rule engine's apply
step, the daily sweep, and check_all's length-safe report.

Rules mirror the production server (Dec 2026): Verified adds lvl 0 and
removes unverified; each level rule removes lvl 0; Bitch Boy removes
unverified. The level roles are given by another bot, one at a time.
"""
import asyncio
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils.role_rules import plan_role_changes  # noqa: E402

VERIFIED, UNVERIFIED, LVL0, BITCH_BOY = 1, 2, 3, 4
LEVELS = {"lvl 1": 11, "lvl 3": 13, "lvl 5": 15, "lvl 10": 20, "lvl 25": 35,
          "lvl 50": 60, "lvl 75": 85, "lvl 100+": 110}


def rule(name, trigger, add=(), remove=()):
    return {"rule_name": name, "trigger_role_id": trigger,
            "roles_to_add": list(add), "roles_to_remove": list(remove)}


RULES = ([rule("Verified", VERIFIED, add=[LVL0], remove=[UNVERIFIED]),
          rule("Bitch Boy", BITCH_BOY, remove=[UNVERIFIED])]
         + [rule(n.title().replace(" ", ""), rid, remove=[LVL0]) for n, rid in LEVELS.items()])


# --- the plan -----------------------------------------------------------------

def test_newly_verified_member_gets_base_level_and_loses_unverified():
    plan = plan_role_changes(RULES, {VERIFIED, UNVERIFIED})
    assert plan.to_add == {LVL0} and plan.to_remove == {UNVERIFIED}
    assert plan.reason[LVL0] == "Verified"


@pytest.mark.parametrize("level", list(LEVELS.values()))
def test_levelled_up_member_without_lvl0_is_compliant(level):
    # The 270 production members check_all used to flag.
    assert plan_role_changes(RULES, {VERIFIED, level}).empty


def test_levelled_up_member_still_holding_lvl0_loses_it():
    # What a level-up missed while the bot was down looks like.
    plan = plan_role_changes(RULES, {VERIFIED, LVL0, LEVELS["lvl 5"]})
    assert plan.to_add == set() and plan.to_remove == {LVL0}
    assert plan.reason[LVL0] == "Lvl5"


def test_member_who_loses_their_level_gets_base_level_back():
    assert plan_role_changes(RULES, {VERIFIED}).to_add == {LVL0}


def test_unverified_newcomer_is_left_alone():
    assert plan_role_changes(RULES, {UNVERIFIED}).empty


def test_compliant_verified_member_is_left_alone():
    assert plan_role_changes(RULES, {VERIFIED, LVL0}).empty


def test_remove_wins_regardless_of_rule_order():
    for rules in (RULES, list(reversed(RULES))):
        assert plan_role_changes(rules, {VERIFIED, LEVELS["lvl 3"]}).empty


def test_works_without_any_level_naming():
    # Arbitrary names/ids: precedence alone decides.
    rules = [rule("A", 100, add=[200]), rule("B", 300, remove=[200])]
    assert plan_role_changes(rules, {100}).to_add == {200}
    assert plan_role_changes(rules, {100, 300}).empty
    assert plan_role_changes(rules, {100, 300, 200}).to_remove == {200}


def test_no_rules_no_changes():
    assert plan_role_changes([], {VERIFIED}).empty


# --- check_all's report ---------------------------------------------------------

def _limits_ok(embeds):
    assert 1 <= len(embeds) <= 10
    for e in embeds:
        assert len(e.fields) <= 25
        assert all(len(f.value) <= 1024 and len(f.name) <= 256 for f in e.fields)
        assert len(e) <= 6000


def test_report_all_clear():
    from commands.permissions.automation_commands import build_compliance_embeds
    embeds = build_compliance_embeds([], 370)
    _limits_ok(embeds)
    assert embeds[0].fields[0].name == "✅ All Clear"
    assert "370 member(s) checked" in embeds[0].footer.text


@pytest.mark.parametrize("count", [1, 12, 270, 5000])
def test_report_never_exceeds_discord_limits(count):
    from commands.permissions.automation_commands import build_compliance_embeds
    line = "<@123456789012345678> missing <@&123456789012345678> (rule: Verified)"
    embeds = build_compliance_embeds([line] * count, 370)
    _limits_ok(embeds)
    assert f"Issues Found ({count})" in embeds[0].fields[0].name
    shown = sum(f.value.count("<@1") for e in embeds for f in e.fields)
    more = [f.value for e in embeds for f in e.fields if f.name == "..."]
    hidden = int(more[0].split()[1]) if more else 0
    assert shown + hidden == count


# --- applying the plan -------------------------------------------------------------

class FakeRole:
    def __init__(self, rid, name):
        self.id, self.name = rid, name


class FakeGuild:
    def __init__(self):
        names = {VERIFIED: "verified", UNVERIFIED: "unverified", LVL0: "lvl 0", BITCH_BOY: "bitch boy",
                 **{rid: n for n, rid in LEVELS.items()}}
        self.id, self.name = 1, "Test guild"
        self.roles = {rid: FakeRole(rid, n) for rid, n in names.items()}
        self.members = []

    def get_role(self, rid):
        return self.roles.get(rid)

    async def fetch_member(self, mid):
        return next(m for m in self.members if m.id == mid)


class FakeMember:
    def __init__(self, guild, mid, role_ids, bot=False):
        self.guild, self.id, self.bot = guild, mid, bot
        self.display_name = f"m{mid}"
        self.roles = [guild.get_role(r) for r in role_ids]
        self.calls = []
        guild.members.append(self)

    async def add_roles(self, *roles, reason=None):
        self.calls.append(("add", sorted(r.id for r in roles)))
        self.roles += list(roles)

    async def remove_roles(self, *roles, reason=None):
        self.calls.append(("remove", sorted(r.id for r in roles)))
        self.roles = [r for r in self.roles if r not in roles]


@pytest.fixture
def tasks(monkeypatch):
    import core.tasks as tasks
    monkeypatch.setattr(tasks.db, "get_role_rules", lambda gid, *a, **k: RULES)
    monkeypatch.setattr(tasks.db, "get_guild_setting", lambda gid, name, default=None: default)
    async def nosleep(*a, **k):
        return None
    monkeypatch.setattr(tasks.asyncio, "sleep", nosleep)
    return tasks


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_apply_removes_then_adds_in_one_call_each(tasks):
    g = FakeGuild()
    m = FakeMember(g, 1, [VERIFIED, UNVERIFIED])
    assert run(tasks.apply_role_rules(m)) is True
    assert m.calls == [("remove", [UNVERIFIED]), ("add", [LVL0])]


def test_apply_leaves_levelled_member_alone(tasks):
    g = FakeGuild()
    m = FakeMember(g, 1, [VERIFIED, LEVELS["lvl 10"]])
    assert run(tasks.apply_role_rules(m)) is False
    assert m.calls == []


def test_apply_skips_bots(tasks):
    g = FakeGuild()
    m = FakeMember(g, 1, [VERIFIED], bot=True)
    assert run(tasks.apply_role_rules(m)) is False and m.calls == []


def test_handler_ignores_non_role_updates(tasks):
    g = FakeGuild()
    m = FakeMember(g, 1, [VERIFIED])  # would get lvl 0 if handled
    run(tasks.handle_verified_role_logic(m, m))
    assert m.calls == []


def test_handler_on_level_up_removes_lvl0(tasks):
    g = FakeGuild()
    before = types.SimpleNamespace(roles=[g.get_role(VERIFIED), g.get_role(LVL0)])
    m = FakeMember(g, 1, [VERIFIED, LVL0, LEVELS["lvl 1"]])
    run(tasks.handle_verified_role_logic(before, m))
    assert m.calls == [("remove", [LVL0])]


def test_handler_on_level_loss_restores_lvl0(tasks):
    g = FakeGuild()
    before = types.SimpleNamespace(roles=[g.get_role(VERIFIED), g.get_role(LEVELS["lvl 1"])])
    m = FakeMember(g, 1, [VERIFIED])
    run(tasks.handle_verified_role_logic(before, m))
    assert m.calls == [("add", [LVL0])]


def test_daily_sweep_fixes_only_noncompliant_members(tasks):
    g = FakeGuild()
    ok = [FakeMember(g, i, [VERIFIED, LEVELS["lvl 5"]]) for i in range(10)]
    missed = FakeMember(g, 99, [VERIFIED, LVL0, LEVELS["lvl 3"]])
    bot = FakeMember(g, 100, [VERIFIED], bot=True)
    assert run(tasks._check_verified_roles_for_guild(g)) == 1
    assert missed.calls == [("remove", [LVL0])]
    assert all(m.calls == [] for m in ok) and bot.calls == []


# --- /permissions automation apply_all ---------------------------------------------

class FakeFollowup:
    def __init__(self):
        self.embeds = []

    async def send(self, embed=None, ephemeral=None, **kw):
        self.embeds.append(embed)


class FakeResponse:
    async def defer(self, **kw):
        pass


def _interaction(guild):
    return types.SimpleNamespace(guild=guild, user="admin", response=FakeResponse(), followup=FakeFollowup())


def _server(tasks):
    for cls in (FakeMember,):
        cls.mention = property(lambda self: f"<@{self.id}>")
    g = FakeGuild()
    ok = [FakeMember(g, i, [VERIFIED, LEVELS["lvl 5"]]) for i in range(5)]
    missed = FakeMember(g, 99, [VERIFIED, LVL0, LEVELS["lvl 3"]])
    newbie = FakeMember(g, 98, [VERIFIED, UNVERIFIED])
    return g, ok, missed, newbie


def _apply_all(tasks, monkeypatch, guild, dry_run):
    import commands.permissions.automation_commands as ac
    monkeypatch.setattr(ac.db, "get_role_rules", lambda gid, *a, **k: RULES)
    async def nosleep(*a, **k):
        return None
    monkeypatch.setattr(ac.asyncio, "sleep", nosleep)
    inter = _interaction(guild)
    run(ac.PermissionsAutomationGroup().apply_all.callback(ac.PermissionsAutomationGroup(), inter, dry_run=dry_run))
    return inter.followup.embeds


def test_apply_all_dry_run_reports_and_changes_nothing(tasks, monkeypatch):
    g, ok, missed, newbie = _server(tasks)
    embeds = _apply_all(tasks, monkeypatch, g, dry_run=True)
    assert all(m.calls == [] for m in g.members)
    assert "DRY RUN" in embeds[0].title
    assert "Would change (3)" in embeds[0].fields[0].name  # missed: -lvl0; newbie: +lvl0, -unverified
    assert "7 member(s) checked, 2 would change" in embeds[-1].footer.text


def test_apply_all_fixes_only_out_of_line_members(tasks, monkeypatch):
    g, ok, missed, newbie = _server(tasks)
    embeds = _apply_all(tasks, monkeypatch, g, dry_run=False)
    assert missed.calls == [("remove", [LVL0])]
    assert newbie.calls == [("remove", [UNVERIFIED]), ("add", [LVL0])]
    assert all(m.calls == [] for m in ok)
    assert "2 changed" in embeds[-1].footer.text
    # a second run finds nothing left to do
    for m in g.members:
        m.calls = []
    embeds = _apply_all(tasks, monkeypatch, g, dry_run=False)
    assert all(m.calls == [] for m in g.members)
    assert embeds[0].fields[0].name == "✅ All Clear"
