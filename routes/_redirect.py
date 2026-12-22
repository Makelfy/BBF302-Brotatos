"""Where to send the visitor after a form was posted (NFR-02)."""
from __future__ import annotations

from urllib.parse import urlsplit

from flask import request


def previous_page(fallback: str) -> str:
    """Path of the page the form was posted from, if it is on this site, else fallback.
    The Referer header comes from the browser, so another site or a broken address in it
    must not cause a redirect to that site or a server error."""
    try:
        parsed = urlsplit(request.referrer or "")
    except ValueError:  # for example "http://[bad"
        return fallback
    if parsed.scheme not in ("http", "https") or parsed.netloc != request.host:
        return fallback
    path = parsed.path or "/"
    if path.startswith(("//", "/\\")):  # a browser reads this as another site
        return fallback
    return f"{path}?{parsed.query}" if parsed.query else path
