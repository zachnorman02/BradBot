"""BradBot - Discord Bot Main Entry Point"""
# Standard library imports
import os
from typing import Literal

# Third-party imports
import discord
from discord.ext import commands
from dotenv import load_dotenv

# Local imports - Configuration
from config import (
    BOT_PREFIX,
    PANEL_TYPE_ADMIN_SETTINGS,
    PANEL_TYPE_COMMAND_SETTINGS,
    PANEL_TYPE_ISSUE_PANEL,
    SETTING_AUTO_BAN_SINGLE_SERVER,
    SETTING_AUTO_KICK_SINGLE_SERVER,
    DEFAULT_FALSE
)
from database import db
from utils.logger import logger
from utils.secrets_manager import load_secret_env

# Debug: Check environment at import time
logger.info(f"[IMPORT] DB_USER={os.getenv('DB_USER')}")
logger.info(f"[IMPORT] USE_IAM_AUTH={os.getenv('USE_IAM_AUTH')}")
logger.info(f"[IMPORT] AWS_ACCESS_KEY_ID={'SET' if os.getenv('AWS_ACCESS_KEY_ID') else 'NOT SET'}")

# Local imports - Command groups
from commands.registry import register_all
from commands.admin import AdminSettingsView, CommandToggleView
from commands.issues import IssuePanelView
from commands.link.reactions import handle_link_message_reaction
from commands.verification.helpers import handle_rules_agreement_reaction
from commands.poll import PollView

# Local imports - Core functionality
from core import (
    birthday_check,
    daily_booster_role_check,
    handle_counting_message,
    handle_message_delete,
    handle_message_edit,
    handle_message_mirror,
    handle_reply_notification,
    is_link_processing_exempt,
    member_activity_flush_check,
    on_guild_update_handler,
    on_member_remove_handler,
    on_member_update_handler,
    poll_auto_close_check,
    poll_results_refresh,
    process_message_links,
    record_member_activity,
    reminder_check,
    scheduled_role_check,
    send_processed_message,
    timer_check
)
from utils.ffmpeg_helper import ensure_ffmpeg, which_ffmpeg

# Load environment variables. load_secret_env() overwrites .env values with
# whatever's in AWS Secrets Manager, so local runs can set SKIP_SECRETS_MANAGER=1
# to keep .env authoritative instead.
load_dotenv()
if not os.getenv("SKIP_SECRETS_MANAGER"):
    load_secret_env()

# Setup Discord intents
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

# Initialize bot
bot = commands.Bot(command_prefix=BOT_PREFIX, intents=intents)

# ============================================================================
# COMMAND REGISTRATION
# ============================================================================

# Every group, context menu, and standalone command is registered here in
# one pass -- see commands/registry.py for the full list.
register_all(bot.tree)


# ============================================================================
# EVENT HANDLERS
# ============================================================================

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    """Handle member updates - delegate to core module"""
    await on_member_update_handler(before, after)


@bot.event
async def on_member_remove(member: discord.Member):
    """Handle member leave events - delegate to core module"""
    await on_member_remove_handler(member)


@bot.event
async def on_guild_update(before: discord.Guild, after: discord.Guild):
    """Handle guild feature changes (e.g. ENHANCED_ROLE_COLORS) - delegate to core module"""
    await on_guild_update_handler(before, after)

@bot.event
async def on_member_join(member: discord.Member):
    """Handle new members joining - check if they should be auto-kicked/banned"""
    guild = member.guild
    
    # Don't apply to bots
    if member.bot:
        return
    
    # Check if auto-kick for single-server members is enabled
    kick_enabled = db.get_guild_setting(guild.id, SETTING_AUTO_KICK_SINGLE_SERVER, DEFAULT_FALSE).lower() == 'true'
    ban_enabled = db.get_guild_setting(guild.id, SETTING_AUTO_BAN_SINGLE_SERVER, DEFAULT_FALSE).lower() == 'true'
    
    if not kick_enabled and not ban_enabled:
        return  # Feature disabled
    
    # Check if member is only in this server (and no other mutual servers with bot)
    mutual_guilds = member.mutual_guilds
    if len(mutual_guilds) == 1:  # Only in this server
        try:
            if ban_enabled:
                await member.ban(reason="Auto-ban: Member is only in this server with bot")
                logger.info(f"Auto-banned {member} ({member.id}) from {guild.name} - single server member")
            elif kick_enabled:
                await member.kick(reason="Auto-kick: Member is only in this server with bot")
                logger.info(f"Auto-kicked {member} ({member.id}) from {guild.name} - single server member")
        except discord.Forbidden:
            logger.warning(f"Failed to kick/ban {member} - insufficient permissions")
        except (discord.HTTPException, discord.NotFound) as e:
            logger.error(f"Error auto-kicking/banning {member}: {e}")

