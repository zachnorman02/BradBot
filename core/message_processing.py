"""
Message processing logic for link replacement and reply notifications
"""
import asyncio
import discord
import re
from database import db
from utils.helpers import is_url_suppressed, get_embedez_link, fix_amp_links
from utils.websites import websites, get_site_name


# List of sites that support EmbedEZ (Instagram handled separately)
EMBEDEZ_SITES = {'snapchat', 'ifunny', 'weibo', 'rule34'}

TRAILING_URL_PUNCTUATION = '.,!?;:'
REDDIT_PROFILE_URL_RE = re.compile(
    r"^https?://(?:www\.)?reddit\.com/(?:u|user)/[\w-]+/?(?:\?.*)?$",
    re.IGNORECASE,
)

def _strip_trailing_slash(url: str) -> str:
    if url.endswith('/') and not re.match(r'^https?://$', url):
        return url.rstrip('/')
    return url


def _split_url_trailing_punctuation(url: str) -> tuple[str, str]:
    """Split sentence punctuation from the end of a URL candidate."""
    normalized = url.rstrip(TRAILING_URL_PUNCTUATION)
    if not normalized:
        return url, ''
    return normalized, url[len(normalized):]


def _is_inside_spoiler(content: str, index: int) -> bool:
    """True if position `index` in `content` falls between Discord "||" spoiler markers."""
    return content.count('||', 0, index) % 2 == 1


def _should_skip_link_replacement(url: str) -> bool:
    """Skip URLs that should remain untouched by link replacement."""
    return bool(REDDIT_PROFILE_URL_RE.match(url))


async def handle_reply_notification(message: discord.Message, bot: discord.Client):
    """
    Handle reply notifications - ping original poster if they have notifications enabled.
    
    Args:
        message: The message that is a reply
        bot: The bot client instance
    """
    if not message.reference:
        return
    
    # Check for :s at the beginning to suppress ping for this specific message
    if message.content and message.content.startswith(':s'):
        return
    
    try:
        # Get the message being replied to
        replied_message = await message.channel.fetch_message(message.reference.message_id)
        
        # Check if it's a message from the bot
        if replied_message.author != bot.user:
            return
        
        # Don't ping if the replier is also the bot (bot replying to itself)
        if message.author == bot.user:
            return
        
        # Check if the bot's message is just a reply ping notification
        # Reply ping messages start with "-# " and contain only a mention
        bot_message_content = replied_message.content.strip()
        if bot_message_content.startswith('-# ') and bot_message_content.count('<@') == 1 and bot_message_content.count('>') == 1:
            # This is just a reply ping message, don't create another ping
            return
        
        # Check if reply pings are enabled for this guild
        guild_id = message.guild.id if message.guild else None
        if guild_id:
            reply_pings_enabled = db.get_guild_setting(guild_id, 'reply_pings_enabled', 'true').lower() == 'true'
            if not reply_pings_enabled:
                return  # Feature disabled for this guild
            
            # Check if members can send pings in this guild
            member_send_pings_enabled = db.get_guild_setting(guild_id, 'member_send_pings_enabled', 'true').lower() == 'true'
            if not member_send_pings_enabled:
                return  # Members can't trigger pings in this guild
        
        # Look up the original user from message tracking
        user_data = db.get_message_original_user(replied_message.id)
        original_user_id = None
        
        if user_data:
            # Found in tracking database
            original_user_id, guild_id = user_data
        else:
            # Not in database (old message) - parse the mention from the bot's message
            # Bot messages start with "<@user_id>: ..." format
            mention_match = re.match(r'^<@!?(\d+)>:', replied_message.content)
            if mention_match:
                original_user_id = int(mention_match.group(1))
        
        # If we found an original user, check if they want notifications
        if original_user_id and guild_id:
            # Don't ping if the replier is the original poster
            if message.author.id != original_user_id:
                # Check if the replier has opted out of sending pings
                # Check global setting first (guild_id = None), then fall back to server-specific
                global_send_pings = db.get_user_setting(message.author.id, None, 'send_reply_pings', True)
                
                # If global setting exists and is disabled, skip notification
                if not global_send_pings:
                    return
                
                # Check server-specific setting for the replier
                send_pings_enabled = db.get_user_setting(message.author.id, guild_id, 'send_reply_pings', True)
                
                if not send_pings_enabled:
                    return
                
                # Now check if the original poster wants to receive notifications
                # Check global setting first (guild_id = None), then fall back to server-specific
                global_notifications = db.get_user_reply_notifications(original_user_id, None)
                
                # If global setting exists and is disabled, skip notification
                if global_notifications is not None and not global_notifications:
                    return
                
                # Check server-specific setting
                notifications_enabled = db.get_user_reply_notifications(original_user_id, guild_id)
                
                if notifications_enabled:
                    # Send a subtle ping message
                    ping_message = f"-# <@{original_user_id}>"
                    await message.channel.send(ping_message, reference=message, mention_author=False)
    except Exception as e:
        # Silently fail to avoid spam (message might be deleted, db error, etc.)
        print(f"Error handling reply notification: {e}")


