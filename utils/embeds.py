"""Embeds that stay inside Discord's size limits whatever goes into them.

Limits: 1,024 characters per field value, 256 per field name, 4,096 per
description, 25 fields and 6,000 characters per embed, 10 embeds per
message. Going over any of them makes Discord reject the whole message
(a command's reply, a mirrored message), which is how /permissions
automation check_all (now apply_all's dry run) broke once a report passed ~11 lines.
"""
import discord

FIELD_CHARS = 1000        # under the 1,024 limit, room for a newline or two
FIELDS_PER_EMBED = 5      # 5 x 1,000 = 5,000 of the 6,000 per-embed budget...
TITLE_CHARS = 200         # ...leaving room for the title,
FOOTER_CHARS = 400        # the footer, field names and a "+N more" field
MAX_EMBEDS = 5


def pack_lines(lines: list[str], limit: int = FIELD_CHARS) -> list[str]:
    """Join lines into chunks of at most `limit` characters each (a single
    over-long line is truncated)."""
    chunks, current = [], ""
    for line in lines:
        line = line if len(line) <= limit else line[:limit - 1] + "…"
        if current and len(current) + 1 + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks


def build_line_report(lines: list[str], *, title: str, footer: str = None,
                      heading: str = "Items", all_clear: str = "Nothing to report.",
                      color: discord.Color = None, clear_color: discord.Color = None) -> list[discord.Embed]:
    """A list of lines as one or more embeds within Discord's limits. Past
    the cap, the last embed says how many more lines there were."""
    if not lines:
        embed = discord.Embed(title=title[:TITLE_CHARS], color=clear_color or discord.Color.blue())
        embed.add_field(name="✅ All Clear", value=all_clear, inline=False)
        if footer:
            embed.set_footer(text=footer[:FOOTER_CHARS])
        return [embed]

    chunks = pack_lines(lines)
    capacity = FIELDS_PER_EMBED * MAX_EMBEDS
    shown, hidden = chunks[:capacity], chunks[capacity:]
    hidden_lines = sum(c.count("\n") + 1 for c in hidden)

    embeds = []
    for i in range(0, len(shown), FIELDS_PER_EMBED):
        embed = discord.Embed(title=(title[:TITLE_CHARS] if not embeds else f"{title[:TITLE_CHARS - 8]} (cont.)"),
                              color=color or discord.Color.orange())
        for j, chunk in enumerate(shown[i:i + FIELDS_PER_EMBED]):
            name = f"{heading} ({len(lines)})" if i + j == 0 else "\u200b"
            embed.add_field(name=name[:100], value=chunk, inline=False)
        embeds.append(embed)
    if hidden_lines:
        embeds[-1].add_field(name="...", value=f"and {hidden_lines} more", inline=False)
    if footer:
        embeds[-1].set_footer(text=footer[:FOOTER_CHARS])
    return embeds


def add_attachment_links(embed: discord.Embed, attachments) -> None:
    """Add links to a message's attachments: in the description if it fits,
    otherwise in a field holding as many links as fit, then "+N more"."""
    if not attachments:
        return
    links = [f"[{a.filename}]({a.url})" for a in attachments]
    text = "\n\n**Attachments:**\n" + "\n".join(links)
    if len(embed.description or "") + len(text) <= 4096:
        embed.description = (embed.description or "") + text
        return
    value, shown = "", 0
    for link in links:
        candidate = f"{value}\n{link}" if value else link
        if len(candidate) > FIELD_CHARS - 20:
            break
        value, shown = candidate, shown + 1
    if shown < len(links):
        value = (value + "\n" if value else "") + f"+{len(links) - shown} more attachment(s)"
    embed.add_field(name="📎 Attachments", value=value, inline=False)
