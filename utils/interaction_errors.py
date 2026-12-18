"""One place that answers the user when a slash command, context menu,
modal or button/select fails with an exception nobody caught.

Without it, a command that had already deferred ("BradBot is thinking…")
and then raised stayed that way until Discord gave up 15 minutes later, and
a failed modal showed Discord's generic "Something went wrong". Now the
user gets a short ephemeral error and the full traceback goes to the log.
"""
import discord
from discord import app_commands

from utils.logger import logger

GENERIC = "❌ Something went wrong running that. The error has been logged."


def _unwrap(error: BaseException) -> BaseException:
    while isinstance(error, (app_commands.CommandInvokeError, app_commands.TransformerError)) and error.__cause__:
        error = error.__cause__
    return getattr(error, "original", error)


async def _reply(interaction: discord.Interaction, message: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except Exception as e:  # expired interaction, missing access, ...
        logger.warning(f"Could not send error reply: {e}")


async def report_interaction_error(interaction: discord.Interaction, error: BaseException, where: str) -> None:
    if isinstance(error, app_commands.CheckFailure):
        # Permission/guild checks answer the user themselves; only fill in
        # if one didn't.
        if not interaction.response.is_done():
            await _reply(interaction, "❌ You can't use this here.")
        return
    if isinstance(error, app_commands.CommandOnCooldown):
        await _reply(interaction, f"⏳ Slow down: try again in {error.retry_after:.0f}s.")
        return

    original = _unwrap(error)
    user = getattr(interaction, "user", None)
    logger.error(f"Unhandled error in {where} (user {getattr(user, 'id', '?')}): {original!r}", exc_info=original)
    detail = f"{type(original).__name__}: {original}"[:180]
    await _reply(interaction, f"{GENERIC}\n-# {detail}")


def install(tree: app_commands.CommandTree) -> None:
    """Route every unhandled interaction error through report_interaction_error."""

    @tree.error
    async def _on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
        name = interaction.command.qualified_name if interaction.command else "app command"
        await report_interaction_error(interaction, error, f"/{name}")

    async def _modal_on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await report_interaction_error(interaction, error, f"modal {type(self).__name__}")

    async def _view_on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        await report_interaction_error(interaction, error, f"{type(self).__name__} / {type(item).__name__}")

    # Defaults for every Modal and View that doesn't define its own on_error
    # (none in this codebase do).
    discord.ui.Modal.on_error = _modal_on_error
    # BaseView is where View and LayoutView get on_error from.
    view_base = getattr(discord.ui.view, "BaseView", discord.ui.View)
    view_base.on_error = _view_on_error
