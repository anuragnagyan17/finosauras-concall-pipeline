# Summarizer Module (`summarizer/`)

The **Summarizer** is Stage 3 of the Finosauras pipeline. It converts raw, lengthy earnings conference call transcripts (often 15–40+ pages) into faithful, factually grounded, institutional-grade summaries using **Google Gemini** (`google-generativeai`) and strict **Pydantic schema validation**.

---

## Architecture & Map-Reduce Strategy

Long conference calls cannot be summarized safely in a single unconstrained prompt without hallucinating guidance or losing granular Q&A interactions. The Summarizer implements a multi-stage **Map-Reduce** workflow:

```
                  [ Clean Transcript (15 - 40+ pages) ]
                                    |
                                    v
                       [ TranscriptChunker ]
             Splits cleanly along Speaker-Turn Boundaries
                 (e.g., "Management:", "Analyst:")
                                    |
        +---------------------------+---------------------------+
        |                           |                           |
        v                           v                           v
  [ Chunk 1 ]                 [ Chunk 2 ]                 [ Chunk N ]
        |                           |                           |
        v                           v                           v
   [ MAP STEP ]                [ MAP STEP ]                [ MAP STEP ]
Extract grounded facts     Extract grounded facts     Extract grounded facts
(metrics, Q&A, commentary) (metrics, Q&A, commentary) (metrics, Q&A, commentary)
        |                           |                           |
        +---------------------------+---------------------------+
                                    |
                                    v
                    [ Aggregated Factual Bullet Notes ]
                                    |
                                    v
                              [ REDUCE STEP ]
            Gemini with Structured JSON Mode (response_schema)
            Cross-verifies claims & populates Pydantic Schema
                                    |
                                    +---------------------------+
                                    |                           |
                                    v                           v
                      [ data/summaries/{id}.json ]  [ data/summaries/{id}.md ]
```

### 1. Speaker-Turn Boundary Chunking (`chunker.py`)
- **No Mid-Sentence Breaks**: Transcripts are segmented at speaker transitions (e.g. `Moderator:`, `Analyst:`, `Executive:`).
- **Context Integrity**: Individual questions and answers remain bound together rather than sliced across arbitrary token cutoffs.
- **Size**: Targets ~14,000 characters (~3,000–3,500 tokens) per chunk, ensuring generous headroom for the model's context window and structured prompt outputs.

### 2. Map Phase (Factual Extraction)
- Each chunk is processed with strict anti-hallucination instructions (`CHUNK_MAP_SYSTEM_PROMPT`).
- Extracts only facts, numbers, and quotes explicitly stated by speakers.
- If a chunk contains purely procedural moderator pleasantries, it produces zero notes.

### 3. Reduce Phase (Synthesis & Verification)
- Aggregates all mapped notes and generates a verified `ConcallSummary`.
- Uses Gemini's JSON mode (`response_mime_type: "application/json"`).
- Double-checks that every number, percentage, guidance statement, and risk traces directly to the transcript notes.

---

## Anti-Hallucination Guardrails

To prevent LLM confabulation:
1. **Explicit Negative Constraints**: The prompt explicitly commands: *"DO NOT assume, extrapolate, calculate, or invent any numbers, percentages, dates, or forward guidance. If management did not provide guidance, leave the field empty rather than invent one."*
2. **Schema Default Nullability**: Fields like `guidance`, `risks`, and `segment_performance` default to empty lists rather than forcing speculative output.
3. **Automated Error Correction & Retry**: If the model output fails Pydantic validation (or outputs malformed JSON), an automated single retry is triggered with `ERROR_CORRECTION_PROMPT` containing the exact validation error message.

---

## Output Schema & Improvements

The schema strictly adheres to the assignment's specification and introduces an analytical improvement:

```python
class ConcallSummary(BaseModel):
    company: str
    scrip_code: Optional[str]
    nse_symbol: Optional[str]
    quarter: Optional[str]
    call_date: Optional[str]
    source: str
    source_url: Optional[str]
    tldr: list[str]
    management_commentary: list[str]
    guidance: list[str]
    segment_performance: list[SegmentPerformance]
    key_metrics: list[KeyMetric]
    notable_qa: list[NotableQA]
    risks: list[str]
    # Schema Improvement:
    grounding: GroundingMetadata
```

### Why `grounding: GroundingMetadata` Was Added
```python
class GroundingMetadata(BaseModel):
    overall_sentiment: str   # Bullish, Constructive, Neutral, Cautious, Defensive
    guidance_tone: str       # Optimistic, Stable, Cautious, Not Provided
    grounding_note: str      # Audit sentence confirming source grounding
```
**Rationale**:
- **Executive Tone Scoring**: Financial analysts and portfolio managers need to understand not just what was said, but the management's tone and sentiment regarding headwinds and guidance.
- **Audit & Compliance Trail**: The `grounding_note` establishes a factual verification note verifying that statements are not generated by open hallucination.

---

## Output Persistence

For every filing with ID `{filing_id}`:
1. **JSON Output**: Saved to `data/summaries/{filing_id}.json` (machine-readable, strict Pydantic JSON).
2. **Markdown Output**: Saved to `data/summaries/{filing_id}.md` (clean, human-readable report with tables and Q&A formatting).
3. **Database State**: The filing status in SQLite is updated to `summarized`, and `summary_path` is recorded.

---

## Key Functions

- **`summarize_filing(filing_id: int)`**: Summarizes a specific filing by ID, reads its extracted or raw text, writes `.json` and `.md`, and updates the database.
- **`batch_summarize_extracted()`**: Finds all filings in `extracted` or downloaded state and runs the summarizer on each.
