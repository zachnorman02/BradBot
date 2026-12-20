"""Unit tests for /birthday list user:... (formerly /birthday view) -- get_birthday existed in database.py
since the very first birthday commit but was never wired to a command, so
there was no way to check a birthday (your own or someone else's) without
re-setting it. Viewing is open to everyone, same as /birthday list/month/
age already are -- only set_for (writing someone else's) needs a
permission check.

No pytest-asyncio dependency, same pattern as the rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands.birthday.commands import BirthdayGroup
import commands.birthday.commands as birthday_commands


def _run(coro):
    return asyncio.run(coro)


def _interaction(user_id=2):
    response = SimpleNamespace(send_message=AsyncMock(), is_done=lambda: False)
    return SimpleNamespace(guild=SimpleNamespace(id=1), user=SimpleNamespace(id=user_id), response=response, followup=SimpleNamespace(send=AsyncMock()))


def _call_view(interaction, user=None):
    # /birthday view is now /birthday list user:<member> (yourself included).
    group = BirthdayGroup()
    cmd = group.get_command("list")
    return cmd.callback(group, interaction, user or interaction.user)


def test_view_shows_your_own_formatted_birthday_when_set():
    interaction = _interaction()
    with patch.object(birthday_commands.db, "get_birthday", return_value={"year": 1995, "month": 6, "day": 10}):
        _run(_call_view(interaction))
        text = interaction.response.send_message.call_args[0][0]
        assert "1995-06-10" in text
        assert "Your birthday" in text


def test_view_handles_a_birthday_with_no_day_set():
    interaction = _interaction()
    with patch.object(birthday_commands.db, "get_birthday", return_value={"year": None, "month": 6, "day": None}):
        _run(_call_view(interaction))
        assert "06" in interaction.response.send_message.call_args[0][0]


def test_view_reports_when_your_own_is_not_set():
    interaction = _interaction()
    with patch.object(birthday_commands.db, "get_birthday", return_value=None):
        _run(_call_view(interaction))
        assert "You haven't" in interaction.response.send_message.call_args[0][0]


def test_view_can_look_up_another_users_birthday():
    interaction = _interaction(user_id=2)
    other = SimpleNamespace(id=3, mention="<@3>")
    with patch.object(birthday_commands.db, "get_birthday", return_value={"year": 2000, "month": 1, "day": 2}) as mock_get:
        _run(_call_view(interaction, other))
        mock_get.assert_called_once_with(1, 3)
        text = interaction.response.send_message.call_args[0][0]
        assert "<@3>'s birthday" in text
        assert "2000-01-02" in text


def test_view_reports_when_another_users_birthday_is_not_set():
    interaction = _interaction(user_id=2)
    other = SimpleNamespace(id=3, mention="<@3>")
    with patch.object(birthday_commands.db, "get_birthday", return_value=None):
        _run(_call_view(interaction, other))
        assert "<@3> hasn't" in interaction.response.send_message.call_args[0][0]
