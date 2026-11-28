"""
Pipeline Orchestrator: End-to-end coordinator for Finosauras Concall Intelligence.

ROLE:
Ties all 4 pipeline stages together cleanly:
1. Watcher: Polls NSE/BSE feeds for concall filings and downloads raw PDFs.
2. Extractor: Batch extracts text from pending filings to data/processed/{id}.txt.
3. Summarizer: Runs Gemini map-reduce on extracted text to generate JSON + Markdown in data/summaries/.
4. WebSocket Broadcast: Broadcasts 'new_summary' events to all connected clients after each summary completes.
5. Error Resilience: Logs clear 'Extracting <id>...' and 'Summarizing <id>...' messages with full exception
   traces, ensuring errors never fail silently and failed filings are never misattributed as processed.
"""

import logging
from collections.abc import Callable, Coroutine
from typing import Any

from extractor.extractor import TranscriptExtractor
from models import Filing, FilingStatus, SessionLocal
from summarizer.summarizer import ConcallSummarizer
from watcher.watcher import ExchangeWatcher

logger = logging.getLogger("pipeline.orchestrator")


class PipelineOrchestrator:
    """Orchestrates end-to-end execution of watch -> extract -> summarize -> broadcast."""

    def __init__(
        self,
        broadcast_func: Callable[[dict[str, Any]], Coroutine[Any, Any, None]] | None = None,
    ):
        self.watcher = ExchangeWatcher()
        self.extractor = TranscriptExtractor()
        self.summarizer = ConcallSummarizer()
        self.broadcast_func = broadcast_func

    async def broadcast_summary(self, filing_id: int, summary_dict: dict[str, Any]):
        """Broadcasts a newly completed summary via WebSocket."""
        if self.broadcast_func:
            message = {
                "event": "new_summary",
                "data": summary_dict,
                "filing_id": filing_id,
                "company": summary_dict.get("company", "Company"),
                "quarter": summary_dict.get("quarter", ""),
            }
            try:
                await self.broadcast_func(message)
                logger.info(f"Broadcasted new_summary event for Filing #{filing_id} to WebSocket clients.")
            except Exception as e:
                logger.warning(f"Failed to broadcast WebSocket event for Filing #{filing_id}: {e}")

    def run_extraction_step(self, limit: int | None = None) -> dict[str, int]:
        """
        Runs Stage 2 (Extractor) over all pending filings with valid raw PDFs.
        Logs 'Extracting <filing_id>...' explicitly and surfaces full exceptions.
        """
        logger.info("==================================================")
        logger.info("STAGE 2: BATCH EXTRACTION (PDF -> CLEAN TEXT)")
        logger.info("==================================================")

        stats = {"processed": 0, "failed": 0}

        with SessionLocal() as session:
            pending = session.query(Filing).filter(
                Filing.status == FilingStatus.PENDING,
                Filing.raw_file_path.isnot(None),
            ).order_by(Filing.call_date.desc().nullslast(), Filing.id.desc())

            if limit:
                pending = pending.limit(limit)

            filing_ids = [f.id for f in pending.all()]

        if not filing_ids:
            logger.info("No pending filings found requiring text extraction.")
            return stats

        logger.info(f"Found {len(filing_ids)} pending filings to extract: {filing_ids}")

        for fid in filing_ids:
            print(f"Extracting filing {fid}...", flush=True)
            logger.info(f"Extracting filing {fid}...")
            try:
                txt_path = self.extractor.extract_filing(fid)
                if txt_path and txt_path.exists():
                    stats["processed"] += 1
                    print(f"✓ Extracted filing {fid} successfully -> {txt_path}", flush=True)
                else:
                    stats["failed"] += 1
                    print(f"✗ Extraction returned no output for filing {fid}", flush=True)
            except Exception as exc:
                stats["failed"] += 1
                print(f"✗ Extraction failed for filing {fid}: {exc}", flush=True)
                logger.error(f"Full exception extracting filing {fid}:", exc_info=True)

        logger.info(f"Stage 2 Extraction complete: {stats['processed']} succeeded, {stats['failed']} failed.")
        return stats

    async def run_summarization_step(self, limit: int | None = None) -> dict[str, int]:
        """
        Runs Stage 3 (Summarizer) over all extracted filings.
        Logs 'Summarizing <filing_id>...', calls Gemini API / map-reduce,
        and broadcasts new summaries immediately via WebSocket.
        """
        logger.info("==================================================")
        logger.info("STAGE 3: BATCH SUMMARIZATION (LLM MAP-REDUCE)")
        logger.info("==================================================")

        stats = {"processed": 0, "failed": 0}

        with SessionLocal() as session:
            extracted = session.query(Filing).filter(
                Filing.status == FilingStatus.EXTRACTED,
            ).order_by(Filing.call_date.desc().nullslast(), Filing.id.desc())

            if limit:
                extracted = extracted.limit(limit)

            filing_ids = [f.id for f in extracted.all()]

        if not filing_ids:
            logger.info("No extracted filings found ready for summarization.")
            return stats

        logger.info(f"Found {len(filing_ids)} extracted filings to summarize: {filing_ids}")

        for fid in filing_ids:
            print(f"Summarizing filing {fid}...", flush=True)
            logger.info(f"Summarizing filing {fid}...")
            try:
                summary = await self.summarizer.summarize_filing(fid)
                if summary:
                    stats["processed"] += 1
                    print(f"✓ Summarized filing {fid} successfully ({summary.company})", flush=True)
                    # Broadcast immediately via WebSocket
                    await self.broadcast_summary(fid, summary.model_dump())
                else:
                    stats["failed"] += 1
                    print(f"✗ Summarization returned None for filing {fid}", flush=True)
            except Exception as exc:
                stats["failed"] += 1
                print(f"✗ Summarization failed for filing {fid}: {exc}", flush=True)
                logger.error(f"Full exception summarizing filing {fid}:", exc_info=True)

        logger.info(f"Stage 3 Summarization complete: {stats['processed']} succeeded, {stats['failed']} failed.")
        return stats

    async def run_pipeline_cycle(self) -> dict[str, Any]:
        """
        Executes one full cycle of the pipeline:
        1. Watcher: Polls exchanges for new filings.
        2. Extractor: Extracts pending filings to clean text.
        3. Summarizer: Summarizes extracted filings with Gemini & broadcasts.
        """
        logger.info("Starting pipeline execution cycle...")

        # 1. Watch & Ingest
        logger.info("STAGE 1: WATCHER POLLING EXCHANGES...")
        poll_stats = await self.watcher.poll_once()

        # 2. Extract
        extract_stats = self.run_extraction_step()

        # 3. Summarize & Broadcast
        summarize_stats = await self.run_summarization_step()

        cycle_results = {
            "poll": poll_stats,
            "extraction": extract_stats,
            "summarization": summarize_stats,
        }
        logger.info(f"Pipeline cycle completed: {cycle_results}")
        return cycle_results

    async def run_startup_sequence(self):
        """
        Runs once on application startup:
        Immediately processes any existing raw PDFs (from prior backfills or runs)
        through extraction and summarization so the UI is immediately populated.
        """
        print("\n==================================================", flush=True)
        print("RUNNING STARTUP PIPELINE SEQUENCE (EXISTING RAW FILES)", flush=True)
        print("==================================================", flush=True)
        logger.info("Running startup sequence for existing raw files...")

        # Run extraction on any pending filings
        self.run_extraction_step()

        # Run summarization on any extracted filings
        await self.run_summarization_step()

        print("==================================================\n", flush=True)
