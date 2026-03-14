"""Data models for Onleihe media."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Book:
    """Represents an eBook from the Onleihe catalog."""

    id: str
    title: str
    author: str = ""
    available: bool = False
    availability_date: str = ""
    link: str = ""
    description: str = ""

    def __hash__(self) -> int:
        return hash(self.id)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Book):
            return NotImplemented
        return self.id == other.id

    @staticmethod
    def parse_id_from_href(href: str) -> str | None:
        """Extract media ID from an Onleihe URL.

        Onleihe URLs use comma-separated path segments like:
        /frontend/mediaInfo,0-0-123456789-0-0-0-0-0-0-0-0.html
        The ID is the long numeric segment (8+ digits).
        """
        # Try comma-separated format first
        parts = href.split(",")
        if len(parts) > 1:
            segments = parts[1].replace(".html", "").split("-")
            for seg in segments:
                if seg.isdigit() and len(seg) >= 8 and not seg.startswith("0"):
                    return seg

        # Fallback: find any 8+ digit number in the URL
        match = re.search(r"(?<!\d)(\d{8,})(?!\d)", href)
        if match:
            candidate = match.group(1)
            if not candidate.startswith("0"):
                return candidate

        return None


@dataclass
class SearchResult:
    """Result from a catalog search."""

    books: list[Book] = field(default_factory=list)
    total_results: int = 0
    current_page: int = 1
    total_pages: int = 1


@dataclass
class Lending:
    """Represents an active lending from the user's account."""

    media_id: str
    title: str
    acsm_url: str = ""
    lend_href: str = ""
    return_date: str = ""


# Minimum lending period in days (to not block books for other users)
MIN_LENDING_DAYS = 2
