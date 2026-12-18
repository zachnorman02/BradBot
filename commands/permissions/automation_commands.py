"""Automatic role-assignment rules: when a member has a trigger role, add/
remove other roles. Replaces admin_commands.py's `autorole` (5-way action
dispatch) with plain subcommands; the free-text role lists move into
AutomationRuleModal."""
import asyncio

import discord
from discord import app_commands, ui

from commands.common import GuildOnlyGroup
from commands.permissions.modals import AutomationRuleModal
from database import db
from utils.role_rules import plan_role_changes
from utils.interaction_helpers import send_error


class RuleRemoveSelect(ui.Select):
    """Dropdown of a guild's active auto-role rules; picking one deletes it
    immediately -- no modal needed since there's nothing to type, just one
    thing to pick."""

    def __init__(self, guild: discord.Guild, rules: list[dict]):
        options = []
        for rule in rules[:25]:
            trigger = guild.get_role(rule['trigger_role_id'])
            options.append(discord.SelectOption(
                label=rule['rule_name'][:100],
                value=rule['rule_name'],
                description=f"Trigger: {trigger.name if trigger else 'deleted role'}"[:100],
            ))
        super().__init__(placeholder="Select a rule to delete...", options=options)

    async def callback(self, interaction: discord.Interaction):
        rule_name = self.values[0]
        db.remove_role_rule(interaction.guild.id, rule_name)
        await interaction.response.edit_message(content=f"🗑️ Removed role rule `{rule_name}`", view=None)


class RuleRemoveView(ui.View):
    def __init__(self, guild: discord.Guild, rules: list[dict]):
        super().__init__(timeout=300)
        self.add_item(RuleRemoveSelect(guild, rules))


# Discord limits: 1,024 characters per embed field, 25 fields and 6,000
# characters per embed, 10 embeds per message. Stay well inside them.
_FIELD_CHARS = 1000
_FIELDS_PER_EMBED = 5
_MAX_EMBEDS = 5


def build_compliance_embeds(issues: list[str], checked: int,
                            title: str = "🔍 Role Rule Compliance Check",
                            footer: str = None, heading: str = "⚠️ Issues Found",
                            all_clear: str = "No compliance issues found!") -> list[discord.Embed]:
    """A report as one or more embeds that never exceed Discord's limits,
    however many lines there are (beyond the cap it says how many more
    there were)."""
    footer = footer or f"{checked} member(s) checked. Read-only: issues are not fixed automatically."
    if not issues:
        embed = discord.Embed(title=title, color=discord.Color.blue())
        embed.add_field(name="✅ All Clear", value=all_clear, inline=False)
        embed.set_footer(text=footer)
        return [embed]

    chunks, current = [], ""
    for line in issues:
        line = line[:_FIELD_CHARS]
        if current and len(current) + 1 + len(line) > _FIELD_CHARS:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)

    capacity = _FIELDS_PER_EMBED * _MAX_EMBEDS
    shown, hidden = chunks[:capacity], chunks[capacity:]
    hidden_lines = sum(c.count("\n") + 1 for c in hidden)

    embeds = []
    for i in range(0, len(shown), _FIELDS_PER_EMBED):
        embed = discord.Embed(title=title if not embeds else f"{title} (cont.)", color=discord.Color.orange())
        for j, chunk in enumerate(shown[i:i + _FIELDS_PER_EMBED]):
            name = f"{heading} ({len(issues)})" if i + j == 0 else "\u200b"
            embed.add_field(name=name, value=chunk, inline=False)
        embeds.append(embed)
    if hidden_lines:
        embeds[-1].add_field(name="...", value=f"and {hidden_lines} more", inline=False)
    embeds[-1].set_footer(text=footer)
    return embeds


def collect_rule_changes(guild: discord.Guild, rules: list):
    """(report lines, members checked, [(member, plan)] needing changes)."""
    lines, pending, checked = [], [], 0
    for member in guild.members:
        if member.bot:
            continue
        checked += 1
        plan = plan_role_changes(rules, {r.id for r in member.roles})
        if plan.empty:
            continue
        pending.append((member, plan))
        for rid in sorted(plan.to_add):
            if guild.get_role(rid):
                lines.append(f"{member.mention} missing <@&{rid}> (rule: {plan.reason[rid]})")
        for rid in sorted(plan.to_remove):
            if guild.get_role(rid):
                lines.append(f"{member.mention} still has <@&{rid}> (rule: {plan.reason[rid]})")
    return lines, checked, pending


