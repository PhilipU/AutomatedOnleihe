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
    search_parser.add_argument("query", help="Search query")
    search_parser.add_argument(
        "-p", "--page", type=int, default=1, help="Results page number"
    )

    # borrow
    borrow_parser = subparsers.add_parser("borrow", help="Borrow an eBook (2 days)")
    borrow_parser.add_argument("book_id", help="Book media ID")

    # download
    download_parser = subparsers.add_parser(
        "download", help="Download a borrowed eBook as DRM-free EPUB"
    )
    download_parser.add_argument("book_id", help="Book media ID")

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

    print(f"\nResults for '{args.query}' ({result.total_results} total, "
          f"page {result.current_page}/{result.total_pages}):\n")
    print(f"{'ID':<12} {'Available':<10} {'Title':<40} {'Author':<25}")
    print("-" * 87)

    for book in result.books:
        avail = "Yes" if book.available else book.availability_date or "No"
        title = book.title[:38] + ".." if len(book.title) > 40 else book.title
        author = book.author[:23] + ".." if len(book.author) > 25 else book.author
        print(f"{book.id:<12} {avail:<10} {title:<40} {author:<25}")

    return 0


def _handle_borrow(args, config: dict) -> int:
    """Borrow an eBook."""
    from .client import OnleiheClient

    client = OnleiheClient(config)
    try:
        client.borrow_book(args.book_id)
        print(f"Borrowed book {args.book_id} for 2 days (minimum period)")
        return 0
    except Exception as exc:
        print(f"Error borrowing: {exc}", file=sys.stderr)
        return 1


def _handle_download(args, config: dict) -> int:
    """Download a borrowed eBook as DRM-free EPUB."""
    from .client import OnleiheClient
    from .downloader import Downloader, GourouError
    from .parser import parse_my_lendings

    client = OnleiheClient(config)
    downloader = Downloader(config)

    if not downloader.is_available():
        print("Error: libgourou not found. Install it for ACSM download.", file=sys.stderr)
        return 1

    # Find the lending with this ID
    resp = client.get_my_lendings()
    lendings = parse_my_lendings(resp.text)

    lending = next((l for l in lendings if l.media_id == args.book_id), None)
    if not lending:
        print(f"Book {args.book_id} not found in your lendings.", file=sys.stderr)
        return 1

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
    print(f"{'ID':<12} {'Return Date':<12} {'ACSM':<6} {'Title'}")
    print("-" * 70)

    for lending in lendings:
        has_acsm = "Yes" if lending.acsm_url else "No"
        print(f"{lending.media_id:<12} {lending.return_date:<12} {has_acsm:<6} {lending.title}")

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
