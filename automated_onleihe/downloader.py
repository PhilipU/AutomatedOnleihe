"""Download and DRM handling for Onleihe eBooks."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


class GourouError(Exception):
    """Error from libgourou operations."""


class Downloader:
    """Handles ACSM download and DRM removal via libgourou."""

    def __init__(self, config: dict) -> None:
        gourou_config = config.get("gourou", {})
        self.bin_dir = gourou_config.get("bin_dir", "")
        self.adept_dir = Path(
            os.path.expanduser(gourou_config.get("adept_dir", "~/.config/adept"))
        )
        self.download_dir = Path(os.path.expanduser(config.get("download_dir", "~/Downloads/onleihe")))
        self.download_dir.mkdir(parents=True, exist_ok=True)

    def _find_binary(self, name: str) -> str:
        """Find a libgourou binary."""
        # Check custom bin_dir first
        if self.bin_dir:
            candidate = Path(self.bin_dir) / name
            if candidate.exists():
                return str(candidate)

        # Check environment variable
        env_path = os.environ.get(f"GOUROU_{name.upper()}")
        if env_path and Path(env_path).exists():
            return env_path

        # Check PATH
        found = shutil.which(name)
        if found:
            return found

        raise GourouError(
            f"Binary '{name}' not found. Install libgourou or set bin_dir in config."
        )

    def _run(self, binary: str, args: list[str], timeout: int = 120) -> str:
        """Run a libgourou binary and return stdout."""
        cmd = [binary] + args
        logger.debug("Running: %s", " ".join(cmd))

        env = os.environ.copy()
        if self.adept_dir.exists():
            env["ADEPT_DIR"] = str(self.adept_dir)

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise GourouError(f"Command timed out after {timeout}s: {' '.join(cmd)}") from exc

        if result.returncode != 0:
            error_msg = result.stderr.strip() or result.stdout.strip()
            raise GourouError(f"Command failed ({result.returncode}): {error_msg}")

        return result.stdout

    def is_available(self) -> bool:
        """Check if libgourou binaries are available."""
        try:
            self._find_binary("acsmdownloader")
            return True
        except GourouError:
            return False

    def activate_device(self) -> None:
        """Activate an Adobe device (required before first ACSM download)."""
        if (self.adept_dir / "device.xml").exists():
            logger.info("Device already activated")
            return

        binary = self._find_binary("adept_activate")
        self.adept_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Activating Adobe device (anonymous)")
        self._run(binary, ["-a", "-O", str(self.adept_dir)])
        logger.info("Device activated successfully")

    def download_acsm(self, acsm_data: bytes, filename: str = "") -> Path:
        """Download an ACSM file and convert to EPUB.

        Always outputs EPUB format. DRM is automatically removed.
        """
        # Ensure device is activated
        self.activate_device()

        # Write ACSM to temp file
        acsm_path = self.download_dir / "temp.acsm"
        acsm_path.write_bytes(acsm_data)

        try:
            binary = self._find_binary("acsmdownloader")
            args = ["-f", str(acsm_path), "-o", str(self.download_dir), "-t", "epub"]
            output = self._run(binary, args)

            # Parse output to find the downloaded file path
            downloaded_file = self._parse_download_output(output)

            if downloaded_file and Path(downloaded_file).exists():
                result_path = Path(downloaded_file)
            else:
                # Look for recently created epub files
                result_path = self._find_latest_epub()

            if not result_path:
                raise GourouError("Download completed but could not find output file")

            # Remove DRM
            result_path = self.remove_drm(result_path)

            # Rename if filename provided
            if filename:
                final_name = filename if filename.endswith(".epub") else f"{filename}.epub"
                final_path = self.download_dir / self._sanitize_filename(final_name)
                result_path.rename(final_path)
                result_path = final_path

            logger.info("Downloaded: %s", result_path)
            return result_path

        finally:
            acsm_path.unlink(missing_ok=True)

    def remove_drm(self, epub_path: Path) -> Path:
        """Remove DRM from an EPUB file."""
        binary = self._find_binary("adept_remove")
        output_path = epub_path.with_suffix(".nodrm.epub")

        logger.info("Removing DRM from: %s", epub_path.name)
        self._run(binary, ["-f", str(epub_path), "-o", str(output_path)])

        # Replace original with DRM-free version
        epub_path.unlink()
        output_path.rename(epub_path)
        logger.info("DRM removed: %s", epub_path.name)
        return epub_path

    def _parse_download_output(self, output: str) -> str | None:
        """Parse acsmdownloader stdout to find the output file path."""
        for line in output.strip().splitlines():
            line = line.strip()
            if line.endswith(".epub") or line.endswith(".pdf"):
                return line
            if "output" in line.lower() or "saved" in line.lower():
                # Try to extract file path from the line
                parts = line.split()
                for part in parts:
                    if part.endswith(".epub") or part.endswith(".pdf"):
                        return part
        return None

    def _find_latest_epub(self) -> Path | None:
        """Find the most recently created EPUB in the download directory."""
        epubs = list(self.download_dir.glob("*.epub"))
        if epubs:
            return max(epubs, key=lambda p: p.stat().st_mtime)
        return None

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """Remove unsafe characters from a filename."""
        # Keep alphanumeric, spaces, hyphens, underscores, dots
        safe = "".join(c for c in name if c.isalnum() or c in " -_.")
        return safe.strip() or "book.epub"
