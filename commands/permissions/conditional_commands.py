"""Conditional role assignment: roles that are only granted when a member
doesn't have configured "blocking" roles, optionally deferred while they
hold a "deferral" role. Replaces admin_commands.py's single `conditionalrole`
command (13-way action dispatch) with plain, purpose-named subcommands.
"""
import discord
from discord import app_commands

from commands.common import GuildOnlyGroup
from commands.permissions.helpers import build_conditional_role_configs_embed
from commands.permissions.modals import ConditionalRoleConfigModal
from commands.permissions import conditional_actions
from commands.permissions.views import ConditionalMemberView, ConditionalRoleListView
from database import db
from utils.embeds import build_line_report
from utils.interaction_helpers import send_error


class PermissionsConditionalGroup(GuildOnlyGroup):
    """Conditional role assignment with blocking/deferral roles."""

    def __init__(self):
        super().__init__(name="conditional", description="Conditional role assignment with blocking/deferral roles")

    @app_commands.command(name="configure", description="Configure a conditional role's blocking/deferral roles")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(role="The role to configure")
    async def configure(self, interaction: discord.Interaction, role: discord.Role):
        if not db.connection_pool:
            db.init_pool()
        existing = db.get_conditional_role_config(interaction.guild.id, role.id)
        await interaction.response.send_modal(ConditionalRoleConfigModal(role=role, existing=existing))

    @app_commands.command(name="list", description="List conditional roles; pick one to see eligible members and overrides")
    @app_commands.default_permissions(administrator=True)
    async def list_configs(self, interaction: discord.Interaction):
        """Also covers the former list_eligible, list_overrides and
        remove_config commands, through the role dropdown."""
        await interaction.response.defer(ephemeral=True)
        embed = build_conditional_role_configs_embed(interaction.guild)
        await interaction.followup.send(embed=embed, view=ConditionalRoleListView(interaction.guild))

    @app_commands.command(name="member", description="See and change a member's status for a conditional role")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="Target member", role="Configured conditional role")
    async def member(self, interaction: discord.Interaction, user: discord.Member, role: discord.Role):
        """Replaces check, grant, revoke and set_override: shows where the
        member stands, with buttons for each action."""
        status, override_on = conditional_actions.member_status(interaction.guild, user, role)
        configured = bool(db.get_conditional_role_config(interaction.guild.id, role.id))
        await interaction.response.send_message(
            status, view=ConditionalMemberView(interaction.guild, user, role, override_on) if configured else None,
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="bulk_check", description="Scan all members against all conditional role configs and apply/report changes")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(dry_run="If True, only report what would change without making changes")
    async def bulk_check(self, interaction: discord.Interaction, dry_run: bool = True):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        configs = db.get_all_conditional_role_configs(guild.id)
        if not configs:
            await send_error(interaction, "No conditional roles configured for this server.")
            return

        # Load overrides and eligibility for the whole server once, instead of
        # two queries per member per config (which took minutes and stalled
        # the bot while it ran).
        overrides = {(o['user_id'], o['role_id']) for o in db.get_conditional_role_overrides(guild.id)}
        eligible = {c['role_id']: {e['user_id'] for e in db.get_conditional_role_eligible_users(guild.id, c['role_id'])}
                    for c in configs}

        lines, errors = [], []
        removed = granted = 0

        async def change(member, role, add: bool, reason: str, unmark: bool, line: str):
            nonlocal removed, granted
            lines.append(line)
            if add:
                granted += 1
            else:
                removed += 1
            if dry_run or not role:
                return
            try:
                if add:
                    await member.add_roles(role, reason=reason)
                else:
                    await member.remove_roles(role, reason=reason)
                if unmark:
                    db.unmark_conditional_role_eligible(guild.id, member.id, role.id)
            except Exception as e:
                errors.append(f"⚠️ Failed to {'grant' if add else 'remove'} {role.name} for {member.mention}: {e}"[:300])

        async for member in guild.fetch_members(limit=None):
            if member.bot:
                continue
            member_role_ids = {r.id for r in member.roles}
            for config in configs:
                role_id = config['role_id']
                blocking = config.get('blocking_role_ids', [])
                deferral = config.get('deferral_role_ids', [])
                role = guild.get_role(role_id)
                role_name = role.name if role else f"Role {role_id}"
                has_role = role_id in member_role_ids
                has_blocking = any(r in member_role_ids for r in blocking)
                has_deferral = any(r in member_role_ids for r in deferral)

                if (member.id, role_id) in overrides:
                    if not has_role:
                        await change(member, role, True, "Conditional role override enabled", True,
                                     f"✨ Grant {role_name} to {member.mention} (override enabled)")
                    continue
                if has_role and has_blocking:
                    names = ", ".join(guild.get_role(r).mention for r in blocking if r in member_role_ids and guild.get_role(r))
                    await change(member, role, False, "Conditional role check: user has blocking roles", True,
                                 f"🗑️ Remove {role_name} from {member.mention} (blocking: {names or 'blocking role'})")
                    continue
                if has_role and has_deferral and deferral:
                    await change(member, role, False, "Conditional role check: user has deferral roles", False,
                                 f"🗑️ Remove {role_name} from {member.mention} (has deferral roles)")
                elif (member.id in eligible.get(role_id, set()) and not has_deferral and not has_role
                      and not has_blocking and deferral):
                    await change(member, role, True, "Conditional role check: criteria met", True,
                                 f"✨ Grant {role_name} to {member.mention} (eligible, deferral criteria met)")

        if dry_run:
            title = "📋 DRY RUN - Conditional Role Check"
            footer = f"Would remove {removed}, grant {granted}. Use dry_run: False to apply."
        else:
            title = "✅ EXECUTED - Conditional Role Check"
            footer = f"Removed {removed}, granted {granted}" + (f", {len(errors)} failed" if errors else "") + "."
        for embed in build_line_report(lines + errors, title=title, footer=footer, heading="Changes",
                                       all_clear="All conditional roles are correctly assigned!",
                                       color=discord.Color.blue() if dry_run else discord.Color.green()):
            await interaction.followup.send(embed=embed, ephemeral=True)
