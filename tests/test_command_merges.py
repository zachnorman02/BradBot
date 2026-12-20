"""The command-count reduction: which commands exist, who sees them, and the
merged commands' new paths (verify check roles, verify settings show,
poll manage, birthday set for others, alarm cancel, counting next_number,
conditional role details).
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
from discord import app_commands

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run(coro):
    return asyncio.run(coro)


def tree():
    from commands.registry import register_all
    t = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
    register_all(t)
    return t


def leaves(command, path=()):
    if isinstance(command, app_commands.Group):
        for sub in command.commands:
            yield from leaves(sub, path + (command.name,))
    else:
        yield " ".join(path + (command.name,)), command


def all_leaves():
    for top in tree().get_commands():
        if isinstance(top, (app_commands.Group, app_commands.Command)):
            yield from leaves(top)


REMOVED = {
    "permissions conditional remove_config", "permissions conditional list_eligible",
    "permissions conditional revoke", "permissions conditional check", "permissions conditional set_override",
    "permissions conditional list_overrides", "permissions conditional grant",
    "permissions automation check_all", "permissions role schedule_delete", "alarm cancel",
    "permissions channel restriction_apply", "admin tools mirror_list", "admin ops command_toggle",
    "admin config counting_set_number", "admin booster list_users", "voice show_tts_options",
    "voice filter_voices", "permissions deny check", "verify status", "verify clear", "verify departed_roles",
    "poll close", "poll reopen", "poll refresh", "poll toggle_show_responses",
    "birthday view", "birthday month", "birthday age", "birthday set_for", "utility refresh_cookies",
}
ADDED = {"permissions conditional member", "poll manage", "voice tts_options", "admin ops refresh_cookies"}


def test_command_inventory():
    names = {name for name, _ in all_leaves()}
    assert len(names) == 84
    assert not names & REMOVED
    assert ADDED <= names
    assert "verify check" in names  # ticket mods keep it


def test_who_sees_what():
    tops = {c.name: c for c in tree().get_commands() if isinstance(c, (app_commands.Group, app_commands.Command))}
    assert tops["permissions"].default_permissions == discord.Permissions(manage_roles=True)
    assert tops["emoji"].default_permissions == discord.Permissions(manage_emojis_and_stickers=True)
    assert tops["admin"].default_permissions == discord.Permissions(administrator=True)
    assert tops["verify"].default_permissions is None  # /verify check must stay reachable for ticket mods
    visible = sum(1 for top in tops.values() if not (top.default_permissions and top.default_permissions.value)
                  for _ in leaves(top))
    assert visible == 36


def test_every_command_fits_discord_limits():
    for top in tree().get_commands():
        if isinstance(top, app_commands.Group):
            assert len(top.commands) <= 25
    for name, cmd in all_leaves():
        assert 1 <= len(cmd.description) <= 100, name
        assert len(cmd.parameters) <= 25, name
        for p in cmd.parameters:
            assert len(p.description) <= 100, (name, p.name)


# --- /verify check access ---------------------------------------------------

class Member:
    def __init__(self, role_ids=(), admin=False):
        self.id = 50
        self.roles = [SimpleNamespace(id=r) for r in role_ids]
        self.guild_permissions = discord.Permissions(administrator=admin)


def test_verify_check_is_open_until_roles_are_picked(monkeypatch):
    import utils.guild_roles as gr
    store = {}
    monkeypatch.setattr(gr.db, "get_guild_setting", lambda g, k, d=None: store.get(k, d))
    monkeypatch.setattr(gr.db, "set_guild_setting", lambda g, k, v: store.__setitem__(k, v))
    assert gr.can_use_verify_check(Member(), 1)                 # nobody picked: everyone, as before
    gr.set_verify_check_role_ids(1, [77])                        # pick Ticket Mod
    assert gr.can_use_verify_check(Member([77]), 1)
    assert not gr.can_use_verify_check(Member([5]), 1)
    assert gr.can_use_verify_check(Member(admin=True), 1)       # admins always


def _verify_interaction(member):
    return SimpleNamespace(guild=SimpleNamespace(id=1, name="g"), user=member,
                           response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(),
                                                    is_done=lambda: False, send_modal=AsyncMock()),
                           followup=SimpleNamespace(send=AsyncMock()))


def test_verify_check_refuses_members_without_a_picked_role(monkeypatch):
    from commands.verification import commands as vc
    monkeypatch.setattr(vc, "can_use_verify_check", lambda m, g: False)
    monkeypatch.setattr(vc, "is_bot_owner", AsyncMock(return_value=False))
    looked_up = []
    monkeypatch.setattr(vc.db, "get_rules_agreement_messages", lambda g: looked_up.append(g) or [])
    it = _verify_interaction(Member())
    group = vc.RulesAgreementGroup()
    run(group.get_command("check").callback(group, it, SimpleNamespace(id=9)))
    assert looked_up == [] and "role that can use this" in it.response.send_message.call_args[0][0]


def test_verify_settings_form_has_the_check_roles_picker():
    from commands.verification.modals import VerifySettingsModal
    ticket = discord.Object(id=77, type=discord.Role)
    guild = SimpleNamespace(id=1, get_role=lambda rid: ticket if rid == 77 else None)

    async def build():
        return VerifySettingsModal(guild, None, False, False, [], current_check_role_ids=[77])
    modal = run(build())
    assert len(modal.children) == 5
    assert [r.id for r in modal.check_roles.component.default_values] == [77]


def test_verify_settings_show_is_for_everyone_but_changes_need_admin(monkeypatch):
    from commands.verification import commands as vc
    monkeypatch.setattr(vc, "has_permission_or_owner", AsyncMock(return_value=False))
    monkeypatch.setattr(vc.db, "get_rules_agreement_messages", lambda g: [])
    monkeypatch.setattr(vc.db, "get_guild_setting", lambda g, k, d=None: d)
    monkeypatch.setattr(vc, "get_verified_role", lambda g: None)
    monkeypatch.setattr(vc, "get_verify_check_role_ids", lambda g: [])
    group = vc.RulesAgreementGroup()
    it = _verify_interaction(Member())
    run(group.get_command("settings").callback(group, it, show=False))
    assert "Only admins" in it.response.send_message.call_args[0][0]
    # Nothing tracked yet: the setup still shows (who can use /verify check
    # included), just without the Stop tracking button.
    it = _verify_interaction(Member())
    it.guild.get_role = lambda rid: None
    run(group.get_command("settings").callback(group, it, show=True))
    kwargs = it.response.send_message.call_args.kwargs
    fields = {f.name: f.value for f in kwargs["embed"].fields}
    assert "No rules messages are tracked yet" in kwargs["embed"].description
    assert fields["🔎 Who Can Use /verify check"] == "Everyone" and kwargs["view"] is None


def test_departed_roles_button_is_admin_only(monkeypatch):
    from commands.verification import views
    monkeypatch.setattr(views, "has_permission_or_owner", AsyncMock(return_value=False))

    async def flow():
        view = views.RulesCheckView(SimpleNamespace(id=9, mention="<@9>"))
        it = _verify_interaction(Member())
        await view.departed.callback(it)
        return it
    it = run(flow())
    assert it.response.send_message.call_args[0][0] == "❌ Admins only."


# --- /poll manage ------------------------------------------------------------

POLL = {"id": 3, "guild_id": 1, "creator_id": 50, "question": "Pizza?", "is_active": True,
        "show_responses": False, "message_id": None, "channel_id": 4}


def test_poll_manage_is_for_the_creator_or_manage_messages(monkeypatch):
    from commands.poll import commands as pc, manage
    monkeypatch.setattr(pc.db, "connection_pool", object())
    monkeypatch.setattr(pc.db, "get_poll", lambda pid: dict(POLL))
    monkeypatch.setattr(manage, "has_permission_or_owner", AsyncMock(return_value=False))
    group = pc.PollGroup()
    creator = _verify_interaction(Member())
    run(group.get_command("manage").callback(group, creator, 3))
    assert isinstance(creator.response.send_message.call_args.kwargs["view"], manage.PollManageView)
    other = _verify_interaction(SimpleNamespace(id=51))
    run(group.get_command("manage").callback(group, other, 3))
    assert "Only the poll's creator" in other.response.send_message.call_args[0][0]


def test_poll_manage_close_button(monkeypatch):
    from commands.poll import manage
    state = dict(POLL)
    monkeypatch.setattr(manage.db, "get_poll", lambda pid: dict(state))
    monkeypatch.setattr(manage.db, "close_poll", lambda pid: state.update(is_active=False))
    edits = []

    async def flow():
        view = manage.PollManageView(3, state)
        assert view.close in view.children and view.reopen not in view.children
        it = _verify_interaction(Member())
        it.edit_original_response = AsyncMock(side_effect=lambda **k: edits.append(k))
        await view.close.callback(it)
    run(flow())
    assert "has been closed" in edits[0]["content"] and "Status: closed" in edits[0]["content"]
    assert edits[0]["view"].reopen in edits[0]["view"].children


# --- birthday, alarm, counting -----------------------------------------------

def test_setting_someone_elses_birthday_needs_manage_server(monkeypatch):
    from commands.birthday import commands as bc
    monkeypatch.setattr(bc, "has_permission_or_owner", AsyncMock(return_value=False))
    saved = []
    monkeypatch.setattr(bc.db, "set_birthday", lambda *a: saved.append(a))
    group = bc.BirthdayGroup()
    it = _verify_interaction(Member())
    run(group.get_command("set").callback(group, it, None, 5, 3, SimpleNamespace(id=99, mention="<@99>")))
    assert saved == []
    run(group.get_command("set").callback(group, it, None, 5, 3, None))    # your own: fine
    assert saved == [(1, 50, None, 5, 3)]


def test_cancel_alarms_only_touches_this_guilds_alarms(monkeypatch):
    from commands.alarm import commands as ac
    monkeypatch.setattr(ac.db, "get_alarms_for_guild", lambda g: [("a1",), ("a2",)])
    deleted = []
    monkeypatch.setattr(ac.db, "delete_alarm", lambda aid: deleted.append(aid))
    task = SimpleNamespace(cancel=lambda: deleted.append("task a1"))
    monkeypatch.setitem(ac.ALARM_TASKS, "a1", task)
    assert ac.cancel_alarms(1, ["a1", "zzz"]) == 1
    assert deleted == ["task a1", "a1"]


def test_counting_next_number(monkeypatch):
    from commands.admin import config_commands as cc
    monkeypatch.setattr(cc.db, "get_counting_config", lambda g: {"channel_id": 1})
    numbers = []
    monkeypatch.setattr(cc.db, "set_counting_number", lambda g, n: numbers.append(n))
    sent = []
    monkeypatch.setattr(cc, "send_success", AsyncMock(side_effect=lambda i, m: sent.append(m)))
    group = cc.AdminConfigGroup()
    run(group.get_command("counting_config").callback(group, _verify_interaction(Member()), next_number=42))
    assert numbers == [42] and "42" in sent[0]


# --- conditional role details ----------------------------------------------------

def test_conditional_role_remove_asks_first(monkeypatch):
    from commands.permissions import views, conditional_actions
    removed = []
    monkeypatch.setattr(conditional_actions.db, "get_conditional_role_config", lambda g, r: {"blocking_role_ids": []})
    monkeypatch.setattr(conditional_actions.db, "remove_conditional_role_config", lambda g, r: removed.append(r))
    guild = SimpleNamespace(id=1, get_role=lambda rid: None)

    async def flow():
        view = views.ConditionalRoleDetailView(guild, 7)
        it = _verify_interaction(Member())
        it.response.edit_message = AsyncMock()
        await view.remove.callback(it)
        confirm_view = it.response.edit_message.call_args.kwargs["view"]
        assert removed == [] and confirm_view.confirm_remove in confirm_view.children
        await confirm_view.confirm_remove.callback(it)
        return it
    it = run(flow())
    assert removed == [7] and "Removed" in it.response.edit_message.call_args.kwargs["content"]