@bot.event
async def on_ready():
    logger.info(f'{bot.user} has logged in!')
    
    # Debug: Check environment at runtime
    logger.info(f"[RUNTIME] DB_USER={os.getenv('DB_USER')}")
    logger.info(f"[RUNTIME] db.user={db.user}")
    logger.info(f"[RUNTIME] USE_IAM_AUTH={os.getenv('USE_IAM_AUTH')}")
    logger.info(f"[RUNTIME] db.use_iam_auth={db.use_iam_auth}")
    logger.info(f"[RUNTIME] AWS_ACCESS_KEY_ID={'SET' if os.getenv('AWS_ACCESS_KEY_ID') else 'NOT SET'}")
    
    # Initialize database connection pool
    try:
        # Force close any existing pool to ensure fresh connections with current IAM token
        try:
            db.close_pool()
        except Exception:
            pass
        
        db.init_pool()
        # Test the connection with a simple query
        db.execute_query("SELECT 1")
        logger.info(f"Database connected successfully (schema: {db.schema})")
        
        # Initialize all database tables
        try:
            logger.info("Initialized conditional roles tables")
        except Exception as table_error:
            logger.warning(f"Could not initialize conditional roles tables: {table_error}")

        # Initialize alarms table and schedule persisted alarms
        try:
            from commands.alarm import schedule_all_existing_alarms
            schedule_all_existing_alarms(bot)
            logger.info("Alarms initialized and scheduled")
        except Exception as e:
            logger.warning(f"Could not initialize/schedule alarms: {e}")

        # Ensure ffmpeg is available (try auto-download on Linux if missing)
        try:
            ff = which_ffmpeg()
            if ff:
                logger.info(f"ffmpeg found at: {ff}")
            else:
                logger.warning("ffmpeg not found on PATH — attempting to download static build (Linux only)")
                installed = ensure_ffmpeg()
                if installed:
                    logger.info(f"ffmpeg installed for runtime at: {installed}")
                else:
                    logger.warning("ffmpeg not available. Please install ffmpeg on the host (apt/dnf/brew) or place binary in PATH.")
        except Exception as e:
            logger.warning(f"ffmpeg check/install failed: {e}")
        
        # Grant admin permissions on all tables
        try:
            # Only where an admin role exists (Aurora DSQL); plain local
            # Postgres has none, which used to log a warning every startup.
            if db.execute_query("SELECT 1 FROM pg_roles WHERE rolname = 'admin'"):
                db.execute_query("""
                    GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA app TO admin
                """, fetch=False)
                logger.info("Granted admin privileges on all tables")
        except Exception as perm_error:
            logger.warning(f"Could not grant admin privileges: {perm_error}")
    except Exception as e:
        logger.error(f"Database initialization failed: {e}")
        logger.warning("Reply notifications will not work until database is configured")
    
    # Re-register persistent views for active polls
    try:
        # Get all active polls
        active_polls = db.execute_query(
            "SELECT id, question FROM app.polls WHERE is_active = TRUE"
        )
        for poll_id, question in active_polls:
            view = PollView(poll_id, question)
            bot.add_view(view)
        logger.info(f"Registered {len(active_polls)} active poll view(s)")
    except Exception as e:
        logger.warning(f"Failed to register poll views: {e}")

    # Re-register persistent panels (admin + issues)
    try:
        stored_panels = db.get_persistent_panels()
        restored_counts = {}
        for panel in stored_panels:
            metadata = panel.get('metadata') or {}
            custom_prefix = metadata.get('custom_id_prefix')
            guild = bot.get_guild(panel['guild_id'])
            if not guild:
                db.delete_persistent_panel(panel['message_id'])
                continue
            channel = guild.get_channel(panel['channel_id'])
            if not channel:
                db.delete_persistent_panel(panel['message_id'])
                continue
            try:
                await channel.fetch_message(panel['message_id'])
            except discord.NotFound:
                db.delete_persistent_panel(panel['message_id'])
                continue
            except (discord.Forbidden, discord.HTTPException) as fetch_error:
                logger.warning(f"Could not verify panel message {panel['message_id']}: {fetch_error}")
                continue

            if panel['panel_type'] == PANEL_TYPE_ADMIN_SETTINGS:
                view = AdminSettingsView(
                    guild_id=panel['guild_id'],
                    persistent=True,
                    custom_id_prefix=custom_prefix
                )
            elif panel['panel_type'] == PANEL_TYPE_COMMAND_SETTINGS:
                view = CommandToggleView(
                    guild_id=panel['guild_id'],
                    persistent=True,
                    custom_id_prefix=custom_prefix
                )
            elif panel['panel_type'] == PANEL_TYPE_ISSUE_PANEL:
                view = IssuePanelView(
                    guild_id=panel['guild_id'],
                    custom_id_prefix=custom_prefix
                )
            else:
                logger.warning(f"Unknown panel type {panel['panel_type']}, skipping.")
                continue

            bot.add_view(view, message_id=panel['message_id'])
            restored_counts[panel['panel_type']] = restored_counts.get(panel['panel_type'], 0) + 1

        if restored_counts:
            summary = ", ".join(f"{ptype}: {count}" for ptype, count in restored_counts.items())
            logger.info(f"Registered persistent panels ({summary})")
        else:
            logger.info("No persistent panels to restore")
    except Exception as e:
        logger.warning(f"Failed to register persistent panels: {e}")
    
    try:
        # Sync slash commands
        synced = await bot.tree.sync()
        logger.info(f"Synced {len(synced)} command(s)")
    except Exception as e:
        logger.error(f"Failed to sync commands: {e}")
    
    # Start background tasks. on_ready isn't a one-time startup hook -- it
    # fires again after every reconnect/resume, not just the initial
    # connection -- so without this guard, each reconnect would spawn a
    # whole extra set of these loops (permanently; nothing ever cancels the
    # old ones), compounding over the bot's uptime into multiple concurrent
    # copies of every daily/periodic check silently doing redundant (and
    # potentially racing) work.
    if not getattr(bot, '_background_tasks_started', False):
        bot._background_tasks_started = True
        logger.info("Starting background tasks...")
        bot.loop.create_task(daily_booster_role_check(bot))
        bot.loop.create_task(poll_auto_close_check(bot))
        bot.loop.create_task(poll_results_refresh(bot))
        bot.loop.create_task(reminder_check(bot))
        bot.loop.create_task(timer_check(bot))
        bot.loop.create_task(birthday_check(bot))
        bot.loop.create_task(scheduled_role_check(bot))
        bot.loop.create_task(member_activity_flush_check(bot))
        logger.info("All background tasks started")
    else:
        logger.info("Background tasks already running; skipping re-start on reconnect")
    
