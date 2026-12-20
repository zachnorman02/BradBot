"""Alarm commands. `set` collects channel/tts/tone/alternate/repeat as native
params, then opens AlarmSetModal for the free-text time/message/interval/tz
fields (previously all 9 were slash-command string params)."""
import discord
from discord import app_commands

from database import db
from utils.logger import logger
from utils.interaction_helpers import send_error, require_guild
from commands.alarm.helpers import ALARM_TASKS
from commands.alarm.modals import AlarmSetModal
from utils.embeds import build_line_report
from utils.paged_select import PagedSelectView


def cancel_alarms(guild_id: int, alarm_ids) -> int:
    """Stop and delete alarms of this guild; returns how many were found."""
    known = {str(r[0]) for r in db.get_alarms_for_guild(guild_id)}
    count = 0
    for aid in alarm_ids:
        if str(aid) not in known:
            continue
        task = ALARM_TASKS.pop(aid, None) or ALARM_TASKS.pop(str(aid), None)
        if task:
            task.cancel()
        try:
            db.delete_alarm(aid)
        except Exception as e:
            logger.error(f"Failed to delete alarm {aid}: {e}")
        count += 1
    return count


def alarm_cancel_view(guild_id: int, rows) -> PagedSelectView:
    options = [discord.SelectOption(label="Cancel all alarms", value="all", emoji="🗑️")]
    options += [discord.SelectOption(label=f"{r[0]}: {r[4] or '(no message)'}"[:100], value=str(r[0]),
                                     description=f"Fires at {r[10]}"[:100]) for r in rows]

    async def on_pick(interaction: discord.Interaction, value: str):
        ids = [r[0] for r in db.get_alarms_for_guild(guild_id)] if value == "all" else [value]
        count = cancel_alarms(guild_id, ids)
        text = (f"Cancelled {count} alarm(s)." if value == "all"
                else f"Cancelled alarm `{value}`." if count else "That alarm already fired or was cancelled.")
        await interaction.response.edit_message(content=text, view=None)

    return PagedSelectView(options, on_pick, "Pick an alarm to cancel...")


class AlarmGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name='alarm', description='Set simple alarms (message or TTS)')

    @app_commands.command(name='set', description='Set an alarm (opens a form for time/message/repeat)')
    @app_commands.describe(
        channel='Channel to send the alarm to (defaults to current channel)',
        tts='If true, try to speak the message in voice if connected',
        tone='If true, play a loud tone in voice instead of TTS',
        alternate='If true and both tone+tts are set, alternate tone and TTS (tone->tts->tone)',
        repeat='Number of times to play the alarm audio (default 1, max 10; 0 = hold continuously until cancelled)',
    )
    async def set(self, interaction: discord.Interaction, channel: discord.TextChannel = None, tts: bool = False, tone: bool = False, alternate: bool = False, repeat: int = 1):
        if not await require_guild(interaction):
            return
        await interaction.response.send_modal(AlarmSetModal(channel or interaction.channel, tts, tone, alternate, repeat))

    @app_commands.command(name='list', description='List scheduled alarms for this server, and cancel them')
    async def list(self, interaction: discord.Interaction):
        if not await require_guild(interaction):
            return

        try:
            rows = db.get_alarms_for_guild(interaction.guild.id)
        except Exception as e:
            logger.error(f"Failed to query alarms: {e}")
            await send_error(interaction, f'Failed to query alarms: {e}')
            return

        if not rows:
            await interaction.response.send_message('No alarms scheduled.', ephemeral=True)
            return

        lines = []
        for r in rows:
            aid, guild_id, creator_id, channel_id, msg, tts_flag, tone_flag, alternate_flag, repeat_val, interval_seconds, fire_at = r
            flags = []
            if tts_flag and str(tts_flag).lower() in ('true', 't', '1'):
                flags.append('tts')
            if tone_flag and str(tone_flag).lower() in ('true', 't', '1'):
                flags.append('tone')
            if alternate_flag and str(alternate_flag).lower() in ('true', 't', '1'):
                flags.append('alternate')
            if repeat_val and int(repeat_val) > 1:
                flags.append(f'repeat={int(repeat_val)}')
            if interval_seconds:
                try:
                    iv = int(interval_seconds)
                    if iv % 86400 == 0:
                        flags.append(f'interval={iv // 86400}d')
                    elif iv % 3600 == 0:
                        flags.append(f'interval={iv // 3600}h')
                    elif iv % 60 == 0:
                        flags.append(f'interval={iv // 60}m')
                    else:
                        flags.append(f'interval={iv}s')
                except Exception:
                    flags.append(f'interval={interval_seconds}')
            flagstr = f" [{', '.join(flags)}]" if flags else ''
            lines.append(f'`{aid}` -> {msg or "(no message)"}{flagstr} (fires at {fire_at})')

        # Also covers the former /alarm cancel command: pick one below.
        embeds = build_line_report(lines, title="⏰ Scheduled Alarms", heading="Alarms",
                                   footer="Pick an alarm below to cancel it.")
        await interaction.response.send_message(embed=embeds[0], view=alarm_cancel_view(interaction.guild.id, rows)
                                                if len(embeds) == 1 else None, ephemeral=True)
        for i, embed in enumerate(embeds[1:], 1):
            last = i == len(embeds) - 1
            await interaction.followup.send(embed=embed, ephemeral=True,
                                            **({"view": alarm_cancel_view(interaction.guild.id, rows)} if last else {}))
