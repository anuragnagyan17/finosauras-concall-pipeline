# Watcher Module (`watcher/`)

The **Watcher** is Stage 1 of the Finosauras pipeline. Its role is to continuously monitor, poll, ingest, and deduplicate earnings call transcripts and investor announcements from India's primary stock exchanges: **NSE** (National Stock Exchange) and **BSE** (Bombay Stock Exchange).

---

## Architecture & Workflow

```
       +-----------------------------+
       |   ExchangeWatcher           |
       |   (poll_once / loop)        |
       +--------------+--------------+
                      |
         +------------+------------+
         |                         |
         v                         v
+-----------------+       +-----------------+
|   NSEScraper    |       |   BSEScraper    |
| (Session Warmup |       | (Session Warmup |
|  & API Ingest)  |       |  & WAF Bypass)  |
+--------+--------+       +--------+--------+
         |                         |
         +------------+------------+
                      v
             Filter Concall / Transcript
                      |
                      v
            [ Compute Dedup Hash ]
         SHA256(Company : Date : Qtr)
                      |
         +------------+------------+
         |                         |
         v                         v
+-----------------+       +-----------------+
|  PDFDownloader  |       |  FilingStorage  |
|  -> data/raw/   |       |  -> SQLite DB   |
+-----------------+       +-----------------+
```

---

## Exchange APIs & Headers

### 1. NSE (`nseindia.com`)
- **Homepage Warmup**: `GET https://www.nseindia.com/` (initializes cookies like `bm_sz`, `_abck`).
- **Corporate Announcements Endpoint**:
  ```http
  GET https://www.nseindia.com/api/corporate-announcements?index=equities&symbol={SYMBOL}
  ```
- **Archive File Downloads**: `https://nsearchives.nseindia.in/corporate/...`
- **Key Headers**:
  - `User-Agent`: Modern browser agent (Chrome 131 macOS/Windows).
  - `Accept`: `application/json, text/plain, */*`
  - `Referer`: `https://www.nseindia.com/companies-listing/corporate-filings/announcements`
  - `Sec-Ch-Ua`, `Sec-Fetch-Mode`: Spoofs standard browser traffic.

### 2. BSE (`bseindia.com`)
- **Announcements Portal**: `GET https://www.bseindia.com/corporates/ann.html`
- **Announcements API**:
  ```http
  GET https://api.bseindia.com/BseIndiaAPI/api/AnnGetData/w?strCat=-1&strScrip={SCRIP_CODE}&strSearch=P&strType=C
  ```
- **Attachments**: `https://www.bseindia.com/xml-data/corpfiling/AttachLive/{ATTACHMENTNAME}`

---

## Known Fragility & Friction Handling

Financial exchange endpoints are prone to frequent disruptions:
1. **Cloud-edge WAFs & Akamai Bot Protection**:
   - Both NSE and BSE operate behind strict WAF protections (Akamai / Cloudflare).
   - If an endpoint returns `403 Forbidden` or `429 Too Many Requests`, the scraper **does not crash**. It logs the notice at warning level, applies exponential backoff, and proceeds with the next exchange or ticker.
2. **Dynamic Markup & API Contract Shifts**:
   - Parameters and response schemas on exchange portals frequently change. We query JSON feeds rather than fragile HTML selectors wherever possible, and validate keys using robust fallback getters (`item.get('desc') or item.get('attchmntText')`).
3. **Rate Limiting & Politeness**:
   - Built-in asynchronous delay (`async_rate_limit`) with random jitter between requests (`REQUEST_DELAY_SECONDS=1.5` default).
   - `execute_with_retry` with exponential backoff factor (`2.0`) and jittered wait times.

---

## Watchlist Seed Companies (`companies.json`)

The default watchlist comprises large-cap market leaders spanning key sectors:
| Company Name | NSE Symbol | BSE Scrip Code | Sector |
| :--- | :--- | :--- | :--- |
| **HDFC Bank Limited** | `HDFCBANK` | `500180` | Banking & Financial Services |
| **Maruti Suzuki India Limited** | `MARUTI` | `532500` | Automobile |
| **Sun Pharmaceutical Industries Limited** | `SUNPHARMA` | `524715` | Pharmaceuticals & Healthcare |
| **Infosys Limited** | `INFY` | `500209` | Information Technology |
| **Hindustan Unilever Limited** | `HINDUNILVR` | `500696` | Fast-Moving Consumer Goods (FMCG) |

---

## Deduplication Strategy

The same concall transcript is routinely filed on both NSE and BSE. To avoid duplicate downloads and database clutter:
1. Normalizes `company_identifier` (`nse_symbol` or registered company name).
2. Formats `call_date` as `YYYY-MM-DD`.
3. Normalizes `quarter` (e.g., `Q2FY25`).
4. Generates a SHA-256 hash:
   $$\text{dedup\_hash} = \text{SHA256}(\text{Company} : \text{Date} : \text{Quarter})$$
5. Checks the SQLite `filings` table for `dedup_hash` prior to creating records.

---

## Key Functions

- **`poll_once()`**: Sweeps all watchlist companies across NSE and BSE once, downloading new PDFs and saving database records.
- **`start_polling_loop(interval_seconds)`**: Long-running async loop executing `poll_once()` every $N$ seconds.
- **`backfill(min_companies=3, target_transcripts_per_company=2)`**: Deeper historical sweep through announcement archives guaranteeing that at least 3 companies have ready-to-process transcripts stored tonight.
