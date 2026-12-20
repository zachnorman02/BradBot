"""View components for the verification domain."""
import discord
from discord import ui

from database import db
from commands.verification.helpers import build_rules_check_embed
from utils.interaction_helpers import has_permission_or_owner
from utils.logger import logger


def departed_roles_text(guild: discord.Guild, user: discord.abc.User) -> str:
    roles = db.get_member_departure_roles(guild.id, user.id)
    if not roles:
        return (f"No departure role snapshot for {user.mention} (they may have never left, "
                "or left before this tracking existed).")
    lines = [f"- {r.mention if (r := guild.get_role(row['role_id'])) else (row['role_name'] or row['role_id'])}"
             for row in roles]
    text = f"**{user.mention}** held these roles when they last left (at {roles[0]['left_at']}):\n" + "\n".join(lines)
    return text[:2000]


async def _admin_only(interaction: discord.Interaction) -> bool:
    if await has_permission_or_owner(interaction, administrator=True):
        return True
    await interaction.response.send_message("❌ Admins only.", ephemeral=True)
    return False


class RulesCheckView(ui.View):
    """Refresh button for /verify check -- reactions can change after the
    embed is sent, so this re-fetches live state instead of making the
    user re-run the whole command."""

    def __init__(self, user: discord.abc.User):
        super().__init__(timeout=300)
        self.user = user

    @ui.button(label="Refresh", style=discord.ButtonStyle.secondary, emoji="🔄")
    async def refresh(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.defer()

        rules_messages = db.get_rules_agreement_messages(interaction.guild.id)
        if not rules_messages:
            await interaction.edit_original_response(content="Rules agreement tracking is no longer set up.", embed=None, view=None)
            return

        embed = await build_rules_check_embed(interaction.guild, self.user)
        await interaction.edit_original_response(embed=embed, view=self)

    @ui.button(label="Roles when they last left", style=discord.ButtonStyle.secondary, emoji="🚪")
    async def departed(self, interaction: discord.Interaction, button: ui.Button):
        """Admins only, answered privately (formerly /verify departed_roles)."""
        if not await _admin_only(interaction):
            return
        await interaction.response.send_message(departed_roles_text(interaction.guild, self.user), ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())


class VerifyStatusView(ui.View):
    """Under /verify settings show:True. Stop tracking (formerly /verify clear)."""

    def __init__(self, confirming: bool = False):
        super().__init__(timeout=300)
        if confirming:
            self.remove_item(self.stop_tracking)
        else:
            self.remove_item(self.confirm)
            self.remove_item(self.cancel)

    @ui.button(label="Stop tracking rules messages", style=discord.ButtonStyle.danger)
    async def stop_tracking(self, interaction: discord.Interaction, button: ui.Button):
        if not await _admin_only(interaction):
            return
        await interaction.response.edit_message(
            content="Stop tracking all rules messages? The settings above stay; you'd re-add the message links "
                    "in `/verify settings` to start again.", view=VerifyStatusView(confirming=True))

    @ui.button(label="Yes, stop tracking", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: ui.Button):
        if not await _admin_only(interaction):
            return
        count = len(db.get_rules_agreement_messages(interaction.guild.id))
        db.clear_rules_agreement_messages(interaction.guild.id)
        logger.info(f"Rules agreement cleared by {interaction.user} in {interaction.guild.name}")
        await interaction.response.edit_message(
            content=f"✅ Cleared rules agreement tracking ({count} message(s) removed).", embed=None, view=None)

    @ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.edit_message(content=None, view=VerifyStatusView())
