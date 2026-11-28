"""
Stage 3 - Summarizer package initialization.
Provides LLM chunking, financial analysis, Pydantic schemas, and concall summarization components.
"""

from .markdown_exporter import format_summary_markdown
from .schemas import (
    ConcallSummary,
    GroundingMetadata,
    KeyMetric,
    NotableQA,
    SegmentPerformance,
)
from .summarizer import ConcallSummarizer, batch_summarize_extracted, summarize_filing

__all__ = [
    "ConcallSummarizer",
    "ConcallSummary",
    "GroundingMetadata",
    "KeyMetric",
    "NotableQA",
    "SegmentPerformance",
    "batch_summarize_extracted",
    "format_summary_markdown",
    "summarize_filing",
]
