"""HTTP client for Onleihe interactions."""

from __future__ import annotations

import functools
import logging
import random
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from .models import MIN_LENDING_DAYS

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
DEFAULT_TIMEOUT = 20


def retry_on_error(max_retries: int = 3, max_delay: float = 30.0):
    """Decorator for retrying on request errors with exponential backoff."""

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except (requests.RequestException, ConnectionError) as exc:
                    last_exc = exc
                    if attempt < max_retries:
                        delay = min(2**attempt + random.uniform(0, 1), max_delay)
                        logger.warning(
                            "Request failed (attempt %d/%d): %s. Retrying in %.1fs",
                            attempt + 1,
                            max_retries + 1,
                            exc,
                            delay,
                        )
                        time.sleep(delay)
            raise last_exc

        return wrapper

    return decorator


class OnleiheClient:
    """Client for interacting with an Onleihe library website."""

    def __init__(self, config: dict) -> None:
        self.config = config
        self.base_url = config["library_url"].rstrip("/")
        self.library_id = config.get("library_id", "")
        self.username = config["username"]
        self.password = config["password"]

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
            }
        )
        self._logged_in = False

    def _url(self, path: str) -> str:
        """Build full URL from relative path."""
        if path.startswith("http"):
            return path
        return urljoin(self.base_url + "/", path.lstrip("/"))

    def _normalize_url(self, href: str) -> str:
        """Normalize a URL from Onleihe HTML to a full HTTPS URL."""
        if href.startswith("http"):
            return href
        if href.startswith("//"):
            return "https:" + href
        return self._url(href)

    def _is_login_page(self, soup: BeautifulSoup) -> bool:
        """Check if the current page is a login page."""
        login_form = soup.find("form", id="loginForm") or soup.find(
            "form", attrs={"name": "loginForm"}
        )
        if login_form:
            return True
        # Check for German login keywords
        page_text = soup.get_text()
        return "Anmelden" in page_text and "Benutzernummer" in page_text

    @retry_on_error()
    def login(self) -> bool:
        """Log in to the Onleihe library."""
        login_url = self._url(
            f"frontend/login,0-0-0-800-0-0-0-0-0-0-0.html?libraryId={self.library_id}"
        )
        logger.info("Fetching login page: %s", login_url)

        resp = self.session.get(login_url, timeout=DEFAULT_TIMEOUT)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "lxml")

        # Extract form action and hidden fields
        form = soup.find("form", id="loginForm") or soup.find("form")
        if not form:
            logger.error("Could not find login form")
            return False

        action = form.get("action", "")
        form_url = self._normalize_url(action) if action else login_url

        # Collect all form fields (hidden inputs + credentials)
        form_data = {}
        for inp in form.find_all("input"):
            name = inp.get("name")
            if name:
                form_data[name] = inp.get("value", "")

        # Set credentials - try common field names
        username_fields = ["username", "userId", "loginId", "Benutzernummer"]
        password_fields = ["password", "passwd", "Kennwort"]

        for field in username_fields:
            if field in form_data:
                form_data[field] = self.username
                break
        else:
            # Fallback: set the most likely field
            form_data["username"] = self.username

        for field in password_fields:
            if field in form_data:
                form_data[field] = self.password
                break
        else:
            form_data["password"] = self.password

        logger.info("Submitting login form to: %s", form_url)
        resp = self.session.post(form_url, data=form_data, timeout=DEFAULT_TIMEOUT)
        resp.raise_for_status()

        # Verify login success
        result_soup = BeautifulSoup(resp.text, "lxml")
        if self._is_login_page(result_soup):
            # Check for error messages
            error = result_soup.find(class_="error") or result_soup.find(
                class_="alert-danger"
            )
            error_msg = error.get_text(strip=True) if error else "Unknown login error"
            logger.error("Login failed: %s", error_msg)
            return False

        self._logged_in = True
        logger.info("Login successful")
        return True

    def _request_with_login(self, method: str, url: str, **kwargs) -> requests.Response:
        """Make a request, automatically logging in if needed."""
        if not self._logged_in:
            if not self.login():
                raise RuntimeError("Failed to log in to Onleihe")

        kwargs.setdefault("timeout", DEFAULT_TIMEOUT)
        resp = self.session.request(method, url, **kwargs)
        resp.raise_for_status()

        # Check if we got redirected to login page
        soup = BeautifulSoup(resp.text, "lxml")
        if self._is_login_page(soup):
            logger.info("Session expired, re-authenticating")
            self._logged_in = False
            if not self.login():
                raise RuntimeError("Failed to re-authenticate")
            resp = self.session.request(method, url, **kwargs)
            resp.raise_for_status()

        return resp

    @retry_on_error()
    def search(self, query: str, page: int = 1) -> requests.Response:
        """Search the library catalog."""
        search_url = self._url("frontend/search,0-0-0-0-0-0-0-0-0-0-0.html")
        params = {
            "cmdId": "703",
            "sK": "1000",
            "pText": query,
            "mediaType": "eBook",
            "page": str(page),
        }
        return self._request_with_login("GET", search_url, params=params)

    @retry_on_error()
    def get_book_details(self, book_url: str) -> requests.Response:
        """Fetch the detail page for a specific book."""
        full_url = self._normalize_url(book_url)
        return self._request_with_login("GET", full_url)

    @retry_on_error()
    def borrow_book(self, media_id: str) -> requests.Response:
        """Borrow a book with minimum lending period (2 days)."""
        borrow_url = self._url(
            f"frontend/mediaLend,0-0-{media_id}-303-0-0-0-0-0-0-0.html"
        )
        data = {
            "pVersionId": media_id,
            "pLendPeriod": str(MIN_LENDING_DAYS),
        }
        logger.info(
            "Borrowing media %s for %d days (minimum period)", media_id, MIN_LENDING_DAYS
        )
        return self._request_with_login("POST", borrow_url, data=data)

    @retry_on_error()
    def get_my_lendings(self) -> requests.Response:
        """Fetch the user's current lendings from 'Mein Konto'."""
        account_url = self._url("frontend/myBib,0-0-0-0-0-0-0-0-0-0-0.html")
        return self._request_with_login("GET", account_url)

    @retry_on_error()
    def fetch_acsm(self, acsm_url: str) -> bytes:
        """Download an ACSM file."""
        full_url = self._normalize_url(acsm_url)
        logger.info("Downloading ACSM: %s", full_url)
        resp = self._request_with_login("GET", full_url)
        return resp.content
