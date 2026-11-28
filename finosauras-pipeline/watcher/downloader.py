"""
PDF downloader module for raw concall transcripts.
Downloads PDF attachments to data/raw/ with safe filenames, browser headers, and validation.
"""

import logging
from pathlib import Path

import httpx

from config import settings
from watcher.http_client import execute_with_retry, get_browser_headers

logger = logging.getLogger("watcher.downloader")


class PDFDownloader:
    """Handles downloading and local storage of filing PDFs."""

    def __init__(self, download_dir: Path | None = None, client: httpx.AsyncClient | None = None):
        self.download_dir = download_dir or settings.raw_data_path
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self._external_client = client is not None
        self.client = client or httpx.AsyncClient(
            follow_redirects=True,
            timeout=40.0,
            headers=get_browser_headers(referer="https://www.nseindia.com/"),
        )

    def generate_filename(self, symbol: str, call_date_str: str, dedup_hash: str) -> str:
        """Constructs a clean, deterministic filename for the PDF."""
        clean_date = call_date_str.replace(":", "-").replace(" ", "_")
        return f"{symbol}_{clean_date}_{dedup_hash[:8]}.pdf"

    async def download_pdf(
        self,
        pdf_url: str,
        symbol: str,
        call_date_str: str,
        dedup_hash: str,
    ) -> Path | None:
        """
        Downloads a PDF from an exchange archive URL and stores it in data/raw/.
        Skips downloading if the file already exists with identical hash.
        """
        filename = self.generate_filename(symbol, call_date_str, dedup_hash)
        target_path = self.download_dir / filename

        if target_path.exists() and target_path.stat().st_size > 0:
            logger.info(f"File already downloaded: {target_path}")
            return target_path

        logger.info(f"Downloading PDF from: {pdf_url}")
        headers = get_browser_headers(referer="https://www.nseindia.com/")
        headers["Accept"] = "application/pdf,application/octet-stream,*/*"

        async def _req():
            return await self.client.get(pdf_url, headers=headers)

        resp = await execute_with_retry(_req, max_retries=3, operation_name=f"Download {symbol} PDF")
        if resp is None or resp.status_code != 200:
            logger.error(f"Failed to download PDF from {pdf_url}")
            return None

        # Verify content looks like a PDF (%PDF magic number)
        content = resp.content
        if not content.startswith(b"%PDF"):
            logger.warning(f"Downloaded content from {pdf_url} does not start with %PDF header.")

        try:
            target_path.write_bytes(content)
            logger.info(f"Successfully saved {len(content)} bytes to {target_path}")
            return target_path
        except Exception as e:
            logger.error(f"Error writing PDF to disk at {target_path}: {e}")
            return None

    async def close(self):
        """Closes the underlying HTTP client if internally managed."""
        if not self._external_client:
            await self.client.aclose()
