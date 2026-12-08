"""Sticky-role reassignment on verification: when a member leaves, their
current roles are snapshotted; if they rejoin and get (re-)verified, any
role on the admin-configured sticky-role list that was in that snapshot is
reassigned automatically, instead of staff having to dig through tickets
to check and re-add it by hand."""
import discord

from database import db
from utils.logger import logger


async def snapshot_departure_roles(member: discord.Member) -> None:
    """Replaces a member's departure-role snapshot with their current
    roles. Called when they leave the guild."""
    if member.bot:
        return
    roles = [(role.id, role.name) for role in member.roles if role != member.guild.default_role]
    db.set_member_departure_roles(member.guild.id, member.id, roles)


async def reassign_sticky_roles(before: discord.Member, after: discord.Member) -> None:
    """If a member was just (re-)verified and held any configured sticky
    role when they last left the server, reassign it now."""
    try:
        if after.bot:
            return

        verified_role_name = db.get_guild_setting(after.guild.id, "verified_role_name", "verified")
        verified_role = discord.utils.get(after.guild.roles, name=verified_role_name)
        if not verified_role:
            return

        before_role_ids = {role.id for role in before.roles}
        after_role_ids = {role.id for role in after.roles}
        if verified_role.id not in (after_role_ids - before_role_ids):
            return

        sticky_role_ids = db.get_verify_sticky_roles(after.guild.id)
        if not sticky_role_ids:
            return

        departure_role_ids = {r['role_id'] for r in db.get_member_departure_roles(after.guild.id, after.id)}

        for role_id in sticky_role_ids:
            if role_id not in departure_role_ids or role_id in after_role_ids:
                continue
            role = after.guild.get_role(role_id)
            if not role:
                continue
            try:
                await after.add_roles(role, reason="Reassigned sticky role on verification")
                db.clear_member_departure_role(after.guild.id, after.id, role_id)
                logger.info(f"Reassigned sticky role {role.name} to {after.display_name} on verification")
            except (discord.Forbidden, discord.HTTPException) as e:
                logger.warning(f"Failed to reassign sticky role {role_id} to {after.display_name}: {e}")
    except Exception as e:
        logger.error(f"Error reassigning sticky roles for {after}: {e}")
