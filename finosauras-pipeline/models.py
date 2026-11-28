"""
Database models and connection setup for Finosauras concall transcript pipeline.
Defines SQLite schema using SQLAlchemy 2.0 ORM:
- Company: Registered companies with NSE/BSE symbols.
- Filing: Ingested concall transcripts, stage statuses, source URLs, and deduplication hashes.
"""

from collections.abc import Generator
from datetime import datetime
from enum import Enum as PyEnum

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    create_engine,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)

from config import settings


class Base(DeclarativeBase):
    pass

class FilingStatus(str, PyEnum):
    PENDING = "pending"
    EXTRACTED = "extracted"
    SUMMARIZED = "summarized"
    FAILED = "failed"
    WRONG_DOCUMENT = "wrong_document"

class Company(Base):
    """Represents a company tracked on NSE/BSE."""
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    scrip_code: Mapped[str | None] = mapped_column(String(50), nullable=True, unique=True, index=True)  # BSE Scrip Code
    nse_symbol: Mapped[str | None] = mapped_column(String(50), nullable=True, unique=True, index=True)  # NSE Symbol
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    filings: Mapped[list["Filing"]] = relationship("Filing", back_populates="company", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Company(id={self.id}, name='{self.name}', nse='{self.nse_symbol}', bse='{self.scrip_code}')>"

class Filing(Base):
    """Represents an earnings call filing/transcript across pipeline stages."""
    __tablename__ = "filings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(Integer, ForeignKey("companies.id"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)  # 'NSE', 'BSE', etc.
    source_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    call_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    quarter: Mapped[str | None] = mapped_column(String(20), nullable=True)  # e.g., 'Q3FY24'
    status: Mapped[FilingStatus] = mapped_column(Enum(FilingStatus), default=FilingStatus.PENDING, nullable=False, index=True)
    dedup_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)  # SHA256 of file/URL
    raw_file_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    processed_text_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    summary_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    company: Mapped["Company"] = relationship("Company", back_populates="filings")

    def __repr__(self) -> str:
        return f"<Filing(id={self.id}, company_id={self.company_id}, status='{self.status}', hash='{self.dedup_hash}')>"

# Engine and Session setup
engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db() -> None:
    """Initializes database tables if they do not exist."""
    Base.metadata.create_all(bind=engine)

def get_db() -> Generator[Session, None, None]:
    """Yields a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
