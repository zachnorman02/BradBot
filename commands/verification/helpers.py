"""Rules-agreement tracking business logic: bulk reaction cleanup for
verified/departed users, shared by the `cleanup` command, and the shared
embed builder behind `/verify check` and its refresh button."""
import discord

from database import db
from utils.logger import logger
from utils.interaction_helpers import send_error


async def build_rules_check_embed(guild: discord.Guild, user: discord.abc.User) -> discord.Embed:
    """Builds the "which rules messages has this user reacted to" embed.
    Shared by /verify check and RulesCheckView's refresh button so a
    refresh re-fetches live reaction state instead of just re-showing the
    same snapshot.

    Falls back to the persisted rules_agreement_log for messages where the
    live reaction is gone -- rules_reaction_cleanup_on_verify_enabled
    removes it the moment a user is verified, so without this a refresh
    after that point would wrongly flip them back to "not agreed". A row
    with left_at set means they agreed, then left the server, and haven't
    re-reacted since rejoining -- shown as its own "left" status rather
    than counting as agreed or lumping in with never-agreed."""
    rules_messages = db.get_rules_agreement_messages(guild.id)
    persisted_log = db.get_rules_agreement_log_for_user(guild.id, user.id)

    results = []
    for msg_data in rules_messages:
        message_id = msg_data['message_id']
        jump_url = msg_data.get('jump_url', '#')
        in_log = message_id in persisted_log
        persisted_active = in_log and persisted_log[message_id] is None
        persisted_left = in_log and persisted_log[message_id] is not None
        try:
            channel = guild.get_channel(msg_data['channel_id'])
            if not channel:
                results.append({'reacted': persisted_active, 'reactions': [], 'persisted_only': persisted_active, 'left': persisted_left, 'error': None if (persisted_active or persisted_left) else 'Channel not found', 'jump_url': jump_url})
                continue

            message = await channel.fetch_message(message_id)
            user_reacted = False
            user_reactions = []
            for reaction in message.reactions:
                users = [u async for u in reaction.users()]
                if user in users:
                    user_reacted = True
                    user_reactions.append(str(reaction.emoji))

            results.append({
                'reacted': user_reacted or persisted_active,
                'reactions': user_reactions,
                'persisted_only': persisted_active and not user_reacted,
                'left': persisted_left and not user_reacted,
                'error': None,
                'jump_url': message.jump_url,
            })
        except discord.NotFound:
            results.append({'reacted': persisted_active, 'reactions': [], 'persisted_only': persisted_active, 'left': persisted_left, 'error': None if (persisted_active or persisted_left) else 'Message not found', 'jump_url': jump_url})
        except discord.Forbidden:
            results.append({'reacted': persisted_active, 'reactions': [], 'persisted_only': persisted_active, 'left': persisted_left, 'error': None if (persisted_active or persisted_left) else 'No permission', 'jump_url': jump_url})

    agreed_count = sum(1 for r in results if r['reacted'])
    total_count = len(results)
    all_agreed = agreed_count == total_count

    embed = discord.Embed(
        title="📋 Rules Agreement Check",
        description=f"**User:** {user.mention}\n**Status:** {agreed_count}/{total_count} messages reacted",
        color=discord.Color.green() if all_agreed else discord.Color.orange(),
    )
    for i, result in enumerate(results, 1):
        if result['reacted']:
            if result['persisted_only']:
                status = "✅ Agreed (reaction removed after verification)"
            else:
                status = f"✅ Agreed ({' '.join(result['reactions'])})"
        elif result['left']:
            status = "🚪 Left after agreeing (must re-agree)"
        elif result['error']:
            status = f"⚠️ {result['error']}"
        else:
            status = "❌ Not agreed"
        embed.add_field(name=f"Message {i}", value=f"{status}\n[Jump to message]({result['jump_url']})", inline=False)

    embed.set_footer(text="✅ User has agreed to all rules!" if all_agreed else "⚠️ User has not agreed to all rules")
    return embed


async def handle_rules_agreement_reaction(bot: discord.Client, payload: discord.RawReactionActionEvent) -> None:
    """Persist a reaction to a tracked rules message as soon as it happens,
    before rules_reaction_cleanup_on_verify/on_leave can ever remove it."""
    if not payload.guild_id:
        return
    if payload.member and payload.member.bot:
        return

    rules_messages = db.get_rules_agreement_messages(payload.guild_id)
    if not any(m['message_id'] == payload.message_id for m in rules_messages):
        return

    db.record_rules_agreement(payload.guild_id, payload.user_id, payload.message_id)


