"""Refreshable list views for the permissions domain.

Unlike the pre-reorg versions, these take just a guild and call the
standalone embed-builder helpers directly, instead of holding a reference to
the command-group instance that defined them.
"""
import discord
from discord import ui

from commands.permissions.helpers import build_channel_restrictions_embed, build_conditional_role_configs_embed
from commands.permissions import conditional_actions
from database import db
from utils.interaction_helpers import has_permission_or_owner


class ChannelRestrictionListView(ui.View):
    """Channel restrictions list: refresh, apply to current members (all
    restricted channels, or one picked from the dropdown)."""

    def __init__(self, guild: discord.Guild):
        super().__init__(timeout=300)
        self.guild = guild
        channel_ids = []
        for r in db.get_channel_restrictions(guild.id):
            if r['channel_id'] not in channel_ids:
                channel_ids.append(r['channel_id'])
        options = [discord.SelectOption(label=f"#{ch.name}"[:100], value=str(ch.id))
                   for cid in channel_ids[:25] if (ch := guild.get_channel(cid))]
        if options:
            self.one = ui.Select(placeholder="Apply to one channel's members...", options=options)
            self.one.callback = self._apply_one
            self.add_item(self.one)

    @ui.button(label="Apply to current members", style=discord.ButtonStyle.secondary)
    async def apply_all(self, interaction: discord.Interaction, button: ui.Button):
        if not await self._ensure_admin(interaction):
            return
        from commands.permissions.channel_commands import run_restriction_apply
        await run_restriction_apply(interaction)

    async def _apply_one(self, interaction: discord.Interaction):
        if not await self._ensure_admin(interaction):
            return
        from commands.permissions.channel_commands import run_restriction_apply
        await run_restriction_apply(interaction, self.guild.get_channel(int(self.one.values[0])))

    async def _ensure_admin(self, interaction: discord.Interaction) -> bool:
        if not await has_permission_or_owner(interaction, administrator=True):
            await interaction.response.send_message("❌ Admins only.", ephemeral=True)
            return False
        return True

    @ui.button(label="🔄 Refresh", style=discord.ButtonStyle.blurple)
    async def refresh(self, interaction: discord.Interaction, button: ui.Button):
        if not await self._ensure_admin(interaction):
            return
        embed = build_channel_restrictions_embed(self.guild)
        await interaction.response.edit_message(embed=embed, view=self)


class ConditionalRoleListView(ui.View):
    """/permissions conditional list: refresh, plus a dropdown of configured
    roles that opens a role's details (eligible members, overrides) with
    Edit / Remove buttons."""

    def __init__(self, guild: discord.Guild):
        super().__init__(timeout=300)
        self.guild = guild
        configs = db.get_all_conditional_role_configs(guild.id)
        options = []
        for config in configs[:25]:
            role = guild.get_role(config['role_id'])
            options.append(discord.SelectOption(label=(role.name if role else f"Deleted role {config['role_id']}")[:100],
                                                value=str(config['role_id'])))
        if options:
            self.pick = ui.Select(placeholder="Show a role's eligible members and overrides...", options=options)
            self.pick.callback = self._picked
            self.add_item(self.pick)

    async def _ensure_admin(self, interaction: discord.Interaction) -> bool:
        if not await has_permission_or_owner(interaction, administrator=True):
            await interaction.response.send_message("❌ Admins only.", ephemeral=True)
            return False
        return True

    @ui.button(label="🔄 Refresh", style=discord.ButtonStyle.blurple)
    async def refresh(self, interaction: discord.Interaction, button: ui.Button):
        if not await self._ensure_admin(interaction):
            return
        embed = build_conditional_role_configs_embed(self.guild)
        await interaction.response.edit_message(embed=embed, view=ConditionalRoleListView(self.guild))

    async def _picked(self, interaction: discord.Interaction):
        if not await self._ensure_admin(interaction):
            return
        role_id = int(self.pick.values[0])
        await interaction.response.send_message(
            embed=conditional_actions.role_details_embed(self.guild, role_id),
            view=ConditionalRoleDetailView(self.guild, role_id), ephemeral=True)


class ConditionalRoleDetailView(ui.View):
    """Edit or remove one conditional role's configuration."""

    def __init__(self, guild: discord.Guild, role_id: int, confirming: bool = False):
        super().__init__(timeout=300)
        self.guild, self.role_id = guild, role_id
        if confirming:
            self.remove_item(self.edit)
            self.remove_item(self.remove)
        else:
            self.remove_item(self.confirm_remove)
            self.remove_item(self.cancel)

    @ui.button(label="Edit configuration", style=discord.ButtonStyle.secondary)
    async def edit(self, interaction: discord.Interaction, button: ui.Button):
        from commands.permissions.modals import ConditionalRoleConfigModal
        role = self.guild.get_role(self.role_id)
        if not role:
            await interaction.response.send_message("That role was deleted; you can only remove it.", ephemeral=True)
            return
        existing = db.get_conditional_role_config(self.guild.id, self.role_id)
        await interaction.response.send_modal(ConditionalRoleConfigModal(role=role, existing=existing))

    @ui.button(label="Remove configuration", style=discord.ButtonStyle.danger)
    async def remove(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.edit_message(
            content="Remove this conditional role's configuration? Its eligibility list and overrides stop "
                    "being used. The role itself isn't touched.",
            view=ConditionalRoleDetailView(self.guild, self.role_id, confirming=True))

    @ui.button(label="Yes, remove it", style=discord.ButtonStyle.danger)
    async def confirm_remove(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.edit_message(
            content=conditional_actions.remove_config(self.guild, self.role_id), embed=None, view=None)

    @ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.edit_message(content=None, view=ConditionalRoleDetailView(self.guild, self.role_id))


class ConditionalMemberView(ui.View):
    """/permissions conditional member: one member + one conditional role,
    with Grant / Revoke eligibility / Override buttons. Replaces the former
    check, grant, revoke and set_override commands."""

    def __init__(self, guild: discord.Guild, user: discord.Member, role: discord.Role, override_on: bool):
        super().__init__(timeout=600)
        self.guild, self.user, self.role = guild, user, role
        self.override.label = "Turn override off" if override_on else "Turn override on"
        self.override_on = override_on

    async def _run(self, interaction: discord.Interaction, action):
        await interaction.response.defer()
        result = await action()
        member = self.guild.get_member(self.user.id) or self.user
        status, override_on = conditional_actions.member_status(self.guild, member, self.role)
        await interaction.edit_original_response(
            content=f"{status}\n\n{result}",
            view=ConditionalMemberView(self.guild, member, self.role, override_on),
            allowed_mentions=discord.AllowedMentions.none())

    @ui.button(label="Grant", style=discord.ButtonStyle.success)
    async def grant(self, interaction: discord.Interaction, button: ui.Button):
        await self._run(interaction, lambda: conditional_actions.grant(self.guild, self.user, self.role, interaction.user))

    @ui.button(label="Revoke eligibility", style=discord.ButtonStyle.secondary)
    async def revoke(self, interaction: discord.Interaction, button: ui.Button):
        async def act():
            return conditional_actions.revoke(self.guild, self.user, self.role)
        await self._run(interaction, act)

    @ui.button(label="Turn override on", style=discord.ButtonStyle.secondary)
    async def override(self, interaction: discord.Interaction, button: ui.Button):
        await self._run(interaction, lambda: conditional_actions.set_override(
            self.guild, self.user, self.role, not self.override_on, interaction.user))
