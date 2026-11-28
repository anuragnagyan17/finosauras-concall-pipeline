"""
Stage 2 - Extractor: PDF text extraction & XBRL parser module.

ROLE:
Extracts clean, uncorrupted plain text from downloaded concall transcript PDFs,
stripping headers, footers, page numbering, and line artifacts, while parsing XBRL
financial statements using lxml.

INPUTS:
- Raw PDF documents from data/raw/{filename}.pdf
- Raw XBRL XML files / disclosures.

OUTPUTS:
- Clean transcript text written to data/processed/{filing_id}.txt
- Extracted XBRL structured metadata dict.
- Filing status updated to EXTRACTED in SQLite database.
"""

import logging
import re
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import pdfplumber
from lxml import etree

from models import Filing, FilingStatus, SessionLocal

logger = logging.getLogger("extractor")

# Regex patterns for stripping page numbers, headers, and footers
PAGE_NUMBER_PATTERN = re.compile(
    r"(?m)^\s*(?:page\s+\d+(?:\s+of\s+\d+)?|\d+\s*/\s*\d+|\b\d{1,3}\b)\s*$",
    re.IGNORECASE,
)
HEADER_FOOTER_PATTERNS = [
    re.compile(r"(?m)^\s*transcript\s+of\s+earnings\s+call.*$", re.IGNORECASE),
    re.compile(r"(?m)^\s*conference\s+call\s+transcript.*$", re.IGNORECASE),
    re.compile(r"(?m)^\s*q[1-4]\s*fy\d{2,4}\s+earnings\s+conference\s+call.*$", re.IGNORECASE),
    re.compile(r"(?m)^\s*strictly\s+confidential.*$", re.IGNORECASE),
    re.compile(r"(?m)^\s*please\s+note\s+that\s+this\s+is\s+a\s+transcription.*$", re.IGNORECASE),
]