@bot.event
async def on_message(message):
    """Process messages for link replacement, reply notifications, and mirroring"""
    if message.author.bot:
        # Global audit: log bot-authored messages with channel-aware context.
        if bot.user and message.author.id == bot.user.id:
            # Ephemeral interaction replies arrive without a guild_id, so
            # discord.py files them under a placeholder DM channel -- they
            # are not DMs, so log them separately.
            is_ephemeral = message.flags.ephemeral
            is_dm_channel = not is_ephemeral and isinstance(message.channel, (discord.DMChannel, discord.GroupChannel))
            dm_channel = message.channel
            recipient = getattr(dm_channel, "recipient", None)
            recipient_label = None
            recipient_id = None

            if recipient:
                recipient_id = recipient.id
                recipient_label = f"{recipient} ({recipient.id})"
            else:
                # Fall back to recipients list for group DMs; this helps when recipient cache is cold.
                recipients = getattr(dm_channel, "recipients", None)
                if recipients:
                    recipient_label = ", ".join(f"{u} ({u.id})" for u in recipients)
                else:
                    recipient_label = str(dm_channel)

            embed_summaries = [
                {
                    "title": e.title,
                    "description": e.description,
                    "field_count": len(e.fields),
                    "author": e.author.name if e.author else None,
                    "footer": e.footer.text if e.footer else None,
                }
                for e in message.embeds
            ]
            attachment_urls = [a.url for a in message.attachments]
            component_types = [c.type.name for row in message.components for c in row.children]
            interaction_name = None
            interaction_user_id = None
            if message.interaction_metadata:
                metadata = message.interaction_metadata
                interaction_name = getattr(metadata, "name", None)
                if interaction_name is None:
                    command_obj = getattr(metadata, "command", None)
                    interaction_name = getattr(command_obj, "name", None)

                interaction_user = getattr(metadata, "user", None)
                if interaction_user is None and getattr(message, "interaction", None):
                    interaction_user = getattr(message.interaction, "user", None)
                interaction_user_id = interaction_user.id if interaction_user else None
            if is_dm_channel:
                logger.info(
                    "Bot DM sent: message_id=%s channel_id=%s recipient=%s recipient_id=%s "
                    "type=%s flags=%s content=%r embeds=%s attachments=%s components=%s "
                    "interaction_name=%s interaction_user_id=%s reference_id=%s",
                    message.id,
                    message.channel.id,
                    recipient_label,
                    recipient_id,
                    message.type.name,
                    int(message.flags.value),
                    message.content,
                    embed_summaries,
                    attachment_urls,
                    component_types,
                    interaction_name,
                    interaction_user_id,
                    message.reference.message_id if message.reference else None,
                )
            else:
                logger.info(
                    ("Bot ephemeral reply" if is_ephemeral else "Bot guild message") +
                    ": message_id=%s guild_id=%s channel_id=%s channel_type=%s "
                    "type=%s flags=%s content=%r embeds=%s attachments=%s components=%s "
                    "interaction_name=%s interaction_user_id=%s reference_id=%s",
                    message.id,
                    message.guild.id if message.guild else None,
                    message.channel.id,
                    type(message.channel).__name__,
                    message.type.name,
                    int(message.flags.value),
                    message.content,
                    embed_summaries,
                    attachment_urls,
                    component_types,
                    interaction_name,
                    interaction_user_id,
                    message.reference.message_id if message.reference else None,
                )
        return
    await bot.process_commands(message)

    # Track last activity -- buffered in memory, flushed to the DB
    # periodically (see member_activity_flush_check) rather than written
    # here directly; this runs on every message, so it can't risk a
    # blocking DB call stalling the gateway heartbeat.
    if message.guild:
        record_member_activity(message.guild.id, message.author.id, message.created_at)
    
    # Handle replies to bot's messages - ping the original poster if they have notifications enabled
    await handle_reply_notification(message, bot)
    
    # Process message links for replacement and embeds, unless this message
    # opens with the forum-mod bypass marker (see is_link_processing_exempt)
    if not await is_link_processing_exempt(message, bot):
        processed_result = await process_message_links(message)
        await send_processed_message(message, processed_result, bot)
    
    # Counting channel logic (sequential counting with penalties)
    await handle_counting_message(message)
    
    # Handle message mirroring to configured target channels
    await handle_message_mirror(message)

