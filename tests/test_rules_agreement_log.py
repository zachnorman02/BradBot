"""Unit tests for handle_rules_agreement_reaction -- persists a rules-message
reaction the moment it happens so /verify check can still show a user as
agreed after rules_reaction_cleanup_on_verify/on_leave removes the actual
reaction.

No pytest-asyncio dependency, same pattern as the rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands.verification.helpers as helpers


def _run(coro):
    return asyncio.run(coro)


def _payload(guild_id=1, message_id=3, user_id=5, member=None):
    return SimpleNamespace(guild_id=guild_id, message_id=message_id, user_id=user_id, member=member)


def test_records_agreement_for_a_tracked_message():
    with patch.object(helpers.db, "get_rules_agreement_messages", return_value=[{"message_id": 3}]), \
         patch.object(helpers.db, "record_rules_agreement") as mock_record:
        _run(helpers.handle_rules_agreement_reaction(None, _payload()))
        mock_record.assert_called_once_with(1, 5, 3)


def test_ignores_reactions_on_untracked_messages():
    with patch.object(helpers.db, "get_rules_agreement_messages", return_value=[{"message_id": 999}]), \
         patch.object(helpers.db, "record_rules_agreement") as mock_record:
        _run(helpers.handle_rules_agreement_reaction(None, _payload()))
        mock_record.assert_not_called()


def test_ignores_dm_reactions():
    with patch.object(helpers.db, "get_rules_agreement_messages") as mock_get, \
         patch.object(helpers.db, "record_rules_agreement") as mock_record:
        _run(helpers.handle_rules_agreement_reaction(None, _payload(guild_id=None)))
        mock_get.assert_not_called()
        mock_record.assert_not_called()


def test_ignores_bot_reactions():
    bot_member = SimpleNamespace(bot=True)
    with patch.object(helpers.db, "get_rules_agreement_messages", return_value=[{"message_id": 3}]), \
         patch.object(helpers.db, "record_rules_agreement") as mock_record:
        _run(helpers.handle_rules_agreement_reaction(None, _payload(member=bot_member)))
        mock_record.assert_not_called()


def test_marks_agreement_left_when_a_member_departs():
    member = SimpleNamespace(bot=False, id=5, guild=SimpleNamespace(id=1))
    with patch.object(helpers.db, "mark_rules_agreement_left") as mock_mark:
        _run(helpers.mark_rules_agreement_left_on_leave(member))
        mock_mark.assert_called_once_with(1, 5)


def test_does_not_mark_agreement_left_for_bots():
    member = SimpleNamespace(bot=True, id=5, guild=SimpleNamespace(id=1))
    with patch.object(helpers.db, "mark_rules_agreement_left") as mock_mark:
        _run(helpers.mark_rules_agreement_left_on_leave(member))
        mock_mark.assert_not_called()