# A trailing "-# raw" line, Discord's own muted-subtext markdown -- this
# bot already uses "-# " elsewhere (reply pings, EmbedEZ credit lines) for
# small greyed-out footnotes, so this reads as an ordinary footnote rather
# than bot-control syntax. Left in place when exempt -- it's meant to look
# like a normal, intentional part of the message, not something to hide.
LINK_PROCESSING_BYPASS_MARKER = "-# raw"


def _ends_with_bypass_marker(content: str) -> bool:
    lines = content.rstrip().split("\n")
    return bool(lines) and lines[-1].strip().lower() == LINK_PROCESSING_BYPASS_MARKER


async def is_link_processing_exempt(message: discord.Message, bot: discord.Client) -> bool:
    """True if `message` ends with a "-# raw" line and the author is
    actually allowed to use it: Administrator, Manage Threads in this
    channel (the same permission Discord itself requires to post in a
    locked thread -- i.e. its own definition of "forum moderator" here), or
    the bot owner. Anyone else's marker is ignored and the message is
    processed normally, so this can't be used to dodge link replacement."""
    if not _ends_with_bypass_marker(message.content):
        return False
    if not message.guild or not isinstance(message.author, discord.Member):
        return False

    perms = message.channel.permissions_for(message.author)
    if perms.administrator or perms.manage_threads:
        return True
    return await bot.is_owner(message.author)


