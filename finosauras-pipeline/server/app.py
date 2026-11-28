"""
Stage 4 - Server: FastAPI web service & WebSocket manager.

ROLE:
Ties the entire pipeline together:
- Hosts background asyncio worker running recurring watch -> extract -> summarize sweeps.
- Broadcasts real-time events to connected clients via WebSockets (/ws/summaries).
- Exposes REST APIs for companies, filings, JSON summaries, and Markdown reports.
- Mounts and serves the static modern UI from ui/ at /.

INPUTS:
- SQLite database (data/finosauras.db).
- Generated summaries from data/summaries/ and PDFs from data/raw/.
- Client HTTP and WebSocket requests on port 8000.

OUTPUTS:
- JSON REST API responses (/api/companies, /api/filings, /api/summaries/{id}, /api/pipeline-stats).
- Plaintext Markdown responses (/api/summaries/{id}/markdown).
- Streamed PDF responses (/api/filings/{id}/pdf).
- Live WebSocket broadcasts: {"event": "new_summary", "data": <summary_json>}.
"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from config import settings
from models import Company, Filing, FilingStatus, get_db, init_db
from pipeline.orchestrator import PipelineOrchestrator

logger = logging.getLogger("server")


class ConnectionManager:
    """Manages active WebSocket connections for live notifications."""
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"WebSocket client connected. Total connections: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
            logger.info(f"WebSocket client disconnected. Total connections: {len(self.active_connections)}")

    async def broadcast(self, message: dict):
        """Broadcasts a JSON message to all active WebSocket clients."""
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception as e:
                logger.warning(f"Error sending message to client: {e}")
                self.disconnect(connection)


manager = ConnectionManager()
orchestrator = PipelineOrchestrator(broadcast_func=manager.broadcast)
watcher_task: asyncio.Task | None = None


async def pipeline_worker():
    """
    Background worker that runs continuously:
    1. Runs startup sequence over any existing raw PDFs (extract -> summarize -> broadcast).
    2. Then, every poll cycle:
       a. Watcher polls NSE/BSE feeds.
       b. Extractor converts pending filings to clean text in data/processed/.
       c. Summarizer runs Gemini map-reduce on extracted text to generate JSON + Markdown.
       d. Broadcasts 'new_summary' event over WebSocket.
    3. Sleeps for settings.POLL_INTERVAL_SECONDS.
    """
    logger.info("Starting background pipeline worker...")

    # Run startup sequence once over existing files before entering recurring loop
    try:
        await orchestrator.run_startup_sequence()
    except Exception as e:
        logger.error(f"Error during startup pipeline sequence: {e}", exc_info=True)

    while True:
        try:
            logger.info("Executing recurring pipeline cycle (watch -> extract -> summarize)...")
            await orchestrator.run_pipeline_cycle()
        except asyncio.CancelledError:
            logger.info("Pipeline worker task cancelled. Shutting down gracefully.")
            break
        except Exception as e:
            logger.error(f"Error during recurring pipeline cycle: {e}", exc_info=True)

        try:
            await asyncio.sleep(settings.POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            break


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initializes DB and launches the background watcher worker on startup."""
    global watcher_task
    init_db()
    watcher_task = asyncio.create_task(pipeline_worker())
    logger.info("Pipeline worker task launched.")
    yield
    if watcher_task and not watcher_task.done():
        watcher_task.cancel()
        try:
            await watcher_task
        except asyncio.CancelledError:
            pass
    logger.info("Pipeline worker task stopped.")


