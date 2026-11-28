"""
Stage 1 - Watcher: Ingestion module for NSE/BSE corporate announcements & transcripts.

ROLE:
Monitors stock exchange feeds (NSE and BSE) on a recurring schedule, detects earnings
concall transcripts and investor presentations, downloads raw PDFs to data/raw/, and
persists filing records to SQLite with SHA-256 deduplication.

INPUTS:
- Watchlist configuration: watcher/companies.json & config.settings.watchlist_symbols.
- Exchange HTTP feeds:
  - NSE: https://www.nseindia.com/api/corporate-announcements?index=equities&symbol={symbol}
  - BSE: https://api.bseindia.com/BseIndiaAPI/api/AnnGetData/w?strScrip={scrip}

OUTPUTS:
- Downloaded PDFs stored in: data/raw/{symbol}_{date}_{hash}.pdf
- SQLite records in 'companies' and 'filings' tables (status: PENDING).
- Stats dictionary summarizing { nse_matches, bse_matches, new_saved }.
"""

import asyncio
import json
import logging
from pathlib import Path

from config import settings
from models import init_db
from watcher.bse_scraper import BSEScraper
from watcher.downloader import PDFDownloader
from watcher.http_client import async_rate_limit
from watcher.nse_scraper import NSEScraper
from watcher.schemas import AnnouncementItem, WatchlistCompany
from watcher.storage import FilingStorage, compute_dedup_hash

logger = logging.getLogger("watcher")


