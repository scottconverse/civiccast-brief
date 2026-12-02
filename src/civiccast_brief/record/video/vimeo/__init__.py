"""St. Vrain Vimeo videos with media and caption addresses."""

import re

from .listing import VimeoLister, vimeo_lister

_MEETING_ID = re.compile(r"vimeo-[A-Za-z0-9_-]+-([0-9]+)")


def watch_url_from_meeting_id(meeting_id: str) -> str | None:
    """Recover the public watch page for a saved Vimeo run without a page URL."""
    match = _MEETING_ID.fullmatch(meeting_id)
    return f"https://vimeo.com/{match[1]}" if match else None


__all__ = ["VimeoLister", "vimeo_lister", "watch_url_from_meeting_id"]
