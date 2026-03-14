"""Command-line interface for AutomatedOnleihe."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .config import create_default_config, get_config_path, load_config

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    """Main entry point for the CLI."""
    parser = argparse.ArgumentParser(
        prog="automated-onleihe",
        description="Search, borrow and download eBooks from Onleihe",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "-c", "--config", type=Path, help="Path to config file"
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Set logging level (default: INFO)",
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # search
    search_parser = subparsers.add_parser("search", help="Search for eBooks")
    search_parser.add_argument("query", help="Search query (book title, author, keyword)")
    search_parser.add_argument(
        "-p", "--page", type=int, default=1, help="Results page number"
    )

    # borrow
    borrow_parser = subparsers.add_parser("borrow", help="Borrow an eBook (2 days)")
    borrow_parser.add_argument("title", help="Book title to search and borrow")

    # download
    download_parser = subparsers.add_parser(
        "download", help="Download a borrowed eBook as DRM-free EPUB"
    )
    download_parser.add_argument("title", help="Title of the borrowed book to download")

    # my-books
    subparsers.add_parser("my-books", help="Show current lendings")

    # watchlist
    wl_parser = subparsers.add_parser("watchlist", help="Manage watchlist keywords")
    wl_sub = wl_parser.add_subparsers(dest="wl_action")
    wl_add = wl_sub.add_parser("add", help="Add keyword to watchlist")
    wl_add.add_argument("keyword", help="Keyword to add")
    wl_remove = wl_sub.add_parser("remove", help="Remove keyword from watchlist")
    wl_remove.add_argument("keyword", help="Keyword to remove")
    wl_sub.add_parser("list", help="List watchlist keywords")

    # watch
    subparsers.add_parser("watch", help="Start watchlist polling mode")

    # config
    config_parser = subparsers.add_parser("config", help="Configuration management")
    config_sub = config_parser.add_subparsers(dest="config_action")
    config_sub.add_parser("init", help="Create default config file")
    config_sub.add_parser("path", help="Show config file path")

    args = parser.parse_args(argv)

    # Setup logging
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if not args.command:
        parser.print_help()
        return 0

    # Handle config commands (don't need loaded config)
    if args.command == "config":
        return _handle_config(args)

    # Load config for all other commands
    try:
        config = load_config(args.config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    # Dispatch commands
    handlers = {
        "search": _handle_search,
        "borrow": _handle_borrow,
        "download": _handle_download,
        "my-books": _handle_my_books,
        "watchlist": _handle_watchlist,
        "watch": _handle_watch,
    }

    handler = handlers.get(args.command)
    if handler:
        return handler(args, config)

    parser.print_help()
    return 0


def _handle_config(args) -> int:
    """Handle config subcommands."""
    if args.config_action == "init":
        path = create_default_config()
        print(f"Config created: {path}")
        print("Edit it with your library credentials.")
        return 0
    elif args.config_action == "path":
        print(get_config_path())
        return 0
    else:
        print("Usage: automated-onleihe config {init|path}")
        return 1


def _print_book_table(books, header: str = "") -> None:
    """Print a formatted table of books."""
    if header:
        print(f"\n{header}\n")
    print(f"  {'#':<4} {'Available':<10} {'Title':<40} {'Author':<25}")
    print("  " + "-" * 79)
    for i, book in enumerate(books, 1):
        avail = "Yes" if book.available else book.availability_date or "No"
        title = book.title[:38] + ".." if len(book.title) > 40 else book.title
        author = book.author[:23] + ".." if len(book.author) > 25 else book.author
        print(f"  {i:<4} {avail:<10} {title:<40} {author:<25}")


def _select_book(books, prompt: str = "Select book") -> int | None:
    """Let the user select a book by number. Returns index or None."""
    while True:
        try:
            choice = input(f"\n{prompt} (1-{len(books)}, 0 to cancel): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None

        if not choice:
            continue
        if choice == "0":
            return None
        try:
            idx = int(choice)
            if 1 <= idx <= len(books):
                return idx - 1
            print(f"Please enter a number between 1 and {len(books)}")
        except ValueError:
            print("Please enter a number")


def _handle_search(args, config: dict) -> int:
    """Search for eBooks."""
    from .client import OnleiheClient
    from .parser import parse_search_results

    client = OnleiheClient(config)
    resp = client.search(args.query, page=args.page)
    result = parse_search_results(resp.text)

    if not result.books:
        print(f"No results for '{args.query}'")
        return 0

    _print_book_table(
        result.books,
        f"Results for '{args.query}' ({result.total_results} total, "
        f"page {result.current_page}/{result.total_pages}):",
    )
    return 0


def _handle_borrow(args, config: dict) -> int:
    """Search for a book by title, let user pick, then borrow it."""
    from .client import OnleiheClient
    from .parser import parse_search_results

    client = OnleiheClient(config)

    # Search by the given title
    resp = client.search(args.title)
    result = parse_search_results(resp.text)

    if not result.books:
        print(f"No results for '{args.title}'")
        return 1

    # Filter to available books only
    available = [b for b in result.books if b.available]
    if not available:
        print(f"Found {len(result.books)} results for '{args.title}', but none are currently available:")
        _print_book_table(result.books)
        return 1

    # If exactly one match, confirm directly
    if len(available) == 1:
        book = available[0]
        print(f"\nFound: '{book.title}' by {book.author}")
        try:
            confirm = input("Borrow for 2 days? (y/n): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled.")
            return 0
        if confirm != "y":
            print("Cancelled.")
            return 0
    else:
        # Multiple matches: let user pick
        _print_book_table(
            available,
            f"Available books matching '{args.title}' ({len(available)} results):",
        )
        idx = _select_book(available, "Which book do you want to borrow?")
        if idx is None:
            print("Cancelled.")
            return 0
        book = available[idx]

    # Borrow
    try:
        client.borrow_book(book.id)
        print(f"\nBorrowed '{book.title}' for 2 days (minimum period)")
        return 0
    except Exception as exc:
        print(f"Error borrowing: {exc}", file=sys.stderr)
        return 1


def _handle_download(args, config: dict) -> int:
    """Find a borrowed book by title and download it as DRM-free EPUB."""
    from .client import OnleiheClient
    from .downloader import Downloader, GourouError
    from .parser import parse_my_lendings

    client = OnleiheClient(config)
    downloader = Downloader(config)

    if not downloader.is_available():
        print("Error: libgourou not found. Install it for ACSM download.", file=sys.stderr)
        return 1

    # Get current lendings
    resp = client.get_my_lendings()
    lendings = parse_my_lendings(resp.text)

    if not lendings:
        print("You have no current lendings.")
        return 1

    # Search by title (case-insensitive substring match)
    query = args.title.lower()
    matches = [l for l in lendings if query in l.title.lower()]

    if not matches:
        print(f"No lending found matching '{args.title}'.")
        print("\nYour current lendings:")
        for l in lendings:
            print(f"  - {l.title}")
        return 1

    # Select the lending
    if len(matches) == 1:
        lending = matches[0]
        print(f"\nFound: '{lending.title}'")
    else:
        print(f"\nMultiple lendings match '{args.title}':\n")
        for i, l in enumerate(matches, 1):
            has_acsm = "ready" if l.acsm_url else "no download link"
            print(f"  {i}. {l.title} ({has_acsm})")

        while True:
            try:
                choice = input(f"\nWhich one? (1-{len(matches)}, 0 to cancel): ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nCancelled.")
                return 0
            if choice == "0":
                print("Cancelled.")
                return 0
            try:
                idx = int(choice)
                if 1 <= idx <= len(matches):
                    lending = matches[idx - 1]
                    break
            except ValueError:
                pass
            print(f"Please enter a number between 1 and {len(matches)}")

    if not lending.acsm_url:
        print(f"No download link available for: {lending.title}", file=sys.stderr)
        return 1

    try:
        acsm_data = client.fetch_acsm(lending.acsm_url)
        path = downloader.download_acsm(acsm_data, lending.title)
        print(f"Downloaded: {path}")
        return 0
    except GourouError as exc:
        print(f"Download error: {exc}", file=sys.stderr)
        return 1


def _handle_my_books(args, config: dict) -> int:
    """Show current lendings."""
    from .client import OnleiheClient
    from .parser import parse_my_lendings

    client = OnleiheClient(config)
    resp = client.get_my_lendings()
    lendings = parse_my_lendings(resp.text)

    if not lendings:
        print("No current lendings.")
        return 0

    print(f"\nYour lendings ({len(lendings)}):\n")
    print(f"  {'#':<4} {'Return Date':<14} {'Download':<10} {'Title'}")
    print("  " + "-" * 68)

    for i, lending in enumerate(lendings, 1):
        has_acsm = "ready" if lending.acsm_url else "-"
        print(f"  {i:<4} {lending.return_date:<14} {has_acsm:<10} {lending.title}")

    return 0


def _handle_watchlist(args, config: dict) -> int:
    """Manage watchlist keywords."""
    config_path = args.config or get_config_path()

    if args.wl_action == "add":
        config.setdefault("watchlist", {}).setdefault("keywords", [])
        if args.keyword not in config["watchlist"]["keywords"]:
            config["watchlist"]["keywords"].append(args.keyword)
            _save_config(config, config_path)
            print(f"Added '{args.keyword}' to watchlist")
        else:
            print(f"'{args.keyword}' is already in watchlist")
        return 0

    elif args.wl_action == "remove":
        keywords = config.get("watchlist", {}).get("keywords", [])
        if args.keyword in keywords:
            keywords.remove(args.keyword)
            _save_config(config, config_path)
            print(f"Removed '{args.keyword}' from watchlist")
        else:
            print(f"'{args.keyword}' not found in watchlist")
        return 0

    elif args.wl_action == "list":
        keywords = config.get("watchlist", {}).get("keywords", [])
        if keywords:
            print("Watchlist keywords:")
            for kw in keywords:
                print(f"  - {kw}")
        else:
            print("Watchlist is empty.")
        return 0

    print("Usage: automated-onleihe watchlist {add|remove|list}")
    return 1


def _handle_watch(args, config: dict) -> int:
    """Start watchlist polling mode."""
    from .watchlist import WatchlistRunner

    runner = WatchlistRunner(config)
    runner.start()
    return 0


def _save_config(config: dict, config_path: Path) -> None:
    """Save config back to file."""
    config_path.write_text(json.dumps(config, indent=4, ensure_ascii=False))
