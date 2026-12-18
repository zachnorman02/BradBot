"""utils/interaction_errors: unhandled interaction errors get an ephemeral
reply (followup when already deferred) and are logged; nothing hangs."""
import asyncio
import os
import sys
import types

import discord
from discord import app_commands

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from utils import interaction_errors as ie  # noqa: E402


class FakeResponse:
    def __init__(self, done=False):
        self.done = done
        self.sent = []

    def is_done(self):
        return self.done

    async def send_message(self, content, ephemeral=None):
        self.sent.append((content, ephemeral))
        self.done = True


class FakeFollowup:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    async def send(self, content, ephemeral=None):
        if self.fail:
            raise discord.NotFound(types.SimpleNamespace(status=404, reason="x"), "Unknown interaction")
        self.sent.append((content, ephemeral))


def interaction(deferred=False, followup_fails=False):
    return types.SimpleNamespace(response=FakeResponse(deferred), followup=FakeFollowup(followup_fails),
                                 user=types.SimpleNamespace(id=1), command=None)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_deferred_command_gets_followup_not_hang():
    it = interaction(deferred=True)
    err = app_commands.CommandInvokeError(types.SimpleNamespace(qualified_name="x", name="x"), ValueError("boom"))
    err.__cause__ = ValueError("boom")
    run(ie.report_interaction_error(it, err, "/permissions automation check_all"))
    assert it.followup.sent and it.followup.sent[0][1] is True
    assert "Something went wrong" in it.followup.sent[0][0] and "ValueError: boom" in it.followup.sent[0][0]


def test_undeferred_error_uses_initial_response():
    it = interaction(deferred=False)
    run(ie.report_interaction_error(it, RuntimeError("bad"), "modal X"))
    assert it.response.sent and it.response.sent[0][1] is True and not it.followup.sent


def test_check_failure_already_answered_stays_quiet():
    it = interaction(deferred=True)
    run(ie.report_interaction_error(it, app_commands.CheckFailure("nope"), "/x"))
    assert not it.followup.sent and not it.response.sent


def test_check_failure_unanswered_gets_a_reply():
    it = interaction(deferred=False)
    run(ie.report_interaction_error(it, app_commands.CheckFailure("nope"), "/x"))
    assert "can't use this" in it.response.sent[0][0]


def test_failure_to_reply_is_swallowed():
    it = interaction(deferred=True, followup_fails=True)
    run(ie.report_interaction_error(it, RuntimeError("bad"), "/x"))  # must not raise


def test_long_errors_are_truncated():
    it = interaction(deferred=True)
    run(ie.report_interaction_error(it, RuntimeError("x" * 5000), "/x"))
    assert len(it.followup.sent[0][0]) < 300


def test_install_covers_commands_modals_and_views():
    client = discord.Client(intents=discord.Intents.none())
    tree = app_commands.CommandTree(client)
    original_modal, original_view = discord.ui.Modal.on_error, discord.ui.view.BaseView.on_error
    try:
        ie.install(tree)
        assert tree.on_error.__name__ == "_on_app_command_error"
        assert discord.ui.Modal.on_error.__name__ == "_modal_on_error"
        assert discord.ui.View.on_error.__name__ == "_view_on_error"
        assert discord.ui.LayoutView.on_error.__name__ == "_view_on_error"
    finally:
        discord.ui.Modal.on_error = original_modal
        discord.ui.view.BaseView.on_error = original_view
