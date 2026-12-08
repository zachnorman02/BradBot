"""View components for the verification domain."""
import discord
from discord import ui

from database import db
from commands.verification.helpers import build_rules_check_embed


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
