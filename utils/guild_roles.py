"""The server's verified role, unverified role, and verification category.

Stored by ID so renaming them in Discord doesn't silently break the
features that use them. Older settings saved only names
(verified_role_name, unverified_role_name; the category was hard-coded as
"verification"): those still resolve by name, and the first successful
lookup saves the ID, so existing servers upgrade themselves with no
migration. Names keep being written as well, so older code still works if
the bot is ever rolled back.
"""
import discord

from utils.logger import logger

from database import db

VERIFIED = ("verified_role_id", "verified_role_name", "verified")
UNVERIFIED = ("unverified_role_id", "unverified_role_name", "unverified")
CATEGORY = ("verification_category_id", None, "verification")


def _setting(guild_id: int, key: str) -> str:
    return db.get_guild_setting(guild_id, key, "") or ""


def _resolve(guild: discord.Guild, spec, by_id, by_name):
    id_key, name_key, default_name = spec
    stored = _setting(guild.id, id_key)
    if stored.isdigit():
        found = by_id(int(stored))
        if found:
            return found
    name = (_setting(guild.id, name_key) if name_key else "") or default_name
    found = by_name(name)
    if found:
        try:  # upgrade to ID; best-effort, the lookup already succeeded
            db.set_guild_setting(guild.id, id_key, str(found.id))
        except Exception as e:
            logger.warning("Couldn't save %s for guild %s: %s", id_key, guild.id, e)
    return found


def get_verified_role(guild: discord.Guild):
    return _resolve(guild, VERIFIED, guild.get_role, lambda n: discord.utils.get(guild.roles, name=n))


def get_unverified_role(guild: discord.Guild):
    return _resolve(guild, UNVERIFIED, guild.get_role, lambda n: discord.utils.get(guild.roles, name=n))


def get_verification_category(guild: discord.Guild):
    def by_id(cid):
        channel = guild.get_channel(cid)
        return channel if isinstance(channel, discord.CategoryChannel) else None
    return _resolve(guild, CATEGORY, by_id, lambda n: discord.utils.get(guild.categories, name=n))


def _save(guild_id: int, spec, obj) -> None:
    id_key, name_key, _ = spec
    db.set_guild_setting(guild_id, id_key, str(obj.id))
    if name_key:
        db.set_guild_setting(guild_id, name_key, obj.name)


def set_verified_role(guild_id: int, role) -> None:
    _save(guild_id, VERIFIED, role)


def set_unverified_role(guild_id: int, role) -> None:
    _save(guild_id, UNVERIFIED, role)


def set_verification_category(guild_id: int, category) -> None:
    _save(guild_id, CATEGORY, category)


# Who may run /verify check besides admins (e.g. ticket mods without admin).
# Empty = anyone, which is how it worked before this setting existed.
VERIFY_CHECK_ROLES_KEY = "verify_check_role_ids"


def get_verify_check_role_ids(guild_id: int) -> list[int]:
    raw = db.get_guild_setting(guild_id, VERIFY_CHECK_ROLES_KEY, "") or ""
    return [int(x) for x in raw.split(",") if x.strip().isdigit()]


def set_verify_check_role_ids(guild_id: int, role_ids) -> None:
    db.set_guild_setting(guild_id, VERIFY_CHECK_ROLES_KEY, ",".join(str(r) for r in role_ids))


def can_use_verify_check(member, guild_id: int) -> bool:
    """Admins always; otherwise anyone when no roles are picked, else members
    holding one of the picked roles. (The bot owner is checked separately.)"""
    allowed = get_verify_check_role_ids(guild_id)
    if not allowed:
        return True
    perms = getattr(member, "guild_permissions", None)
    if perms and perms.administrator:
        return True
    return any(r.id in allowed for r in getattr(member, "roles", []))
