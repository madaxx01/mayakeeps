"""Thin wrapper around dateparser returning timezone-aware datetimes in local time."""
from datetime import datetime
import re
from typing import Optional

import dateparser


def parse(text: str, reference: Optional[datetime] = None) -> Optional[datetime]:
    from . import temporal

    base = temporal.local(reference) if reference is not None else temporal.now()
    if base is None or not text or not text.strip():
        return None
    explicit_zone = bool(
        re.search(r"(?:Z$|[+-]\d{2}:?\d{2}|\b(?:UTC|GMT|EST|EDT|PST|PDT|CST|CDT|MST|MDT)\b)", text, re.I)
    )
    dt = dateparser.parse(
        text,
        settings={
            "RETURN_AS_TIMEZONE_AWARE": explicit_zone,
            "TIMEZONE": temporal.ZONE_NAME,
            "RELATIVE_BASE": base if explicit_zone else base.replace(tzinfo=None),
            "PREFER_DATES_FROM": "future",
        },
    )
    if dt is None:
        return None
    if not explicit_zone:
        dt = dt.replace(tzinfo=temporal.ZONE)
        if not temporal.unambiguous_wall(dt):
            return None
    return dt.astimezone(temporal.ZONE)
