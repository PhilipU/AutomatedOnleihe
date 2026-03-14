# AutomatedOnleihe

Python CLI tool to search, borrow and download eBooks from Onleihe digital libraries.

## Features

- Search for eBooks in your Onleihe library
- Borrow eBooks (always with minimum lending period of 2 days)
- Download as DRM-free EPUB files
- Watchlist mode: automatically borrow and download matching eBooks

## Installation

```bash
pip install -e .
```

## Configuration

```bash
automated-onleihe config init
```

Edit `~/.config/automated_onleihe/config.json` with your library credentials.

## Usage

```bash
automated-onleihe search "Python"
automated-onleihe borrow <book-id>
automated-onleihe download <book-id>
automated-onleihe my-books
automated-onleihe watch
```

## Requirements

- Python 3.10+
- [libgourou](https://github.com/AdrienMusic/libgourou) (for ACSM download and DRM removal)
