"""Conditional role assignment: roles that are only granted when a member
doesn't have configured "blocking" roles, optionally deferred while they
hold a "deferral" role. Replaces admin_commands.py's single `conditionalrole`
command (13-way action dispatch) with plain, purpose-named subcommands.
"""
import discord
from discord import app_commands

from commands.common import GuildOnlyGroup
from commands.permissions.helpers import build_conditional_role_configs_embed, should_defer_assignment
from commands.permissions.modals import ConditionalRoleConfigModal
from commands.permissions.views import ConditionalRoleListView
from database import db
from utils.embeds import build_line_report
from utils.interaction_helpers import send_error, send_success, error_response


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

    @app_commands.command(name="remove_config", description="Remove a conditional role's configuration")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(role="The configured role")
    async def remove_config(self, interaction: discord.Interaction, role: discord.Role):
        await interaction.response.defer(ephemeral=True)
        if not db.get_conditional_role_config(interaction.guild.id, role.id):
            await send_error(interaction, f"{role.mention} is not configured as a conditional role.")
            return
        db.remove_conditional_role_config(interaction.guild.id, role.id)
        await send_success(interaction, f"Removed conditional role configuration for {role.mention}")

    @app_commands.command(name="list", description="List all configured conditional roles")
    @app_commands.default_permissions(administrator=True)
    async def list_configs(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        embed = build_conditional_role_configs_embed(interaction.guild)
        await interaction.followup.send(embed=embed, view=ConditionalRoleListView(interaction.guild))

    @app_commands.command(name="list_eligible", description="Show users currently marked eligible for a conditional role")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(role="The configured role")
    async def list_eligible(self, interaction: discord.Interaction, role: discord.Role):
        await interaction.response.defer(ephemeral=True)
        config = db.get_conditional_role_config(interaction.guild.id, role.id)
        if not config:
            await send_error(interaction, f"{role.mention} is not configured as a conditional role.\nUse `/permissions conditional configure` first.")
            return

        eligible_users = db.get_conditional_role_eligible_users(interaction.guild.id, role.id)
        if not eligible_users:
            await interaction.followup.send(f"📋 No users currently marked as eligible for {role.mention}.", ephemeral=True)
            return

        embed = discord.Embed(title=f"🔓 Eligible Users for {role.name}", description=f"Found {len(eligible_users)} eligible user(s)", color=discord.Color.green())
        for user_data in eligible_users[:25]:
            member = interaction.guild.get_member(user_data['user_id'])
            member_name = member.display_name if member else "Unknown User"
            marked_by = ""
            if user_data['marked_by_user_id']:
                marker = interaction.guild.get_member(user_data['marked_by_user_id'])
                marked_by = f"\nMarked by: {marker.mention if marker else 'Unknown'}"
            notes = f"\nNotes: {user_data['notes']}" if user_data['notes'] else ""
            embed.add_field(
                name=f"✅ {member_name}",
                value=f"<@{user_data['user_id']}> • {user_data['marked_at'].strftime('%Y-%m-%d')}{marked_by}{notes}",
                inline=False,
            )
        if len(eligible_users) > 25:
            embed.set_footer(text=f"Showing 25 of {len(eligible_users)} eligible users")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="revoke", description="Remove a user's eligibility for a conditional role")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="Target user", role="Configured role")
    async def revoke(self, interaction: discord.Interaction, user: discord.Member, role: discord.Role):
        await interaction.response.defer(ephemeral=True)
        if not db.get_conditional_role_config(interaction.guild.id, role.id):
            await send_error(interaction, f"{role.mention} is not configured as a conditional role.\nUse `/permissions conditional configure` first.")
            return
        db.unmark_conditional_role_eligible(interaction.guild.id, user.id, role.id)
        await send_success(interaction, f"Removed eligibility for {user.mention} to receive {role.mention}. (Does not remove the role if they already have it.)")

    @app_commands.command(name="check", description="Check a user's eligibility and override status for a conditional role")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="Target user", role="Configured role")
    async def check(self, interaction: discord.Interaction, user: discord.Member, role: discord.Role):
        await interaction.response.defer(ephemeral=True)
        is_eligible = db.is_conditional_role_eligible(interaction.guild.id, user.id, role.id)
        has_override = db.has_conditional_role_override(interaction.guild.id, user.id, role.id)

        status = f"✅ {user.mention} is eligible for {role.mention}." if is_eligible else f"❌ {user.mention} is NOT eligible for {role.mention}."
        if has_override:
            status += "\n🛡️ Override is enabled (blocking/deferral checks are bypassed)."
        await interaction.followup.send(status, ephemeral=True)

    @app_commands.command(name="set_override", description="Enable or disable the blocking/deferral bypass for a user")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="Target user", role="Configured role", enabled="True to enable the override, False to disable it")
    async def set_override(self, interaction: discord.Interaction, user: discord.Member, role: discord.Role, enabled: bool):
        await interaction.response.defer(ephemeral=True)
        db.set_conditional_role_override(interaction.guild.id, user.id, role.id, enabled)

        if not enabled:
            await send_success(interaction, f"Override disabled for {user.mention} on {role.mention}. Future checks will enforce blocking/deferral rules again.")
            return

        assigned_now = False
        if role not in user.roles:
            try:
                await user.add_roles(role, reason=f"Conditional role override enabled by {interaction.user.display_name}")
                assigned_now = True
            except discord.Forbidden:
                await send_error(interaction, f"Override enabled for {user.mention} on {role.mention}, but I couldn't assign the role due to permissions.")
                return
            except Exception as e:
                await error_response(interaction, e, context="set_override")
                return

        db.unmark_conditional_role_eligible(interaction.guild.id, user.id, role.id)
        result = f"🛡️ Override enabled for {user.mention} on {role.mention}."
        result += "\n✅ Role assigned immediately." if assigned_now else "\nℹ️ User already has the role."
        await interaction.followup.send(result, ephemeral=True)

    @app_commands.command(name="list_overrides", description="List active blocking/deferral overrides")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(role="Limit to a specific configured role (optional)")
    async def list_overrides(self, interaction: discord.Interaction, role: discord.Role = None):
        await interaction.response.defer(ephemeral=True)
        overrides = db.get_conditional_role_overrides(interaction.guild.id, role.id if role else None)
        if not overrides:
            await interaction.followup.send(
                f"📋 No active overrides found for {role.mention}." if role else "📋 No active conditional-role overrides found.", ephemeral=True
            )
            return

        title = f"🛡️ Active Overrides for {role.name}" if role else "🛡️ Active Conditional-Role Overrides"
        embed = discord.Embed(title=title, description=f"Found {len(overrides)} override(s)", color=discord.Color.blue())
        for entry in overrides[:25]:
            member = interaction.guild.get_member(entry['user_id'])
            role_obj = interaction.guild.get_role(entry['role_id'])
            user_text = member.mention if member else f"<@{entry['user_id']}>"
            role_text = role_obj.mention if role_obj else f"<@&{entry['role_id']}>"
            when_text = entry['updated_at'].strftime('%Y-%m-%d %H:%M UTC') if entry.get('updated_at') else "Unknown"
            embed.add_field(name=f"User: {user_text}", value=f"Role: {role_text}\nUpdated: {when_text}", inline=False)
        if len(overrides) > 25:
            embed.set_footer(text=f"Showing 25 of {len(overrides)} overrides")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="grant", description="Mark a user eligible for a conditional role and grant it immediately if the rules allow")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(user="Target user", role="Configured role")
    async def grant(self, interaction: discord.Interaction, user: discord.Member, role: discord.Role):
        await interaction.response.defer(ephemeral=True)
        config = db.get_conditional_role_config(interaction.guild.id, role.id)
        if not config:
            await send_error(interaction, f"{role.mention} is not configured as a conditional role.\nUse `/permissions conditional configure` first.")
            return

        has_override = db.has_conditional_role_override(interaction.guild.id, user.id, role.id)
        if has_override:
            try:
                await user.add_roles(role, reason=f"Conditional role override assignment by {interaction.user.display_name}")
                db.unmark_conditional_role_eligible(interaction.guild.id, user.id, role.id)
                await send_success(interaction, f"🛡️ Override active: assigned {role.mention} to {user.mention} (blocking/deferral ignored).")
            except discord.Forbidden:
                await send_error(interaction, f"I don't have permission to assign roles.\nMake sure my role is higher than {role.mention}.")
            except Exception as e:
                await error_response(interaction, e, context="conditional_grant")
            return

        # Mark eligible up front -- grant combines the old set_eligibility(True)
        # + assign into one step, so there's no separate "mark eligible first"
        # command to run before this one works.
        db.mark_conditional_role_eligible(interaction.guild.id, user.id, role.id, interaction.user.id)

        blocking_role_ids = config['blocking_role_ids']
        user_role_ids = {r.id for r in user.roles}
        blocking_roles_found = [interaction.guild.get_role(rid) for rid in blocking_role_ids if rid in user_role_ids]
        if blocking_roles_found:
            mentions = ', '.join(r.mention for r in blocking_roles_found if r)
            await send_error(interaction, f"Cannot assign {role.mention} to {user.mention}.\nThey have one or more blocking roles: {mentions}\n\nRemove these roles first.")
            return

        if role in user.roles:
            await interaction.followup.send(f"ℹ️ {user.mention} already has {role.mention}.", ephemeral=True)
            return

        if should_defer_assignment(user, config):
            deferral_role_names = [
                interaction.guild.get_role(did).name for did in config.get('deferral_role_ids', []) if interaction.guild.get_role(did)
            ]
            db.mark_conditional_role_eligible(
                interaction.guild.id, user.id, role.id, interaction.user.id,
                notes=f"Deferred: has deferral role(s): {', '.join(deferral_role_names)}",
            )
            await interaction.followup.send(
                f"⏳ {user.mention} has been marked as eligible for {role.mention}.\n"
                f"**Assignment deferred:** They currently have one or more deferral roles: {', '.join(deferral_role_names)}\n"
                f"The role will be assignable once these roles are removed.",
                ephemeral=True,
            )
            return

        try:
            await user.add_roles(role, reason=f"Conditional role assigned by {interaction.user.display_name}")
            db.mark_conditional_role_eligible(interaction.guild.id, user.id, role.id, interaction.user.id, notes="Assigned directly by admin")
            await send_success(interaction, f"Successfully assigned {role.mention} to {user.mention}!")
        except discord.Forbidden:
            await send_error(interaction, f"I don't have permission to assign roles.\nMake sure my role is higher than {role.mention}.")
        except Exception as e:
            await error_response(interaction, e, context="conditional_grant")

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
