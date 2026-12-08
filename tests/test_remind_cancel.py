"""Unit tests for /utility remind_cancel -- delete_reminder existed in
database.py but was never wired to a command, so cancelling a pending
reminder was impossible. Ownership is re-checked server-side since
autocomplete only suggests the user's own reminders, it doesn't restrict
what they can actually submit.

No pytest-asyncio dependency: asyncio.run() per test, same pattern as the
rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands.utility.commands import UtilityGroup
import commands.utility.commands as utility_commands


def _run(coro):
    return asyncio.run(coro)


def _interaction(user_id=1):
    response = SimpleNamespace(send_message=AsyncMock(), is_done=lambda: False)
    return SimpleNamespace(user=SimpleNamespace(id=user_id), response=response, followup=SimpleNamespace(send=AsyncMock()))


def _call_cancel(interaction, id):
    group = UtilityGroup()
    cmd = group.get_command("remind_cancel")
    return cmd.callback(group, interaction, id)


def test_cancel_rejects_a_reminder_the_user_does_not_own():
    interaction = _interaction(user_id=1)
    with patch.object(utility_commands.db, "get_pending_reminders_for_user", return_value=[{"id": 5, "message": "x", "remind_at": None}]), \
         patch.object(utility_commands.db, "delete_reminder") as mock_delete:
        _run(_call_cancel(interaction, "999"))
        mock_delete.assert_not_called()
        assert "not one of your" in interaction.response.send_message.call_args[0][0]


def test_cancel_deletes_an_owned_reminder():
    interaction = _interaction(user_id=1)
    with patch.object(utility_commands.db, "get_pending_reminders_for_user", return_value=[{"id": 5, "message": "x", "remind_at": None}]), \
         patch.object(utility_commands.db, "delete_reminder") as mock_delete:
        _run(_call_cancel(interaction, "5"))
        mock_delete.assert_called_once_with(5)
        assert "cancelled" in interaction.response.send_message.call_args[0][0].lower()


def test_cancel_rejects_a_non_numeric_id():
    interaction = _interaction(user_id=1)
    with patch.object(utility_commands.db, "delete_reminder") as mock_delete:
        _run(_call_cancel(interaction, "not-a-number"))
        mock_delete.assert_not_called()
        assert "Invalid" in interaction.response.send_message.call_args[0][0]


def test_autocomplete_only_suggests_the_requesting_users_own_reminders():
    import datetime as dt
    interaction = SimpleNamespace(user=SimpleNamespace(id=1))
    reminders = [{"id": 7, "message": "water the plants", "remind_at": dt.datetime(2026, 1, 1)}]
    with patch.object(utility_commands.db, "get_pending_reminders_for_user", return_value=reminders) as mock_get:
        choices = _run(utility_commands.reminder_autocomplete(interaction, ""))
        mock_get.assert_called_once_with(1)
        assert len(choices) == 1
        assert choices[0].value == "7"
        assert "water the plants" in choices[0].name
