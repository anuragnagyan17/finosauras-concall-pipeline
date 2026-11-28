"""
Unit tests for the watcher module (NSE/BSE scrapers, deduplication, and storage).
"""

import unittest
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

from watcher.bse_scraper import BSEScraper
from watcher.downloader import PDFDownloader
from watcher.nse_scraper import NSEScraper
from watcher.schemas import AnnouncementItem, WatchlistCompany
from watcher.storage import compute_dedup_hash
from watcher.watcher import ExchangeWatcher


class TestWatcherModule(unittest.TestCase):
    def setUp(self):
        self.sample_company = WatchlistCompany(
            name="Infosys Limited",
            nse_symbol="INFY",
            scrip_code="500209",
            sector="Information Technology",
        )

    def test_dedup_hash_consistency(self):
        """Verifies that dedup hash is identical across duplicate records from different sources."""
        dt = datetime(2026, 10, 15, 14, 30)
        hash1 = compute_dedup_hash("INFY", dt, "Q2FY25")
        hash2 = compute_dedup_hash("INFY", dt, "Q2FY25")
        hash_diff_qtr = compute_dedup_hash("INFY", dt, "Q3FY25")

        self.assertEqual(hash1, hash2)
        self.assertNotEqual(hash1, hash_diff_qtr)
        self.assertEqual(len(hash1), 64)

    def test_nse_concall_matching(self):
        """Verifies regex filtering of concall transcripts from raw NSE announcements."""
        scraper = NSEScraper(client=MagicMock())

        valid_item = {
            "desc": "Analysts/Institutional Investor Meet/Con. Call Updates",
            "attchmntText": "Transcript of Earnings Conference Call held on October 17, 2026",
            "attchmntFile": "https://nsearchives.nseindia.in/corporate/INFY_transcript.pdf",
            "an_dt": "18-Oct-2026 10:00:00",
        }
        self.assertTrue(scraper.is_concall_match(valid_item))

        parsed = scraper.parse_announcement(valid_item, self.sample_company)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.symbol, "INFY")
        self.assertEqual(parsed.source, "NSE")
        self.assertEqual(parsed.event_type, "concall_transcript")

        irrelevant_item = {
            "desc": "Loss of Share Certificates",
            "attchmntText": "Intimation regarding loss of share certificate",
            "attchmntFile": "https://nsearchives.nseindia.in/corporate/loss.pdf",
            "an_dt": "18-Oct-2026 10:00:00",
        }
        self.assertFalse(scraper.is_concall_match(irrelevant_item))

    def test_bse_concall_matching(self):
        """Verifies filtering of concall transcripts from raw BSE announcements."""
        scraper = BSEScraper(client=MagicMock())

        valid_bse = {
            "NEWSSUB": "Transcript of Earnings Conference Call Q2 FY25",
            "CATEGORYNAME": "Company Update",
            "ATTACHMENTNAME": "infy_q2_transcript.pdf",
            "NEWS_DT": "2026-10-18T10:00:00",
        }
        self.assertTrue(scraper.is_concall_match(valid_bse))

        parsed = scraper.parse_announcement(valid_bse, self.sample_company)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.source, "BSE")
        self.assertEqual(parsed.quarter, "Q2FY25")
        self.assertTrue(parsed.pdf_url.endswith("infy_q2_transcript.pdf"))

    def test_pdf_filename_generation(self):
        """Verifies clean deterministic filenames for downloaded PDFs."""
        downloader = PDFDownloader(client=MagicMock())
        filename = downloader.generate_filename("INFY", "2026-10-18", "a1b2c3d4e5f6")
        self.assertEqual(filename, "INFY_2026-10-18_a1b2c3d4.pdf")


class TestAsyncWatcher(unittest.IsolatedAsyncioTestCase):
    async def test_poll_sweep_mock(self):
        """Mocks exchange scraping and verifies poll_once logic flow."""
        watcher = ExchangeWatcher()
        # Mock scrapers to avoid network dependency in unit test
        mock_announcement = AnnouncementItem(
            company_name="Infosys Limited",
            symbol="INFY",
            scrip_code="500209",
            source="NSE",
            announcement_date=datetime(2026, 10, 18, 10, 0),
            subject="Transcript of Earnings Conference Call",
            details="Infosys earnings call transcript Q2FY25",
            pdf_url="https://mock.nse.in/test.pdf",
            quarter="Q2FY25",
            event_type="concall_transcript",
        )

        watcher.nse.poll_company = AsyncMock(return_value=[mock_announcement])
        watcher.bse.poll_company = AsyncMock(return_value=[])
        watcher.downloader.download_pdf = AsyncMock(return_value=None)

        stats = await watcher.poll_once()
        self.assertGreaterEqual(stats["nse_matches"], 1)
        await watcher.close()


if __name__ == "__main__":
    unittest.main()
