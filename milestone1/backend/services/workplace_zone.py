"""Validation and normalization for user-supplied workplace zone names."""
from __future__ import annotations

import re
import unicodedata


MAX_WORKPLACE_ZONE_LENGTH = 120


def normalize_workplace_zone(value: str | None) -> str | None:
    """Return a trimmed user-entered zone, rejecting unsafe/oversized input.

    An empty value is deliberately represented as ``None``. This function
    never derives a zone from media or from legacy location/department fields.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Workplace Zone must be text.")
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"\s+", " ", value).strip()
    if not value:
        return None
    if len(value) > MAX_WORKPLACE_ZONE_LENGTH:
        raise ValueError(f"Workplace Zone must be {MAX_WORKPLACE_ZONE_LENGTH} characters or fewer.")
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError("Workplace Zone cannot contain control characters.")
    return value
