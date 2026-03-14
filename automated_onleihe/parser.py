"""HTML parser for Onleihe pages."""

from __future__ import annotations

import logging
import re

from bs4 import BeautifulSoup, Tag

from .models import Book, Lending, SearchResult

logger = logging.getLogger(__name__)


def _find_with_fallback(soup: BeautifulSoup | Tag, *selectors) -> Tag | None:
    """Try multiple CSS selectors, return first match."""
    for selector in selectors:
        result = soup.select_one(selector)
        if result:
            return result
    return None


def _extract_text(element: Tag | None) -> str:
    """Safely extract text from a BeautifulSoup element."""
    if element is None:
        return ""
    return element.get_text(strip=True)


def parse_search_results(html: str) -> SearchResult:
    """Parse a search results page into a SearchResult object."""
    soup = BeautifulSoup(html, "lxml")
    result = SearchResult()

    # Extract total results count
    count_el = _find_with_fallback(
        soup, ".result-count", ".search-result-count", "[data-test-id='result-count']"
    )
    if count_el:
        numbers = re.findall(r"\d+", _extract_text(count_el))
        if numbers:
            result.total_results = int(numbers[0])

    # Extract pagination info
    page_el = _find_with_fallback(soup, ".pagination .active", ".page-current")
    if page_el:
        page_text = _extract_text(page_el)
        if page_text.isdigit():
            result.current_page = int(page_text)

    total_pages_els = soup.select(".pagination li a, .pagination a")
    if total_pages_els:
        page_numbers = []
        for el in total_pages_els:
            text = _extract_text(el)
            if text.isdigit():
                page_numbers.append(int(text))
        if page_numbers:
            result.total_pages = max(page_numbers)

    # Extract book cards - Onleihe uses test-id="mediaCard"
    cards = soup.find_all(attrs={"test-id": "mediaCard"})
    if not cards:
        cards = soup.select(".card-media, .media-card, .list-item, .search-result-item")
    if not cards:
        # Fallback: look for any container with media links
        cards = soup.find_all(
            lambda tag: tag.name in ("div", "li", "article")
            and tag.find("a", href=re.compile(r"mediaInfo"))
        )

    seen_ids: set[str] = set()
    for card in cards:
        book = _parse_book_card(card)
        if book and book.id not in seen_ids:
            seen_ids.add(book.id)
            result.books.append(book)

    logger.debug("Parsed %d books from search results", len(result.books))
    return result


def _parse_book_card(card: Tag) -> Book | None:
    """Parse a single book card element into a Book object."""
    # Extract link
    link_el = card.find("a", href=re.compile(r"mediaInfo"))
    if not link_el:
        return None

    href = link_el.get("href", "")
    media_id = Book.parse_id_from_href(href)
    if not media_id:
        return None

    # Extract title - Onleihe uses test-id="cardTitle"
    title_el = card.find(attrs={"test-id": "cardTitle"}) or _find_with_fallback(
        card, ".card-title", ".media-title", "h3", "h4"
    )
    title = _extract_text(title_el) or _extract_text(link_el)

    # Extract author - Onleihe uses test-id="cardAuthor"
    author_el = card.find(attrs={"test-id": "cardAuthor"}) or _find_with_fallback(
        card, ".card-author", ".media-author", ".author"
    )
    author = _extract_text(author_el)
    # Normalize whitespace in author names
    author = re.sub(r"\s+", " ", author)

    # Check availability - Onleihe uses test-id="mediaLendButton" or a <p> after cardAvailability
    lend_btn = card.find(attrs={"test-id": "mediaLendButton"})
    lend_btn_text = _extract_text(lend_btn).lower() if lend_btn else ""
    available = "jetzt ausleihen" in lend_btn_text

    # Extract availability date if not available
    availability_date = ""
    if not available:
        avail_el = card.find(attrs={"test-id": "cardAvailability"}) or _find_with_fallback(
            card, ".availability", ".media-availability"
        )
        if avail_el:
            # Onleihe puts the date text in the next sibling <p>
            avail_p = avail_el.find_next_sibling("p")
            avail_text = _extract_text(avail_p) if avail_p else _extract_text(avail_el)
            date_match = re.search(r"\d{2}\.\d{2}\.\d{4}", avail_text)
            if date_match:
                availability_date = date_match.group()

    return Book(
        id=media_id,
        title=title,
        author=author,
        available=available,
        availability_date=availability_date,
        link=href,
    )