class TranscriptExtractor:
    """Handles text extraction and sanitization from raw concall filing documents."""

    def __init__(self, output_dir: Path | None = None):
        self.output_dir = output_dir or Path("./data/processed")
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def clean_page_text(self, text: str) -> str:
        """Strips redundant header/footer banners, standalone page numbers, and excess whitespace."""
        if not text:
            return ""

        # Remove page numbers
        text = PAGE_NUMBER_PATTERN.sub("", text)

        # Remove common repeating header/footer patterns
        for pat in HEADER_FOOTER_PATTERNS:
            text = pat.sub("", text)

        # Normalize line endings and multiple blank lines
        text = re.sub(r"\r\n|\r", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    def extract_from_pdf(self, pdf_path: Path) -> str:
        """
        Extracts clean plain text from a concall transcript PDF.
        Uses PyMuPDF (fitz) for speed and fidelity, with pdfplumber fallback.
        Automatically strips leading exchange cover-letter submission pages if a full
        presentation or transcript follows.
        """
        if not pdf_path.exists() or pdf_path.stat().st_size == 0:
            raise FileNotFoundError(f"PDF file does not exist or is empty: {pdf_path}")

        logger.info(f"Extracting text from: {pdf_path}")
        extracted_pages: list[str] = []

        try:
            # Primary engine: PyMuPDF (fitz)
            doc = fitz.open(pdf_path)
            start_page = 0
            # If multi-page and first page is just an exchange submission letter, strip it
            if len(doc) > 1:
                p0_text = doc[0].get_text("text").lower()
                if any(m in p0_text for m in ["vice president", "exchange plaza", "phiroze jeejeebhoy", "dear sir", "sub:"]):
                    start_page = 1

            for page_idx in range(start_page, len(doc)):
                page = doc[page_idx]
                raw_page_text = page.get_text("text")
                cleaned = self.clean_page_text(raw_page_text)
                if cleaned:
                    extracted_pages.append(cleaned)
            doc.close()
        except Exception as e:
            logger.warning(f"PyMuPDF failed on {pdf_path}: {e}. Retrying with pdfplumber...")
            try:
                # Fallback engine: pdfplumber
                with pdfplumber.open(pdf_path) as pdf:
                    for page in pdf.pages:
                        raw_page_text = page.extract_text() or ""
                        cleaned = self.clean_page_text(raw_page_text)
                        if cleaned:
                            extracted_pages.append(cleaned)
            except Exception as exc:
                logger.error(f"pdfplumber also failed on {pdf_path}: {exc}")
                raise RuntimeError(f"Failed to extract text from {pdf_path} using PyMuPDF and pdfplumber: {exc}") from exc

        full_text = "\n\n".join(extracted_pages).strip()
        if not full_text:
            raise ValueError(f"No textual content could be extracted from PDF: {pdf_path}")

        logger.info(f"Successfully extracted {len(full_text)} characters across {len(extracted_pages)} pages from {pdf_path.name}")
        return full_text

    def parse_xbrl(self, xbrl_content: str) -> dict[str, Any]:
        """Parses XBRL XML document content using lxml.etree."""
        logger.info("Parsing XBRL filing metadata")
        if not xbrl_content or not xbrl_content.strip():
            return {}

        metadata: dict[str, Any] = {}
        try:
            parser = etree.XMLParser(recover=True, remove_blank_text=True)
            root = etree.fromstring(xbrl_content.encode("utf-8"), parser=parser)
            for elem in root.iter():
                tag_name = etree.QName(elem).localname
                if elem.text and elem.text.strip():
                    metadata[tag_name] = elem.text.strip()
        except Exception as e:
            logger.warning(f"Error parsing XBRL XML: {e}")

        return metadata

    def is_cover_letter(self, text: str) -> bool:
        """
        Sanity checks whether extracted text is merely a short exchange cover letter / intimation notice
        rather than a full concall transcript or complete investor presentation.
        Criteria:
        - Word count < 500 words
        - Mentions exchange notice markers like "Sub:", "Kind Attn:", addressed to "the Exchange",
          "Dear Sir", "Listing Obligations", etc.
        """
        words = text.split()
        word_count = len(words)

        # Check for cover letter markers
        cover_markers = [
            r"\bsub\s*:\b",
            r"\bkind\s+attn\s*:\b",
            r"\bthe\s+exchange\b",
            r"\bnational\s+stock\s+exchange\b",
            r"\bbse\s+limited\b",
            r"\bdear\s+sir\b",
            r"\blisting\s+obligations\b",
            r"\btake\s+the\s+same\s+on\s+record\b",
        ]
        marker_hits = sum(1 for m in cover_markers if re.search(m, text, re.IGNORECASE))

        # Under 500 words and has exchange submission markers = definitely a cover letter
        if word_count < 500 and marker_hits >= 2:
            return True

        # Pure 1-page intimations that simply link to external sites or state submission under 300 words
        return word_count < 300

    def extract_filing(self, filing_id: int) -> Path | None:
        """
        Extracts a single filing from data/raw/ to data/processed/{filing_id}.txt
        and updates the filing status to EXTRACTED in SQLite.
        If document fails sanity check (e.g. short cover letter <500 words),
        marks filing as WRONG_DOCUMENT.
        """
        logger.info(f"Extracting Filing #{filing_id}...")
        with SessionLocal() as session:
            filing = session.query(Filing).filter(Filing.id == filing_id).first()
            if not filing:
                logger.error(f"Filing #{filing_id} not found in database.")
                return None

            if not filing.raw_file_path or not Path(filing.raw_file_path).exists():
                logger.error(f"Filing #{filing_id} has no valid raw PDF file at: {filing.raw_file_path}")
                return None

            try:
                raw_path = Path(filing.raw_file_path)
                clean_text = self.extract_from_pdf(raw_path)

                # Sanity check: verify this is not a short intimation/cover letter
                if self.is_cover_letter(clean_text):
                    word_cnt = len(clean_text.split())
                    logger.warning(
                        f"Filing #{filing_id} appears to be a cover letter/intimation notice "
                        f"({word_cnt} words). Marking as '{FilingStatus.WRONG_DOCUMENT.value}'."
                    )
                    # Still save processed text for forensic auditing
                    output_txt_path = self.output_dir / f"{filing_id}.txt"
                    output_txt_path.write_text(clean_text, encoding="utf-8")
                    filing.processed_text_path = str(output_txt_path.resolve())
                    filing.status = FilingStatus.WRONG_DOCUMENT
                    session.commit()
                    return None

                # Save processed text
                output_txt_path = self.output_dir / f"{filing_id}.txt"
                output_txt_path.write_text(clean_text, encoding="utf-8")

                # Update database
                filing.processed_text_path = str(output_txt_path.resolve())
                filing.status = FilingStatus.EXTRACTED
                session.commit()
                logger.info(f"Filing #{filing_id} extracted successfully -> {output_txt_path}")
                return output_txt_path

            except Exception as e:
                # Do NOT mark as extracted on failure
                session.rollback()
                logger.error(f"Failed to extract Filing #{filing_id}: {e}", exc_info=True)
                raise

    def batch_extract_pending(self, limit: int | None = None) -> dict[str, int]:
        """
        Extracts all filings currently in 'pending' status with a valid raw PDF on disk.
        Returns stats dict: {"processed": int, "failed": int}.
        """
        logger.info("--- Starting batch extraction for pending filings ---")
        stats = {"processed": 0, "failed": 0}

        with SessionLocal() as session:
            query = session.query(Filing).filter(
                Filing.status == FilingStatus.PENDING,
                Filing.raw_file_path.isnot(None),
            ).order_by(Filing.call_date.desc().nullslast(), Filing.id.desc())
            
            if limit:
                query = query.limit(limit)

            pending_filings = query.all()
            filing_ids = [f.id for f in pending_filings]

        logger.info(f"Found {len(filing_ids)} pending filings ready for extraction.")
        for fid in filing_ids:
            try:
                out = self.extract_filing(fid)
                if out:
                    stats["processed"] += 1
                else:
                    stats["failed"] += 1
            except Exception as e:
                logger.error(f"Extraction error for filing #{fid}: {e}")
                stats["failed"] += 1

        logger.info(f"Batch extraction completed: {stats['processed']} extracted, {stats['failed']} failed.")
        return stats


# Convenience module-level functions
def extract_filing(filing_id: int) -> Path | None:
    """Extracts a single filing by ID."""
    extractor = TranscriptExtractor()
    return extractor.extract_filing(filing_id)


def batch_extract_pending(limit: int | None = None) -> dict[str, int]:
    """Runs batch extraction on pending filings."""
    extractor = TranscriptExtractor()
    return extractor.batch_extract_pending(limit=limit)
