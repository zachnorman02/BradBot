"""Per-server feature configuration unrelated to any settings panel:
the counting-game channel/penalty role, and level-role naming."""
import discord
from discord import app_commands

from commands.common import GuildOnlyGroup
from commands.admin.modals import verification_settings_text, CountingConfigModal, LevelSettingsModal
from database import db
from utils.interaction_helpers import send_error, send_success


class AdminConfigGroup(GuildOnlyGroup):
    """Per-server feature configuration (counting, level roles)."""

    def __init__(self):
        super().__init__(name="config", description="Counting and level-role configuration")

    @app_commands.command(name="counting_config", description="Configure counting channel and penalty role")
    @app_commands.describe(
        channel="Channel to use for counting",
        next_number="Set the next number users should post (instead of configuring)",
        disable="Disable counting in this server",
    )
    @app_commands.default_permissions(administrator=True)
    async def counting_config(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        next_number: int | None = None,
        disable: bool = False,
    ):
        """Set or disable the counting channel and penalty role, or set the
        next expected number (formerly counting_set_number)."""
        if next_number is not None:
            if channel or disable:
                await send_error(interaction, "Set the next number on its own, without a channel or disable.")
                return
            await interaction.response.defer(ephemeral=True)
            if not db.get_counting_config(interaction.guild.id):
                await send_error(interaction, "Counting is not configured. Run `/admin config counting_config` with a channel first.")
                return
            number = max(1, next_number)
            db.set_counting_number(interaction.guild.id, number)
            await send_success(interaction, f"Counting set. Next expected number is now **{number}**.")
            return

        if disable:
            await interaction.response.defer(ephemeral=True)
            if not db.connection_pool:
                db.init_pool()
            db.clear_counting_config(interaction.guild.id)
            await interaction.followup.send("🛑 Counting disabled and configuration cleared.", ephemeral=True)
            return

        if not channel:
            await send_error(interaction, "Please specify a channel for counting.")
            return

        if not db.connection_pool:
            db.init_pool()
        existing = db.get_counting_config(interaction.guild.id)
        await interaction.response.send_modal(CountingConfigModal(channel=channel, existing=existing))

    @app_commands.command(name="level_settings", description="Configure the verified/unverified roles and verification category")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(show="If true, only show current settings")
    async def level_settings(self, interaction: discord.Interaction, show: bool = False):
        """Which roles count as verified/unverified (per guild). Level roles
        themselves are handled by auto-role rules (/permissions automation)."""
        if not db.connection_pool:
            db.init_pool()

        if show:
            await interaction.response.send_message(
                verification_settings_text(interaction.guild, "📋 Verification settings"), ephemeral=True)
            return

        await interaction.response.send_modal(LevelSettingsModal(interaction.guild))
