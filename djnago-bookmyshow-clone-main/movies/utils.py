"""
Feature 3: Secure YouTube trailer embedding.

We never trust a raw URL/HTML snippet from the database (or a form) enough
to drop it into a template with `|safe`. Instead we:

  1. Parse the URL and only accept known YouTube hostnames.
  2. Extract the 11-character video ID with a strict regex.
  3. Rebuild a fresh, fully-controlled `youtube-nocookie.com/embed/<id>`
     URL ourselves for the <iframe src="...">.

Because we discard everything about the original URL except a validated
video ID, there is no way for a malicious value (e.g. a `javascript:` URL,
an `onerror=` attribute, a `<script>` tag, or a URL to an unrelated site)
to reach the page -- this is what prevents XSS/HTML-injection via this
field, independent of Django's normal auto-escaping.
"""

import re
from typing import Optional
from urllib.parse import urlparse, parse_qs

ALLOWED_HOSTS = {
    "www.youtube.com",
    "youtube.com",
    "m.youtube.com",
    "youtu.be",
}

# A YouTube video ID is exactly 11 characters of [A-Za-z0-9_-]
VIDEO_ID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')


def extract_youtube_id(url: str) -> Optional[str]:
    """Return a validated 11-char YouTube video ID, or None if `url`
    is missing, malformed, not a YouTube URL, or doesn't resolve to a
    clean video ID."""
    if not url:
        return None
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None

    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.netloc.lower() not in ALLOWED_HOSTS:
        return None

    video_id = None
    if parsed.netloc.lower() == "youtu.be":
        # https://youtu.be/<id>
        video_id = parsed.path.lstrip("/").split("/")[0]
    elif parsed.path.startswith("/embed/"):
        video_id = parsed.path.split("/embed/")[-1].split("/")[0]
    elif parsed.path in ("/watch", "/watch/"):
        qs = parse_qs(parsed.query)
        video_id = (qs.get("v") or [None])[0]
    elif parsed.path.startswith("/shorts/"):
        video_id = parsed.path.split("/shorts/")[-1].split("/")[0]

    if video_id and VIDEO_ID_RE.match(video_id):
        return video_id
    return None


def get_safe_youtube_embed_url(url: str) -> Optional[str]:
    """Build a safe, privacy-enhanced embed URL, or None if the trailer
    is missing/invalid so the template can show a graceful fallback."""
    video_id = extract_youtube_id(url)
    if not video_id:
        return None
    # youtube-nocookie.com avoids setting tracking cookies until playback,
    # and only ever contains characters we've already whitelisted above.
    return f"https://www.youtube-nocookie.com/embed/{video_id}?rel=0&modestbranding=1"
