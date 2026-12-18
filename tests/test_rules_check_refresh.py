"""Unit tests for /verify check's refresh button -- reactions can change
after the embed is sent, so the button re-fetches live state via
build_rules_check_embed instead of leaving the user stuck with a stale
snapshot.

No pytest-asyncio dependency, same pattern as the rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands.verification.views import RulesCheckView
import commands.verification.helpers as helpers


def _run(coro):
    return asyncio.run(coro)


def _reaction(emoji, users):
    async def users_gen():
        for u in users:
            yield u
    return SimpleNamespace(emoji=emoji, users=users_gen)


def _interaction(guild):
    response = SimpleNamespace(defer=AsyncMock(), is_done=lambda: True)
    return SimpleNamespace(guild=guild, response=response, edit_original_response=AsyncMock())


def test_refresh_rebuilds_the_embed_with_live_reaction_state():
    user = SimpleNamespace(id=1, mention="<@1>")
    message = SimpleNamespace(reactions=[_reaction("✅", [user])], jump_url="http://x")
    channel = SimpleNamespace(fetch_message=AsyncMock(return_value=message))
    guild = SimpleNamespace(id=1, get_channel=lambda cid: channel)
    interaction = _interaction(guild)

    with patch.object(helpers.db, "get_rules_agreement_messages", return_value=[{"channel_id": 2, "message_id": 3, "jump_url": "http://x"}]), \
         patch.object(helpers.db, "get_rules_agreement_log_for_user", return_value={}):
        view = RulesCheckView(user)
        _run(view.refresh.callback(interaction))
        interaction.response.defer.assert_called_once()
        kwargs = interaction.edit_original_response.call_args[1]
        assert kwargs["view"] is view
        assert "1/1" in kwargs["embed"].description


def test_refresh_still_shows_agreed_after_verify_cleanup_removes_the_reaction():
    """The whole point of rules_agreement_log: cleanup-on-verify strips the
    live reaction, but a refresh afterward should still show agreed."""
    user = SimpleNamespace(id=1, mention="<@1>")
    message = SimpleNamespace(reactions=[], jump_url="http://x")
    channel = SimpleNamespace(fetch_message=AsyncMock(return_value=message))
    guild = SimpleNamespace(id=1, get_channel=lambda cid: channel)
    interaction = _interaction(guild)

    with patch.object(helpers.db, "get_rules_agreement_messages", return_value=[{"channel_id": 2, "message_id": 3, "jump_url": "http://x"}]), \
         patch.object(helpers.db, "get_rules_agreement_log_for_user", return_value={3: None}):
        view = RulesCheckView(user)
        _run(view.refresh.callback(interaction))
        kwargs = interaction.edit_original_response.call_args[1]
        assert "1/1" in kwargs["embed"].description
        assert "reaction removed after verification" in kwargs["embed"].fields[0].value


def test_refresh_shows_left_status_instead_of_agreed_after_a_departure():
    """A user who agreed, then left (left_at set), shouldn't count as
    agreed if they haven't re-reacted since rejoining."""
    user = SimpleNamespace(id=1, mention="<@1>")
    message = SimpleNamespace(reactions=[], jump_url="http://x")
    channel = SimpleNamespace(fetch_message=AsyncMock(return_value=message))
    guild = SimpleNamespace(id=1, get_channel=lambda cid: channel)
    interaction = _interaction(guild)

    with patch.object(helpers.db, "get_rules_agreement_messages", return_value=[{"channel_id": 2, "message_id": 3, "jump_url": "http://x"}]), \
         patch.object(helpers.db, "get_rules_agreement_log_for_user", return_value={3: "2026-01-01 00:00:00"}):
        view = RulesCheckView(user)
        _run(view.refresh.callback(interaction))
        kwargs = interaction.edit_original_response.call_args[1]
        assert "0/1" in kwargs["embed"].description
        assert "Left after agreeing" in kwargs["embed"].fields[0].value


def test_refresh_handles_tracking_being_cleared_in_the_meantime():
    user = SimpleNamespace(id=1, mention="<@1>")
    guild = SimpleNamespace(id=1, get_channel=lambda cid: None)
    interaction = _interaction(guild)

    with patch.object(helpers.db, "get_rules_agreement_messages", return_value=[]):
        view = RulesCheckView(user)
        _run(view.refresh.callback(interaction))
        kwargs = interaction.edit_original_response.call_args[1]
        assert kwargs["embed"] is None
        assert kwargs["view"] is None
