# Finosauras · Concall Intelligence Pipeline

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![SQLite](https://img.shields.io/badge/SQLite-3-003B57.svg)](https://www.sqlite.org/)
[![Google Gemini](https://img.shields.io/badge/Google%20Gemini-1.5%20Flash-4285F4.svg)](https://ai.google.dev/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

An automated, real-time FinTech intelligence pipeline that monitors India's primary stock exchanges (**NSE** and **BSE**), ingests corporate earnings call filings, extracts clean transcript data, synthesizes faithful financial summaries using **Google Gemini** map-reduce chunking, and streams live results to an interactive financial dashboard over WebSockets.

---

## Architecture Overview

The system operates across four decoupled, resilient stages coordinated by an async orchestrator:

```
[ NSE / BSE Feeds ] ──> [ Stage 1: Watcher ] ──> [ Stage 2: Extractor ] ──> [ Stage 3: Summarizer ] ──> [ Stage 4: Server & UI ]
                          • Session warmup          • PyMuPDF / fitz          • Speaker-turn chunking     • FastAPI REST APIs
                          • WAF bypass headers      • Cover letter stripping  • Map-reduce extraction     • WebSocket (/ws/summaries)
                          • SHA-256 dedupe          • Sanity validation       • Anti-hallucination        • Standalone Dashboard
                          • PDF to data/raw/        • to data/processed/      • JSON & MD to data/        • Real-time Ticker
```

### 1. Stage 1: Watcher (`watcher/`)
- **Inputs**: Exchange announcement feeds (NSE API & BSE API), watchlist seed (`watcher/companies.json`).
- **Outputs**: Raw PDFs saved to `data/raw/{symbol}_{date}_{hash}.pdf`, database records in SQLite (`data/finosauras.db`) with `status=pending`.
- **Key Capabilities**:
  - **Session Cookie Warmup**: Visits the exchange portal first to establish valid session cookies and anti-bot tokens.
  - **Realistic Browser Emulation**: Configures browser headers (`User-Agent`, `Accept`, `Referer`, `sec-ch-ua`).
  - **Smart PDF Selection**: Ranks multiple attachments to prefer full earnings call transcripts or investor presentation decks over short 1-page intimation letters.
  - **Cross-Exchange Deduplication**: Uses deterministic SHA-256 hashing to deduplicate identical filings appearing across both NSE and BSE:
    $$\text{dedup\_hash} = \text{SHA-256}(\text{Company} : \text{YYYY-MM-DD} : \text{Quarter})$$
  - **Resilience**: Exponential backoff with random jitter, rate limiting, and graceful degradation on blocked/empty responses.

### 2. Stage 2: Extractor (`extractor/`)
- **Inputs**: Raw filing PDFs from `data/raw/` and XBRL XML disclosures.
- **Outputs**: Cleaned text saved to `data/processed/{filing_id}.txt`, filing status updated to `extracted`.
- **Key Capabilities**:
  - **High-Fidelity Text Extraction**: Uses `PyMuPDF` (`fitz`) for sub-second text extraction, with `pdfplumber` as a fallback engine.
  - **Header & Footer Stripping**: Normalizes line endings and removes repeating corporate banners, confidential notices, and page numbers.
  - **Cover-Letter Auto-Stripping**: Strips leading 1-page exchange compliance letters when followed by real slides or transcript notes.
  - **Sanity Check & `wrong_document` Detection**: Detects short intimation notices (<500 words with exchange notice markers) and marks them as `wrong_document` to prevent summarizing empty content.
  - **XBRL Parser**: Uses `lxml.etree` to parse structured financial metadata from XML attachments.

### 3. Stage 3: Summarizer (`summarizer/`)
- **Inputs**: Clean transcript text from Stage 2, filing metadata, `GEMINI_API_KEY`.
- **Outputs**:
  - `data/summaries/{filing_id}.json` (ConcallSummary Pydantic model).
  - `data/summaries/{filing_id}.md` (Human-readable Markdown report).
  - Filing status updated to `summarized`.
- **Key Capabilities**:
  - **Speaker-Turn Boundary Chunking**: Partitions 15–40+ page transcripts strictly at speaker boundaries (`Management:`, `Analyst:`) to preserve complete Q&A context.
  - **Map-Reduce Architecture**: Chunks are summarized into grounded factual bullet notes in parallel (Map), then synthesized into the final schema (Reduce).
  - **Strict Anti-Hallucination Prompting**: Negative constraints mandate that the model only cite facts directly present in the source text.
  - **Structured JSON Mode & Auto-Retry**: Enforces valid JSON via response schemas, validates against Pydantic, and retries once with an error-correction prompt on failure.
  - **Deterministic Grounded Fallback**: Operates in zero-crash offline mode with heuristic extraction if the Gemini API key is absent or quota is exceeded.
  - **Schema Improvement (`grounding: GroundingMetadata`)**: Adds section-level executive sentiment (`overall_sentiment`, `guidance_tone`) and an audit grounding note.

### 4. Stage 4: Server & UI (`server/` & `ui/`)
- **Inputs**: SQLite database (`data/finosauras.db`), summary files, client HTTP & WebSocket connections.
- **Outputs**:
  - **REST Endpoints**: `/api/companies`, `/api/filings`, `/api/summaries/{id}`, `/api/summaries/{id}/markdown`, `/api/filings/{id}/pdf`, `/api/pipeline-stats`.
  - **WebSocket Feed**: `/ws/summaries` broadcasting `{"event": "new_summary", "data": <summary_json>}`.
  - **Frontend Dashboard**: Responsive, zero-build UI (`ui/index.html`, `ui/style.css`, `ui/app.js`) matching the Finosauras design spec with custom typography (`Space Grotesk`, `Inter`, `JetBrains Mono`), watchlist status dots, KPI metric tiles, guidance callouts, and an auto-scrolling ticker.

---

## Watchlist Coverage

The pipeline is pre-configured with real large-cap companies across key sectors:

| Sector | Company | NSE Symbol | BSE Scrip Code |
| :--- | :--- | :--- | :--- |
| **Banking** | HDFC Bank Limited | `HDFCBANK` | `500180` |
| **Auto** | Maruti Suzuki India Limited | `MARUTI` | `532500` |
| **Pharma** | Sun Pharmaceutical Industries Limited | `SUNPHARMA` | `524715` |
| **IT Services** | Infosys Limited | `INFY` | `500209` |
| **FMCG** | Hindustan Unilever Limited | `HINDUNILVR` | `500696` |

---

## Key Design Decisions & Trade-offs

1. **Polling vs. Push Webhooks**:
   - *Decision*: Polling with exponential backoff and jitter over push webhooks.
   - *Trade-off*: Indian exchanges (NSE and BSE) do not provide public push webhooks or SSE feeds for corporate announcements. Polling is the only real-world integration pattern. We mitigated exchange rate limits using session warming, cookie persistence, polite rate limiting, and graceful degradation.
2. **Google Gemini (`gemini-1.5-flash`)**:
   - *Decision*: Gemini 1.5 Flash via `google-generativeai`.
   - *Trade-off*: Large token context capacity, fast inference, and native JSON mode (`response_mime_type: "application/json"`). Includes a deterministic regex/heuristic fallback parser so the pipeline continues functioning even without an API key.
3. **Speaker-Turn Chunking over Fixed Token Windows**:
   - *Decision*: Splitting transcripts strictly on speaker markers (`TranscriptChunker`).
   - *Trade-off*: Fixed-size token windows frequently split financial numbers (e.g. splitting `₹30,` and `200 Cr`) or isolate an analyst's question from executive answers. Speaker boundary chunking guarantees complete semantic units.
4. **SQLite for Ingestion State**:
   - *Decision*: SQLite via SQLAlchemy 2.0 ORM.
   - *Trade-off*: Zero external daemon requirements, zero setup friction, and reproducible local evaluation. Concurrency is handled via `check_same_thread=False` and connection pooling.

---

## Setup & Running

### Prerequisites
- Python 3.11+
- Virtualenv (`python3 -m venv`)

### 1. Clone & Set Up Environment
```bash
git clone https://github.com/your-username/finosauras-pipeline.git
cd finosauras-pipeline

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```

Edit `.env` to configure your Gemini API key (optional for heuristic offline mode):
```env
GEMINI_API_KEY=your_actual_gemini_api_key_here
DATABASE_URL=sqlite:///./data/finosauras.db
POLL_INTERVAL_SECONDS=60
```

### 3. Run the Complete Pipeline
Start the server and pipeline worker with a single command:
```bash
python run.py
```

Open your browser to:
👉 **[http://localhost:8000](http://localhost:8000)**

On startup, `run.py` automatically:
1. Runs extraction (`PDF -> clean .txt` in `data/processed/`) on existing filings.
2. Runs summarization (`.txt -> structured JSON & Markdown` in `data/summaries/`).
3. Launches the background watcher to monitor NSE and BSE for new concall filings.
4. Serves the web dashboard and streams live updates over `/ws/summaries`.

---

## Committed Sample Outputs

Sample outputs for watchlist companies are committed in the repository under `data/`:

| Company | NSE Symbol | Raw PDF | Processed Text | JSON Summary | Markdown Summary |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Maruti Suzuki** | `MARUTI` | [`data/raw/MARUTI_2026-10-27_e41701a7.pdf`](data/raw/MARUTI_2026-10-27_e41701a7.pdf) | [`data/processed/78.txt`](data/processed/78.txt) | [`data/summaries/78.json`](data/summaries/78.json) | [`data/summaries/78.md`](data/summaries/78.md) |
| **Infosys** | `INFY` | [`data/raw/INFY_2026-10-28_cfe70e44.pdf`](data/raw/INFY_2026-10-28_cfe70e44.pdf) | [`data/processed/36.txt`](data/processed/36.txt) | [`data/summaries/36.json`](data/summaries/36.json) | [`data/summaries/36.md`](data/summaries/36.md) |
| **Hindustan Unilever** | `HINDUNILVR` | [`data/raw/HINDUNILVR_2026-11-04_d03fa9bd.pdf`](data/raw/HINDUNILVR_2026-11-04_d03fa9bd.pdf) | [`data/processed/46.txt`](data/processed/46.txt) | [`data/summaries/46.json`](data/summaries/46.json) | [`data/summaries/46.md`](data/summaries/46.md) |

---

## REST & WebSocket API Reference

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/companies` | List all watchlist companies with latest filing metadata and pipeline status |
| `GET` | `/api/filings` | List all ingested filings across pipeline stages |
| `GET` | `/api/summaries/{filing_id}` | Retrieve structured `ConcallSummary` JSON |
| `GET` | `/api/summaries/{filing_id}/markdown` | Retrieve formatted Markdown report |
| `GET` | `/api/filings/{filing_id}/pdf` | Stream or view raw transcript PDF |
| `GET` | `/api/pipeline-stats` | Summary count of `summarized`, `extracted`, and `pending` filings |
| `WS` | `/ws/summaries` | WebSocket streaming `{"event": "new_summary", "data": <summary_json>}` |

---

## Running Automated Tests

Run the unit test suite covering models, scrapers, chunking, and schemas:
```bash
python -m unittest discover tests
```

To run linting and type checks:
```bash
ruff check .
mypy --ignore-missing-imports .
```

---

## Known Limitations

1. **Exchange WAF / Rate Limiting**:
   - NSE and BSE employ strict edge security (Akamai/Cloudflare). High-frequency polling from a single IP can trigger HTTP 403 / Access Denied. The scraper handles this with exponential backoff and polite sleep intervals.
2. **Pure Scanned PDFs (No Text Layer)**:
   - Transcripts stored as scanned raster images without digital text streams require an OCR engine. `PyMuPDF` will flag these as unextractable unless OCR is enabled.
3. **Variable Filing Categories**:
   - Exchanges occasionally list transcripts under general categories (e.g. `Updates`, `Outcome of Board Meeting`). We mitigate this using multi-token regex scoring over title, description, and attachment names.

---

## What I'd Do With More Time

1. **OCR Fallback Pipeline**: Integrate `Surya OCR` or `Tesseract` for older or poorly digitized filings that lack native text streams.
2. **Multi-Dimensional Sentiment Scoring**: Provide section-specific sentiment scores (Guidance vs. Q&A) and detect management defensiveness during analyst cross-examinations.
3. **Distributed Ingestion Workers**: Deploy serverless edge workers across Indian data center regions to monitor feeds with sub-second detection latency.
4. **Interactive "Chat with Transcript" Copilot**: Index chunk embeddings in `pgvector` or `ChromaDB` to enable conversational financial analysis directly from the dashboard.
5. **Backfill-On-Demand UI Control**: Add a one-click button in the UI to trigger historical multi-quarter backfilling for any selected company.
