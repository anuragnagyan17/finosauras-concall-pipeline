"""
BSE scraper module for corporate announcements and concall transcripts.
Handles BSE announcements endpoints, browser headers, rate limiting, and graceful degradation
if cloud-edge WAF / Akamai denies automated access without crashing the pipeline.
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

logger = logging.getLogger("watcher.bse")

CONCALL_PATTERNS = [
    re.compile(r"\btranscript\b", re.IGNORECASE),
    re.compile(r"\bearnings\s+call\b", re.IGNORECASE),
    re.compile(r"\bconcall\b", re.IGNORECASE),
    re.compile(r"\bconference\s+call\b", re.IGNORECASE),
    re.compile(r"\banalyst(\s+or\s+institutional)?\s+investor\s+meet\b", re.IGNORECASE),
    re.compile(r"\binvestor\s+presentation\b", re.IGNORECASE),
]

TRANSCRIPT_CONFIRMATION = [
    re.compile(r"\btranscript\b", re.IGNORECASE),
    re.compile(r"\baudio\s+recording\b", re.IGNORECASE),
]


class BSEScraper:
    """Handles polling, parsing, and resilient error recovery for BSE filings."""

    BASE_URL = "https://www.bseindia.com"
    API_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnGetData/w"

    def __init__(self, client: httpx.AsyncClient | None = None):
        self._external_client = client is not None
        self.client = client or httpx.AsyncClient(
            follow_redirects=True,
            timeout=25.0,
            headers=get_browser_headers(referer=f"{self.BASE_URL}/corporates/ann.html"),
        )
        self._session_warmed = False

    async def warm_session(self) -> bool:
        """Warms up cookies on the BSE announcements portal."""
        if self._session_warmed:
            return True

        logger.info("Warming up BSE session cookies...")
        try:
            warmup_headers = get_browser_headers(referer="https://www.google.com/")
            warmup_headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"

            async def _req():
                return await self.client.get(f"{self.BASE_URL}/corporates/ann.html", headers=warmup_headers)

            resp = await execute_with_retry(_req, max_retries=2, operation_name="BSE Session Warmup")
            status = resp.status_code if resp else "None"
            logger.info(f"BSE session warmup completed (status: {status}, cookies: {len(self.client.cookies)})")
            self._session_warmed = True
            return True
        except Exception as e:
            logger.warning(f"BSE session warmup notice: {e}")
            self._session_warmed = True
            return False

    async def fetch_announcements(
        self,
        scrip_code: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Queries BSE API for announcements.
        If blocked by WAF or returns non-200, logs the notice and safely returns an empty list.
        """
        await self.warm_session()
        params = {
            "strCat": "-1",
            "strPrevDate": from_date or "",
            "strScrip": scrip_code or "",
            "strSearch": "P",
            "strToDate": to_date or "",
            "strType": "C",
        }

        headers = get_browser_headers(
            referer=f"{self.BASE_URL}/corporates/ann.html",
            origin=self.BASE_URL,
        )

        async def _req():
            return await self.client.get(self.API_URL, params=params, headers=headers)

        op_name = f"BSE Announcements ({scrip_code or 'all'})"
        resp = await execute_with_retry(_req, operation_name=op_name)

        if resp is None:
            logger.warning(f"[{op_name}] Network or connection failure from BSE.")
            return []

        if resp.status_code == 403:
            logger.warning(
                f"[{op_name}] BSE API returned 403 Access Denied (Akamai/WAF block). "
                f"Continuing gracefully with other sources."
            )
            return []

        if resp.status_code != 200:
            logger.warning(f"[{op_name}] Received HTTP {resp.status_code} from BSE.")
            return []

        try:
            data = resp.json()
            # BSE returns { "Table": [...] } or list
            if isinstance(data, dict) and "Table" in data:
                return data["Table"]
            elif isinstance(data, list):
                return data
            logger.warning(f"[{op_name}] Unexpected format from BSE: {type(data)}")
            return []
        except Exception as e:
            logger.warning(f"[{op_name}] Could not parse JSON from BSE response: {e}")
            return []

    def is_concall_match(self, item: dict[str, Any]) -> bool:
        """Determines if a BSE announcement entry relates to an earnings call or transcript."""
        subj = item.get("NEWSSUB") or item.get("HEADLINE") or ""
        details = item.get("MORE") or item.get("CATEGORYNAME") or ""
        combined = f"{subj} {details}".lower()
        attachment = item.get("ATTACHMENTNAME") or item.get("NSURL") or ""

        if not attachment:
            return False

        return any(pattern.search(combined) for pattern in CONCALL_PATTERNS)

    def parse_announcement(self, item: dict[str, Any], company: WatchlistCompany) -> AnnouncementItem | None:
        """Parses and normalizes a BSE announcement into an AnnouncementItem."""
        attachment = item.get("ATTACHMENTNAME") or item.get("NSURL") or ""
        if not attachment:
            return None

        # Build full PDF URL if relative
        if attachment.startswith("http"):
            pdf_url = attachment
        else:
            pdf_url = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{attachment}"

        # Parse BSE date e.g. "2026-11-20T17:15:00" or "20/11/2026"
        raw_dt = item.get("NEWS_DT") or item.get("DT_TM") or ""
        call_dt = None
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                call_dt = datetime.strptime(raw_dt.strip(), fmt)
                break
            except (ValueError, TypeError):
                continue

        subject = item.get("NEWSSUB") or item.get("HEADLINE") or "BSE Announcement"
        details = item.get("MORE") or ""

        quarter_match = re.search(r"\b(Q[1-4](?:\s*FY\d{2,4}|\s*20\d{2})?)\b", f"{subject} {details}", re.IGNORECASE)
        quarter = quarter_match.group(1).upper().replace(" ", "") if quarter_match else None

        event_type = "concall_transcript" if any(p.search(f"{subject} {details}") for p in TRANSCRIPT_CONFIRMATION) else "investor_meet"

        return AnnouncementItem(
            company_name=company.name,
            symbol=company.nse_symbol,
            scrip_code=company.scrip_code,
            source="BSE",
            announcement_date=call_dt,
            subject=subject,
            details=details,
            pdf_url=pdf_url,
            quarter=quarter,
            event_type=event_type,
        )

    async def poll_company(self, company: WatchlistCompany, limit: int | None = None) -> list[AnnouncementItem]:
        """Polls BSE for a single watchlist company."""
        if not company.scrip_code:
            return []
        logger.info(f"Polling BSE for scrip code {company.scrip_code} ({company.name})...")
        raw_items = await self.fetch_announcements(scrip_code=company.scrip_code)
        await async_rate_limit()

        matches: list[AnnouncementItem] = []
        for it in raw_items:
            if self.is_concall_match(it):
                parsed = self.parse_announcement(it, company)
                if parsed:
                    matches.append(parsed)
                    if limit and len(matches) >= limit:
                        break

        logger.info(f"BSE [{company.scrip_code}]: Found {len(matches)} concall/transcript matches out of {len(raw_items)} filings.")
        return matches

    async def close(self):
        """Closes the underlying HTTP client if internally managed."""
        if not self._external_client:
            await self.client.aclose()
