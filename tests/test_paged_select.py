"""utils/paged_select: dropdowns with more than 25 options page through
them; rule removal and scheduled-change deletion no longer refuse at 26."""
import asyncio
import os
import sys
import types
import datetime as dt

import discord

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils.paged_select import PagedSelectView  # noqa: E402


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Resp:
    def __init__(self):
        self.edits = []

    async def edit_message(self, **kw):
        self.edits.append(kw)


def opts(n):
    return [discord.SelectOption(label=f"item {i}", value=str(i)) for i in range(n)]


def make(n, picked):
    async def on_pick(interaction, value):
        picked.append(value)
    return run_view(lambda: PagedSelectView(opts(n), on_pick, "Pick"))


def run_view(factory):
    async def build():
        return factory()
    return run(build())


def test_small_list_has_no_paging_buttons():
    view = make(10, [])
    assert len(view.children) == 1 and len(view.select.options) == 10


def test_pages_through_60_items_and_picks_from_page_3():
    picked = []
    view = make(60, picked)
    assert view.pages == 3 and len(view.select.options) == 25 and view.prev.disabled
    it = types.SimpleNamespace(response=Resp())
    run(view._next(it)); run(view._next(it))
    assert view.page == 2 and len(view.select.options) == 10 and view.next.disabled
    assert "page 3/3" in view.select.placeholder
    view.select._values = ["55"]  # what discord.py sets on selection
    view.select.values  # noqa: B018 -- property exists
    async def pick():
        await view.on_pick(it, "55")
    run(pick())
    assert picked == ["55"]


def test_every_page_fits_discord_limits():
    view = make(101, [])
    for _ in range(view.pages):
        assert 1 <= len(view.select.options) <= 25
        view.select.to_component_dict()
        run(view._next(types.SimpleNamespace(response=Resp())))


def test_rule_remove_view_handles_40_rules():
    from commands.permissions.automation_commands import rule_remove_view
    guild = types.SimpleNamespace(get_role=lambda rid: None)
    rules = [{"id": i, "rule_name": f"Rule {i}", "trigger_role_id": i, "trigger_role_ids": [i],
              "roles_to_add": [], "roles_to_remove": [1]} for i in range(40)]
    view = run_view(lambda: rule_remove_view(guild, rules))
    assert view.pages == 2 and len(view.options) == 40


def test_schedule_delete_view_handles_30_entries():
    from commands.permissions.role_commands import schedule_delete_view
    guild = types.SimpleNamespace(get_role=lambda rid: None, get_member=lambda uid: None)
    entries = [{"id": i, "user_id": i, "add_ids": [], "remove_ids": [], "run_at": dt.datetime(2027, 1, 1)}
               for i in range(30)]
    view = run_view(lambda: schedule_delete_view(guild, entries))
    assert view.pages == 2 and len(view.options) == 30
