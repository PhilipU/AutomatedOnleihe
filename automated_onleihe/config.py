"""Configuration management for AutomatedOnleihe."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    "library_url": "https://www.onleihe.de/247online-bibliothek/",
    "library_id": 23,
    "username": "",
    "password": "",
    "download_dir": "~/Downloads/onleihe",
    "watchlist": {
        "enabled": False,
        "keywords": [],
        "poll_interval_seconds": 300,
    },
    "gourou": {
        "bin_dir": "",
        "adept_dir": "~/.config/adept",
    },
}


def get_config_dir() -> Path:
    """Get platform-specific config directory."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", "~"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config"))
    return Path(os.path.expanduser(str(base / "automated_onleihe")))


def get_config_path() -> Path:
    """Get the default config file path."""
    return get_config_dir() / "config.json"


def create_default_config(path: Path | None = None) -> Path:
    """Create a default config file and return its path."""
    config_path = path or get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(DEFAULT_CONFIG, indent=4, ensure_ascii=False))
    logger.info("Config created at: %s", config_path)
    return config_path


def load_config(path: Path | None = None) -> dict:
    """Load and validate configuration from JSON file."""
    config_path = path or get_config_path()

    if not config_path.exists():
        raise FileNotFoundError(
            f"Config not found: {config_path}\n"
            f"Run 'automated-onleihe config init' to create one."
        )

    with open(config_path) as f:
        config = json.load(f)

    # Apply environment variable overrides
    env_map = {
        "ONLEIHE_USERNAME": "username",
        "ONLEIHE_PASSWORD": "password",
        "ONLEIHE_LIBRARY_URL": "library_url",
        "ONLEIHE_DOWNLOAD_DIR": "download_dir",
    }
    for env_key, config_key in env_map.items():
        value = os.environ.get(env_key)
        if value:
            config[config_key] = value

    _validate_config(config)
    return config


def _validate_config(config: dict) -> None:
    """Validate required config fields."""
    required = ["library_url", "username", "password"]
    missing = [key for key in required if not config.get(key)]
    if missing:
        raise ValueError(
            f"Missing required config fields: {', '.join(missing)}\n"
            f"Edit your config file: {get_config_path()}"
        )
