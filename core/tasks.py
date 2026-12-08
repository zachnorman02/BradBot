"""
Background tasks for BradBot
"""
import discord
import datetime as dt
import asyncio
from database import db
from collections import defaultdict
from commands.booster.helpers import (
    _apply_icon, _ensure_role_position, _degraded_colors_for_guild, find_personal_roles as _find_personal_roles,
)
from commands.permissions.helpers import member_sees_channel_via_roles
from commands.verification.helpers import mark_rules_agreement_left_on_leave
from commands.verification.sticky_roles import snapshot_departure_roles, reassign_sticky_roles
from utils.logger import logger


_ROLE_UPDATE_ACTOR_CACHE: dict[tuple[int, int], tuple[dt.datetime, int | None]] = {}


# ============================================================================
# VERIFIED ROLE AUTOMATION
# ============================================================================

async def handle_verified_role_logic(before: discord.Member, after: discord.Member):
    """
    Handle role assignment logic based on configured role rules.
    When a member gains a role, check if it triggers any role rules
    and apply the corresponding role additions/removals.
    """
    try:
        # Skip bots
        if after.bot:
            return
        
        # Check if verified role automation is enabled for this guild
        verify_enabled = db.get_guild_setting(after.guild.id, 'verify_roles_enabled', 'true')
        if verify_enabled.lower() != 'true':
            return  # Feature disabled for this guild
        
        # Get role changes
        before_role_ids = {role.id for role in before.roles}
        after_role_ids = {role.id for role in after.roles}
        added_roles = after_role_ids - before_role_ids
        
        if not added_roles:
            return  # No roles were added, nothing to do
        
        # Get all role rules for this guild
        role_rules = db.get_role_rules(after.guild.id)
        
        # Check if any of the added roles trigger a rule
        for added_role_id in added_roles:
            for rule in role_rules:
                if rule['trigger_role_id'] == added_role_id:
                    trigger_role = after.guild.get_role(added_role_id)
                    print(f"[ROLE RULE] {after.display_name} gained {trigger_role.name if trigger_role else added_role_id}, applying rule '{rule['rule_name']}'")
                    
                    # Remove roles
                    for role_id in rule['roles_to_remove']:
                        role = after.guild.get_role(role_id)
                        if role and role in after.roles:
                            try:
                                await after.remove_roles(role, reason=f"Role rule '{rule['rule_name']}' triggered")
                                print(f"[ROLE RULE] Removed {role.name} from {after.display_name}")
                            except Exception as e:
                                print(f"[ROLE RULE] Error removing {role.name}: {e}")
                    
                    # Add roles (but only if they don't already have them)
                    for role_id in rule['roles_to_add']:
                        role = after.guild.get_role(role_id)
                        if role and role not in after.roles:
                            # Special case: Don't add "lvl 0" if user has a higher level role
                            if role.name == "lvl 0":
                                has_higher_level = any(r.name.startswith("lvl ") and r.name != "lvl 0" for r in after.roles)
                                if has_higher_level:
                                    print(f"[ROLE RULE] Skipped adding lvl 0 to {after.display_name} (has higher level)")
                                    continue
                            
                            try:
                                await after.add_roles(role, reason=f"Role rule '{rule['rule_name']}' triggered")
                                print(f"[ROLE RULE] Added {role.name} to {after.display_name}")
                            except Exception as e:
                                print(f"[ROLE RULE] Error adding {role.name}: {e}")
        
        # ===== ENFORCEMENT: Validate all role rules are satisfied =====
        # Refresh member object to get current roles after any rule applications
        try:
            after = await after.guild.fetch_member(after.id)
        except Exception as e:
            print(f"[ROLE RULE ENFORCEMENT] Could not refresh member: {e}")
            return
        
        # Check if user has any trigger roles and ensure the rules are properly applied
        after_role_ids = {r.id for r in after.roles}
        
        for rule in role_rules:
            trigger_role_id = rule['trigger_role_id']
            
            # If user has the trigger role, enforce the rule
            if trigger_role_id in after_role_ids:
                # Ensure roles_to_add are present
                for add_role_id in rule['roles_to_add']:
                    if add_role_id not in after_role_ids:
                        add_role = after.guild.get_role(add_role_id)
                        if add_role:
                            # Special case: Don't add "lvl 0" if user has a higher level role
                            if add_role.name == "lvl 0":
                                has_higher_level = any(r.name.startswith("lvl ") and r.name != "lvl 0" for r in after.roles)
                                if has_higher_level:
                                    print(f"[ROLE RULE ENFORCEMENT] Skipped adding lvl 0 to {after.display_name} (has higher level)")
                                    continue
                            
                            try:
                                await after.add_roles(add_role, reason=f"Role rule enforcement: '{rule['rule_name']}'")
                                print(f"[ROLE RULE ENFORCEMENT] Added {add_role.name} to {after.display_name}")
                            except Exception as e:
                                print(f"[ROLE RULE ENFORCEMENT] Error adding {add_role.name}: {e}")
                
                # Ensure roles_to_remove are not present
                for remove_role_id in rule['roles_to_remove']:
                    if remove_role_id in after_role_ids:
                        remove_role = after.guild.get_role(remove_role_id)
                        if remove_role:
                            try:
                                await after.remove_roles(remove_role, reason=f"Role rule enforcement: '{rule['rule_name']}'")
                                print(f"[ROLE RULE ENFORCEMENT] Removed {remove_role.name} from {after.display_name}")
                            except Exception as e:
                                print(f"[ROLE RULE ENFORCEMENT] Error removing {remove_role.name}: {e}")
    
    except Exception as e:
        print(f"[ROLE RULE] Error in handle_verified_role_logic: {e}")


async def handle_rules_reaction_cleanup_on_verify(before: discord.Member, after: discord.Member):
    """Remove tracked rules-message reactions when a member becomes verified."""
    try:
        if after.bot:
            return

        enabled = db.get_guild_setting(
            after.guild.id,
            'rules_reaction_cleanup_on_verify_enabled',
            'false'
        ).lower() == 'true'
        if not enabled:
            return

        verified_role_name = db.get_guild_setting(after.guild.id, "verified_role_name", "verified")
        verified_role = discord.utils.get(after.guild.roles, name=verified_role_name)
        if not verified_role:
            return

        before_role_ids = {role.id for role in before.roles}
        after_role_ids = {role.id for role in after.roles}
        if verified_role.id not in (after_role_ids - before_role_ids):
            return

        rules_messages = db.get_rules_agreement_messages(after.guild.id)
        if not rules_messages:
            return

        removed = 0
        for msg_data in rules_messages:
            try:
                channel = after.guild.get_channel(msg_data['channel_id'])
                if not channel:
                    continue
                message = await channel.fetch_message(msg_data['message_id'])

                for reaction in message.reactions:
                    try:
                        await reaction.remove(after)
                        removed += 1
                    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                        continue
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue

        if removed:
            print(f"[RULES AGREEMENT] Removed {removed} tracked reactions for newly verified user {after.display_name}")
    except Exception as e:
        print(f"[RULES AGREEMENT] Error cleaning reactions for verified user: {e}")


async def handle_rules_reaction_cleanup_on_leave(member: discord.Member):
    """Remove tracked rules-message reactions when a member leaves the guild."""
    try:
        if member.bot:
            return

        enabled = db.get_guild_setting(
            member.guild.id,
            'rules_reaction_cleanup_on_leave_enabled',
            'false'
        ).lower() == 'true'
        if not enabled:
            return

        rules_messages = db.get_rules_agreement_messages(member.guild.id)
        if not rules_messages:
            return

        removed = 0
        user_ref = discord.Object(id=member.id)
        for msg_data in rules_messages:
            try:
                channel = member.guild.get_channel(msg_data['channel_id'])
                if not channel:
                    continue
                message = await channel.fetch_message(msg_data['message_id'])

                for reaction in message.reactions:
                    try:
                        await reaction.remove(user_ref)
                        removed += 1
                    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
                        continue
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                continue

        if removed:
            print(f"[RULES AGREEMENT] Removed {removed} tracked reactions for departed user {member.display_name}")
    except Exception as e:
        print(f"[RULES AGREEMENT] Error cleaning reactions for departed user: {e}")


# ============================================================================
# CHANNEL RESTRICTION AUTOMATION
# ============================================================================

