"""Birthday commands for users and servers.

Bug fix: the old `list_month_birthdays` method had no @app_commands.command
decorator, so it was dead/unregistered code. It's registered here as `month`.
"""
import calendar
import datetime as dt
from typing import Optional

import discord
from discord import app_commands

from database import db
from utils.interaction_helpers import send_error, send_success, send_info, require_guild, has_permission_or_owner
from commands.birthday.helpers import validate_birthday, format_birthday


class BirthdayChannelGroup(app_commands.Group):
    """Manage birthday announcement channels."""

    def __init__(self):
        super().__init__(name="channel", description="Manage birthday announcement channel")

    @app_commands.command(name="set", description="Set or clear the channel for birthday announcements")
    @app_commands.describe(channel="Channel where birthday pings will be sent", clear="Clear the birthday channel instead")
    @app_commands.default_permissions(manage_guild=True)
    async def set_channel(self, interaction: discord.Interaction, channel: discord.TextChannel = None, clear: bool = False):
        if not await require_guild(interaction):
            return
        if not await has_permission_or_owner(interaction, manage_guild=True):
            await send_error(interaction, "You need Manage Server to do that.")
            return

        if clear:
            db.set_guild_setting(interaction.guild.id, 'birthday_channel_id', '')
            await send_success(interaction, "Birthday channel cleared.")
            return

        if not channel:
            await send_error(interaction, "Please specify a channel, or pass clear=True to clear it.")
            return

        db.set_guild_setting(interaction.guild.id, 'birthday_channel_id', str(channel.id))
        await send_success(interaction, f"Birthday channel set to {channel.mention}.")


class BirthdayGroup(app_commands.Group):
    """Birthday commands for users and servers."""

    def __init__(self):
        super().__init__(name="birthday", description="Birthday settings")
        self.add_command(BirthdayChannelGroup())

    @app_commands.command(name="set", description="Set your birthday for this server (or someone else's, with Manage Server)")
    @app_commands.describe(year="Optional year (e.g., 1995)", month="Month number (1-12)", day="Day of month (1-31)",
                           user="Set someone else's birthday (needs Manage Server)")
    async def set_birthday(
        self, interaction: discord.Interaction,
        year: Optional[app_commands.Range[int, 1900, 2100]] = None,
        month: Optional[app_commands.Range[int, 1, 12]] = None,
        day: Optional[app_commands.Range[int, 1, 31]] = None,
        user: Optional[discord.Member] = None,
    ):
        """Also covers the former set_for command (the user option)."""
        if not await require_guild(interaction):
            return
        other = user is not None and user.id != interaction.user.id
        if other and not await has_permission_or_owner(interaction, manage_guild=True):
            await send_error(interaction, "You need Manage Server to set someone else's birthday.")
            return

        valid, error = validate_birthday(year, month, day)
        if not valid:
            await send_error(interaction, error)
            return

        target = user if other else interaction.user
        db.set_birthday(interaction.guild.id, target.id, year, month, day)
        date_text = format_birthday(year, month, day)
        prefix = f"Birthday set for {target.mention}: " if other else "Birthday set to "
        note = " (no day set, so no announcements)" if day is None else ""
        await send_success(interaction, f"{prefix}{date_text}{note}.")

    @app_commands.command(name="clear", description="Clear your birthday for this server")
    async def clear_birthday(self, interaction: discord.Interaction):
        if not await require_guild(interaction):
            return
        db.clear_birthday(interaction.guild.id, interaction.user.id)
        await send_success(interaction, "Birthday cleared.")

    @app_commands.command(name="list", description="List birthdays: everyone, one member's, a month's, or by age")
    @app_commands.describe(user="Show this member's birthday", month="Birthdays in this month (1-12)",
                           age="Members who are this age now")
    async def list_birthdays(self, interaction: discord.Interaction, user: Optional[discord.Member] = None,
                             month: Optional[app_commands.Range[int, 1, 12]] = None,
                             age: Optional[app_commands.Range[int, 1, 120]] = None):
        """Replaces view, month, age and the old list: no option lists
        everyone; each option narrows it."""
        if not await require_guild(interaction):
            return
        if sum(x is not None for x in (user, month, age)) > 1:
            await send_error(interaction, "Pick one of user, month or age.")
            return
        if user:
            await self._show_one(interaction, user)
            return
        if age is not None:
            await self._by_age(interaction, age)
            return
        if month is not None:
            title = f"🎂 Birthdays in {calendar.month_name[month]}"
            entries, empty = db.get_birthdays_for_month(interaction.guild.id, month), \
                f"No birthdays recorded for {calendar.month_name[month]}."
        else:
            title, entries, empty = "🎂 All birthdays", db.get_birthdays_for_guild(interaction.guild.id), \
                "No birthdays recorded."
        lines = []
        for entry in entries:
            member = interaction.guild.get_member(entry['user_id'])
            if not member:
                continue
            m, d = entry.get('month') or month, entry.get('day')
            lines.append(f"- {member.mention} — {calendar.month_name[m]}"
                         + (" (day unknown)" if d is None else f" {d:02d}"))
        if not lines:
            await send_info(interaction, empty)
            return
        await self._send_lines(interaction, title, lines)

    async def _send_lines(self, interaction, title, lines):
        response = title + "\n" + "\n".join(lines)
        if len(response) > 1900:
            response = response[:1900] + "\n... (truncated)"
        await interaction.response.send_message(response, ephemeral=True)

    async def _show_one(self, interaction, target):
        entry = db.get_birthday(interaction.guild.id, target.id)
        if not entry:
            whose = "You haven't" if target.id == interaction.user.id else f"{target.mention} hasn't"
            await send_info(interaction, f"{whose} set a birthday for this server yet.", ephemeral=True)
            return
        date_text = format_birthday(entry.get('year'), entry.get('month'), entry.get('day'))
        whose = "Your birthday" if target.id == interaction.user.id else f"{target.mention}'s birthday"
        await interaction.response.send_message(f"🎂 {whose} for this server: {date_text}", ephemeral=True)

    async def _by_age(self, interaction, age):
        today = dt.datetime.now(dt.timezone.utc).date()
        matches = []
        for entry in db.get_birthdays_with_year_and_day(interaction.guild.id):
            member = interaction.guild.get_member(entry['user_id'])
            if not member:
                continue
            year, month, day = entry.get('year'), entry.get('month'), entry.get('day')
            if year is None or day is None:
                continue
            computed = today.year - year - (1 if (month, day) > (today.month, today.day) else 0)
            if computed == age:
                matches.append(f"- {member.mention}")
        if not matches:
            await send_info(interaction, f"No users with age {age} found.")
            return
        await self._send_lines(interaction, f"🎉 Users with age {age}:", matches)