async def process_message_links(message: discord.Message) -> dict | None:
    """
    Process URLs in a message for link replacement and embed fixes.
    
    Args:
        message: The Discord message to process
        
    Returns:
        Dictionary with processing results:
        - content_changed: Whether the content was modified
        - new_content: The modified content
        - embedez_url: EmbedEZ URL if applicable
        - urls: Original URLs found
        - fixed_urls: Dictionary of URL replacements
        
        Returns None if no processing is needed
    """
    # Check if link replacement is enabled for this guild. Off the event
    # loop thread -- this runs on every message that contains a URL, so a
    # slow DB call here can't be allowed to stall gateway heartbeats.
    if message.guild:
        try:
            link_replacement_enabled = await asyncio.to_thread(
                db.get_guild_link_replacement_enabled, message.guild.id
            )
            if not link_replacement_enabled:
                return None  # Skip link replacement if disabled
        except Exception as e:
            # If there's a database error, default to enabled (fail open)
            print(f"Error checking guild link replacement setting: {e}")
    
    # Find URLs in message
    # Stop at "||" (Discord's spoiler marker) so a link like
    # "||https://x.com/...||" doesn't pull the closing marker into the URL.
    # A lone "|" is still allowed since it can legitimately appear in URLs.
    url_pattern = re.compile(r'https?://(?:[^\s<>()|]|\|(?!\|))+')
    raw_urls = url_pattern.findall(message.content)

    # Filter suppressed URLs and normalize trailing punctuation for matching.
    # Keep the original URL so punctuation is preserved when replacing in content.
    urls_to_process: list[tuple[str, str, str]] = []
    for raw_url in raw_urls:
        if is_url_suppressed(message.content, raw_url):
            continue
        normalized_url, trailing_punctuation = _split_url_trailing_punctuation(raw_url)
        if normalized_url and _should_skip_link_replacement(normalized_url):
            continue
        if normalized_url:
            urls_to_process.append((raw_url, normalized_url, trailing_punctuation))

    urls = [raw_url for raw_url, _, _ in urls_to_process]
    
    if not urls:
        return None
    
    new_content = message.content
    content_changed = False
    fixed_urls = {}
    embedez_url = None

    # Process all URLs for fixes
    for raw_url, normalized_url, trailing_punctuation in urls_to_process:
        for website_class in websites:
            website = website_class.if_valid(normalized_url)
            if website:
                fixed_url = await website.render()
                fixed_url = _strip_trailing_slash(fixed_url) if fixed_url else fixed_url
                if fixed_url and fixed_url != normalized_url:
                    fixed_urls[raw_url] = f"{fixed_url}{trailing_punctuation}"
                break
    
    # Apply website fixes
    if fixed_urls:
        for original_url, fixed_url in fixed_urls.items():
            new_content = new_content.replace(original_url, fixed_url)
        content_changed = True
    
    # Fix AMP links
    amp_fixed_content = await fix_amp_links(new_content)
    if amp_fixed_content != new_content:
        new_content = amp_fixed_content
        content_changed = True
    
    # Get updated URLs after fixes
    updated_urls = url_pattern.findall(new_content)
    
    # Check first URL for EmbedEZ compatibility
    embedez_spoilered = False
    if updated_urls:
        first_url = updated_urls[0]
        embedez_spoilered = _is_inside_spoiler(new_content, new_content.find(first_url))
        for site in EMBEDEZ_SITES:
            if site.lower() in get_site_name(first_url).lower():
                embedez_url = await get_embedez_link(first_url)
                break
    
    # Format URLs as markdown links if they're not already formatted
    markdown_link_pattern = re.compile(r'\[([^\]]+)\]\(([^)]+)\)')
    existing_markdown_urls = {match.group(2) for match in markdown_link_pattern.finditer(new_content)}
    
    for i, url in enumerate(updated_urls):
        # Skip if URL is already in a markdown link
        if url in existing_markdown_urls:
            continue
        
        # Get site name from original URL if it was fixed, otherwise use current URL
        original_url = None
        for orig, fixed in fixed_urls.items():
            if fixed == url:
                original_url = orig
                break
        site_name = get_site_name(original_url or url)
        
        # Skip markdown formatting if site name is the same as the URL (no site recognized)
        if site_name == url or site_name == (original_url or url):
            continue
        
        # Check if this URL should have suppressed embed (EmbedEZ only, not Instagram)
        should_suppress = embedez_url is not None
        
        if i == 0 and not should_suppress:
            # First URL gets normal markdown link (will show embed)
            new_content = new_content.replace(url, f'[{site_name}]({url})')
            content_changed = True
        else:
            # Other URLs or URLs with separate embeds get suppressed embeds
            new_content = new_content.replace(url, f'[{site_name}](<{url}>)')
            content_changed = True
    
    if content_changed:
        new_content = f'{message.author.mention}: {new_content}'
        if embedez_url:
            # The EmbedEZ embed shows the same content, so keep it spoilered
            # when the source link was.
            embedez_link = f"[EmbedEZ]({embedez_url})"
            if embedez_spoilered:
                embedez_link = f"||{embedez_link}||"
            new_content += f"\n-# {embedez_link}"

    return {
        'content_changed': content_changed,
        'new_content': new_content,
        'embedez_url': embedez_url,
        'urls': urls,
        'fixed_urls': fixed_urls
    }


async def send_processed_message(message: discord.Message, processed_result: dict, bot: discord.Client):
    """
    Send the processed message and handle message tracking.
    
    Args:
        message: Original message to replace
        processed_result: Result from process_message_links()
        bot: Bot client instance
    """
    if not processed_result or not processed_result['content_changed']:
        return
    
    # If original message was a reply, make the new message a reply too
    reference = message.reference
    allowed_users = [user for user in message.mentions if user.id != message.author.id]
    allowed_mentions = discord.AllowedMentions(
        everyone=True,
        roles=True,
        users=allowed_users,
        replied_user=False
    )
    silent_flag = '@silent' in message.content
    sent_message = await message.channel.send(
        processed_result['new_content'],
        reference=reference,
        allowed_mentions=allowed_mentions,
        mention_author=False,
        silent=silent_flag
    )

    if sent_message:
        from commands.link.reactions import add_link_message_reactions
        await add_link_message_reactions(sent_message)


    # Store message tracking for reply notifications
    if sent_message and message.guild:
        # Get the first fixed URL for tracking
        original_url = processed_result['urls'][0] if processed_result['urls'] else None
        fixed_url = list(processed_result['fixed_urls'].values())[0] if processed_result['fixed_urls'] else None
        
        try:
            await asyncio.to_thread(
                db.store_message_tracking,
                bot_message_id=sent_message.id,
                user_id=message.author.id,
                guild_id=message.guild.id,
                original_url=original_url,
                fixed_url=fixed_url
            )
        except Exception as e:
            # Silently log database errors, don't interrupt message flow
            print(f"Failed to store message tracking: {e}")
    
    # Delete original message
    try:
        await message.delete()
    except discord.Forbidden:
        await message.channel.send('I don\'t have permission to delete your message.')
    except discord.NotFound:
        pass
