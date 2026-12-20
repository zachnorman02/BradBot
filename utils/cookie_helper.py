"""
Cookie handling utilities for BradBot
"""


async def fetch_youtube_cookies():
    """
    Fetch YouTube cookies by logging in automatically if credentials are provided.
    Uses YOUTUBE_USERNAME and YOUTUBE_PASSWORD environment variables.
    Returns path to cookie file, or None if failed.

    NOTE: Browser-based cookie fetching has been disabled.
    """
    print("[COOKIES] Browser-based cookie fetching is disabled")
    return None