async def mark_rules_agreement_left_on_leave(member: discord.Member) -> None:
    """Flags a departed member's persisted rules agreement as left, so a
    rejoin doesn't silently count their old agreement. Independent of
    rules_reaction_cleanup_on_leave_enabled, which only controls removing
    the literal reaction -- this status tracking always runs."""
    if member.bot:
        return
    db.mark_rules_agreement_left(member.guild.id, member.id)


async def run_rules_reaction_cleanup(
    interaction: discord.Interaction,
    dry_run: bool,
    include_verified: bool,
    include_departed: bool,
) -> None:
    """Remove (or, if dry_run, just count) tracked rules-message reactions
    from verified and/or departed users."""
    if not include_verified and not include_departed:
        await send_error(interaction, "Nothing to clean. Enable at least one target (verified or departed users).")
        return

    rules_messages = db.get_rules_agreement_messages(interaction.guild.id)
    if not rules_messages:
        await send_error(interaction, "Rules agreement tracking is not set up. Use `/verify setup` first.")
        return

    verified_member_ids = set()
    verified_role_name = db.get_guild_setting(interaction.guild.id, "verified_role_name", "verified")
    verified_role = discord.utils.get(interaction.guild.roles, name=verified_role_name)

    if include_verified:
        if not verified_role:
            await send_error(interaction, f"Could not find the verified role named '{verified_role_name}'.")
            return
        verified_member_ids = {m.id for m in verified_role.members if not m.bot}

    await interaction.response.defer(ephemeral=True)

    processed_messages = 0
    removed_reactions = 0
    skipped_messages = 0
    errors = 0
    departed_matches = 0
    verified_matches = 0

    for msg_data in rules_messages:
        try:
            channel = interaction.guild.get_channel(msg_data['channel_id'])
            if not channel:
                skipped_messages += 1
                continue

            message = await channel.fetch_message(msg_data['message_id'])
            processed_messages += 1

            for reaction in message.reactions:
                users = [u async for u in reaction.users()]
                for user in users:
                    should_remove = False
                    is_verified_target = include_verified and user.id in verified_member_ids
                    is_departed_target = include_departed and interaction.guild.get_member(user.id) is None

                    if is_verified_target:
                        verified_matches += 1
                        should_remove = True
                    if is_departed_target:
                        departed_matches += 1
                        should_remove = True

                    if not should_remove:
                        continue

                    if dry_run:
                        removed_reactions += 1
                        continue
                    try:
                        await reaction.remove(user)
                        removed_reactions += 1
                    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                        errors += 1

        except (discord.NotFound, discord.Forbidden):
            skipped_messages += 1
        except Exception as e:
            errors += 1
            logger.error(f"Error during rules cleanup on message {msg_data.get('message_id')}: {e}")

    mode = "Dry Run" if dry_run else "Cleanup Complete"
    embed = discord.Embed(title=f"🧹 Rules Reaction {mode}", color=discord.Color.orange() if dry_run else discord.Color.green())
    embed.add_field(name="Messages Processed", value=str(processed_messages), inline=True)
    embed.add_field(name="Messages Skipped", value=str(skipped_messages), inline=True)
    embed.add_field(name="Reactions Matched" if dry_run else "Reactions Removed", value=str(removed_reactions), inline=True)
    embed.add_field(name="Matched Verified", value=str(verified_matches), inline=True)
    embed.add_field(name="Matched Departed", value=str(departed_matches), inline=True)
    embed.add_field(name="Errors", value=str(errors), inline=True)
    if include_verified:
        embed.add_field(name="Verified Members", value=str(len(verified_member_ids)), inline=True)
    embed.add_field(
        name="Targets",
        value=f"Verified: {'Yes' if include_verified else 'No'}\nDeparted: {'Yes' if include_departed else 'No'}",
        inline=True,
    )
    if dry_run:
        embed.set_footer(text="Dry run only. Run again with dry_run: false to apply removals.")

    await interaction.followup.send(embed=embed, ephemeral=True)
