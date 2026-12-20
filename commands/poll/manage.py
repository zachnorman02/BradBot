"""/poll manage: one panel per poll with Close/Reopen, Show/Hide responses
and Refresh buttons (formerly the close, reopen, toggle_show_responses and
refresh commands). The poll's creator or anyone with Manage Messages can
use it -- what those commands' own checks intended (three of them were
additionally gated on Manage Messages alone, which locked creators out).
"""
import discord
from discord import ui

from database import db
from utils.interaction_helpers import has_permission_or_owner
from utils.logger import logger
from commands.poll.views import PollView, ClosedPollView
from commands.poll.helpers import update_poll_embed


async def can_manage(interaction: discord.Interaction, poll_info: dict) -> bool:
    return poll_info['creator_id'] == interaction.user.id or \
        await has_permission_or_owner(interaction, manage_messages=True)


async def _poll_message(guild: discord.Guild, poll_info: dict):
    if not poll_info.get('message_id'):
        return None
    channel = guild.get_channel(poll_info['channel_id'])
    if not channel:
        return None
    return await channel.fetch_message(poll_info['message_id'])


async def close_poll(guild, poll_id, poll_info, actor) -> str:
    db.close_poll(poll_id)
    try:
        message = await _poll_message(guild, poll_info)
        if message:
            embed = message.embeds[0] if message.embeds else discord.Embed()
            embed.color = discord.Color.red()
            embed.title = "📊 Poll (CLOSED)"
            await message.edit(embed=embed, view=None)
    except Exception as e:
        logger.error(f"Could not edit poll message: {e}")
    logger.info(f"📊 Poll {poll_id} closed by {actor}")
    return f"✅ Poll #{poll_id} has been closed. No new responses will be accepted."


async def reopen_poll(guild, poll_id, poll_info, actor) -> str:
    if poll_info['is_active']:
        return "❌ This poll is already open."
    db.reopen_poll(poll_id)
    try:
        message = await _poll_message(guild, poll_info)
        if message:
            embed = message.embeds[0] if message.embeds else discord.Embed()
            embed.color = discord.Color.blue()
            embed.title = "📊 Poll"
            await message.edit(embed=embed, view=PollView(poll_id, poll_info['question']))
    except Exception as e:
        logger.error(f"Could not edit poll message: {e}")
    logger.info(f"📊 Poll {poll_id} reopened by {actor}")
    return f"✅ Poll #{poll_id} has been reopened. Responses are now accepted."


async def set_show_responses(guild, poll_id, poll_info, show: bool) -> str:
    db.set_poll_show_responses(poll_id, show)
    if poll_info.get('message_id'):
        channel = guild.get_channel(poll_info['channel_id'])
        if channel:
            try:
                await update_poll_embed(poll_id, channel, poll_info['message_id'])
            except Exception as e:
                logger.error(f"Could not refresh poll embed after toggling responses: {e}")
    return f"✅ Poll #{poll_id} is {'now showing' if show else 'no longer showing'} responses in its panel."


async def refresh_poll(guild, poll_id, poll_info, actor) -> str:
    if not poll_info.get('message_id'):
        return "❌ This poll doesn't have an associated message."
    try:
        message = await _poll_message(guild, poll_info)
        if not message:
            return "❌ Poll channel not found."
        await message.edit(view=PollView(poll_id, poll_info['question']) if poll_info['is_active'] else ClosedPollView())
        logger.info(f"📊 Poll {poll_id} refreshed by {actor}")
        return f"✅ Poll #{poll_id} has been refreshed! The button should work now."
    except discord.NotFound:
        return "❌ Poll message not found. It may have been deleted."
    except Exception as e:
        logger.error(f"Error fetching/editing poll message: {e}")
        return f"❌ Could not refresh poll message: {str(e)[:100]}"


def status_text(poll_id: int, poll_info: dict) -> str:
    return (f"**Poll #{poll_id}:** {poll_info['question'][:300]}\n"
            f"Status: {'open' if poll_info['is_active'] else 'closed'} • "
            f"Responses shown in its message: {'yes' if poll_info.get('show_responses') else 'no'}")


class PollManageView(ui.View):
    def __init__(self, poll_id: int, poll_info: dict):
        super().__init__(timeout=600)
        self.poll_id = poll_id
        self.remove_item(self.close if not poll_info['is_active'] else self.reopen)
        self.toggle.label = "Hide responses" if poll_info.get('show_responses') else "Show responses"

    async def _run(self, interaction: discord.Interaction, action):
        poll_info = db.get_poll(self.poll_id)
        if not poll_info:
            await interaction.response.edit_message(content="❌ Poll not found.", view=None)
            return
        if not await can_manage(interaction, poll_info):
            await interaction.response.send_message("❌ You don't have permission to manage this poll.", ephemeral=True)
            return
        await interaction.response.defer()
        try:
            result = await action(interaction.guild, poll_info)
        except Exception as e:
            logger.error(f"Error managing poll {self.poll_id}: {e}")
            result = "❌ An error occurred while updating the poll."
        fresh = db.get_poll(self.poll_id) or poll_info
        await interaction.edit_original_response(content=f"{status_text(self.poll_id, fresh)}\n\n{result}",
                                                 view=PollManageView(self.poll_id, fresh))

    @ui.button(label="Close poll", style=discord.ButtonStyle.danger)
    async def close(self, interaction: discord.Interaction, button: ui.Button):
        await self._run(interaction, lambda g, p: close_poll(g, self.poll_id, p, interaction.user))

    @ui.button(label="Reopen poll", style=discord.ButtonStyle.success)
    async def reopen(self, interaction: discord.Interaction, button: ui.Button):
        await self._run(interaction, lambda g, p: reopen_poll(g, self.poll_id, p, interaction.user))

    @ui.button(label="Show responses", style=discord.ButtonStyle.secondary)
    async def toggle(self, interaction: discord.Interaction, button: ui.Button):
        await self._run(interaction, lambda g, p: set_show_responses(g, self.poll_id, p, not p.get('show_responses')))

    @ui.button(label="Refresh buttons", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: ui.Button):
        await self._run(interaction, lambda g, p: refresh_poll(g, self.poll_id, p, interaction.user))