async def handle_channel_restrictions(before: discord.Member, after: discord.Member):
    """
    Handle channel permission overwrites based on role changes.
    When a member gains a blocking role, deny them access to restricted channels.
    When a member loses a blocking role, remove the denial.
    """
    try:
        # Skip bots
        if after.bot:
            return

        # Ensure DB is ready
        if not db.connection_pool:
            db.init_pool()
        
        # Get all channel restrictions for this guild
        restrictions = db.get_channel_restrictions(after.guild.id)
        
        if not restrictions:
            return  # No restrictions configured

        # Reconcile all configured restrictions against current roles
        role_ids = {r.id for r in after.roles}

        # Group by channel
        by_channel = defaultdict(list)
        for r in restrictions:
            by_channel[r['channel_id']].append(r)

        changes_applied = 0

        for channel_id, rules in by_channel.items():
            channel = after.guild.get_channel(channel_id)
            if not channel:
                continue
            matches_rule = False
            for r in rules:
                mode = r.get('mode', 'block')
                rid = r['blocking_role_id']
                has_role = rid in role_ids
                if mode == 'block' and has_role:
                    matches_rule = True
                    break
                if mode == 'require' and not has_role:
                    matches_rule = True
                    break

            # Only worth enforcing with a per-member overwrite if they'd
            # otherwise be able to see the channel at all -- see
            # restriction_apply's identical check for why.
            should_block = matches_rule and member_sees_channel_via_roles(channel, after)

            try:
                ow = channel.overwrites_for(after)
                if should_block:
                    if ow.view_channel is not False:
                        await channel.set_permissions(
                            after,
                            view_channel=False,
                            reason="Channel restriction enforcement"
                        )
                        changes_applied += 1
                else:
                    if ow.view_channel is False:
                        await channel.set_permissions(after, overwrite=None, reason="Channel restriction cleared")
                        changes_applied += 1

                if changes_applied and changes_applied % 10 == 0:
                    await asyncio.sleep(0.25)
            except Exception as e:
                print(f"[CHANNEL RESTRICTION] Error updating {channel} for {after.display_name}: {e}")
    
    except Exception as e:
        print(f"[CHANNEL RESTRICTION] Error in handle_channel_restrictions: {e}")


# ============================================================================
# LEVEL ROLE ENFORCEMENT
# ============================================================================

async def ensure_base_level_role(member: discord.Member):
    """Ensure a verified member has at least one level role; if none, assign lvl 0-style role."""
    if member.bot:
        return

    # Only apply to verified members (configurable name)
    verified_role_name = db.get_guild_setting(member.guild.id, "verified_role_name", "verified")
    verified_role = discord.utils.get(member.guild.roles, name=verified_role_name)
    if verified_role and verified_role not in member.roles:
        return

    # Detect level roles by prefix (configurable, default "lvl ")
    prefix = db.get_guild_setting(member.guild.id, "level_role_prefix", "lvl ")
    has_level_role = any(r.name.lower().startswith(prefix.lower()) for r in member.roles)
    if has_level_role:
        return

    lvl0_name = f"{prefix}0"
    lvl0 = discord.utils.get(member.guild.roles, name=lvl0_name)
    if not lvl0:
        return

    try:
        await member.add_roles(lvl0, reason="Auto-assign base level role")
        print(f"[LEVEL] Assigned {lvl0.name} to {member.display_name} (no level role)")
    except Exception as e:
        print(f"[LEVEL] Failed to assign {lvl0_name} to {member.display_name}: {e}")


# ============================================================================
# BOOSTER ROLE AUTOMATION
# ============================================================================
# _find_personal_roles is imported from commands.booster.helpers (as
# find_personal_roles) -- it used to be duplicated here.


def _is_counting_penalty_role(guild_id: int, role_id: int) -> bool:
    """Check if a role_id matches the configured counting penalty role for the guild."""
    try:
        config = db.get_counting_config(guild_id)
        return bool(config and config.get("idiot_role_id") == role_id)
    except Exception:
        return False


async def _apply_global_mute_overwrites(member: discord.Member, deny: bool, reason: str):
    """Apply or clear per-channel overwrites for a muted member."""
    perms_kwargs = {
        "send_messages": False,
        "add_reactions": False,
        "speak": False,
        "send_messages_in_threads": False,
        "create_public_threads": False,
        "create_private_threads": False,
        "send_tts_messages": False,
        "use_application_commands": False,
        "stream": False,
        "embed_links": False,
        "attach_files": False,
    }
    for channel in member.guild.channels:
        try:
            is_ticket = isinstance(channel, discord.TextChannel) and channel.name.startswith("ticket-")
            if is_ticket:
                # Allow tickets: clear any existing member overwrite when muting
                await channel.set_permissions(member, overwrite=None, reason=reason)
                continue
            if deny:
                await channel.set_permissions(member, **perms_kwargs, reason=reason)
            else:
                # Clear overwrite for this member
                await channel.set_permissions(member, overwrite=None, reason=reason)
        except Exception as e:
            print(f"[GLOBAL MUTE] Failed to update {channel} for {member.display_name}: {e}")


async def handle_global_mute_role(before: discord.Member, after: discord.Member):
    """When a configured global mute role is added/removed, toggle member overwrites."""
    try:
        setting = db.get_guild_setting(after.guild.id, "global_mute_role_id", "")
        if not setting or not setting.isdigit():
            return
        mute_role_id = int(setting)
        before_roles = {r.id for r in before.roles}
        after_roles = {r.id for r in after.roles}

        added = mute_role_id in after_roles and mute_role_id not in before_roles
        removed = mute_role_id in before_roles and mute_role_id not in after_roles

        if added:
            await _apply_global_mute_overwrites(after, True, "Global mute role applied")
        if removed:
            await _apply_global_mute_overwrites(after, False, "Global mute role removed")
    except Exception as e:
        print(f"[GLOBAL MUTE] Error handling global mute role change: {e}")


async def _save_booster_role(member: discord.Member, role: discord.Role):
    """Save a booster role configuration to the database"""
    try:
        color_hex = f"#{role.color.value:06x}"
        secondary_color_hex = f"#{role.secondary_color.value:06x}" if role.secondary_color else None
        tertiary_color_hex = f"#{role.tertiary_color.value:06x}" if role.tertiary_color else None
        icon_hash = role.icon.key if role.icon else None
        icon_data = None
        if role.icon:
            try:
                icon_data = await role.icon.read()
            except Exception:
                pass
        
        # Get existing role data to preserve color_type
        existing_role = db.get_booster_role(member.id, member.guild.id)
        color_type = existing_role['color_type'] if existing_role else 'solid'
        
        db.store_booster_role(
            user_id=member.id,
            guild_id=member.guild.id,
            role_id=role.id,
            role_name=role.name,
            color_hex=color_hex,
            color_type=color_type,
            icon_hash=icon_hash,
            icon_data=icon_data,
            secondary_color_hex=secondary_color_hex,
            tertiary_color_hex=tertiary_color_hex
        )
        return True
    except Exception as e:
        print(f"Error saving role configuration for {member.display_name}: {e}")
        return False


