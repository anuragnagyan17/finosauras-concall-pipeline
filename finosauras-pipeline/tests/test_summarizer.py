"""
Unit and integration tests for the summarizer module.
Tests chunking boundaries, Pydantic validation, Markdown export, and mock map-reduce summarization.
"""

import unittest

from summarizer.chunker import TranscriptChunker
from summarizer.markdown_exporter import format_summary_markdown
from summarizer.schemas import (
    ConcallSummary,
    GroundingMetadata,
    KeyMetric,
    NotableQA,
    SegmentPerformance,
)
from summarizer.summarizer import ConcallSummarizer


class TestSummarizerModule(unittest.TestCase):
    def setUp(self):
        self.chunker = TranscriptChunker(target_chunk_size=200, max_chunk_size=300)
        self.sample_summary = ConcallSummary(
            company="HDFC Bank Limited",
            nse_symbol="HDFCBANK",
            scrip_code="500180",
            quarter="Q2FY25",
            call_date="2026-10-18",
            source="NSE",
            source_url="https://nsearchives.nseindia.in/test.pdf",
            tldr=[
                "Net interest margin remained stable at 3.46%.",
                "Deposit growth outpaced system credit growth.",
            ],
            management_commentary=[
                "Management expressed confidence in branch expansion strategy.",
            ],
            guidance=[
                "Targeting 15-18% loan growth for FY25.",
            ],
            segment_performance=[
                SegmentPerformance(segment="Retail Banking", notes="Grew 18% YoY driven by mortgage demand."),
            ],
            key_metrics=[
                KeyMetric(metric="NIM", value="3.46%", context="Flat QoQ"),
                KeyMetric(metric="GNPA", value="1.36%", context="Improved by 4 bps QoQ"),
            ],
            notable_qa=[
                NotableQA(
                    question="What is the outlook on cost-to-income ratio?",
                    answer="We expect cost-to-income to trend down towards 38% over 8 quarters.",
                    asked_by="Suresh Ganapathy (Macquarie)",
                ),
            ],
            risks=[
                "Unsecured retail portfolio seeing mild stress in industry.",
            ],
            grounding=GroundingMetadata(
                overall_sentiment="Constructive",
                guidance_tone="Optimistic",
                grounding_note="Verified against Q2FY25 official transcript.",
            ),
        )

    def test_schema_serialization_and_validation(self):
        """Verifies that ConcallSummary serializes to JSON and passes Pydantic validation."""
        json_data = self.sample_summary.model_dump_json()
        self.assertIn("HDFC Bank Limited", json_data)
        self.assertIn("3.46%", json_data)

        # Deserialize back
        loaded = ConcallSummary.model_validate_json(json_data)
        self.assertEqual(loaded.company, "HDFC Bank Limited")
        self.assertEqual(len(loaded.key_metrics), 2)
        self.assertEqual(loaded.grounding.overall_sentiment, "Constructive")

    def test_speaker_boundary_chunking(self):
        """Verifies that chunking breaks at speaker turns without slicing sentences."""
        transcript = (
            "Moderator: Good day and welcome to the conference call. I now hand the conference over to Mr. Jagdishan.\n\n"
            "Sashidhar Jagdishan: Thank you. Good evening everyone. We are pleased to report strong performance.\n\n"
            "Analyst 1: Can you provide color on credit growth across segments?\n\n"
            "Sashidhar Jagdishan: Retail grew 18% while corporate was disciplined."
        )

        chunks = self.chunker.chunk_transcript(transcript)
        self.assertGreaterEqual(len(chunks), 1)
        for ch in chunks:
            self.assertTrue(any(marker in ch for marker in ("Moderator:", "Sashidhar Jagdishan:", "Analyst 1:")))

    def test_markdown_formatting(self):
        """Verifies conversion of ConcallSummary into publication-ready Markdown."""
        md = format_summary_markdown(self.sample_summary)
        self.assertIn("# Earnings Call Summary: HDFC Bank Limited (Q2FY25)", md)
        self.assertIn("## ⚡ Executive TL;DR", md)
        self.assertIn("| **NIM** | `3.46%` | Flat QoQ |", md)
        self.assertIn("Suresh Ganapathy (Macquarie)", md)
        self.assertIn("**Executive Sentiment:** Constructive", md)


class TestAsyncSummarizer(unittest.IsolatedAsyncioTestCase):
    async def test_offline_summarizer_map_reduce(self):
        """Tests map-reduce flow in offline/fallback mode (no live Gemini API required)."""
        summarizer = ConcallSummarizer(api_key=None)
        transcript = (
            "Management: Net profit grew 16% YoY to ₹16,820 crore. NIM stood at 3.46%.\n\n"
            "Guidance: We expect loan growth of 15% and stable margins in H2.\n\n"
            "Analyst: What is your CAPEX guidance for FY25?\n\n"
            "Management: CAPEX will be around ₹3,000 crore."
        )

        metadata = {
            "company_name": "Test Bank",
            "nse_symbol": "TESTBANK",
            "quarter": "Q2FY25",
            "call_date": "2026-10-18",
            "source": "NSE",
        }

        summary = await summarizer.summarize_transcript(transcript, metadata)
        self.assertIsInstance(summary, ConcallSummary)
        self.assertEqual(summary.company, "Test Bank")
        self.assertGreaterEqual(len(summary.tldr), 1)

        # Test output saving
        json_path, md_path = summarizer.save_outputs(9999, summary)
        self.assertTrue(json_path.exists())
        self.assertTrue(md_path.exists())

        # Cleanup test files
        json_path.unlink(missing_ok=True)
        md_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
