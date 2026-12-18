"""Length-safe embeds (utils/embeds.py) and the reports built on them:
conditional bulk_check, the auto-role rule list, mirrored attachments.
Every embed produced must fit Discord's limits or the message is rejected."""
import asyncio
import os
import sys
import types

import discord
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils.embeds import add_attachment_links, build_line_report, pack_lines  # noqa: E402


def within_limits(embeds):
    assert 1 <= len(embeds) <= 10
    for e in embeds:
        assert len(e.title or "") <= 256 and len(e.description or "") <= 4096
        assert len(e.fields) <= 25
        assert all(len(f.name) <= 256 and len(f.value) <= 1024 for f in e.fields)
        assert len(e) <= 6000


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# --- helpers ---------------------------------------------------------------------------

def test_pack_lines_respects_limit_and_keeps_every_line():
    lines = [f"line {i} " + "x" * (i % 300) for i in range(200)]
    chunks = pack_lines(lines)
    assert all(len(c) <= 1000 for c in chunks)
    assert sum(c.count("\n") + 1 for c in chunks) == 200


def test_pack_lines_truncates_a_single_huge_line():
    assert len(pack_lines(["y" * 5000])[0]) == 1000


@pytest.mark.parametrize("n", [0, 1, 30, 400, 10000])
def test_build_line_report_within_limits(n):
    lines = ["<@123456789012345678> something about <@&123456789012345678> " + "z" * 40] * n
    embeds = build_line_report(lines, title="T" * 300, footer="F" * 3000, heading="H")
    within_limits(embeds)


def test_attachments_go_in_description_when_they_fit():
    e = discord.Embed(description="hi")
    add_attachment_links(e, [types.SimpleNamespace(filename="a.png", url="https://cdn/x")])
    assert "a.png" in e.description and not e.fields


def test_many_long_attachment_links_fit_in_one_field_with_count():
    e = discord.Embed(description="x" * 4000)
    atts = [types.SimpleNamespace(filename=f"photo_{i}.png",
                                  url="https://cdn.discordapp.com/attachments/1/2/f.png?ex=" + "a" * 200)
            for i in range(10)]
    add_attachment_links(e, atts)
    within_limits([e])
    assert e.fields[0].name == "📎 Attachments" and "more attachment(s)" in e.fields[0].value


# --- auto-role rule list -------------------------------------------------------------------

class Resp:
    async def defer(self, **k):
        pass


class Followup:
    def __init__(self):
        self.embeds = []

    async def send(self, content=None, embed=None, ephemeral=None, **k):
        self.embeds.append(embed)


def test_rule_list_with_40_rules_fits(monkeypatch):
    import commands.permissions.automation_commands as ac
    rules = [{"rule_name": f"Rule {i}", "trigger_role_id": 1000 + i,
              "roles_to_add": [2000 + j for j in range(5)], "roles_to_remove": [3000 + j for j in range(5)]}
             for i in range(40)]
    monkeypatch.setattr(ac.db, "get_role_rules", lambda gid, *a, **k: rules)
    guild = types.SimpleNamespace(id=1, get_role=lambda rid: None)
    it = types.SimpleNamespace(guild=guild, response=Resp(), followup=Followup())
    run(ac.PermissionsAutomationGroup().list_rules.callback(ac.PermissionsAutomationGroup(), it))
    within_limits(it.followup.embeds)
    text = "".join(f.value for e in it.followup.embeds for f in e.fields)
    assert all(f"Rule {i}" in text for i in range(40))


# --- conditional bulk_check ----------------------------------------------------------------

COND, BLOCK, DEFER = 50, 51, 52


class Role:
    def __init__(self, rid, name):
        self.id, self.name, self.mention = rid, name, f"<@&{rid}>"


class Member:
    def __init__(self, mid, roles, guild):
        self.id, self.bot, self.mention = mid, False, f"<@{mid}>"
        self.roles = [guild.roles[r] for r in roles]
        self.calls = []

    async def add_roles(self, role, reason=None):
        self.calls.append(("add", role.id))

    async def remove_roles(self, role, reason=None):
        self.calls.append(("remove", role.id))


class Guild:
    def __init__(self):
        self.id = 1
        self.roles = {r: Role(r, n) for r, n in ((COND, "cond"), (BLOCK, "block"), (DEFER, "defer"))}
        self.members = []

    def get_role(self, rid):
        return self.roles.get(rid)

    async def fetch_members(self, limit=None):
        for m in self.members:
            yield m


@pytest.fixture
def cond(monkeypatch):
    import commands.permissions.conditional_commands as cc
    calls = {"unmark": []}
    monkeypatch.setattr(cc.db, "get_all_conditional_role_configs", lambda gid: [
        {"role_id": COND, "blocking_role_ids": [BLOCK], "deferral_role_ids": [DEFER]}])
    monkeypatch.setattr(cc.db, "get_conditional_role_overrides", lambda gid: [{"user_id": 4, "role_id": COND}])
    monkeypatch.setattr(cc.db, "get_conditional_role_eligible_users", lambda gid, rid: [{"user_id": 3}])
    monkeypatch.setattr(cc.db, "unmark_conditional_role_eligible", lambda g, u, r: calls["unmark"].append(u))

    def forbidden(*a, **k):
        raise AssertionError("per-member query called")
    monkeypatch.setattr(cc.db, "has_conditional_role_override", forbidden)
    monkeypatch.setattr(cc.db, "get_conditional_role_eligibility", forbidden)
    return cc, calls


def _server():
    g = Guild()
    blocked = Member(1, [COND, BLOCK], g)    # remove (blocking)
    deferred = Member(2, [COND, DEFER], g)   # remove (deferral)
    ready = Member(3, [], g)                 # eligible, deferral cleared: grant
    override = Member(4, [BLOCK], g)         # override: grant despite blocking
    fine = Member(5, [COND], g)              # untouched
    g.members = [blocked, deferred, ready, override, fine]
    return g, blocked, deferred, ready, override, fine


def _bulk(cc, guild, dry_run):
    it = types.SimpleNamespace(guild=guild, response=Resp(), followup=Followup())
    grp = cc.PermissionsConditionalGroup()
    run(grp.bulk_check.callback(grp, it, dry_run=dry_run))
    return it.followup.embeds


def test_bulk_check_dry_run_reports_without_changes(cond):
    cc, calls = cond
    g, *members = _server()
    embeds = _bulk(cc, g, True)
    within_limits(embeds)
    assert all(m.calls == [] for m in members) and calls["unmark"] == []
    assert "Would remove 2, grant 2" in embeds[-1].footer.text


def test_bulk_check_applies_same_decisions(cond):
    cc, calls = cond
    g, blocked, deferred, ready, override, fine = _server()
    embeds = _bulk(cc, g, False)
    assert blocked.calls == [("remove", COND)] and deferred.calls == [("remove", COND)]
    assert ready.calls == [("add", COND)] and override.calls == [("add", COND)]
    assert fine.calls == []
    assert sorted(calls["unmark"]) == [1, 3, 4]  # deferral removal keeps eligibility
    assert "Removed 2, granted 2." in embeds[-1].footer.text


def test_bulk_check_large_report_fits(cond):
    cc, _ = cond
    g = Guild()
    g.members = [Member(i, [COND, BLOCK], g) for i in range(10, 600)]
    within_limits(_bulk(cc, g, True))
