"""
NSE scraper module for corporate announcements and concall transcripts.
Implements session warmup against nseindia.com, headers mimicking modern browsers,
filtering for earnings calls / investor meets / transcripts, and metadata normalization.
"""

import logging
import re
from datetime import datetime
from typing import Any

import httpx

from watcher.http_client import (
    async_rate_limit,
    execute_with_retry,
    get_browser_headers,
)
from watcher.schemas import AnnouncementItem, WatchlistCompany

logger = logging.getLogger("watcher.nse")

# Keywords identifying concall transcripts, earnings calls, and investor meets
CONCALL_PATTERNS = [
    re.compile(r"\btranscript\b", re.IGNORECASE),
    re.compile(r"\bearnings\s+call\b", re.IGNORECASE),
    re.compile(r"\bconcall\b", re.IGNORECASE),
    re.compile(r"\bconference\s+call\b", re.IGNORECASE),
    re.compile(r"\banalyst(\s+or\s+institutional)?\s+investor\s+meet\b", re.IGNORECASE),
    re.compile(r"\binvestor\s+presentation\b", re.IGNORECASE),
]

# Patterns specifically identifying confirmed transcripts (for high-priority classification)
TRANSCRIPT_CONFIRMATION = [
    re.compile(r"\btranscript\b", re.IGNORECASE),
    re.compile(r"\bearnings\s+call\s+transcript\b", re.IGNORECASE),
]

# Filename / subject patterns that indicate pure cover letters or intimations rather than full transcripts
INTIMATION_FILENAME_PATTERNS = [
    re.compile(r"intimation", re.IGNORECASE),
    re.compile(r"covering\s*letter", re.IGNORECASE),
    re.compile(r"submission\s*of\s*audio", re.IGNORECASE),
    re.compile(r"schedule", re.IGNORECASE),
]


