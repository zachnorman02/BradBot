"""Unit tests for remove_from_starboard (commands/starboard/helpers.py) --
delete_starboard_post existed in database.py but nothing called it. Unlike
block (keeps the row, permanently suppresses it), remove deletes the
posted message in the starboard channel and the tracking row outright, so
new reactions on the original message start fresh.

No pytest-asyncio dependency, same pattern as the rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands.starboard.helpers as helpers


def _run(coro):
    return asyncio.run(coro)


def _guild(channel=None):
    return SimpleNamespace(get_channel=lambda cid: channel)


def test_remove_deletes_the_star_message_and_the_row():
    star_msg = SimpleNamespace(delete=AsyncMock())
    channel = SimpleNamespace(fetch_message=AsyncMock(return_value=star_msg))
    guild = _guild(channel)
    board = {"id": 1, "channel_id": 99}
    message = SimpleNamespace(id=42)

    with patch.object(helpers.db, "get_starboard_post", return_value={"star_message_id": 777}), \
         patch.object(helpers.db, "delete_starboard_post") as mock_delete:
        _run(helpers.remove_from_starboard(guild, board, message))
        channel.fetch_message.assert_called_once_with(777)
        star_msg.delete.assert_called_once()
        mock_delete.assert_called_once_with(42, 1)


def test_remove_without_a_posted_star_message_still_deletes_the_row():
    guild = _guild(None)
    board = {"id": 1, "channel_id": 99}
    message = SimpleNamespace(id=42)
    with patch.object(helpers.db, "get_starboard_post", return_value={"star_message_id": None}), \
         patch.object(helpers.db, "delete_starboard_post") as mock_delete:
        _run(helpers.remove_from_starboard(guild, board, message))
        mock_delete.assert_called_once_with(42, 1)


def test_remove_with_no_existing_entry_is_a_noop():
    guild = _guild(None)
    board = {"id": 1, "channel_id": 99}
    message = SimpleNamespace(id=42)
    with patch.object(helpers.db, "get_starboard_post", return_value=None), \
         patch.object(helpers.db, "delete_starboard_post") as mock_delete:
        _run(helpers.remove_from_starboard(guild, board, message))
        mock_delete.assert_not_called()
