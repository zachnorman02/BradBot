"""Automatic role-assignment rules: when a member has a trigger role, add/
remove other roles. Replaces admin_commands.py's `autorole` (5-way action
dispatch) with plain subcommands; the free-text role lists move into
AutomationRuleModal."""
import asyncio

import discord
from discord import app_commands

from commands.common import GuildOnlyGroup
from commands.permissions.modals import AutomationRuleModal
from database import db
from utils.role_rules import group_rules_by_effect, plan_role_changes
from utils.embeds import build_line_report
from utils.paged_select import PagedSelectView
from utils.interaction_helpers import send_error


def rule_remove_view(guild: discord.Guild, rules: list[dict]) -> PagedSelectView:
    """Paged dropdown of a guild's active auto-role rules; picking one
    deletes it immediately -- nothing to type, just one thing to pick."""
    options = []
    for rule in rules:
        trigger = guild.get_role(rule['trigger_role_id'])
        options.append(discord.SelectOption(
            label=rule['rule_name'][:100],
            value=rule['rule_name'][:100],
            description=f"Trigger: {trigger.name if trigger else 'deleted role'}"[:100],
        ))

    async def on_pick(interaction: discord.Interaction, rule_name: str):
        db.remove_role_rule(interaction.guild.id, rule_name)
        await interaction.response.edit_message(content=f"🗑️ Removed role rule `{rule_name}`", view=None)

    return PagedSelectView(options, on_pick, "Select a rule to delete...")


def build_compliance_embeds(issues: list[str], checked: int,
                            title: str = "🔍 Role Rule Compliance Check",
                            footer: str = None, heading: str = "⚠️ Issues Found",
                            all_clear: str = "No compliance issues found!") -> list[discord.Embed]:
    """Report embeds for check_all/apply_all (see utils.embeds for limits)."""
    footer = footer or f"{checked} member(s) checked. Read-only: issues are not fixed automatically."
    return build_line_report(issues, title=title, footer=footer, heading=heading, all_clear=all_clear)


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
        await interaction.response.send_message(
            "Pick a rule to delete:", view=rule_remove_view(interaction.guild, rules), ephemeral=True
        )

    @app_commands.command(name="list", description="Show all auto-role rules")
    @app_commands.default_permissions(administrator=True)
    async def list_rules(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        rules = db.get_role_rules(interaction.guild.id)
        if not rules:
            await interaction.followup.send("📋 No role rules configured for this server.", ephemeral=True)
            return

        def mention(rid):
            role = interaction.guild.get_role(rid)
            return role.mention if role else f"<@&{rid}> (deleted)"

        # Rules with the same effect are shown together; they're still
        # separate rules (one trigger each) for configure/remove.
        blocks = []
        for group in group_rules_by_effect(rules):
            if len(group["names"]) == 1:
                title = f"📌 **{group['names'][0]}**"
                when = f"Trigger: {mention(group['triggers'][0])}"
            else:
                title = f"📌 **{len(group['names'])} rules** ({', '.join(group['names'])})"
                when = "When a member has any of: " + ", ".join(mention(r) for r in group["triggers"])
            parts = [title, when]
            if group["add"]:
                parts.append("Add: " + ", ".join(mention(r) for r in group["add"]))
            if group["remove"]:
                parts.append("Remove: " + ", ".join(mention(r) for r in group["remove"]))
            blocks.append("\n".join(parts) + "\n")
        for embed in build_line_report(blocks, title="⚙️ Automatic Role Assignment Rules", heading="Rules",
                                       footer="When rules disagree about a role, removal wins.",
                                       color=discord.Color.blue()):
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