class NSEScraper:
    """Handles session management, polling, and filtering for NSE corporate filings."""

    BASE_URL = "https://www.nseindia.com"
    API_URL = "https://www.nseindia.com/api/corporate-announcements"

    def __init__(self, client: httpx.AsyncClient | None = None):
        self._external_client = client is not None
        self.client = client or httpx.AsyncClient(
            follow_redirects=True,
            timeout=25.0,
            headers=get_browser_headers(referer=f"{self.BASE_URL}/companies-listing/corporate-filings/announcements"),
        )
        self._session_warmed = False

    async def warm_session(self) -> bool:
        """
        Hits the NSE homepage to warm up cookies and anti-bot tokens.
        Gracefully handles 403 / CDN redirects without failing.
        """
        if self._session_warmed:
            return True

        logger.info("Warming up NSE session cookies...")
        try:
            warmup_headers = get_browser_headers(referer="https://www.google.com/")
            warmup_headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"

            async def _req():
                return await self.client.get(f"{self.BASE_URL}/", headers=warmup_headers)

            resp = await execute_with_retry(_req, max_retries=2, operation_name="NSE Session Warmup")
            status = resp.status_code if resp else "None"
            logger.info(f"NSE session warmup completed (status: {status}, cookies: {len(self.client.cookies)})")
            self._session_warmed = True
            return True
        except Exception as e:
            logger.warning(f"NSE session warmup encountered notice: {e}. Proceeding with standard headers.")
            self._session_warmed = True
            return False

    async def fetch_announcements(
        self,
        symbol: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetches raw announcement items from the NSE API.
        If symbol is provided, queries specific company. Otherwise queries the general equity feed.
        """
        await self.warm_session()
        params = {"index": "equities"}
        if symbol:
            params["symbol"] = symbol
        if from_date and to_date:
            params["from_date"] = from_date
        if to_date:
            params["to_date"] = to_date

        headers = get_browser_headers(
            referer=f"{self.BASE_URL}/companies-listing/corporate-filings/announcements"
        )

        async def _req():
            return await self.client.get(self.API_URL, params=params, headers=headers)

        op_name = f"NSE Announcements ({symbol or 'general'})"
        resp = await execute_with_retry(_req, operation_name=op_name)
        if resp is None or resp.status_code != 200:
            logger.warning(f"[{op_name}] Empty or non-200 response from NSE.")
            return []

        try:
            data = resp.json()
            if isinstance(data, list):
                return data
            logger.warning(f"[{op_name}] Unexpected response format from NSE: {type(data)}")
            return []
        except Exception as e:
            logger.warning(f"[{op_name}] Failed to decode JSON from NSE: {e}")
            return []

    def score_announcement_item(self, item: dict[str, Any]) -> float:
        """
        Scores an announcement/attachment item to pick the true transcript or comprehensive presentation.
        Higher score = preferred document.
        - True transcripts (+100)
        - Substantial files (>500KB +15, >1MB +25)
        - Pure cover letters / intimations (-50)
        """
        score = 0.0
        desc = (item.get("desc") or "").lower()
        attch_text = (item.get("attchmntText") or "").lower()
        file_url = (item.get("attchmntFile") or "").lower()
        fname = file_url.split("/")[-1]

        # 1. Transcript keyword prioritization
        if "transcript" in attch_text:
            score += 100.0
        elif "transcript" in desc or "transcript" in fname:
            score += 80.0
        elif "investor presentation" in desc or "presentation" in desc:
            score += 50.0
        elif "presentation" in attch_text or "presentation" in fname:
            score += 40.0

        # 2. Penalize intimation / covering letter filenames if not accompanied by full transcript
        if any(p.search(fname) for p in INTIMATION_FILENAME_PATTERNS):
            score -= 40.0
        if "schedule" in desc or "schedule" in attch_text:
            score -= 60.0
        if "audio recording" in desc or "audio recording" in attch_text:
            score -= 50.0

        # 3. Size bonus: larger files are much more likely to be full multi-page transcripts/decks
        raw_size = (item.get("fileSize") or item.get("attFileSize") or "").upper()
        if "MB" in raw_size:
            score += 30.0
        elif "KB" in raw_size:
            try:
                kb_val = float(raw_size.replace("KB", "").strip())
                if kb_val > 500:
                    score += 20.0
                elif kb_val < 50:
                    score -= 30.0  # Under 50KB is almost always a 1-page notice
            except ValueError:
                pass

        return score

    def is_concall_match(self, item: dict[str, Any]) -> bool:
        """
        Checks if an announcement subject, description, or attachment text matches
        concall / transcript / investor meet patterns.
        """
        desc = item.get("desc") or ""
        attch_text = item.get("attchmntText") or ""
        sm_name = item.get("sm_name") or ""
        combined = f"{desc} {attch_text} {sm_name}".lower()

        # Must have a valid PDF attachment
        file_url = item.get("attchmntFile")
        if not file_url or not file_url.lower().endswith(".pdf"):
            return False

        # Exclude pure administrative notices if no transcript/presentation keywords
        if "schedule" in combined and "transcript" not in combined and "presentation" not in combined:
            return False
        if "audio recording" in combined and "transcript" not in combined and "presentation" not in combined:
            return False

        return any(pattern.search(combined) for pattern in CONCALL_PATTERNS)

    def parse_announcement(self, item: dict[str, Any], company: WatchlistCompany) -> AnnouncementItem | None:
        """Normalizes an NSE JSON announcement into an AnnouncementItem."""
        pdf_url = item.get("attchmntFile")
        if not pdf_url or not pdf_url.lower().endswith(".pdf"):
            return None

        # Parse date e.g. "23-Oct-2026 22:50:22" or "28-Nov-2026 15:01:15"
        raw_dt = item.get("an_dt") or ""
        call_dt = None
        for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                call_dt = datetime.strptime(raw_dt.strip(), fmt)
                break
            except (ValueError, TypeError):
                continue

        subject = item.get("desc") or item.get("sm_name") or "Corporate Announcement"
        details = item.get("attchmntText") or ""

        # Extract quarter if mentioned e.g. Q1, Q2FY25, Q3 2026
        quarter_match = re.search(r"\b(Q[1-4](?:\s*FY\d{2,4}|\s*20\d{2})?)\b", f"{subject} {details}", re.IGNORECASE)
        quarter = quarter_match.group(1).upper().replace(" ", "") if quarter_match else None

        # Event type: prioritize transcripts
        event_type = "concall_transcript" if any(p.search(f"{subject} {details}") for p in TRANSCRIPT_CONFIRMATION) else "investor_presentation"

        return AnnouncementItem(
            company_name=company.name,
            symbol=company.nse_symbol,
            scrip_code=company.scrip_code,
            source="NSE",
            announcement_date=call_dt,
            subject=subject,
            details=details,
            pdf_url=pdf_url,
            quarter=quarter,
            event_type=event_type,
        )

    async def poll_company(self, company: WatchlistCompany, limit: int | None = None) -> list[AnnouncementItem]:
        """Polls NSE for a single watchlist company, filters and ranks matching filings, returning the best items."""
        logger.info(f"Polling NSE for {company.nse_symbol} ({company.name})...")
        raw_items = await self.fetch_announcements(symbol=company.nse_symbol)
        await async_rate_limit()

        # Filter valid concall items and score them
        matched_items = [it for it in raw_items if self.is_concall_match(it)]
        # Sort by score descending, keeping chronological order as tie-breaker
        matched_items.sort(key=lambda it: self.score_announcement_item(it), reverse=True)

        matches: list[AnnouncementItem] = []
        for it in matched_items:
            parsed = self.parse_announcement(it, company)
            if parsed:
                matches.append(parsed)
                if limit and len(matches) >= limit:
                    break

        logger.info(f"NSE [{company.nse_symbol}]: Found {len(matches)} concall/transcript matches out of {len(raw_items)} filings.")
        return matches

    async def close(self):
        """Closes the underlying HTTP client if internally managed."""
        if not self._external_client:
            await self.client.aclose()
