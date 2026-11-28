"""
Schemas and metadata structures for exchange concall filings.
Defines standard models representing raw and normalized exchange announcement items.
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass
class WatchlistCompany:
    """Represents a company configured in the watchlist."""
    name: str
    nse_symbol: str
    scrip_code: str
    sector: str


@dataclass
class AnnouncementItem:
    """Normalized metadata for a corporate announcement detected on NSE or BSE."""
    company_name: str
    symbol: str
    scrip_code: str | None
    source: str  # 'NSE' or 'BSE'
    announcement_date: datetime | None
    subject: str
    details: str
    pdf_url: str
    quarter: str | None = None
    event_type: str = "concall_transcript"