async def _restore_or_create_booster_role(member: discord.Member) -> bool:
    """Restore a saved booster role or create a new one"""
    try:
        db_role_data = db.get_booster_role(member.id, member.guild.id)
        
        if db_role_data:
            # Try to find existing role
            existing_role = None
            if db_role_data.get('role_id'):
                existing_role = member.guild.get_role(db_role_data['role_id'])
            
            if existing_role:
                await _ensure_role_position(existing_role, member.guild.me, member)
                # Role still exists! Just assign it back
                await member.add_roles(existing_role, reason="Re-assigning existing booster role")
                print(f"✅ Re-assigned existing booster role '{existing_role.name}' to {member.display_name}")
                return True
            else:
                # Role was deleted, recreate from saved configuration
                primary_color = discord.Color(int(db_role_data['color_hex'].replace('#', ''), 16))
                secondary_color = None
                tertiary_color = None
                
                if db_role_data.get('secondary_color_hex'):
                    secondary_color = discord.Color(int(db_role_data['secondary_color_hex'].replace('#', ''), 16))
                if db_role_data.get('tertiary_color_hex'):
                    tertiary_color = discord.Color(int(db_role_data['tertiary_color_hex'].replace('#', ''), 16))
                secondary_color, tertiary_color = _degraded_colors_for_guild(member.guild, secondary_color, tertiary_color)

                # Create role with saved configuration
                restored_role = await member.guild.create_role(
                    name=db_role_data['role_name'],
                    color=primary_color,
                    secondary_color=secondary_color,
                    tertiary_color=tertiary_color,
                    reason=f"Auto-restoring booster role for {member.display_name}"
                )
                
                # Set icon if it exists
                if db_role_data['icon_data']:
                    await _apply_icon(restored_role, db_role_data['icon_data'], member.guild)

                await _ensure_role_position(restored_role, member.guild.me, member)
                
                # Assign to user
                await member.add_roles(restored_role, reason="Auto-restoring booster role")
                
                # Update role_id in database
                db.update_booster_role_id(member.id, member.guild.id, restored_role.id)
                
                print(f"✅ Recreated and assigned booster role '{db_role_data['role_name']}' for {member.display_name}")
                return True
        else:
            # No saved role - create a new default role
            new_role = await member.guild.create_role(
                name=member.name,
                reason=f"Auto-creating booster role for new booster {member.name}"
            )
            
            # Position it using the same logic as commands
            await _ensure_role_position(new_role, member.guild.me, member)
            
            # Assign to user
            await member.add_roles(new_role, reason="Auto-creating booster role")
            
            # Save to database
            color_hex = f"#{new_role.color.value:06x}"
            secondary_color_hex = f"#{new_role.secondary_color.value:06x}" if new_role.secondary_color else None
            tertiary_color_hex = f"#{new_role.tertiary_color.value:06x}" if new_role.tertiary_color else None
            
            # Auto-detect color type
            if tertiary_color_hex:
                color_type = "holographic"
            elif secondary_color_hex:
                color_type = "gradient"
            else:
                color_type = "solid"
            
            db.store_booster_role(
                user_id=member.id,
                guild_id=member.guild.id,
                role_id=new_role.id,
                role_name=new_role.name,
                color_hex=color_hex,
                color_type=color_type,
                icon_hash=None,
                icon_data=None,
                secondary_color_hex=secondary_color_hex,
                tertiary_color_hex=tertiary_color_hex
            )
            
            print(f"✅ Auto-created new booster role '{new_role.name}' for {member.display_name}")
            return True
            
    except Exception as e:
        print(f"Error restoring/creating booster role for {member.display_name}: {e}")
        return False


async def handle_booster_stopped(member: discord.Member):
    """Handle when a member stops boosting: save their role's current
    appearance, then delete it. handle_booster_started will recreate it
    from the saved data if/when they boost again.

    Only acts on personal roles already tracked in the booster_roles table
    (i.e. the bot created/saved them) -- a "personal role" (single-holder,
    non-@everyone) that was never associated with boosting is left alone.
    """
    try:
        personal_roles = _find_personal_roles(member)
        personal_roles = [r for r in personal_roles if not _is_counting_penalty_role(member.guild.id, r.id)]

        for role in personal_roles:
            if not db.get_booster_role(member.id, member.guild.id):
                continue

            if await _save_booster_role(member, role):
                print(f"💾 Saved booster role configuration for {member.display_name}")
            try:
                await role.delete(reason=f"Booster role removed: {member.display_name} is no longer boosting")
                print(f"🗑️ Removed booster role '{role.name}' from {member.display_name} (no longer boosting)")
            except Exception as e:
                print(f"Error removing booster role for {member.display_name}: {e}")
    except Exception as e:
        print(f"Error processing booster status loss for {member.display_name}: {e}")


async def handle_booster_started(member: discord.Member):
    """Handle when a member starts boosting - restore or create their role.

    Skips entirely for guild-excluded users (see commands/booster/helpers.py
    add_excluded_user) -- they can still get a role via /booster customize
    or /booster restore if run manually, just not automatically on boost.
    """
    from commands.booster.helpers import get_excluded_user_ids

    if member.id in get_excluded_user_ids(member.guild.id):
        return

    await _restore_or_create_booster_role(member)


# ============================================================================
# DAILY MAINTENANCE TASKS
# ============================================================================

async def _check_booster_roles_for_guild(guild: discord.Guild):
    """Safety net for members who lost booster status without the
    on_member_update handler catching it (e.g. missed gateway event): save
    and remove their tracked booster role, same as handle_booster_stopped.

    Walks every DB-tracked booster role for this guild and re-fetches each
    member fresh from the API, rather than gating on guild.members' cached
    premium_since. That cache is exactly what a missed event leaves stale --
    gating on "cached not boosting" before ever checking would silently skip
    anyone whose cache is stuck showing them as still boosting after they
    actually stopped, which is precisely the case this scan exists to catch.
    A short delay between fetches keeps a guild with many tracked boosters
    from firing an unbounded burst of requests in one go.
    """
    for row in db.get_all_booster_roles(guild.id):
        user_id = row['user_id']
        try:
            member = await guild.fetch_member(user_id)
        except discord.NotFound:
            continue  # they've left the guild; not this scan's concern
        except Exception as e:
            print(f"[Daily scan] Could not confirm boost status for user {user_id}, skipping: {e}")
            continue

        await asyncio.sleep(1)  # be gentle on the API across a guild with many tracked boosters

        if member.bot or member.premium_since:
            continue  # still boosting -- nothing to reconcile

        personal_roles = _find_personal_roles(member)
        personal_roles = [r for r in personal_roles if not _is_counting_penalty_role(guild.id, r.id)]
        if not personal_roles:
            continue

        # Use the highest personal role by position
        role = max(personal_roles, key=lambda r: r.position)
        if await _save_booster_role(member, role):
            print(f"💾 [Daily scan] Updated booster role configuration for {member.display_name}")
        try:
            await role.delete(reason=f"[Daily scan] Booster role removed: {member.display_name} is no longer boosting")
            print(f"🗑️ [Daily scan] Removed booster role '{role.name}' from {member.display_name} (no longer boosting)")
        except Exception as e:
            print(f"[Daily scan] Error removing booster role for {member.display_name}: {e}")


async def _reconcile_degraded_booster_colors(guild: discord.Guild):
    """Catch up booster roles that got stuck on just their solid primary
    color because 'ENHANCED_ROLE_COLORS' wasn't available in guild.features
    when they were created/restored (see commands.booster.helpers.
    _degraded_colors_for_guild). The guild's feature list updates live as
    Discord sends guild_update events, so once it's back (boost level
    recovered, etc.) this reapplies the saved gradient/holographic colors
    without anyone having to notice and run /role restore themselves.
    """
    if 'ENHANCED_ROLE_COLORS' not in guild.features:
        return  # still not available -- nothing to reconcile yet

    for row in db.get_all_booster_roles(guild.id):
        if not (row.get('secondary_color_hex') or row.get('tertiary_color_hex')):
            continue  # this one was never saved as a gradient/holographic role

        role = guild.get_role(row['role_id']) if row.get('role_id') else None
        if not role:
            continue  # missing role entirely -- the regular restore paths handle that

        try:
            secondary_color = discord.Color(int(row['secondary_color_hex'].replace('#', ''), 16)) if row.get('secondary_color_hex') else None
            tertiary_color = discord.Color(int(row['tertiary_color_hex'].replace('#', ''), 16)) if row.get('tertiary_color_hex') else None
        except Exception as e:
            print(f"[Daily scan] Invalid saved gradient color data for role {row['role_id']}: {e}")
            continue

        if role.secondary_color == secondary_color and role.tertiary_color == tertiary_color:
            continue  # already matches -- not degraded (or already reconciled)

        try:
            await role.edit(
                secondary_color=secondary_color, tertiary_color=tertiary_color,
                reason="Reapplying saved gradient/holographic colors now that ENHANCED_ROLE_COLORS is available again",
            )
            print(f"🌈 [Daily scan] Reapplied saved gradient/holographic colors for role '{role.name}'")
        except Exception as e:
            print(f"[Daily scan] Could not reapply gradient colors for role {role.id}: {e}")
        await asyncio.sleep(1)  # same gentle pacing as _check_booster_roles_for_guild


async def on_guild_update_handler(before: discord.Guild, after: discord.Guild):
    """Reacts to ENHANCED_ROLE_COLORS appearing in guild.features (a boost
    level recovering, etc.) by reconciling degraded booster colors right
    away, instead of waiting for the once-a-day maintenance sweep to get
    to it. The sweep stays in place as a safety net for a missed gateway
    event, same reasoning as _check_booster_roles_for_guild.
    """
    if 'ENHANCED_ROLE_COLORS' in after.features and 'ENHANCED_ROLE_COLORS' not in before.features:
        booster_roles_enabled = db.get_guild_setting(after.id, 'booster_roles_enabled', 'true').lower() == 'true'
        if booster_roles_enabled:
            print(f"🌈 ENHANCED_ROLE_COLORS became available in {after.name}; reconciling degraded booster colors")
            await _reconcile_degraded_booster_colors(after)