class ExchangeWatcher:
    """Watches NSE/BSE for earnings concall transcripts and filings."""

    def __init__(self, companies_file: Path | None = None):
        self.companies_file = companies_file or (Path(__file__).parent / "companies.json")
        self.watchlist: list[WatchlistCompany] = self._load_watchlist()
        self.storage = FilingStorage()
        self.downloader = PDFDownloader()
        self.nse = NSEScraper()
        self.bse = BSEScraper()

    def _load_watchlist(self) -> list[WatchlistCompany]:
        """Loads watchlist companies from companies.json filtered by config symbols."""
        if not self.companies_file.exists():
            logger.warning(f"Watchlist seed file not found at {self.companies_file}. Using defaults.")
            return []

        try:
            with open(self.companies_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            
            allowed_symbols = set(settings.watchlist_symbols)
            companies: list[WatchlistCompany] = []
            for item in data:
                # Include if matches config watchlist, or include all if config is empty
                if not allowed_symbols or item.get("nse_symbol") in allowed_symbols or item.get("scrip_code") in allowed_symbols:
                    companies.append(
                        WatchlistCompany(
                            name=item["name"],
                            nse_symbol=item.get("nse_symbol", ""),
                            scrip_code=item.get("scrip_code", ""),
                            sector=item.get("sector", ""),
                        )
                    )
            logger.info(f"Loaded {len(companies)} companies in active watchlist.")
            return companies
        except Exception as e:
            logger.error(f"Error loading companies.json: {e}", exc_info=True)
            return []

    async def _process_announcement(
        self,
        announcement: AnnouncementItem,
        company: WatchlistCompany,
        company_id: int,
    ) -> bool:
        """Downloads PDF and persists filing into DB with deduplication."""
        date_str = announcement.announcement_date.strftime("%Y-%m-%d") if announcement.announcement_date else "unknown"
        dedup_hash = compute_dedup_hash(
            company_identifier=company.nse_symbol or company.name,
            call_date=announcement.announcement_date,
            quarter=announcement.quarter,
        )

        # Download raw PDF
        pdf_path = await self.downloader.download_pdf(
            pdf_url=announcement.pdf_url,
            symbol=company.nse_symbol or company.scrip_code or "CORP",
            call_date_str=date_str,
            dedup_hash=dedup_hash,
        )

        # Record in DB
        path_str = str(pdf_path.resolve()) if pdf_path else None
        filing, is_new = self.storage.record_filing(
            announcement=announcement,
            company_id=company_id,
            company_symbol=company.nse_symbol or company.name,
            raw_file_path=path_str,
        )
        return is_new

    async def poll_once(self) -> dict[str, int]:
        """
        Executes one complete sweep across all watchlist companies on both NSE and BSE.
        Returns a dictionary summary of { 'nse_matches': int, 'bse_matches': int, 'new_saved': int }.
        """
        logger.info("--- Starting single poll sweep across NSE and BSE ---")
        init_db()

        stats = {"nse_matches": 0, "bse_matches": 0, "new_saved": 0}

        company_ids: dict[str, int] = {}
        with self.storage.session_factory() as session:
            # Pre-register companies in database and capture primitive IDs
            for comp in self.watchlist:
                c_model = self.storage.get_or_create_company(session, comp)
                company_ids[comp.nse_symbol] = c_model.id

        for company in self.watchlist:
            c_id = company_ids.get(company.nse_symbol)
            if not c_id:
                continue

            # 1. Poll NSE
            try:
                nse_items = await self.nse.poll_company(company, limit=10)
                stats["nse_matches"] += len(nse_items)
                for item in nse_items:
                    if await self._process_announcement(item, company, c_id):
                        stats["new_saved"] += 1
            except Exception as e:
                logger.error(f"Error polling NSE for {company.nse_symbol}: {e}", exc_info=True)

            # 2. Poll BSE
            try:
                bse_items = await self.bse.poll_company(company, limit=10)
                stats["bse_matches"] += len(bse_items)
                for item in bse_items:
                    if await self._process_announcement(item, company, c_id):
                        stats["new_saved"] += 1
            except Exception as e:
                logger.error(f"Error polling BSE for {company.scrip_code}: {e}", exc_info=True)

            await async_rate_limit()

        logger.info(
            f"--- Poll sweep completed: {stats['nse_matches']} NSE matches, "
            f"{stats['bse_matches']} BSE matches, {stats['new_saved']} new filings saved ---"
        )
        return stats

    async def backfill(self, min_companies: int = 3, target_transcripts_per_company: int = 2) -> dict[str, int]:
        """
        One-off backfill function that searches deeper into historical announcements (e.g. past 2-4 quarters)
        so at least `min_companies` each have usable transcript PDFs downloaded and stored in the database.
        Prefers actual transcripts or substantial investor presentations over intimation letters.
        """
        logger.info(f"--- Starting historical backfill (target: >= {min_companies} companies with transcripts) ---")
        init_db()

        stats = {"companies_satisfied": 0, "total_downloaded": 0}

        company_ids: dict[str, int] = {}
        with self.storage.session_factory() as session:
            for comp in self.watchlist:
                c_model = self.storage.get_or_create_company(session, comp)
                company_ids[comp.nse_symbol] = c_model.id

        companies_with_transcripts = 0

        for company in self.watchlist:
            c_id = company_ids.get(company.nse_symbol)
            if not c_id:
                continue

            logger.info(f"Backfilling filings for {company.name} ({company.nse_symbol})...")
            # Fetch announcements from NSE
            items = await self.nse.fetch_announcements(symbol=company.nse_symbol)
            await async_rate_limit()

            # Rank items by quality/score
            matched_items = [it for it in items if self.nse.is_concall_match(it)]
            matched_items.sort(key=lambda it: self.nse.score_announcement_item(it), reverse=True)

            company_downloaded = 0
            for raw_it in matched_items:
                parsed = self.nse.parse_announcement(raw_it, company)
                if parsed:
                    is_new = await self._process_announcement(parsed, company, c_id)
                    if is_new or parsed.pdf_url:
                        company_downloaded += 1
                        stats["total_downloaded"] += 1

                    if company_downloaded >= target_transcripts_per_company:
                        break

            if company_downloaded > 0:
                companies_with_transcripts += 1

            if companies_with_transcripts >= min_companies and stats["total_downloaded"] >= (min_companies * target_transcripts_per_company):
                logger.info(f"Backfill goal satisfied ({companies_with_transcripts} companies with transcripts).")
                break

        stats["companies_satisfied"] = companies_with_transcripts
        logger.info(
            f"--- Backfill completed: {stats['companies_satisfied']} companies satisfied, "
            f"{stats['total_downloaded']} total transcript PDFs downloaded and registered. ---"
        )
        return stats

    async def poll_exchanges(self) -> None:
        """Alias for poll_once to maintain compatibility with APScheduler / existing callers."""
        await self.poll_once()

    async def start_polling_loop(self, interval_seconds: int | None = None) -> None:
        """
        Continuous async polling loop that calls poll_once() every N seconds.
        Handles cancellation and unexpected errors without crashing.
        """
        interval = interval_seconds or settings.POLL_INTERVAL_SECONDS
        logger.info(f"Starting async polling loop (interval: {interval}s)...")

        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                logger.info("Polling loop cancelled. Exiting loop.")
                break
            except Exception as e:
                logger.error(f"Unexpected error during polling sweep: {e}", exc_info=True)

            logger.info(f"Sleeping for {interval}s until next poll cycle...")
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                logger.info("Sleep interrupted by cancellation. Exiting loop.")
                break

    async def close(self):
        """Closes all underlying HTTP clients."""
        await self.nse.close()
        await self.bse.close()
        await self.downloader.close()


async def poll_once() -> dict[str, int]:
    """Top-level convenience function for running a single poll sweep."""
    watcher = ExchangeWatcher()
    try:
        return await watcher.poll_once()
    finally:
        await watcher.close()


async def backfill(min_companies: int = 3, target_transcripts_per_company: int = 2) -> dict[str, int]:
    """Top-level convenience function for running historical backfill."""
    watcher = ExchangeWatcher()
    try:
        return await watcher.backfill(min_companies, target_transcripts_per_company)
    finally:
        await watcher.close()
