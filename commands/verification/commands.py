"""Rules-agreement tracking commands. The old setup/remove_on_verify/
remove_on_leave/set_verified_role commands are merged into one `settings`
command backed by VerifySettingsModal (see commands/verification/modals.py)
-- same things /verify status already displays together, one modal instead
of four near-identical commands."""
import discord
from discord import app_commands

from database import db
from utils.logger import logger
from utils.interaction_helpers import require_guild, send_error, send_success, send_info
from commands.common import owner_or_permissions
from commands.verification.helpers import run_rules_reaction_cleanup, build_rules_check_embed
from commands.verification.modals import VerifySettingsModal, StickyRolesModal
from commands.verification.views import RulesCheckView


class RulesAgreementGroup(app_commands.Group):
    """Commands for managing rules agreement tracking."""

    def __init__(self):
        super().__init__(name="verify", description="Manage rules agreement tracking")

    @app_commands.command(name="settings", description="Configure the verified role, cleanup behavior, and which messages to track (Admin only)")
    @owner_or_permissions(administrator=True)
    async def settings(self, interaction: discord.Interaction):
        """Replaces the old setup/remove_on_verify/remove_on_leave/
        set_verified_role commands -- the same things /verify status
        already displays together, now configured in one modal (prefilled
        with the current values) instead of four near-identical commands."""
        if not await require_guild(interaction):
            return

        current_verified_role_name = db.get_guild_setting(interaction.guild.id, 'verified_role_name', 'verified')
        current_remove_on_verify = db.get_guild_setting(interaction.guild.id, 'rules_reaction_cleanup_on_verify_enabled', 'false').lower() == 'true'
        current_remove_on_leave = db.get_guild_setting(interaction.guild.id, 'rules_reaction_cleanup_on_leave_enabled', 'false').lower() == 'true'
        current_message_urls = [m['jump_url'] for m in db.get_rules_agreement_messages(interaction.guild.id) if m.get('jump_url')]

        await interaction.response.send_modal(VerifySettingsModal(
            interaction.guild, current_verified_role_name, current_remove_on_verify, current_remove_on_leave, current_message_urls,
        ))

    @app_commands.command(name="sticky_roles", description="Configure roles reassigned on verification if the member held them when they last left (Admin only)")
    @owner_or_permissions(administrator=True)
    async def sticky_roles(self, interaction: discord.Interaction):
        """Replaces the old sticky_roles add/remove/list commands -- same
        prefilled-modal pattern as settings, one command instead of three."""
        if not await require_guild(interaction):
            return

        current_role_ids = db.get_verify_sticky_roles(interaction.guild.id)
        await interaction.response.send_modal(StickyRolesModal(interaction.guild, current_role_ids))

    @app_commands.command(name="check", description="Check which rules messages a user has reacted to")
    @app_commands.describe(user="The user to check")
    async def check(self, interaction: discord.Interaction, user: discord.User):
        if not await require_guild(interaction):
            return

        rules_messages = db.get_rules_agreement_messages(interaction.guild.id)
        if not rules_messages:
            await send_error(interaction, "Rules agreement tracking is not set up. Use `/verify settings` first.")
            return

        await interaction.response.defer()

        embed = await build_rules_check_embed(interaction.guild, user)
        await interaction.followup.send(embed=embed, view=RulesCheckView(user))

    @app_commands.command(name="departed_roles", description="Show the roles a user held when they last left this server (Admin only)")
    @app_commands.describe(user="The user to check")
    @owner_or_permissions(administrator=True)
    async def departed_roles(self, interaction: discord.Interaction, user: discord.User):
        if not await require_guild(interaction):
            return

        roles = db.get_member_departure_roles(interaction.guild.id, user.id)
        if not roles:
            await send_info(interaction, f"No departure role snapshot for {user.mention} (they may have never left, or left before this tracking existed).", ephemeral=True)
            return

        left_at = roles[0]['left_at']
        lines = [f"- {interaction.guild.get_role(r['role_id']).mention if interaction.guild.get_role(r['role_id']) else (r['role_name'] or r['role_id'])}" for r in roles]
        await send_info(interaction, f"**{user.mention}** held these roles when they last left (at {left_at}):\n" + "\n".join(lines), ephemeral=True)

    @app_commands.command(name="status", description="Show current rules agreement configuration")
    async def status(self, interaction: discord.Interaction):
        if not await require_guild(interaction):
            return

        rules_messages = db.get_rules_agreement_messages(interaction.guild.id)
        if not rules_messages:
            await send_info(interaction, "Rules agreement tracking is not set up.\nAdministrators can use `/verify settings` to configure it.")
            return

        embed = discord.Embed(
            title="📋 Rules Agreement Configuration",
            description=f"Tracking {len(rules_messages)} message(s) for rules agreement.",
            color=discord.Color.blue(),
        )

        remove_on_verify = db.get_guild_setting(interaction.guild.id, 'rules_reaction_cleanup_on_verify_enabled', 'false').lower() == 'true'
        remove_on_leave = db.get_guild_setting(interaction.guild.id, 'rules_reaction_cleanup_on_leave_enabled', 'false').lower() == 'true'
        verified_role_name = db.get_guild_setting(interaction.guild.id, 'verified_role_name', 'verified')
        verified_role = discord.utils.get(interaction.guild.roles, name=verified_role_name)

        embed.add_field(name="🧹 Remove Reactions On Verify", value="🟢 Enabled" if remove_on_verify else "🔴 Disabled", inline=False)
        embed.add_field(name="🚪 Remove Reactions On Leave", value="🟢 Enabled" if remove_on_leave else "🔴 Disabled", inline=False)
        embed.add_field(name="✅ Verified Role", value=verified_role.mention if verified_role else f"{verified_role_name} (not found)", inline=False)

        for i, msg_data in enumerate(rules_messages, 1):
            embed.add_field(name=f"Message {i}", value=f"Channel: <#{msg_data['channel_id']}>\n[Jump to message]({msg_data.get('jump_url', '#')})", inline=False)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="cleanup", description="Remove tracked rules reactions for verified and/or departed users (Admin only)")
    @app_commands.describe(dry_run="Preview counts only without removing reactions", include_verified="Include members with the configured verified role", include_departed="Include users no longer in the server")
    @owner_or_permissions(administrator=True)
    async def cleanup(self, interaction: discord.Interaction, dry_run: bool = False, include_verified: bool = True, include_departed: bool = True):
        if not await require_guild(interaction):
            return
        await run_rules_reaction_cleanup(interaction, dry_run, include_verified, include_departed)

    @app_commands.command(name="clear", description="Clear rules agreement configuration (Admin only)")
    @owner_or_permissions(administrator=True)
    async def clear(self, interaction: discord.Interaction):
        if not await require_guild(interaction):
            return

        rules_messages = db.get_rules_agreement_messages(interaction.guild.id)
        if not rules_messages:
            await send_info(interaction, "Rules agreement tracking is not currently set up.")
            return

        db.clear_rules_agreement_messages(interaction.guild.id)
        await send_success(interaction, f"Cleared rules agreement tracking ({len(rules_messages)} message(s) removed).")
        logger.info(f"Rules agreement cleared by {interaction.user} in {interaction.guild.name}")