async def _check_verified_roles_for_guild(guild: discord.Guild, verified_role, lvl0_role):
    """Assign lvl 0 to verified members who don't have a level role (configurable prefix)."""
    level_prefix = db.get_guild_setting(guild.id, "level_role_prefix", "lvl ")
    for member in guild.members:
        # Skip bots
        if member.bot:
            continue
        
        # Check if they have verified role but no lvl role
        if verified_role and verified_role in member.roles and lvl0_role:
            has_lvl_role = any(role.name.lower().startswith(level_prefix.lower()) for role in member.roles)
            
            if not has_lvl_role:
                try:
                    await member.add_roles(lvl0_role, reason="Daily check - assigning missing lvl 0 to verified user")
                    print(f"[DAILY TASK] Assigned lvl 0 to {member.display_name}")
                except Exception as e:
                    print(f"[DAILY TASK] Error assigning lvl 0 to {member.display_name}: {e}")


async def _check_unverified_kicks_for_guild(guild: discord.Guild, unverified_role, verification_category, now):
    """Kick unverified users who have been members for 30+ days"""
    for member in guild.members:
        # Skip bots or members without the unverified role
        if member.bot or not unverified_role or unverified_role not in member.roles:
            continue
        
        # Check how long they've been a member
        if not member.joined_at:
            continue
        
        days_since_join = (now - member.joined_at).days
        print(f"[DAILY TASK] Checking {member.display_name}: unverified for {days_since_join} days (joined: {member.joined_at.isoformat()})")
        
        if days_since_join >= 30:
            # Check if they're in a verification ticket
            in_verification_ticket = False
            
            if verification_category:
                for channel in verification_category.channels:
                    if isinstance(channel, discord.TextChannel) and channel.name.startswith("ticket-"):
                        permissions = channel.permissions_for(member)
                        if permissions.read_messages:
                            in_verification_ticket = True
                            print(f"[DAILY TASK] {member.display_name} is in ticket: {channel.name}")
                            break
            
            # Kick if not in a verification ticket
            if not in_verification_ticket:
                try:
                    print(f"[DAILY TASK] Attempting to kick {member.display_name} (unverified for {days_since_join} days)")
                    await member.kick(reason=f"Unverified for {days_since_join} days with no active verification ticket")
                    print(f"[DAILY TASK] ✅ Successfully kicked {member.display_name}")
                except Exception as e:
                    print(f"[DAILY TASK] ❌ Error kicking {member.display_name}: {e}")
            else:
                print(f"[DAILY TASK] Skipping {member.display_name} - in verification ticket")


