"""
Deduplication and filing persistence storage module.
Computes cross-exchange SHA-256 deduplication hashes based on company, call_date, and quarter,
and synchronizes with SQLite filings database via SQLAlchemy.
"""

import hashlib
import logging
from datetime import datetime

from sqlalchemy.orm import Session

from models import Company, Filing, FilingStatus, SessionLocal
from watcher.schemas import AnnouncementItem, WatchlistCompany

logger = logging.getLogger("watcher.storage")


def compute_dedup_hash(company_identifier: str, call_date: datetime | None, quarter: str | None) -> str:
    """
    Computes a cross-exchange deduplication hash.
    The same concall filing on NSE and BSE for the same company and call_date / quarter
    will yield an identical SHA-256 hash.
    """
    date_key = call_date.strftime("%Y-%m-%d") if call_date else "unknown-date"
    quarter_key = (quarter or "unknown-qtr").upper().strip()
    norm_company = company_identifier.strip().upper()

    combined_key = f"{norm_company}:{date_key}:{quarter_key}"
    return hashlib.sha256(combined_key.encode("utf-8")).hexdigest()


class FilingStorage:
    """Handles company registration, deduplication checking, and filing persistence in SQLite."""

    def __init__(self, session_factory=SessionLocal):
        self.session_factory = session_factory

    def get_or_create_company(self, session: Session, comp: WatchlistCompany) -> Company:
        """Finds or creates a Company record in the database."""
        existing = session.query(Company).filter(
            (Company.nse_symbol == comp.nse_symbol) | (Company.scrip_code == comp.scrip_code)
        ).first()

        if existing:
            # Update fields if missing
            if not existing.scrip_code and comp.scrip_code:
                existing.scrip_code = comp.scrip_code
            if not existing.nse_symbol and comp.nse_symbol:
                existing.nse_symbol = comp.nse_symbol
            session.commit()
            return existing

        new_company = Company(
            name=comp.name,
            nse_symbol=comp.nse_symbol,
            scrip_code=comp.scrip_code,
        )
        session.add(new_company)
        session.commit()
        session.refresh(new_company)
        logger.info(f"Registered new company in DB: {new_company.name} (NSE: {new_company.nse_symbol})")
        return new_company

    def record_filing(
        self,
        announcement: AnnouncementItem,
        company_id: int,
        company_symbol: str,
        raw_file_path: str | None = None,
    ) -> tuple[Filing | None, bool]:
        """
        Stores an announcement filing in the SQLite database.
        Returns: (Filing record, is_new: bool).
        If an identical filing hash exists, skips duplicate insertion.
        """
        # Primary deduplication key: company + call_date + quarter
        dedup_hash = compute_dedup_hash(
            company_identifier=company_symbol,
            call_date=announcement.announcement_date,
            quarter=announcement.quarter,
        )

        with self.session_factory() as session:
            existing = session.query(Filing).filter(Filing.dedup_hash == dedup_hash).first()
            if existing:
                logger.info(
                    f"Duplicate filing detected for {company_symbol} (Date: {announcement.announcement_date}, "
                    f"Quarter: {announcement.quarter}). Existing ID: {existing.id}, Source: {existing.source}"
                )
                # If raw_file_path was newly downloaded and existing lacked it, update it
                if raw_file_path and not existing.raw_file_path:
                    existing.raw_file_path = raw_file_path
                    session.commit()
                return existing, False

            filing = Filing(
                company_id=company_id,
                source=announcement.source,
                source_url=announcement.pdf_url,
                call_date=announcement.announcement_date,
                quarter=announcement.quarter,
                status=FilingStatus.PENDING,
                dedup_hash=dedup_hash,
                raw_file_path=raw_file_path,
            )
            session.add(filing)
            session.commit()
            session.refresh(filing)
            logger.info(
                f"Saved new filing to DB [ID: {filing.id}] for {company_symbol} "
                f"({announcement.source}, Hash: {dedup_hash[:8]})"
            )
            return filing, True
