"""Automatic role-assignment rules: when a member has a trigger role, add/
remove other roles. Replaces admin_commands.py's `autorole` (5-way action
dispatch) with plain subcommands; the free-text role lists move into
AutomationRuleModal."""
import asyncio

import discord
from discord import app_commands

from commands.common import GuildOnlyGroup
from commands.permissions.helpers import rule_name_for_ids
from commands.permissions.modals import AutomationRuleModal
from database import db
from utils.role_rules import (combinable_groups, describe, describe_rule, group_rules_by_effect,
                              plan_role_changes, triggers_of)
from utils.embeds import build_line_report
from utils.paged_select import PagedSelectView
from utils.interaction_helpers import send_error


def _plain(guild: discord.Guild):
    def name(rid):
        role = guild.get_role(rid)
        return role.name if role else "(deleted role)"
    return name


def _rule_option(guild: discord.Guild, rule: dict) -> discord.SelectOption:
    return discord.SelectOption(label=rule['rule_name'][:100], value=str(rule['id']),
                                description=describe(rule, _plain(guild))[:100])


def rule_remove_view(guild: discord.Guild, rules: list[dict]) -> PagedSelectView:
    """Paged dropdown of a guild's active auto-role rules; picking one
    deletes it immediately -- nothing to type, just one thing to pick."""
    async def on_pick(interaction: discord.Interaction, value: str):
        rule = db.get_role_rule_by_id(interaction.guild.id, int(value))
        db.remove_role_rule_by_id(interaction.guild.id, int(value))
        label = rule['rule_name'] if rule else value
        await interaction.response.edit_message(content=f"🗑️ Removed role rule `{label}`", view=None)

    return PagedSelectView([_rule_option(guild, r) for r in rules], on_pick, "Select a rule to delete...")


NEW_RULE = "new"


def rule_configure_view(guild: discord.Guild, rules: list[dict], new_draft: dict = None) -> PagedSelectView:
    """"New rule" plus the existing rules; picking one opens the form."""
    options = [discord.SelectOption(label="➕ New rule", value=NEW_RULE, description="Start an empty rule")]
    options += [_rule_option(guild, r) for r in rules]

    async def on_pick(interaction: discord.Interaction, value: str):
        if value == NEW_RULE:
            await interaction.response.send_modal(AutomationRuleModal(interaction.guild, draft=new_draft))
            return
        rule = db.get_role_rule_by_id(interaction.guild.id, int(value))
        if not rule or not rule['enabled']:
            await interaction.response.edit_message(content="That rule was changed or removed meanwhile; "
                                                    "run the command again.", view=None)
            return
        await interaction.response.send_modal(AutomationRuleModal(interaction.guild, editing=rule))

    return PagedSelectView(options, on_pick, "Pick a rule to edit, or start a new one...")


def combine_preview_text(guild: discord.Guild, groups: list[dict]) -> str:
    def mention(rid):
        return f"<@&{rid}>" if guild.get_role(rid) else "(deleted role)"
    total = sum(len(g["rules"]) for g in groups)
    lines = [f"**Combine {total} rules into {len(groups)}:**", ""]
    for g in groups:
        lines.append(f"• {len(g['rules'])} rules ({', '.join(g['names'])}) become one:")
        lines.append(f"  {describe_rule(g['triggers'], g['add'], g['remove'], name=mention)}")
    lines += ["", "-# Members end up with exactly the same roles; only how the rules are stored changes. "
              "The old rules are kept disabled."]
    text = "\n".join(lines)
    return text if len(text) <= 2000 else text[:1990] + "\n…"


class CombineRulesView(discord.ui.View):
    """Under /permissions automation list when rules share an effect.
    Shows a preview first; Confirm re-reads the rules so it can't act on a
    stale list."""

    def __init__(self, confirm: bool = False):
        super().__init__(timeout=600)
        if confirm:
            self.remove_item(self.start)
        else:
            self.remove_item(self.confirm)
            self.remove_item(self.cancel)

    @discord.ui.button(label="Combine rules that do the same thing", style=discord.ButtonStyle.primary)
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        groups = combinable_groups(db.get_role_rules(interaction.guild.id))
        if not groups:
            await interaction.response.send_message("Nothing to combine.", ephemeral=True)
            return
        await interaction.response.send_message(
            combine_preview_text(interaction.guild, groups), view=CombineRulesView(confirm=True),
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="Combine", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        groups = combinable_groups(db.get_role_rules(guild.id))
        for g in groups:
            db.combine_role_rules(guild.id, rule_name_for_ids(guild, g["triggers"], g["add"], g["remove"]), g["rules"])
        before, after = sum(len(g["rules"]) for g in groups), len(groups)
        await interaction.response.edit_message(
            content=f"✅ Combined {before} rules into {after}. `/permissions automation list` shows the result."
            if groups else "Nothing to combine anymore.", view=None)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled; nothing changed.", view=None)
        self.stop()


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

    @app_commands.command(name="configure", description="Create or edit an auto-role rule")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(trigger_role="Optional: jump to the rule for this role (or start one with it)")
    async def configure(self, interaction: discord.Interaction, trigger_role: discord.Role = None):
        if not db.connection_pool:
            db.init_pool()
        guild = interaction.guild
        rules = db.get_role_rules(guild.id)
        if trigger_role:
            rules = [r for r in rules if trigger_role.id in triggers_of(r)]
            new_draft = {'trigger_role_ids': [trigger_role.id]}
            if len(rules) == 1:
                await interaction.response.send_modal(AutomationRuleModal(guild, editing=rules[0]))
                return
        else:
            new_draft = None
        if not rules:
            await interaction.response.send_modal(AutomationRuleModal(guild, draft=new_draft))
            return
        about = f" using {trigger_role.mention}" if trigger_role else ""
        await interaction.response.send_message(
            f"Pick a rule{about} to edit, or start a new one:",
            view=rule_configure_view(guild, rules, new_draft), ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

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

        # Rules with the same effect are shown together (as "any of" their
        # triggers); they're still separate rules for configure/remove.
        blocks = []
        for group in group_rules_by_effect(rules):
            if len(group["names"]) == 1:
                title = f"📌 **{group['names'][0]}**"
            else:
                title = f"📌 **{len(group['names'])} rules** ({', '.join(group['names'])})"
            parts = [title, describe_rule(group["triggers"], group["add"], group["remove"],
                                          group["match_all"], group["undo"], mention)]
            blocks.append("\n".join(parts) + "\n")
        embeds = build_line_report(blocks, title="⚙️ Automatic Role Assignment Rules", heading="Rules",
                                   footer="When rules disagree about a role, removal wins.",
                                   color=discord.Color.blue())
        combinable = combinable_groups(rules)
        for i, embed in enumerate(embeds):
            if i == len(embeds) - 1 and combinable:
                await interaction.followup.send(embed=embed, view=CombineRulesView(), ephemeral=True)
            else:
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
