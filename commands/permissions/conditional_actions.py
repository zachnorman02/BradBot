"""What the conditional-role buttons do, kept apart from Discord's
interaction plumbing so /permissions conditional member and list can share
it. Each action does its work and returns the line to show the admin.
The logic is unchanged from the former grant / revoke / set_override /
list_eligible / list_overrides / remove_config commands.
"""
import discord

from commands.permissions.helpers import should_defer_assignment
from database import db
from utils.logger import logger


def _mention_role(guild, rid):
    role = guild.get_role(rid)
    return role.mention if role else f"<@&{rid}> (deleted)"


async def grant(guild: discord.Guild, user: discord.Member, role: discord.Role, actor: discord.abc.User) -> str:
    """Mark eligible and assign now if blocking/deferral rules allow (or an override is on)."""
    config = db.get_conditional_role_config(guild.id, role.id)
    if not config:
        return f"❌ {role.mention} is not configured as a conditional role. Use `/permissions conditional configure` first."

    try:
        if db.has_conditional_role_override(guild.id, user.id, role.id):
            await user.add_roles(role, reason=f"Conditional role override assignment by {actor.display_name}")
            db.unmark_conditional_role_eligible(guild.id, user.id, role.id)
            return f"🛡️ Override active: assigned {role.mention} to {user.mention} (blocking/deferral ignored)."

        db.mark_conditional_role_eligible(guild.id, user.id, role.id, actor.id)
        user_role_ids = {r.id for r in user.roles}
        blocking = [rid for rid in config['blocking_role_ids'] if rid in user_role_ids]
        if blocking:
            return (f"❌ Can't assign {role.mention} to {user.mention}: they have blocking role(s) "
                    f"{', '.join(_mention_role(guild, r) for r in blocking)}. Remove those first. "
                    "(They're marked eligible.)")
        if role in user.roles:
            return f"ℹ️ {user.mention} already has {role.mention}."
        if should_defer_assignment(user, config):
            names = [guild.get_role(d).name for d in config.get('deferral_role_ids', []) if guild.get_role(d)]
            db.mark_conditional_role_eligible(guild.id, user.id, role.id, actor.id,
                                              notes=f"Deferred: has deferral role(s): {', '.join(names)}")
            return (f"⏳ {user.mention} is marked eligible for {role.mention}, but assignment is deferred while "
                    f"they have {', '.join(names)}.")
        await user.add_roles(role, reason=f"Conditional role assigned by {actor.display_name}")
        db.mark_conditional_role_eligible(guild.id, user.id, role.id, actor.id, notes="Assigned directly by admin")
        return f"✅ Assigned {role.mention} to {user.mention}."
    except discord.Forbidden:
        return f"❌ I don't have permission to assign roles. Make sure my role is higher than {role.mention}."


def revoke(guild: discord.Guild, user: discord.abc.User, role: discord.Role) -> str:
    if not db.get_conditional_role_config(guild.id, role.id):
        return f"❌ {role.mention} is not configured as a conditional role."
    db.unmark_conditional_role_eligible(guild.id, user.id, role.id)
    return f"✅ Removed {user.mention}'s eligibility for {role.mention}. (Doesn't remove the role if they already have it.)"


async def set_override(guild: discord.Guild, user: discord.Member, role: discord.Role, enabled: bool,
                       actor: discord.abc.User) -> str:
    db.set_conditional_role_override(guild.id, user.id, role.id, enabled)
    if not enabled:
        return f"✅ Override disabled for {user.mention} on {role.mention}. Blocking/deferral rules apply again."
    assigned = False
    if role not in user.roles:
        try:
            await user.add_roles(role, reason=f"Conditional role override enabled by {actor.display_name}")
            assigned = True
        except discord.Forbidden:
            return f"⚠️ Override enabled for {user.mention} on {role.mention}, but I couldn't assign the role (permissions)."
    db.unmark_conditional_role_eligible(guild.id, user.id, role.id)
    return (f"🛡️ Override enabled for {user.mention} on {role.mention}. "
            + ("Role assigned." if assigned else "They already have the role."))


def member_status(guild: discord.Guild, user: discord.Member, role: discord.Role) -> tuple[str, bool]:
    """Where a member stands for a conditional role. Returns (text, override_on)."""
    config = db.get_conditional_role_config(guild.id, role.id)
    if not config:
        return (f"❌ {role.mention} is not configured as a conditional role. "
                "Use `/permissions conditional configure` first."), False
    override = db.has_conditional_role_override(guild.id, user.id, role.id)
    eligible = db.is_conditional_role_eligible(guild.id, user.id, role.id)
    held = {r.id for r in user.roles}
    blocking = [r for r in config['blocking_role_ids'] if r in held]
    deferral = [r for r in config.get('deferral_role_ids', []) if r in held]
    lines = [f"**{user.mention} and {role.mention}**",
             f"Has the role: {'yes' if role in user.roles else 'no'}",
             f"Marked eligible: {'yes' if eligible else 'no'}",
             f"Override (ignores blocking/deferral): {'on' if override else 'off'}"]
    if blocking:
        lines.append("Blocking roles held: " + ", ".join(_mention_role(guild, r) for r in blocking))
    if deferral:
        lines.append("Deferral roles held: " + ", ".join(_mention_role(guild, r) for r in deferral))
    return "\n".join(lines), override


def role_details_embed(guild: discord.Guild, role_id: int) -> discord.Embed:
    """A configured role's blocking/deferral roles, eligible members and overrides."""
    config = db.get_conditional_role_config(guild.id, role_id)
    role = guild.get_role(role_id)
    name = role.name if role else str(role_id)
    embed = discord.Embed(title=f"⚙️ Conditional role: {name}", color=discord.Color.blue())
    if not config:
        embed.description = "Not configured (it may have been removed)."
        return embed
    blocking = [_mention_role(guild, r) for r in config['blocking_role_ids']]
    deferral = [_mention_role(guild, r) for r in config.get('deferral_role_ids', [])]
    embed.add_field(name="Blocking roles", value=", ".join(blocking)[:1024] or "None", inline=False)
    embed.add_field(name="Deferral roles", value=", ".join(deferral)[:1024] or "None", inline=False)

    def member_list(rows, line):
        out, used = [], 0
        for row in rows:
            text = line(row)
            if used + len(text) + 1 > 1000:
                out.append(f"…and {len(rows) - len(out)} more")
                break
            out.append(text)
            used += len(text) + 1
        return "\n".join(out) or "None"

    eligible = db.get_conditional_role_eligible_users(guild.id, role_id)
    embed.add_field(
        name=f"Marked eligible ({len(eligible)})",
        value=member_list(eligible, lambda r: f"<@{r['user_id']}> • {r['marked_at'].strftime('%Y-%m-%d')}"
                          + (f" • {r['notes']}" if r.get('notes') else "")),
        inline=False)
    overrides = db.get_conditional_role_overrides(guild.id, role_id)
    embed.add_field(name=f"Overrides ({len(overrides)})",
                    value=member_list(overrides, lambda r: f"<@{r['user_id']}>"), inline=False)
    return embed


def remove_config(guild: discord.Guild, role_id: int) -> str:
    if not db.get_conditional_role_config(guild.id, role_id):
        return "That role isn't configured anymore."
    db.remove_conditional_role_config(guild.id, role_id)
    logger.info(f"Removed conditional role config {role_id} in guild {guild.id}")
    return f"✅ Removed the conditional role configuration for {_mention_role(guild, role_id)}."
