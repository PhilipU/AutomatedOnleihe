"""Watchlist mode: automatically search, borrow and download eBooks."""

from __future__ import annotations

import logging
import signal
import time

from .client import OnleiheClient
from .downloader import Downloader, GourouError
from .parser import parse_search_results

logger = logging.getLogger(__name__)


class WatchlistRunner:
    """Runs periodic searches and auto-borrows matching eBooks."""

    def __init__(self, config: dict) -> None:
        self.config = config
        self.client = OnleiheClient(config)
        self.downloader = Downloader(config)

        wl_config = config.get("watchlist", {})
        self.keywords: list[str] = wl_config.get("keywords", [])
        self.interval: int = wl_config.get("poll_interval_seconds", 300)

        self._running = False
        self._borrowed_ids: set[str] = set()

    def start(self) -> None:
        """Start the watchlist polling loop."""
        if not self.keywords:
            logger.error("No watchlist keywords configured. Nothing to watch.")
            return

        self._running = True
        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

        logger.info(
            "Watchlist started. Keywords: %s, Interval: %ds",
            ", ".join(self.keywords),
            self.interval,
        )

        while self._running:
            self._poll_cycle()
            if self._running:
                logger.info("Next poll in %d seconds", self.interval)
                # Sleep in small increments for responsive shutdown
                for _ in range(self.interval):
                    if not self._running:
                        break
                    time.sleep(1)

        logger.info("Watchlist stopped")

    def _handle_signal(self, signum: int, frame) -> None:
        """Handle shutdown signals gracefully."""
        logger.info("Received signal %d, shutting down...", signum)
        self._running = False

    def _poll_cycle(self) -> None:
        """Run one polling cycle: search all keywords and process matches."""
        for keyword in self.keywords:
            if not self._running:
                break

            logger.info("Searching for: %s", keyword)
            try:
                resp = self.client.search(keyword)
                result = parse_search_results(resp.text)
                logger.info(
                    "Found %d results for '%s'", len(result.books), keyword
                )

                for book in result.books:
                    if book.id in self._borrowed_ids:
                        continue
                    if not book.available:
                        logger.debug(
                            "Skipping unavailable: %s (%s)",
                            book.title,
                            book.availability_date or "no date",
                        )
                        continue

                    self._process_match(book)

            except Exception:
                logger.exception("Error during poll cycle for '%s'", keyword)

    def _process_match(self, book) -> None:
        """Borrow and download a matching book."""
        logger.info("Match found: '%s' by %s", book.title, book.author)

        try:
            # Borrow
            self.client.borrow_book(book.id)
            self._borrowed_ids.add(book.id)
            logger.info("Borrowed: %s (2 days)", book.title)

            # Download if libgourou is available
            if self.downloader.is_available():
                self._download_book(book)
            else:
                logger.info(
                    "libgourou not available, skipping download for: %s", book.title
                )

        except Exception:
            logger.exception("Error processing match: %s", book.title)

    def _download_book(self, book) -> None:
        """Download a borrowed book as DRM-free EPUB."""
        try:
            # Get ACSM data
            resp = self.client.get_my_lendings()
            from .parser import parse_my_lendings

            lendings = parse_my_lendings(resp.text)

            for lending in lendings:
                if lending.media_id == book.id and lending.acsm_url:
                    acsm_data = self.client.fetch_acsm(lending.acsm_url)
                    filename = f"{book.author} - {book.title}" if book.author else book.title
                    path = self.downloader.download_acsm(acsm_data, filename)
                    logger.info("Downloaded to: %s", path)
                    return

            logger.warning("Could not find ACSM link for: %s", book.title)

        except GourouError:
            logger.exception("Download failed for: %s", book.title)