class PermissionsAutomationGroup(GuildOnlyGroup):
    """Automatic role assignment rules keyed on a trigger role."""

    def __init__(self):
        super().__init__(name="automation", description="Automatic role assignment rules")

    @app_commands.command(name="configure", description="Create or update an auto-role rule")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(trigger_role="Role that triggers this rule when added to a member")
    async def configure(self, interaction: discord.Interaction, trigger_role: discord.Role):
        if not db.connection_pool:
            db.init_pool()
        existing = db.get_active_role_rule_for_trigger(interaction.guild.id, trigger_role.id)
        await interaction.response.send_modal(AutomationRuleModal(trigger_role=trigger_role, existing=existing))

    @app_commands.command(name="remove", description="Delete an auto-role rule")
    @app_commands.default_permissions(administrator=True)
    async def remove(self, interaction: discord.Interaction):
        rules = db.get_role_rules(interaction.guild.id)
        if not rules:
            await interaction.response.send_message("📋 No role rules configured for this server.", ephemeral=True)
            return
        if len(rules) > 25:
            await interaction.response.send_message(
                "⚠️ Too many rules to list in one dropdown (25 max) -- delete a few, then try again.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            "Pick a rule to delete:", view=RuleRemoveView(interaction.guild, rules), ephemeral=True
        )

    @app_commands.command(name="list", description="Show all auto-role rules")
    @app_commands.default_permissions(administrator=True)
    async def list_rules(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        rules = db.get_role_rules(interaction.guild.id)
        if not rules:
            await interaction.followup.send("📋 No role rules configured for this server.", ephemeral=True)
            return

        embed = discord.Embed(title="⚙️ Automatic Role Assignment Rules", description=f"Found {len(rules)} rule(s)", color=discord.Color.blue())
        for rule in rules:
            trigger = interaction.guild.get_role(rule['trigger_role_id'])
            trigger_name = trigger.mention if trigger else f"<@&{rule['trigger_role_id']}> (deleted)"

            add_roles = [(interaction.guild.get_role(rid).mention if interaction.guild.get_role(rid) else f"<@&{rid}> (deleted)") for rid in rule['roles_to_add']]
            remove_roles = [(interaction.guild.get_role(rid).mention if interaction.guild.get_role(rid) else f"<@&{rid}> (deleted)") for rid in rule['roles_to_remove']]

            value_parts = [f"**Trigger:** {trigger_name}"]
            if add_roles:
                value_parts.append(f"**Add:** {', '.join(add_roles)}")
            if remove_roles:
                value_parts.append(f"**Remove:** {', '.join(remove_roles)}")
            embed.add_field(name=f"📌 {rule['rule_name']}", value="\n".join(value_parts), inline=False)

        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="check_all", description="Check all members for auto-role rule compliance (read-only)")
    @app_commands.default_permissions(administrator=True)
    async def check_all(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        rules = db.get_role_rules(interaction.guild.id)
        if not rules:
            await send_error(interaction, "No role rules configured.")
            return

        # Same plan the rule engine applies (removals win over additions), so
        # this reports exactly what the bot would change -- e.g. no "missing
        # lvl 0" for members whose level rule removes it.
        issues, checked, _ = collect_rule_changes(interaction.guild, rules)

        for embed in build_compliance_embeds(issues, checked):
            await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="apply_all", description="Apply all auto-role rules to every member (dry run by default)")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(dry_run="If True (default), only report what would change")
    async def apply_all(self, interaction: discord.Interaction, dry_run: bool = True):
        """Bring every member in line with the auto-role rules -- the same
        plan the live handler and the nightly sweep use. Handy after the bot
        was offline, or after adding/changing a rule."""
        await interaction.response.defer(ephemeral=True)
        rules = db.get_role_rules(interaction.guild.id)
        if not rules:
            await send_error(interaction, "No role rules configured.")
            return

        lines, checked, pending = collect_rule_changes(interaction.guild, rules)
        changed, failed = 0, 0
        if not dry_run:
            from core.tasks import apply_role_rules  # local import: core.tasks imports command helpers
            for member, _ in pending:
                if await apply_role_rules(member, rules, context=f"Apply all by {interaction.user}"):
                    changed += 1
                else:
                    failed += 1
                await asyncio.sleep(0.5)  # pace role edits

        if dry_run:
            title, heading = "📋 DRY RUN: Apply Role Rules", "Would change"
            footer = f"{checked} member(s) checked, {len(pending)} would change. Run with dry_run: False to apply."
        else:
            title, heading = "✅ Applied Role Rules", "Changed"
            footer = f"{checked} member(s) checked, {changed} changed" + (f", {failed} failed (see bot log)" if failed else "") + "."
        for embed in build_compliance_embeds(lines, checked, title=title, footer=footer, heading=heading,
                                             all_clear="Every member already matches the rules."):
            await interaction.followup.send(embed=embed, ephemeral=True)
