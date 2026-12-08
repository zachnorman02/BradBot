"""Unit tests for /verify sticky_roles (opens StickyRolesModal) and
/verify departed_roles -- the admin-facing config/lookup side of sticky-role
reassignment (see commands/verification/sticky_roles.py for the automatic
reassignment logic itself).

No pytest-asyncio dependency, same pattern as the rest of this suite.
"""
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord
from commands.verification.commands import RulesAgreementGroup
from commands.verification.modals import StickyRolesModal
import commands.verification.commands as verification_commands
import commands.verification.modals as verification_modals


def _run(coro):
    return asyncio.run(coro)


def _interaction(guild, user_id=1):
    response = SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), is_done=lambda: False)
    return SimpleNamespace(guild=guild, user=SimpleNamespace(id=user_id), response=response, followup=SimpleNamespace(send=AsyncMock()))


def _role(id, name="Role"):
    return SimpleNamespace(id=id, name=name, mention=f"<@&{id}>")


def _call_sticky_roles_command(interaction):
    group = RulesAgreementGroup()
    cmd = group.get_command("sticky_roles")
    return cmd.callback(group, interaction)


def _call_departed_roles(interaction, user):
    group = RulesAgreementGroup()
    cmd = group.get_command("departed_roles")
    return cmd.callback(group, interaction, user)


def test_sticky_roles_command_opens_the_modal_prefilled_with_current_roles():
    # discord.Object (not the SimpleNamespace _role() fakes used elsewhere)
    # because default_values goes through discord.py's real type-checking
    # (_handle_select_defaults), which only accepts Role or Object.
    donor = discord.Object(id=20)
    guild = SimpleNamespace(id=1, get_role=lambda rid: donor if rid == 20 else None)
    interaction = _interaction(guild)
    with patch.object(verification_commands.db, "get_verify_sticky_roles", return_value=[20]):
        _run(_call_sticky_roles_command(interaction))
        interaction.response.send_modal.assert_called_once()
        modal = interaction.response.send_modal.call_args[0][0]
        assert isinstance(modal, StickyRolesModal)
        assert [dv.id for dv in modal.roles.component.default_values] == [20]


def test_sticky_roles_modal_adds_newly_selected_roles():
    donor = _role(20, "Donor")
    guild = SimpleNamespace(id=1, name="Test Guild", get_role=lambda rid: None)
    interaction = _interaction(guild)
    modal = StickyRolesModal(guild, current_role_ids=[])
    modal.roles.component._values = [donor]

    with patch.object(verification_modals.db, "get_verify_sticky_roles", return_value=[]), \
         patch.object(verification_modals.db, "add_verify_sticky_role") as mock_add, \
         patch.object(verification_modals.db, "remove_verify_sticky_role") as mock_remove:
        _run(modal.on_submit(interaction))
        mock_add.assert_called_once_with(1, 20)
        mock_remove.assert_not_called()
        text = interaction.response.send_message.call_args[0][0]
        assert "Added" in text and donor.mention in text


def test_sticky_roles_modal_removes_deselected_roles():
    guild = SimpleNamespace(id=1, name="Test Guild", get_role=lambda rid: _role(20, "Donor") if rid == 20 else None)
    interaction = _interaction(guild)
    modal = StickyRolesModal(guild, current_role_ids=[])
    modal.roles.component._values = []

    with patch.object(verification_modals.db, "get_verify_sticky_roles", return_value=[20]), \
         patch.object(verification_modals.db, "add_verify_sticky_role") as mock_add, \
         patch.object(verification_modals.db, "remove_verify_sticky_role") as mock_remove:
        _run(modal.on_submit(interaction))
        mock_remove.assert_called_once_with(1, 20)
        mock_add.assert_not_called()
        text = interaction.response.send_message.call_args[0][0]
        assert "Removed" in text


def test_sticky_roles_modal_reports_no_changes():
    guild = SimpleNamespace(id=1, name="Test Guild", get_role=lambda rid: None)
    interaction = _interaction(guild)
    modal = StickyRolesModal(guild, current_role_ids=[])
    modal.roles.component._values = []

    with patch.object(verification_modals.db, "get_verify_sticky_roles", return_value=[]), \
         patch.object(verification_modals.db, "add_verify_sticky_role") as mock_add, \
         patch.object(verification_modals.db, "remove_verify_sticky_role") as mock_remove:
        _run(modal.on_submit(interaction))
        mock_add.assert_not_called()
        mock_remove.assert_not_called()
        assert "No changes" in interaction.response.send_message.call_args[0][0]


def test_departed_roles_reports_no_snapshot():
    guild = SimpleNamespace(id=1)
    interaction = _interaction(guild)
    target = SimpleNamespace(id=5, mention="<@5>")
    with patch.object(verification_commands.db, "get_member_departure_roles", return_value=[]):
        _run(_call_departed_roles(interaction, target))
        text = interaction.response.send_message.call_args[0][0]
        assert "No departure role snapshot" in text


def test_departed_roles_lists_the_snapshotted_roles():
    donor = _role(20, "Donor")
    guild = SimpleNamespace(id=1, get_role=lambda rid: donor if rid == 20 else None)
    interaction = _interaction(guild)
    target = SimpleNamespace(id=5, mention="<@5>")
    rows = [{"role_id": 20, "role_name": "Donor", "left_at": "2026-01-01"}]
    with patch.object(verification_commands.db, "get_member_departure_roles", return_value=rows):
        _run(_call_departed_roles(interaction, target))
        text = interaction.response.send_message.call_args[0][0]
        assert donor.mention in text
        assert "2026-01-01" in text