async def daily_maintenance_check(bot):
    """
    Daily task that runs at midnight UTC to:
    - Save booster roles for users who lost booster status
    - Assign lvl 0 to verified users without a level role
    - Kick unverified users after 30 days
    """
    await bot.wait_until_ready()
    await asyncio.sleep(5)  # Give extra time for guild members to fully load
    
    while not bot.is_closed():
        now = dt.datetime.now(dt.timezone.utc)
        next_run = (now + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        wait_seconds = (next_run - now).total_seconds()
        await asyncio.sleep(wait_seconds)
        
        print(f"[DAILY TASK] Running midnight checks...")
        
        # Log task start
        log_id = db.log_task_start('daily_maintenance', details={'guild_count': len(bot.guilds)})
        
        try:
            guild_results = []
            
            for guild in bot.guilds:
                guild_log_id = db.log_task_start('daily_maintenance_guild', guild_id=guild.id)
                
                try:
                    # Get role objects for this guild
                    verified_name = db.get_guild_setting(guild.id, "verified_role_name", "verified")
                    unverified_name = db.get_guild_setting(guild.id, "unverified_role_name", "unverified")
                    level_prefix = db.get_guild_setting(guild.id, "level_role_prefix", "lvl ")

                    verified_role = discord.utils.get(guild.roles, name=verified_name)
                    lvl0_role = discord.utils.get(guild.roles, name=f"{level_prefix}0")
                    unverified_role = discord.utils.get(guild.roles, name=unverified_name)
                    verification_category = discord.utils.get(guild.categories, name="verification")
                    
                    # Check guild automation settings
                    booster_roles_enabled = db.get_guild_setting(guild.id, 'booster_roles_enabled', 'true').lower() == 'true'
                    verify_enabled = db.get_guild_setting(guild.id, 'verify_roles_enabled', 'true').lower() == 'true'
                    unverified_kicks_enabled = db.get_guild_setting(guild.id, 'unverified_kicks_enabled', 'true').lower() == 'true'
                    
                    # Debug logging
                    print(f"[DAILY TASK] Guild: {guild.name}")
                    print(f"[DAILY TASK] - Roles: verified={verified_role is not None}, lvl0={lvl0_role is not None}, unverified={unverified_role is not None}")
                    print(f"[DAILY TASK] - Settings: booster_roles={booster_roles_enabled}, verify_roles={verify_enabled}, unverified_kicks={unverified_kicks_enabled}")
                    
                    unverified_count = 0
                    if unverified_role:
                        unverified_count = len([m for m in guild.members if not m.bot and unverified_role in m.roles])
                        print(f"[DAILY TASK] - Unverified members: {unverified_count}")
                    
                    # Run enabled checks
                    if booster_roles_enabled:
                        await _check_booster_roles_for_guild(guild)
                        await _reconcile_degraded_booster_colors(guild)
                    
                    if verify_enabled:
                        await _check_verified_roles_for_guild(guild, verified_role, lvl0_role)
                    
                    if unverified_kicks_enabled:
                        await _check_unverified_kicks_for_guild(guild, unverified_role, verification_category, now)
                    
                    # Log guild success
                    db.log_task_complete(guild_log_id, 'success', details={
                        'booster_roles_enabled': booster_roles_enabled,
                        'verify_enabled': verify_enabled,
                        'unverified_kicks_enabled': unverified_kicks_enabled,
                        'unverified_count': unverified_count
                    })
                    
                    guild_results.append({'guild_id': guild.id, 'status': 'success'})
                    
                except Exception as e:
                    print(f"[DAILY TASK] Error processing guild {guild.name}: {e}")
                    db.log_task_complete(guild_log_id, 'error', error_message=str(e))
                    guild_results.append({'guild_id': guild.id, 'status': 'error', 'error': str(e)})
            
            print(f"[DAILY TASK] Midnight checks completed")
            
            # Log overall task completion
            success_count = sum(1 for r in guild_results if r['status'] == 'success')
            error_count = sum(1 for r in guild_results if r['status'] == 'error')
            db.log_task_complete(log_id, 'success', details={
                'guilds_processed': len(guild_results),
                'guilds_success': success_count,
                'guilds_error': error_count
            })
            
        except Exception as e:
            print(f"[DAILY TASK] Fatal error in maintenance check: {e}")
            db.log_task_complete(log_id, 'error', error_message=str(e))


# ============================================================================
# CONDITIONAL ROLE ASSIGNMENT HELPERS
# ============================================================================

def get_deferral_role_names(guild: discord.Guild, deferral_role_ids: list[int], user_role_ids: set[int]) -> list[str]:
    """Get names of deferral roles that the user has."""
    deferral_names = []
    for dr_id in deferral_role_ids:
        if dr_id in user_role_ids:
            dr = guild.get_role(dr_id)
            if dr:
                deferral_names.append(dr.name)
    return deferral_names


# ============================================================================
# MEMBER UPDATE HANDLER
# ============================================================================

async def handle_conditional_role_assignment(before: discord.Member, after: discord.Member):
    """Handle manual conditional role assignment with deferred logic.
    
    When a configured conditional role is manually assigned:
    - Check if user has any deferral or blocking roles from config
    - If blocking: remove role and clear eligibility
    - If deferral: mark eligible but remove role (defer assignment)
    - Otherwise: mark eligible and keep role (normal assignment)
    
    When roles are removed:
    - Check if user was marked eligible for any conditional roles
    - If user no longer has deferral roles: grant the conditional role
    
    On every role change:
    - Check if user has any conditional roles they shouldn't have
    - Remove conditional role if they now have deferral or blocking roles (catches cases where those are added later)
    """
    try:
        before_role_ids = {role.id for role in before.roles}
        after_role_ids = {role.id for role in after.roles}
        added_role_ids = after_role_ids - before_role_ids
        removed_role_ids = before_role_ids - after_role_ids
        
        # Get all conditional role configs for this guild
        all_configs = db.get_all_conditional_role_configs(after.guild.id)
        
        # ===== SECTION 1: Handle conditional roles being added =====
        for added_role_id in added_role_ids:
            config = db.get_conditional_role_config(after.guild.id, added_role_id)
            if not config:
                # Not a conditional role being added, but check if it's a DEFERRAL role
                # that should remove any conditional roles the user has
                for check_config in all_configs:
                    conditional_role_id = check_config['role_id']
                    deferral_role_ids = check_config.get('deferral_role_ids', [])

                    # Explicit override bypasses deferral removals.
                    if db.has_conditional_role_override(after.guild.id, after.id, conditional_role_id):
                        continue
                    
                    # If the added role is a deferral role for this conditional role
                    if added_role_id in deferral_role_ids and conditional_role_id in after_role_ids:
                        # User now has both the conditional role AND a deferral role
                        # Remove the conditional role
                        conditional_role = after.guild.get_role(conditional_role_id)
                        if conditional_role:
                            try:
                                await after.remove_roles(conditional_role, reason=f"User acquired deferral role, removing conditional role")
                                
                                # Mark as deferred
                                added_deferral_role = after.guild.get_role(added_role_id)
                                deferral_name = added_deferral_role.name if added_deferral_role else str(added_role_id)
                                
                                db.mark_conditional_role_eligible(
                                    after.guild.id,
                                    after.id,
                                    conditional_role_id,
                                    notes=f"Deferred: has deferral role(s): {deferral_name}"
                                )
                                
                                print(f"[CONDITIONAL ROLE] Removed {conditional_role.name} from {after.display_name} (gained deferral role: {deferral_name})")
                            except Exception as e:
                                print(f"[CONDITIONAL ROLE] Error removing conditional role after deferral role added: {e}")
                continue  # Not a conditional role being added, skip normal processing
            
            blocking_role_ids = config.get('blocking_role_ids', [])
            deferral_role_ids = config.get('deferral_role_ids', [])
            user_role_ids = {r.id for r in after.roles}

            # Explicit override bypasses blocking/deferral checks for this user/role.
            if db.has_conditional_role_override(after.guild.id, after.id, added_role_id):
                db.unmark_conditional_role_eligible(after.guild.id, after.id, added_role_id)
                added_role = after.guild.get_role(added_role_id)
                role_name = added_role.name if added_role else str(added_role_id)
                print(f"[CONDITIONAL ROLE] Override active for {after.display_name}; keeping role {role_name}")
                continue

            # Blocked users should not receive the conditional role
            has_blocking_role = any(br_id in user_role_ids for br_id in blocking_role_ids)
            if has_blocking_role:
                blocking_names = [
                    br.name for br in (after.guild.get_role(br_id) for br_id in blocking_role_ids)
                    if br and br.id in user_role_ids
                ]
                added_role = after.guild.get_role(added_role_id)
                if added_role:
                    try:
                        await after.remove_roles(
                            added_role,
                            reason=f"Conditional role blocked by: {', '.join(blocking_names) if blocking_names else 'blocking role'}"
                        )
                    except Exception as e:
                        print(f"[CONDITIONAL ROLE] Error removing blocked role {added_role.name} from {after.display_name}: {e}")
                # Clear any eligibility so it is not re-granted while blocking roles remain
                db.unmark_conditional_role_eligible(after.guild.id, after.id, added_role_id)
                print(f"[CONDITIONAL ROLE] Blocked {added_role_id} for {after.display_name} (has blocking roles: {', '.join(blocking_names) if blocking_names else blocking_role_ids})")
                continue

            if not deferral_role_ids:
                # No deferral configured. Keep role and ensure any stale eligibility is cleared
                db.unmark_conditional_role_eligible(after.guild.id, after.id, added_role_id)
                print(f"[CONDITIONAL ROLE] Approved manual assignment for {after.display_name} (role ID: {added_role_id}); cleared stale eligibility")
                continue
            
            # Check if user has any deferral roles
            has_deferral_role = any(dr_id in user_role_ids for dr_id in deferral_role_ids)
            
            if has_deferral_role:
                # Get deferral role names for logging
                deferral_names = get_deferral_role_names(after.guild, deferral_role_ids, user_role_ids)
                
                # Mark eligible but remove the role (defer assignment)
                db.mark_conditional_role_eligible(
                    after.guild.id,
                    after.id,
                    added_role_id,
                    notes=f"Deferred: has deferral role(s): {', '.join(deferral_names)}"
                )
                
                added_role = after.guild.get_role(added_role_id)
                if added_role:
                    try:
                        await after.remove_roles(added_role, reason=f"Assignment deferred: user has deferral roles ({', '.join(deferral_names)})")
                        print(f"[CONDITIONAL ROLE] Deferred assignment for {after.display_name} (role: {added_role.name}, has deferral roles: {', '.join(deferral_names)})")
                    except Exception as e:
                        print(f"[CONDITIONAL ROLE] Error removing role for deferred assignment: {e}")
            else:
                # Normal assignment - clear any stale eligibility; keep the role
                db.unmark_conditional_role_eligible(after.guild.id, after.id, added_role_id)
                added_role = after.guild.get_role(added_role_id)
                role_name = added_role.name if added_role else str(added_role_id)
                print(f"[CONDITIONAL ROLE] Approved manual assignment for {after.display_name} (role: {role_name})")
        
        # ===== SECTION 2: Handle roles being removed - grant deferred conditional roles =====
        if removed_role_ids:
            for config in all_configs:
                conditional_role_id = config['role_id']
                deferral_role_ids = config.get('deferral_role_ids', [])

                has_override = db.has_conditional_role_override(after.guild.id, after.id, conditional_role_id)

                if has_override:
                    # Ensure override users keep the configured role even if they are deferred/blocked.
                    if conditional_role_id not in after_role_ids:
                        conditional_role = after.guild.get_role(conditional_role_id)
                        if conditional_role:
                            try:
                                await after.add_roles(conditional_role, reason="Conditional role override enabled")
                                db.unmark_conditional_role_eligible(after.guild.id, after.id, conditional_role_id)
                                print(f"[CONDITIONAL ROLE] Override grant for {after.display_name} ({conditional_role.name})")
                            except Exception as e:
                                print(f"[CONDITIONAL ROLE] Error granting override role: {e}")
                    continue
                
                # If the conditional role itself was removed manually, treat it as intentional and
                # clear eligibility so it doesn't pop back on immediately.
                if conditional_role_id in removed_role_ids:
                    db.unmark_conditional_role_eligible(after.guild.id, after.id, conditional_role_id)
                
                if not deferral_role_ids:
                    continue  # No deferral configured, skip deferral grant flow
                
                # Check if user is marked as eligible for this conditional role
                eligibility = db.get_conditional_role_eligibility(
                    after.guild.id,
                    after.id,
                    conditional_role_id
                )
                
                if not eligibility:
                    continue  # User not tracked for deferral, skip
                
                # Check if user already has the conditional role
                if conditional_role_id in after_role_ids:
                    continue  # Already has the role, skip
                
                # Check if user still has any deferral roles
                user_role_ids = {r.id for r in after.roles}
                has_deferral_role = any(dr_id in user_role_ids for dr_id in deferral_role_ids)
                
                if not has_deferral_role:
                    # User is eligible, doesn't have deferral roles anymore, and doesn't have the conditional role
                    # Grant the conditional role
                    conditional_role = after.guild.get_role(conditional_role_id)
                    if conditional_role:
                        try:
                            await after.add_roles(conditional_role, reason="Deferral criteria no longer met, granting conditional role")
                            
                            # Remove from deferral tracking
                            db.unmark_conditional_role_eligible(
                                after.guild.id,
                                after.id,
                                conditional_role_id
                            )
                            
                            print(f"[CONDITIONAL ROLE] Granted deferred role {conditional_role.name} to {after.display_name} (deferral criteria no longer met)")
                        except Exception as e:
                            print(f"[CONDITIONAL ROLE] Error granting deferred role: {e}")
        
        # ===== SECTION 3: Enforcement - remove conditional roles if user has deferral or blocking roles =====
        # This catches cases where a deferral/blocking role is added after the conditional role was assigned
        for config in all_configs:
            conditional_role_id = config['role_id']
            deferral_role_ids = config.get('deferral_role_ids', [])
            blocking_role_ids = config.get('blocking_role_ids', [])

            # Explicit override bypasses enforcement removals.
            if db.has_conditional_role_override(after.guild.id, after.id, conditional_role_id):
                continue
            
            # Check if user currently has this conditional role
            if conditional_role_id not in after_role_ids:
                continue  # User doesn't have this conditional role, skip
            
            user_role_ids = {r.id for r in after.roles}
            has_blocking_role = any(br_id in user_role_ids for br_id in blocking_role_ids)
            has_deferral_role = any(dr_id in user_role_ids for dr_id in deferral_role_ids)
            
            if has_blocking_role:
                blocking_names = [
                    br.name for br in (after.guild.get_role(br_id) for br_id in blocking_role_ids)
                    if br and br.id in user_role_ids
                ]
                conditional_role = after.guild.get_role(conditional_role_id)
                if conditional_role:
                    try:
                        await after.remove_roles(
                            conditional_role,
                            reason=f"User has blocking roles ({', '.join(blocking_names) if blocking_names else 'blocking role'}), removing conditional role"
                        )
                        db.unmark_conditional_role_eligible(after.guild.id, after.id, conditional_role_id)
                        print(f"[CONDITIONAL ROLE] Removed {conditional_role.name} from {after.display_name} (has blocking roles: {', '.join(blocking_names) if blocking_names else blocking_role_ids})")
                    except Exception as e:
                        print(f"[CONDITIONAL ROLE] Error removing conditional role due to blocking roles: {e}")
                continue
            
            if has_deferral_role:
                # User has conditional role but now has deferral role(s) - remove conditional role
                deferral_names = get_deferral_role_names(after.guild, deferral_role_ids, user_role_ids)
                
                conditional_role = after.guild.get_role(conditional_role_id)
                if conditional_role:
                    try:
                        await after.remove_roles(conditional_role, reason=f"User now has deferral roles ({', '.join(deferral_names)}), removing conditional role")
                        
                        # Mark as eligible but deferred
                        db.mark_conditional_role_eligible(
                            after.guild.id,
                            after.id,
                            conditional_role_id,
                            notes=f"Deferred: gained deferral role(s): {', '.join(deferral_names)}"
                        )
                        
                        print(f"[CONDITIONAL ROLE] Removed {conditional_role.name} from {after.display_name} (gained deferral roles: {', '.join(deferral_names)})")
                    except Exception as e:
                        print(f"[CONDITIONAL ROLE] Error removing conditional role after deferral role added: {e}")
    
    except Exception as e:
        print(f"[CONDITIONAL ROLE] Error in handle_conditional_role_assignment: {e}")


async def handle_role_deny_enforcement(before: discord.Member, after: discord.Member):
    """Remove denied roles and log attempted opt-ins when denied roles are added."""
    try:
        if after.bot:
            return

        before_role_ids = {role.id for role in before.roles}
        after_role_ids = {role.id for role in after.roles}
        added_role_ids = after_role_ids - before_role_ids

        denied_role_ids = set(db.get_denied_role_ids_for_user(after.guild.id, after.id))
        if not denied_role_ids:
            return

        attempted_denied_adds = denied_role_ids.intersection(added_role_ids)
        if attempted_denied_adds:
            actor_user_id = await _resolve_role_update_actor_id(after)
            attempted_names = []
            for role_id in attempted_denied_adds:
                role_obj = after.guild.get_role(role_id)
                attempted_names.append(role_obj.name if role_obj else str(role_id))
                try:
                    db.log_role_deny_attempt(
                        after.guild.id,
                        after.id,
                        role_id,
                        source="member_update",
                        actor_user_id=actor_user_id,
                        notes="Denied role was added to member and immediately removed by enforcement",
                    )
                except Exception as e:
                    print(f"[ROLE DENY] Failed writing deny attempt DB log: {e}")

                await post_role_deny_log(
                    after.guild,
                    after,
                    role_obj,
                    source="member_update",
                    actor_user_id=actor_user_id,
                    notes="Denied role was auto-removed by enforcement.",
                )
            print(
                f"[ROLE DENY] Attempted opt-in blocked for {after.display_name} ({after.id}) "
                f"in guild {after.guild.id}: {', '.join(sorted(attempted_names))}"
            )

        denied_roles_present = [r for r in after.roles if r.id in denied_role_ids]
        if not denied_roles_present:
            return

        try:
            await after.remove_roles(*denied_roles_present, reason="Per-user role deny enforcement")
            removed_names = ", ".join(role.name for role in denied_roles_present)
            print(f"[ROLE DENY] Removed denied role(s) from {after.display_name}: {removed_names}")
        except Exception as e:
            print(f"[ROLE DENY] Failed removing denied roles for {after.display_name}: {e}")
    except Exception as e:
        print(f"[ROLE DENY] Error in deny enforcement: {e}")


async def _resolve_role_update_actor_id(member: discord.Member, lookback_seconds: int = 30) -> int | None:
    """Best-effort resolver for who changed a member's roles via audit logs."""
    try:
        guild = member.guild
        me = guild.me
        if not me or not me.guild_permissions.view_audit_log:
            return None

        cache_key = (guild.id, member.id)
        now = discord.utils.utcnow()
        cached = _ROLE_UPDATE_ACTOR_CACHE.get(cache_key)
        if cached:
            cached_at, cached_actor_id = cached
            if (now - cached_at).total_seconds() <= 10:
                return cached_actor_id

        async for entry in guild.audit_logs(action=discord.AuditLogAction.member_role_update, limit=8):
            target = entry.target
            if not isinstance(target, discord.Member):
                continue
            if target.id != member.id:
                continue
            age_seconds = (now - entry.created_at).total_seconds()
            if age_seconds > lookback_seconds:
                continue
            actor_id = entry.user.id if entry.user else None
            _ROLE_UPDATE_ACTOR_CACHE[cache_key] = (now, actor_id)
            return actor_id

        _ROLE_UPDATE_ACTOR_CACHE[cache_key] = (now, None)
    except Exception as e:
        logger.debug(f"[ROLE DENY] Could not resolve actor from audit log: {e}")

    return None


async def post_role_deny_log(
    guild: discord.Guild,
    member: discord.Member,
    role: discord.Role | None,
    source: str,
    actor_user_id: int | None = None,
    notes: str | None = None,
):
    """Optionally post role-deny attempts to the deny entry's configured channel."""
    try:
        if role is None:
            logger.info(f"[ROLE DENY] Skip channel log: role is unknown for guild {guild.id} member {member.id}")
            return

        deny_entry = db.get_role_deny_entry(guild.id, member.id, role.id)
        if not deny_entry:
            logger.info(f"[ROLE DENY] Skip channel log: no deny entry found for guild {guild.id} member {member.id} role {role.id}")
            return

        channel_id = deny_entry.get("log_channel_id")
        if not channel_id:
            logger.info(
                f"[ROLE DENY] Skip channel log: no log_channel_id set for deny entry "
                f"guild {guild.id} member {member.id} role {role.id}"
            )
            return

        channel = guild.get_channel(channel_id)
        if not channel:
            try:
                channel = await guild.fetch_channel(channel_id)
            except (discord.Forbidden, discord.NotFound, discord.HTTPException) as e:
                logger.warning(f"[ROLE DENY] Could not fetch configured log channel {channel_id} in guild {guild.id}: {e}")
                return

        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            logger.warning(
                f"[ROLE DENY] Configured log channel {channel_id} in guild {guild.id} is not a text channel/thread"
            )
            return

        me = guild.me
        if me and isinstance(channel, discord.TextChannel):
            perms = channel.permissions_for(me)
            if not perms.send_messages:
                logger.warning(
                    f"[ROLE DENY] Missing Send Messages permission for log channel {channel_id} in guild {guild.id}"
                )
                return

        role_text = role.mention if role else "Unknown role"
        actor_text = f"<@{actor_user_id}>" if actor_user_id else "Unknown/automatic"
        message = (
            "🚫 **Role deny triggered**\n"
            f"• User: {member.mention} (`{member.id}`)\n"
            f"• Role: {role_text}\n"
            f"• Source: `{source}`\n"
            f"• Actor: {actor_text}"
        )
        if notes:
            message += f"\n• Notes: {notes}"

        await channel.send(message)
        logger.info(f"[ROLE DENY] Posted deny log message in channel {channel_id} for user {member.id} role {role.id if role else 'unknown'}")
    except Exception as e:
        logger.error(f"[ROLE DENY] Failed to post deny log message: {e}")


async def on_member_update_handler(before: discord.Member, after: discord.Member):
    """
    Handle member updates:
    - Verified role assignment and level 0 logic
    - Conditional role manual assignment logic (with deferral)
    - Global mute role handling (per-member overwrites)
    - Channel restriction enforcement
    - Booster role creation/restoration/deletion
    - Scheduled role changes
    """
    # Always handle verified role logic
    await handle_verified_role_logic(before, after)

    # Optionally remove rules-agreement reactions after verification
    await handle_rules_reaction_cleanup_on_verify(before, after)

    # Reassign configured sticky roles the member held when they last left
    await reassign_sticky_roles(before, after)

    # Handle global mute role application/removal
    await handle_global_mute_role(before, after)
    
    # Handle conditional role manual assignments
    await handle_conditional_role_assignment(before, after)

    # Enforce explicit per-user denied roles
    await handle_role_deny_enforcement(before, after)
    
    # Handle channel restrictions
    await handle_channel_restrictions(before, after)

    # Ensure base level role if none present (verified members)
    await ensure_base_level_role(after)

    # Scheduled roles handled by background task; nothing to do here

    # Check if booster role automation is enabled
    booster_roles_enabled = db.get_guild_setting(after.guild.id, 'booster_roles_enabled', 'true').lower() == 'true'
    if not booster_roles_enabled:
        return
    
    # Handle booster status changes
    if before.premium_since and not after.premium_since:
        # Member stopped boosting
        await handle_booster_stopped(after)
    elif not before.premium_since and after.premium_since:
        # Member started boosting
        await handle_booster_started(after)


async def on_member_remove_handler(member: discord.Member):
    """Handle member leave events for rules-agreement reaction cleanup and
    status tracking, and for snapshotting their roles for sticky-role
    reassignment if they rejoin and get re-verified."""
    await handle_rules_reaction_cleanup_on_leave(member)
    await mark_rules_agreement_left_on_leave(member)
    await snapshot_departure_roles(member)


# ============================================================================
# POLL AUTO-CLOSE TASK
# ============================================================================

async def poll_auto_close_check(bot):
    """Background task to check for polls that should auto-close based on time"""
    await bot.wait_until_ready()
    
    while not bot.is_closed():
        try:
            await asyncio.sleep(60)  # Check every minute
            
            if not db.connection_pool:
                db.init_pool()
            
            # Get all active polls with expired close_at times
            query = """
            SELECT id, guild_id, channel_id, message_id, question, close_at
            FROM app.polls
            WHERE is_active = TRUE AND close_at IS NOT NULL AND close_at <= CURRENT_TIMESTAMP
            """
            expired_polls = db.execute_query(query)
            
            if expired_polls:
                for poll_data in expired_polls:
                    poll_id, guild_id, channel_id, message_id, question, close_at = poll_data
                    
                    try:
                        db.close_poll(poll_id)
                        
                        # Update the message to show closed status
                        if message_id:
                            guild = bot.get_guild(guild_id)
                            if guild:
                                channel = guild.get_channel(channel_id)
                                if channel:
                                    try:
                                        message = await channel.fetch_message(message_id)
                                        
                                        if message.embeds:
                                            embed = message.embeds[0]
                                            embed.color = discord.Color.red()
                                            embed.title = "📊 Poll (CLOSED)"
                                            
                                            # Disable the button
                                            view = discord.ui.View()
                                            button = discord.ui.Button(
                                                label="Poll Closed",
                                                style=discord.ButtonStyle.secondary,
                                                disabled=True
                                            )
                                            view.add_item(button)
                                            
                                            await message.edit(embed=embed, view=view)
                                    except discord.NotFound:
                                        pass
                                    except Exception as e:
                                        print(f"Error updating closed poll message: {e}")
                        
                        print(f"⏱️ Auto-closed poll {poll_id} due to time limit")
                    
                    except Exception as e:
                        print(f"Error auto-closing poll {poll_id}: {e}")
        
        except Exception as e:
            print(f"Error in poll auto-close check: {e}")


async def poll_results_refresh(bot):
    """Periodically refresh poll embeds that display live responses."""
    await bot.wait_until_ready()
    from commands.poll.helpers import update_poll_embed  # Lazy import to avoid circular deps

    while not bot.is_closed():
        try:
            await asyncio.sleep(120)

            if not db.connection_pool:
                db.init_pool()

            polls = db.execute_query("""
                SELECT id, guild_id, channel_id, message_id
                FROM app.polls
                WHERE show_responses = TRUE AND message_id IS NOT NULL
            """)

            if not polls:
                continue

            for poll_id, guild_id, channel_id, message_id in polls:
                guild = bot.get_guild(guild_id)
                if not guild:
                    continue
                channel = guild.get_channel(channel_id)
                if not channel:
                    continue
                try:
                    await update_poll_embed(poll_id, channel, message_id)
                except discord.NotFound:
                    continue
                except Exception as e:
                    print(f"[POLL] Failed to auto-refresh poll {poll_id}: {e}")
        except Exception as e:
            print(f"Error in poll results refresh task: {e}")


# ============================================================================
# REMINDER TASK
# ============================================================================

async def reminder_check(bot):
    """Background task to check for and send pending reminders"""
    await bot.wait_until_ready()
    
    while not bot.is_closed():
        try:
            await asyncio.sleep(30)  # Check every 30 seconds
            
            pending = db.get_pending_reminders()
            
            for reminder in pending:
                try:
                    user = await bot.fetch_user(reminder['user_id'])
                    if not user:
                        db.mark_reminder_sent(reminder['id'])
                        continue
                    
                    message = reminder['message']
                    sent = False
                    
                    # Try to send in the original channel first
                    if reminder['guild_id'] and reminder['channel_id']:
                        guild = bot.get_guild(reminder['guild_id'])
                        if guild:
                            channel = guild.get_channel(reminder['channel_id'])
                            if channel:
                                try:
                                    await channel.send(f"⏰ **Reminder for {user.mention}**\n{message}")
                                    sent = True
                                except (discord.Forbidden, discord.HTTPException):
                                    pass
                    
                    # Fall back to DM if channel send failed
                    if not sent:
                        try:
                            guild_name = ""
                            if reminder['guild_id']:
                                guild = bot.get_guild(reminder['guild_id'])
                                if guild:
                                    guild_name = f"\n(Originally set in {guild.name})"
                            
                            await user.send(f"⏰ **Reminder**\n{message}{guild_name}")
                            sent = True
                        except discord.Forbidden:
                            pass
                    
                    db.mark_reminder_sent(reminder['id'])
                    
                    if sent:
                        print(f"⏰ Sent reminder {reminder['id']} to {user}")
                    else:
                        print(f"⏰ Could not deliver reminder {reminder['id']} (channel and DM failed)")
                
                except Exception as e:
                    print(f"Error sending reminder {reminder['id']}: {e}")
                    db.mark_reminder_sent(reminder['id'])  # Mark sent to avoid retry loops
        
        except Exception as e:
            print(f"Error in reminder check: {e}")
            await asyncio.sleep(30)


# ============================================================================
# TIMER TASK
# ============================================================================

async def timer_check(bot):
    """Background task to update and complete timers"""
    await bot.wait_until_ready()
    
    while not bot.is_closed():
        try:
            await asyncio.sleep(30)  # Check every 30 seconds
            
            active_timers = db.get_active_timers()
            now = dt.datetime.now(dt.timezone.utc)
            
            for timer in active_timers:
                try:
                    end_time = timer.get('end_time')
                    if end_time and end_time.tzinfo is None:
                        # Stored as naive timestamp; treat as UTC.
                        end_time = end_time.replace(tzinfo=dt.timezone.utc)
                        timer['end_time'] = end_time

                    guild = bot.get_guild(timer['guild_id'])
                    if not guild:
                        db.mark_timer_complete(timer['id'])
                        continue
                    
                    channel = guild.get_channel(timer['channel_id'])
                    if not channel:
                        db.mark_timer_complete(timer['id'])
                        continue
                    
                    # Check if timer is complete
                    if timer['end_time'] <= now:
                        # Update embed to show completion
                        if timer['message_id']:
                            try:
                                message = await channel.fetch_message(timer['message_id'])
                                
                                if message.embeds:
                                    embed = message.embeds[0]
                                    embed.color = discord.Color.green()
                                    embed.clear_fields()
                                    embed.add_field(
                                        name="✅ Timer Complete!",
                                        value=f"Ended <t:{int(timer['end_time'].timestamp())}:R>",
                                        inline=False
                                    )
                                    embed.set_footer(text=f"Timer ID: {timer['id']} • Finished")
                                    await message.edit(embed=embed)
                            except discord.NotFound:
                                pass
                            except Exception as e:
                                print(f"Error updating timer message: {e}")
                        
                        # Send completion notification
                        try:
                            user = await bot.fetch_user(timer['user_id'])
                            label_text = f" ({timer['label']})" if timer['label'] else ""
                            await channel.send(f"⏰ Timer complete! {user.mention}{label_text}")
                        except Exception as e:
                            print(f"Error sending timer completion message: {e}")
                        
                        db.mark_timer_complete(timer['id'])
                        print(f"⏱️ Completed timer {timer['id']}")
                    
                    # Timer still running - update the embed
                    elif timer['message_id']:
                        try:
                            message = await channel.fetch_message(timer['message_id'])
                            
                            if message.embeds:
                                embed = message.embeds[0]
                                embed.clear_fields()
                                embed.add_field(
                                    name="Ends",
                                    value=f"<t:{int(timer['end_time'].timestamp())}:R> (<t:{int(timer['end_time'].timestamp())}:T>)",
                                    inline=False
                                )
                                await message.edit(embed=embed)
                        except discord.NotFound:
                            db.mark_timer_complete(timer['id'])  # Message deleted
                        except discord.HTTPException:
                            pass  # Rate limited, skip this update
                        except Exception as e:
                            print(f"Error updating timer {timer['id']}: {e}")
                
                except Exception as e:
                    print(f"Error processing timer {timer.get('id', 'unknown')}: {e}")
        
        except Exception as e:
            print(f"Error in timer check: {e}")
            await asyncio.sleep(30)


# ============================================================================
# BIRTHDAY TASK
# ============================================================================

async def birthday_check(bot):
    """Background task to announce birthdays once per day."""
    await bot.wait_until_ready()

    while not bot.is_closed():
        try:
            await asyncio.sleep(3600)  # Check hourly

            if not db.connection_pool:
                db.init_pool()

            today = dt.datetime.now(dt.timezone.utc).date()
            settings = db.get_guild_settings_by_name('birthday_channel_id')
            for setting in settings:
                try:
                    channel_value = (setting.get('setting_value') or '').strip()
                    if not channel_value.isdigit():
                        continue
                    guild_id = setting['guild_id']
                    channel_id = int(channel_value)

                    guild = bot.get_guild(guild_id)
                    if not guild:
                        continue

                    channel = guild.get_channel(channel_id)
                    if not channel:
                        continue

                    birthdays = db.get_birthdays_for_date(guild_id, today.month, today.day)
                    if not birthdays:
                        continue

                    for birthday in birthdays:
                        last_announced = birthday.get('last_announced')
                        if last_announced == today:
                            continue

                        member = guild.get_member(birthday['user_id'])
                        if not member:
                            continue

                        try:
                            await channel.send(f"🎉 Happy birthday {member.mention}!")
                            db.mark_birthday_announced(guild_id, birthday['user_id'], today)
                        except Exception as e:
                            print(f"Error announcing birthday for {birthday['user_id']}: {e}")
                except Exception as e:
                    print(f"Error processing birthday settings for guild {setting.get('guild_id')}: {e}")
        except Exception as e:
            print(f"Error in birthday check: {e}")
            await asyncio.sleep(30)


# ============================================================================
# SCHEDULED ROLE CHANGES
#
# Counting penalties used to be their own table + a dedicated 60s polling
# task (counting_penalty_check), doing exactly the same "add a role now,
# remove it later" bookkeeping that scheduled_roles already does generically
# for /permissions role temp and /permissions role schedule. _apply_penalty
# (core/counting.py) now just creates a scheduled_roles row like those
# commands do, so the one sweep below covers counting penalties too -- no
# separate table or task needed.
# ============================================================================

async def apply_scheduled_role_job(guild: discord.Guild, job: dict) -> None:
    """Apply one due scheduled role-change job -- add/remove the listed
    roles for job['user_id'] in `guild` -- then mark it completed/failed.

    Shared by the periodic sweep below and any on-demand "is this specific
    thing due right now" check (e.g. clear_counting_penalty_if_expired in
    core/counting.py, which wants an immediate answer on the penalized
    member's next message rather than waiting for the next sweep).
    """
    try:
        member = guild.get_member(job["user_id"])
        if not member:
            try:
                member = await guild.fetch_member(job["user_id"])
            except Exception:
                member = None
        if not member:
            db.mark_scheduled_role_status(job["id"], "failed", "User not found")
            return

        add_roles = [r for r in (guild.get_role(rid) for rid in job["add_ids"]) if r]
        rem_roles = [r for r in (guild.get_role(rid) for rid in job["remove_ids"]) if r]

        if add_roles:
            try:
                await member.add_roles(*add_roles, reason="Scheduled role add")
            except Exception as e:
                db.mark_scheduled_role_status(job["id"], "failed", f"Add failed: {e}")
                return
        if rem_roles:
            try:
                await member.remove_roles(*rem_roles, reason="Scheduled role remove")
            except Exception as e:
                db.mark_scheduled_role_status(job["id"], "failed", f"Remove failed: {e}")
                return

        db.mark_scheduled_role_status(job["id"], "completed", None)
    except Exception as e:
        db.mark_scheduled_role_status(job["id"], "failed", str(e))


async def scheduled_role_check(bot):
    """Background task to execute scheduled role changes."""
    await bot.wait_until_ready()

    while not bot.is_closed():
        try:
            await asyncio.sleep(30)

            if not db.connection_pool:
                db.init_pool()

            now = dt.datetime.now(dt.timezone.utc)
            due = db.get_due_scheduled_role_changes(now)
            if not due:
                continue

            for job in due:
                guild = bot.get_guild(job["guild_id"])
                if not guild:
                    db.mark_scheduled_role_status(job["id"], "failed", "Guild not found")
                    continue
                await apply_scheduled_role_job(guild, job)
        except Exception as e:
            print(f"Error in scheduled role check: {e}")


# ============================================================================
# MEMBER ACTIVITY TRACKING
# ============================================================================

# on_message calls record_member_activity for literally every message sent
# in the server -- it has to stay a plain in-memory dict write with zero
# I/O. The previous design wrote to the DB on every message instead (a
# synchronous psycopg2 call on the bot's event loop thread), which is
# exactly the kind of call that can block Discord gateway heartbeats long
# enough to cause a disconnect/resume. This only exists for a future
# inactive-member-removal feature that needs day/week granularity, not
# per-message precision, so a periodic batched flush (below) is more than
# enough -- losing up to one flush interval of activity on a restart is a
# non-issue at that granularity.
_pending_member_activity: dict[tuple[int, int], dt.datetime] = {}

MEMBER_ACTIVITY_FLUSH_INTERVAL_SECONDS = 1200  # 20 minutes


def record_member_activity(guild_id: int, user_id: int, timestamp: dt.datetime) -> None:
    """Buffer a member's latest message timestamp; no DB access here."""
    _pending_member_activity[(guild_id, user_id)] = timestamp


def _flush_member_activity_batch(batch: list[tuple[tuple[int, int], dt.datetime]]) -> None:
    """Runs off the event loop (via asyncio.to_thread) -- safe to block here."""
    for (guild_id, user_id), timestamp in batch:
        try:
            db.log_member_activity(guild_id, user_id, timestamp)
        except Exception as e:
            print(f"Error flushing member activity for guild {guild_id} user {user_id}: {e}")


async def member_activity_flush_check(bot):
    """Periodically persist the buffered activity timestamps to the DB."""
    await bot.wait_until_ready()

    while not bot.is_closed():
        try:
            await asyncio.sleep(MEMBER_ACTIVITY_FLUSH_INTERVAL_SECONDS)

            if not _pending_member_activity:
                continue

            batch = list(_pending_member_activity.items())
            _pending_member_activity.clear()

            if not db.connection_pool:
                db.init_pool()
            await asyncio.to_thread(_flush_member_activity_batch, batch)
        except Exception as e:
            print(f"Error in member activity flush check: {e}")


# ============================================================================
# LEGACY ALIAS (for backwards compatibility)
# ============================================================================

# Keep the old function name as an alias
daily_booster_role_check = daily_maintenance_check