def parse_book_details(html: str) -> Book | None:
    """Parse a book detail page."""
    soup = BeautifulSoup(html, "lxml")

    # Find the main media info link for the ID
    link_el = soup.find("link", rel="canonical") or soup.find(
        "a", href=re.compile(r"mediaInfo")
    )
    if not link_el:
        # Try to get ID from URL in meta tags
        meta_url = soup.find("meta", property="og:url")
        href = meta_url["content"] if meta_url else ""
    else:
        href = link_el.get("href", "")

    media_id = Book.parse_id_from_href(str(href)) if href else None
    if not media_id:
        logger.warning("Could not extract media ID from detail page")
        return None

    title_el = _find_with_fallback(
        soup, "h1.media-title", "h1", ".detail-title", "[data-test-id='media-title']"
    )
    title = _extract_text(title_el)

    author_el = _find_with_fallback(
        soup, ".media-author", ".detail-author", "[data-test-id='media-author']"
    )
    author = re.sub(r"\s+", " ", _extract_text(author_el))

    desc_el = _find_with_fallback(
        soup, ".media-description", ".detail-description", ".abstract"
    )
    description = _extract_text(desc_el)

    avail_el = _find_with_fallback(soup, ".availability", ".media-availability")
    avail_text = _extract_text(avail_el).lower()
    available = "verfügbar" in avail_text and "nicht" not in avail_text

    return Book(
        id=media_id,
        title=title,
        author=author,
        available=available,
        link=str(href),
        description=description,
    )


def parse_my_lendings(html: str) -> list[Lending]:
    """Parse the user's lending page ('Mein Konto').

    Onleihe organises the account page into tabs:
      tabContent_1_  – active lendings ("Ausgeliehen")
      tabContent_2_  – reservations ("Vorgemerkt")
      tabContent_3_  – watchlist ("Merkzettel")

    We only return active lendings from tab 1.
    """
    soup = BeautifulSoup(html, "lxml")
    lendings: list[Lending] = []
    seen_ids: set[str] = set()

    # Prefer the active-lendings tab; fall back to full page
    lending_pane = soup.find(id="tabContent_1_")
    scope = lending_pane if lending_pane else soup

    cards = scope.find_all(attrs={"test-id": "mediaCard"})
    if not cards and not lending_pane:
        # Broad fallback for unknown page layouts
        cards = scope.find_all(
            lambda tag: tag.name in ("div", "tr", "li")
            and tag.find("a", href=re.compile(r"mediaInfo|acsm"))
        )

    for card in cards:
        lending = _parse_lending_card(card)
        if lending and lending.media_id not in seen_ids:
            seen_ids.add(lending.media_id)
            lendings.append(lending)

    logger.debug("Parsed %d lendings", len(lendings))
    return lendings


def _parse_lending_card(card: Tag) -> Lending | None:
    """Parse a single lending card from the active-lendings tab."""
    # Media ID via mediaInfo link
    media_link = card.find("a", href=re.compile(r"mediaInfo"))
    media_info_href = media_link.get("href", "") if media_link else ""
    media_id = Book.parse_id_from_href(media_info_href) if media_info_href else None
    if not media_id:
        media_id = card.get("data-media-id", "") or None
    if not media_id:
        return None

    # Title
    title_el = card.find(attrs={"test-id": "cardTitle"}) or _find_with_fallback(
        card, ".card-title", ".media-title", "h3", "h4"
    )
    title = _extract_text(title_el) or _extract_text(media_link)

    # ACSM download link (full URL at acs*.onleihe.de)
    acsm_link = card.find("a", href=re.compile(r"\.acsm"))
    acsm_url = acsm_link.get("href", "") if acsm_link else ""

    # Remaining lending time shown as "Restleihdauer: X Tage …"
    remaining_el = card.find(attrs={"test-id": "cardRemainingLendTime"})
    return_date = ""
    if remaining_el:
        span = remaining_el.find("span")
        return_date = re.sub(r"\s+", " ", _extract_text(span)).strip() if span else ""

    return Lending(
        media_id=str(media_id),
        title=title,
        acsm_url=acsm_url,
        lend_href="",
        return_date=return_date,
    )


def extract_acsm_url(html: str) -> str | None:
    """Extract an ACSM download URL from a page."""
    soup = BeautifulSoup(html, "lxml")
    acsm_link = soup.find("a", href=re.compile(r"\.acsm|downloadMedia|acsmDownload"))
    if acsm_link:
        return acsm_link.get("href", "")
    return None
