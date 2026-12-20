"""Unit tests for is_link_processing_exempt (core/message_processing.py) --
the forum-mod bypass marker that lets a privileged author's message skip
link replacement entirely (see the forum-post deletion conversation: the
feature deletes+reposts any message with a recognized link, which destroys
a forum post's starter message). The marker is a trailing "-# raw" line,
Discord's own muted-subtext markdown, so it reads as an ordinary footnote.

isinstance(message.author, discord.Member) gates this, so author fakes use
Mock(spec=discord.Member) rather than SimpleNamespace -- spec makes
isinstance checks pass. No pytest-asyncio dependency: asyncio.run() per
test, same pattern as the rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord

from core.message_processing import is_link_processing_exempt


def _run(coro):
    return asyncio.run(coro)


MARKED = "Check out https://youtube.com/watch?v=abc\n-# raw"


def _message(content, guild=True, author_is_member=True, perms=None, author=None):
    channel = SimpleNamespace(permissions_for=lambda member: perms or discord.Permissions.none())
    if author is None:
        author = Mock(spec=discord.Member) if author_is_member else object()
    return SimpleNamespace(content=content, guild=SimpleNamespace() if guild else None, author=author, channel=channel)


def _bot(is_owner=False):
    return SimpleNamespace(is_owner=AsyncMock(return_value=is_owner))


def test_no_marker_not_exempt():
    message = _message("regular message with no marker")
    assert _run(is_link_processing_exempt(message, _bot())) is False


def test_marker_not_on_last_line_not_exempt():
    # Must be the trailing line specifically, not just present anywhere.
    message = _message("-# raw\nmore text after it", perms=discord.Permissions(administrator=True))
    assert _run(is_link_processing_exempt(message, _bot())) is False


def test_marker_case_and_whitespace_insensitive():
    message = _message("a link here\n  -# RAW  \n", perms=discord.Permissions(administrator=True))
    assert _run(is_link_processing_exempt(message, _bot())) is True


def test_marker_without_guild_not_exempt():
    message = _message(MARKED, guild=False)
    assert _run(is_link_processing_exempt(message, _bot())) is False


def test_marker_from_non_member_author_not_exempt():
    # e.g. a webhook message -- not a discord.Member, so no channel perms to check
    message = _message(MARKED, author_is_member=False)
    assert _run(is_link_processing_exempt(message, _bot())) is False


def test_administrator_is_exempt():
    message = _message(MARKED, perms=discord.Permissions(administrator=True))
    assert _run(is_link_processing_exempt(message, _bot())) is True


def test_manage_threads_is_exempt():
    message = _message(MARKED, perms=discord.Permissions(manage_threads=True))
    assert _run(is_link_processing_exempt(message, _bot())) is True


def test_bot_owner_is_exempt_without_channel_perms():
    message = _message(MARKED, perms=discord.Permissions.none())
    assert _run(is_link_processing_exempt(message, _bot(is_owner=True))) is True


def test_regular_member_with_marker_is_not_exempt():
    # The whole point: an unprivileged member can't use the marker to dodge
    # link replacement, even though it reads as an ordinary footnote.
    message = _message(MARKED, perms=discord.Permissions.none())
    assert _run(is_link_processing_exempt(message, _bot(is_owner=False))) is False
