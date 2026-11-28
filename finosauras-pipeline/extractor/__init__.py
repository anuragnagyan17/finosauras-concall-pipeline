"""
Stage 2 - Extractor package initialization.
Provides document parsing, PDF extraction, batch extraction, and XBRL processing components.
"""

from .extractor import TranscriptExtractor, batch_extract_pending, extract_filing

__all__ = [
    "TranscriptExtractor",
    "batch_extract_pending",
    "extract_filing",
]
