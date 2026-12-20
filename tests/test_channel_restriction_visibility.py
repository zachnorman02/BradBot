"""Unit tests for member_sees_channel_via_roles (commands/permissions/
helpers.py) -- the "would they see this channel anyway" check used by
restriction_apply and handle_channel_restrictions to avoid setting a
pointless per-member deny overwrite on someone a *different* permission
gate (e.g. a 'stealth' channel visible only to one role) already hides
the channel from.

Builds real discord.Permissions/PermissionOverwrite objects (cheap, pure)
with SimpleNamespace fakes for member/role/channel, same lightweight-fake
approach the rest of this suite uses.
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord

from commands.permissions.helpers import member_sees_channel_via_roles


class _Role:
    """SimpleNamespace is unhashable (it defines __eq__), and roles are used
    as dict keys in channel.overwrites -- needs a real hashable object."""
    def __init__(self, is_default=False):
        self._default = is_default

    def is_default(self):
        return self._default


def _role(is_default=False):
    return _Role(is_default=is_default)


def _member(roles, administrator=False, default_role=None):
    # Realistic baseline: @everyone's guild-level permissions normally
    # include view_channel, same as a freshly created Discord role/server.
    base = discord.Permissions(view_channel=True)
    if administrator:
        base = discord.Permissions(administrator=True, view_channel=True)
    # default_role must be the SAME object used as the @everyone key in
    # channel.overwrites -- a real guild only ever has one such Role.
    return SimpleNamespace(
        roles=roles,
        guild_permissions=base,
        guild=SimpleNamespace(default_role=default_role or _role(is_default=True)),
    )


def _channel(overwrites, category_overwrites=None):
    category = SimpleNamespace(overwrites=category_overwrites) if category_overwrites is not None else None
    return SimpleNamespace(overwrites=overwrites, category=category)


def test_everyone_denied_stealth_role_allowed_member_without_it_cannot_see():
    """The exact scenario from the conversation: @everyone denied,
    'stealth' role allowed, member has an unrelated role (e.g. level_0)
    but not stealth -- they already can't see it, regardless of level_0."""
    everyone = _role(is_default=True)
    stealth = _role()
    level_0 = _role()
    overwrites = {
        everyone: discord.PermissionOverwrite(view_channel=False),
        stealth: discord.PermissionOverwrite(view_channel=True),
    }
    channel = _channel(overwrites)
    member = _member(roles=[level_0], default_role=everyone)  # has level_0, NOT stealth
    assert member_sees_channel_via_roles(channel, member) is False


def test_member_with_stealth_role_can_see_even_with_other_roles():
    everyone = _role(is_default=True)
    stealth = _role()
    level_0 = _role()
    overwrites = {
        everyone: discord.PermissionOverwrite(view_channel=False),
        stealth: discord.PermissionOverwrite(view_channel=True),
    }
    channel = _channel(overwrites)
    member = _member(roles=[stealth, level_0], default_role=everyone)  # has both
    assert member_sees_channel_via_roles(channel, member) is True


def test_administrator_always_sees_everything():
    everyone = _role(is_default=True)
    overwrites = {everyone: discord.PermissionOverwrite(view_channel=False)}
    channel = _channel(overwrites)
    member = _member(roles=[], administrator=True, default_role=everyone)
    assert member_sees_channel_via_roles(channel, member) is True


def test_no_overwrites_at_all_defaults_to_visible():
    channel = _channel(overwrites={})
    member = _member(roles=[])
    assert member_sees_channel_via_roles(channel, member) is True


def test_category_level_allow_propagates_down_when_channel_has_no_override():
    """A role allowed at the category level should still count if the
    channel itself doesn't explicitly override that role."""
    everyone = _role(is_default=True)
    vip = _role()
    category_overwrites = {
        everyone: discord.PermissionOverwrite(view_channel=False),
        vip: discord.PermissionOverwrite(view_channel=True),
    }
    channel = _channel(overwrites={}, category_overwrites=category_overwrites)
    member = _member(roles=[vip])
    assert member_sees_channel_via_roles(channel, member) is True


def test_channel_level_deny_overrides_category_level_allow():
    everyone = _role(is_default=True)
    vip = _role()
    category_overwrites = {vip: discord.PermissionOverwrite(view_channel=True)}
    channel_overwrites = {vip: discord.PermissionOverwrite(view_channel=False)}
    channel = _channel(overwrites=channel_overwrites, category_overwrites=category_overwrites)
    member = _member(roles=[vip])
    assert member_sees_channel_via_roles(channel, member) is False
