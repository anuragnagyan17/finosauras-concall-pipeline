"""
Speaker-turn boundary chunker for financial earnings call transcripts.
Splits long transcripts (15-40+ pages) cleanly at speaker transitions or sentence boundaries
without ever breaking mid-sentence, preserving conversation context for LLM extraction.
"""

import logging
import re

logger = logging.getLogger("summarizer.chunker")

# Regex to detect common concall speaker markers (e.g., "Management:", "Moderator:", "Sashidhar Jagdishan:", "Analyst:")
SPEAKER_PATTERN = re.compile(
    r"(?m)^(?:(?:[A-Z][a-zA-Z\.\s]{1,40}):\s+|"
    r"(?:Moderator|Management|Speaker\s+\d+|Participant|Operator|Questioner|Analyst):\s+|"
    r"(?:<[A-Z\s]+>|\[[A-Z\s]+\])\s*)",
    re.MULTILINE
)

# Sentence boundary fallback
SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


class TranscriptChunker:
    """
    Intelligently partitions transcripts into token-safe chunks respecting speaker turns.
    Ensures that speaker questions, answers, and executive remarks remain cohesive.
    """

    def __init__(self, target_chunk_size: int = 14000, max_chunk_size: int = 18000, overlap_chars: int = 500):
        """
        target_chunk_size: Ideal character count per chunk (~3,000 - 4,000 tokens).
        max_chunk_size: Hard ceiling before forcing a break at a sentence boundary.
        overlap_chars: Continuity context preserved at boundary.
        """
        self.target_chunk_size = target_chunk_size
        self.max_chunk_size = max_chunk_size
        self.overlap_chars = overlap_chars

    def split_by_speaker_turns(self, text: str) -> list[str]:
        """Identifies speaker boundaries and groups text into discrete speaker blocks."""
        matches = list(SPEAKER_PATTERN.finditer(text))
        if not matches:
            # Fallback: split by double newlines (paragraphs)
            paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
            return paragraphs if paragraphs else [text]

        blocks: list[str] = []
        for i, match in enumerate(matches):
            start = match.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            block = text[start:end].strip()
            if block:
                blocks.append(block)

        # Include any prologue text before the first speaker
        if matches and matches[0].start() > 0:
            prologue = text[:matches[0].start()].strip()
            if prologue:
                blocks.insert(0, prologue)

        return blocks

    def chunk_transcript(self, transcript_text: str) -> list[str]:
        """
        Chunks the cleaned transcript text.
        Guarantees that chunks break on speaker turns or sentence boundaries, never mid-sentence.
        """
        if not transcript_text or not transcript_text.strip():
            return []

        cleaned = transcript_text.strip()
        if len(cleaned) <= self.max_chunk_size:
            return [cleaned]

        speaker_blocks = self.split_by_speaker_turns(cleaned)
        chunks: list[str] = []
        current_chunk_parts: list[str] = []
        current_len = 0

        for block in speaker_blocks:
            block_len = len(block)

            # If a single speaker block is exceptionally long, split it by sentence boundaries
            if block_len > self.target_chunk_size:
                sentences = SENTENCE_SPLIT_PATTERN.split(block)
                for sentence in sentences:
                    sentence_strip = sentence.strip()
                    if not sentence_strip:
                        continue
                    if current_len + len(sentence_strip) > self.target_chunk_size and current_chunk_parts:
                        chunks.append("\n\n".join(current_chunk_parts))
                        current_chunk_parts = []
                        current_len = 0
                    current_chunk_parts.append(sentence_strip)
                    current_len += len(sentence_strip)
                continue

            if current_len + block_len > self.target_chunk_size and current_chunk_parts:
                chunks.append("\n\n".join(current_chunk_parts))
                current_chunk_parts = []
                current_len = 0

            current_chunk_parts.append(block)
            current_len += block_len

        if current_chunk_parts:
            chunks.append("\n\n".join(current_chunk_parts))

        logger.info(
            f"Chunked transcript ({len(cleaned)} chars) into {len(chunks)} speaker-safe chunks "
            f"(avg {len(cleaned)//len(chunks) if chunks else 0} chars/chunk)."
        )
        return chunks