@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    """Handle message edits for mirrored messages"""
    try:
        logger.debug(f"on_message_edit event: before_id={before.id} after_id={after.id} author_id={after.author.id} guild_id={getattr(after.guild, 'id', None)} channel_id={after.channel.id}")
    except AttributeError:
        # Defensive logging - ensure we never crash event handling
        logger.debug("on_message_edit event fired (could not introspect message objects)")

    await handle_message_edit(before, after)


@bot.event
async def on_raw_message_edit(payload: discord.RawMessageUpdateEvent):
    """Fallback for message edits when the message isn't in the cache.

    This will fetch the edited message and call the same handler used by
    `on_message_edit`. `before` will be passed as `None` since we don't have
    the cached previous state.
    """
    try:
        # If Discord provides a cached pre-edit message, on_message_edit will
        # also fire. Skip raw handling to avoid duplicate logging/processing.
        if getattr(payload, "cached_message", None) is not None:
            logger.debug(f"Skipping raw edit for cached message_id={payload.message_id}")
            return

        # MESSAGE_UPDATE can fire for non-content changes (embeds, flags, etc).
        # Only process raw fallback when content is actually part of the update.
        payload_data = getattr(payload, "data", {}) or {}
        if "content" not in payload_data:
            logger.debug(f"Skipping raw edit without content change for message_id={payload.message_id}")
            return

        logger.debug(f"on_raw_message_edit fired: message_id={payload.message_id} channel_id={payload.channel_id} guild_id={payload.guild_id}")
        # Try to resolve channel and fetch the message
        channel = None
        if payload.guild_id:
            guild = bot.get_guild(payload.guild_id)
            if guild:
                channel = guild.get_channel(payload.channel_id)
        if not channel:
            channel = bot.get_channel(payload.channel_id)

        if not channel:
            logger.debug(f"Could not resolve channel for raw edit: {payload.channel_id}")
            return

        try:
            after = await channel.fetch_message(payload.message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as e:
            logger.debug(f"Failed to fetch edited message {payload.message_id}: {e}")
            return

        await handle_message_edit(None, after)
    except Exception as e:
        logger.error(f"on_raw_message_edit handler error: {e}")

@bot.event
async def on_message_delete(message: discord.Message):
    """Handle message deletions for mirrored messages"""
    await handle_message_delete(message)

@bot.event
async def on_raw_message_delete(payload: discord.RawMessageDeleteEvent):
    """Clean up persistent panels when their source message is deleted."""
    try:
        if payload.message_id in getattr(db, 'persistent_panel_ids', set()):
            db.delete_persistent_panel(payload.message_id)
            logger.info(f"Removed persistent panel record for message {payload.message_id}")
    except Exception as e:
        logger.warning(f"Error cleaning up persistent panel {payload.message_id}: {e}")


@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    """Handle reaction additions for the link-message
    delete/edit/remove-embed shortcuts and rules-agreement tracking"""
    await handle_link_message_reaction(bot, payload)
    await handle_rules_agreement_reaction(bot, payload)


# Manual sync command (useful for testing) - keep as text command
@bot.command()
@commands.is_owner()
async def sync(ctx):
    try:
        synced = await bot.tree.sync()
        await ctx.send(f"Synced {len(synced)} command(s)")
    except Exception as e:
        await ctx.send(f"Failed to sync: {e}")

@bot.command()
@commands.is_owner()
async def clearcmds(ctx):
    """Clear all global commands and resync - use this to remove stale commands"""
    try:
        bot.tree.clear_commands(guild=None)
        await bot.tree.sync()
        await ctx.send("✅ Cleared all global commands and resynced")
    except Exception as e:
        await ctx.send(f"Failed to clear commands: {e}")


@bot.command(name="resync")
@commands.has_permissions(administrator=True)
async def resync_commands(ctx, scope: Literal["global", "guild"] = "global"):
    """Manual text-command sync for admins when slash syncs lag."""
    if scope == "guild" and not ctx.guild:
        await ctx.send("❌ Guild-only sync must be run inside a server.")
        return

    async with ctx.typing():
        try:
            if scope == "guild":
                synced = await bot.tree.sync(guild=ctx.guild)
                await ctx.send(f"✅ Synced {len(synced)} command(s) for **{ctx.guild.name}**.")
            else:
                synced = await bot.tree.sync()
                await ctx.send(f"✅ Globally synced {len(synced)} command(s).")
        except Exception as e:
            await ctx.send(f"❌ Failed to sync commands: {e}")


# ============================================================================
# RUN BOT
# ============================================================================

bot.run(os.getenv("DISCORD_TOKEN"))
