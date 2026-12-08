"""Unit tests for commands/verification/sticky_roles.py -- when a member
leaves, their current roles are snapshotted; if they rejoin and get
(re-)verified, any role on the admin-configured sticky-role allow-list that
was in that snapshot is reassigned automatically.

No pytest-asyncio dependency, same pattern as the rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands.verification.sticky_roles as sticky_roles


def _run(coro):
    return asyncio.run(coro)


def _role(id, name="Role"):
    return SimpleNamespace(id=id, name=name)


def _guild(id=1, roles_by_id=None):
    roles_by_id = roles_by_id or {}
    return SimpleNamespace(id=id, default_role=_role(id, "@everyone"), get_role=lambda rid: roles_by_id.get(rid))


def test_snapshot_departure_roles_excludes_everyone_and_persists_the_rest():
    guild = _guild(id=1)
    everyone = guild.default_role
    member = SimpleNamespace(bot=False, id=5, guild=guild, roles=[everyone, _role(10, "Member"), _role(20, "Donor")])

    with patch.object(sticky_roles.db, "set_member_departure_roles") as mock_set:
        _run(sticky_roles.snapshot_departure_roles(member))
        mock_set.assert_called_once_with(1, 5, [(10, "Member"), (20, "Donor")])


def test_snapshot_departure_roles_ignores_bots():
    member = SimpleNamespace(bot=True, id=5, guild=_guild())
    with patch.object(sticky_roles.db, "set_member_departure_roles") as mock_set:
        _run(sticky_roles.snapshot_departure_roles(member))
        mock_set.assert_not_called()


def _member(role_ids, guild):
    return SimpleNamespace(
        id=5, bot=False, guild=guild, display_name="Test",
        roles=[guild.default_role] + [SimpleNamespace(id=rid, name=f"r{rid}") for rid in role_ids],
        add_roles=AsyncMock(),
    )


def test_reassigns_a_sticky_role_held_at_departure():
    donor_role = _role(20, "Donor")
    guild = _guild(roles_by_id={20: donor_role})
    guild.roles = [guild.default_role, _role(99, "verified"), donor_role]
    before = _member([], guild)
    after = _member([99], guild)

    with patch.object(sticky_roles.db, "get_guild_setting", return_value="verified"), \
         patch.object(sticky_roles.db, "get_verify_sticky_roles", return_value=[20]), \
         patch.object(sticky_roles.db, "get_member_departure_roles", return_value=[{"role_id": 20, "role_name": "Donor", "left_at": None}]), \
         patch.object(sticky_roles.db, "clear_member_departure_role") as mock_clear:
        _run(sticky_roles.reassign_sticky_roles(before, after))
        after.add_roles.assert_called_once_with(donor_role, reason="Reassigned sticky role on verification")
        mock_clear.assert_called_once_with(1, 5, 20)


def test_does_not_reassign_when_verified_role_was_not_newly_gained():
    donor_role = _role(20, "Donor")
    guild = _guild(roles_by_id={20: donor_role})
    guild.roles = [guild.default_role, _role(99, "verified"), donor_role]
    before = _member([99], guild)
    after = _member([99], guild)

    with patch.object(sticky_roles.db, "get_guild_setting", return_value="verified"), \
         patch.object(sticky_roles.db, "get_verify_sticky_roles", return_value=[20]), \
         patch.object(sticky_roles.db, "get_member_departure_roles", return_value=[{"role_id": 20, "role_name": "Donor", "left_at": None}]):
        _run(sticky_roles.reassign_sticky_roles(before, after))
        after.add_roles.assert_not_called()


def test_does_not_reassign_a_role_not_in_the_departure_snapshot():
    donor_role = _role(20, "Donor")
    guild = _guild(roles_by_id={20: donor_role})
    guild.roles = [guild.default_role, _role(99, "verified"), donor_role]
    before = _member([], guild)
    after = _member([99], guild)

    with patch.object(sticky_roles.db, "get_guild_setting", return_value="verified"), \
         patch.object(sticky_roles.db, "get_verify_sticky_roles", return_value=[20]), \
         patch.object(sticky_roles.db, "get_member_departure_roles", return_value=[]):
        _run(sticky_roles.reassign_sticky_roles(before, after))
        after.add_roles.assert_not_called()


def test_skips_a_role_not_on_the_sticky_allow_list():
    guild = _guild()
    guild.roles = [guild.default_role, _role(99, "verified")]
    before = _member([], guild)
    after = _member([99], guild)

    with patch.object(sticky_roles.db, "get_guild_setting", return_value="verified"), \
         patch.object(sticky_roles.db, "get_verify_sticky_roles", return_value=[]):
        _run(sticky_roles.reassign_sticky_roles(before, after))
        after.add_roles.assert_not_called()