app = FastAPI(
    title="Finosauras Concall Intelligence API",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Sector mapping helper
SECTOR_MAP = {
    "HDFCBANK": "Banking",
    "MARUTI": "Auto",
    "SUNPHARMA": "Pharma",
    "INFY": "IT Services",
    "HINDUNILVR": "FMCG",
    "TATAMOTORS": "Auto",
    "RELIANCE": "Oil & Gas",
    "TCS": "IT Services",
}


@app.get("/api/companies")
def list_companies(db: Session = Depends(get_db)):
    """
    Returns watchlist companies with sector, ticker, aggregate status,
    and latest filing information.
    """
    companies = db.query(Company).all()
    results = []

    for comp in companies:
        filings = db.query(Filing).filter(Filing.company_id == comp.id).order_by(Filing.created_at.desc()).all()
        
        # Prioritize summarized filing if one exists
        summarized_filings = [f for f in filings if f.status == FilingStatus.SUMMARIZED]
        latest_filing = summarized_filings[0] if summarized_filings else (filings[0] if filings else None)
        
        # Determine aggregate company status for UI dot
        has_summarized = any(f.status == FilingStatus.SUMMARIZED for f in filings)
        has_extracted = any(f.status == FilingStatus.EXTRACTED for f in filings)

        if has_summarized:
            comp_status = "summarized"
        elif has_extracted:
            comp_status = "extracted"
        elif filings:
            comp_status = "pending"
        else:
            comp_status = "watching"

        results.append({
            "id": comp.id,
            "name": comp.name.split(" Limited")[0].split(" Ltd")[0],
            "fullName": comp.name,
            "nse_symbol": comp.nse_symbol,
            "scrip_code": comp.scrip_code,
            "sector": SECTOR_MAP.get(comp.nse_symbol or "", "Conglomerate"),
            "status": comp_status,
            "total_filings": len(filings),
            "latest_filing_id": latest_filing.id if latest_filing else None,
            "quarter": latest_filing.quarter if latest_filing else "Q2 FY26",
            "call_date": latest_filing.call_date.strftime("%d %b %Y") if (latest_filing and latest_filing.call_date) else None,
            "source": latest_filing.source if latest_filing else "NSE",
            "source_url": latest_filing.source_url if latest_filing else None,
        })

    return {"companies": results}


@app.get("/api/filings")
def list_filings(db: Session = Depends(get_db)):
    """Returns all tracked concall filings with company metadata and pipeline status."""
    filings = db.query(Filing).order_by(Filing.created_at.desc()).all()
    results = []
    for f in filings:
        comp = f.company
        results.append({
            "id": f.id,
            "company_id": f.company_id,
            "company_name": comp.name if comp else "Unknown",
            "nse_symbol": comp.nse_symbol if comp else "",
            "scrip_code": comp.scrip_code if comp else "",
            "source": f.source,
            "source_url": f.source_url,
            "call_date": f.call_date.strftime("%Y-%m-%d") if f.call_date else None,
            "quarter": f.quarter,
            "status": f.status.value,
            "has_raw_pdf": bool(f.raw_file_path and Path(f.raw_file_path).exists()),
            "has_summary": bool(f.summary_path and Path(f.summary_path).exists()),
            "created_at": f.created_at.isoformat() if f.created_at else None,
        })
    return {"filings": results}


@app.get("/api/summaries/{filing_id}")
def get_summary(filing_id: int, db: Session = Depends(get_db)):
    """
    Returns the real ConcallSummary JSON structure for a filing.
    Matches schema: tldr, key_metrics, guidance, segment_performance, notable_qa, risks.
    """
    filing = db.query(Filing).filter(Filing.id == filing_id).first()
    if not filing:
        raise HTTPException(status_code=404, detail="Filing not found")

    if not filing.summary_path or not Path(filing.summary_path).exists():
        raise HTTPException(status_code=404, detail="Summary not yet generated for this filing")

    try:
        with open(filing.summary_path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        return data
    except Exception as e:
        logger.error(f"Error reading summary file for filing #{filing_id}: {e}")
        raise HTTPException(status_code=500, detail="Error reading summary data")


@app.get("/api/summaries/{filing_id}/markdown")
def get_summary_markdown(filing_id: int, db: Session = Depends(get_db)):
    """Returns human-readable Markdown report for a filing."""
    filing = db.query(Filing).filter(Filing.id == filing_id).first()
    if not filing:
        raise HTTPException(status_code=404, detail="Filing not found")

    # Look for {filing_id}.md
    md_path = Path(f"./data/summaries/{filing_id}.md")
    if not md_path.exists():
        raise HTTPException(status_code=404, detail="Markdown summary not found")

    return PlainTextResponse(md_path.read_text(encoding="utf-8"), media_type="text/markdown")


@app.get("/api/filings/{filing_id}/pdf")
def get_filing_pdf(filing_id: int, db: Session = Depends(get_db)):
    """Streams the raw downloaded PDF for viewing in browser."""
    filing = db.query(Filing).filter(Filing.id == filing_id).first()
    if not filing or not filing.raw_file_path or not Path(filing.raw_file_path).exists():
        # If no local file, redirect or 404
        raise HTTPException(status_code=404, detail="Raw PDF file not found locally")

    return FileResponse(filing.raw_file_path, media_type="application/pdf", filename=Path(filing.raw_file_path).name)


@app.get("/api/pipeline-stats")
def get_pipeline_stats(db: Session = Depends(get_db)):
    """Returns counts of filings across pipeline stages."""
    summarized_count = db.query(Filing).filter(Filing.status == FilingStatus.SUMMARIZED).count()
    extracted_count = db.query(Filing).filter(Filing.status == FilingStatus.EXTRACTED).count()
    pending_count = db.query(Filing).filter(Filing.status == FilingStatus.PENDING).count()

    return {
        "summarized": summarized_count,
        "extracted": extracted_count,
        "pending": pending_count,
        "total": summarized_count + extracted_count + pending_count,
    }


@app.websocket("/ws/summaries")
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """
    WebSocket endpoint broadcasting real-time concall events:
    {"event": "new_summary", "data": <summary_json>}
    """
    await manager.connect(websocket)
    try:
        # Acknowledge connection
        await websocket.send_json({
            "event": "connected",
            "message": "Connected to Finosauras Live Stream",
        })
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


# Mount static minimal frontend
ui_dir = Path(__file__).resolve().parent.parent / "ui"
if ui_dir.exists():
    app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")
