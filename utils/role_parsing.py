"""
Shared role/member reference parsing.

Consolidates the mention-or-ID-or-name resolution logic that was
independently reimplemented (with minor drift) in admin_commands.py's
autorole/schedule_role/conditionalrole and mod_tools_commands.py.
"""

import discord


def resolve_member_reference(guild: discord.Guild, raw: str) -> discord.Member | None:
    """Resolve a single member mention/ID/username string within a guild."""
    if not raw:
        return None
    token = raw.strip()
    if token.startswith("<@") and token.endswith(">"):
        token = token.lstrip("<@!").rstrip(">")
    if token.isdigit():
        member = guild.get_member(int(token))
        if member:
            return member
    return discord.utils.find(
        lambda m: m.name.lower() == token.lower() or (m.nick and m.nick.lower() == token.lower()),
        guild.members,
    )
