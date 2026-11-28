/**
 * Finosauras Concall Intelligence - Frontend Controller
 * Strictly consumes backend REST endpoints and live WebSockets:
 * - GET /api/companies
 * - GET /api/filings
 * - GET /api/summaries/{filing_id}
 * - GET /api/pipeline-stats
 * - WS  /ws/summaries
 */

let state = {
  companies: [],
  filings: [],
  selectedCompanyId: null,
  activeSummary: null,
  activeFiling: null,
};

// Initialize Application
async function initApp() {
  await fetchPipelineData();
  setupWebSocket();
  setupEventListeners();
  updateLastSyncTime();
  setInterval(updateLastSyncTime, 60000);
}

// Compute avatar initials (e.g. "HDFC Bank" -> "HB")
function getInitials(name) {
  if (!name) return "CO";
  const clean = name.replace(/(Limited|Ltd|\(India\))/gi, "").trim();
  const parts = clean.split(/\s+/).filter(Boolean);
  if (parts.length === 1) return parts[0].substring(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

// Map status to CSS classes
function getStatusDotClass(status) {
  switch ((status || "").toLowerCase()) {
    case "summarized":
      return "bg-accent"; // Green
    case "extracted":
      return "bg-info"; // Blue
    case "pending":
    default:
      return "bg-text-dim"; // Gray
  }
}

function getStatusPill(status) {
  switch ((status || "").toLowerCase()) {
    case "summarized":
      return { label: "Summarized", cls: "status-pill-summarized" };
    case "extracted":
      return { label: "Extracted", cls: "status-pill-extracted" };
    case "pending":
    default:
      return { label: "Pending", cls: "status-pill-pending" };
  }
}

// Fetch Companies, Filings, and Pipeline Stats from Backend
async function fetchPipelineData() {
  try {
    const [compRes, filRes, statsRes] = await Promise.all([
      fetch("/api/companies"),
      fetch("/api/filings"),
      fetch("/api/pipeline-stats"),
    ]);

    if (compRes.ok) {
      const data = await compRes.json();
      state.companies = data.companies || [];
    }

    if (filRes.ok) {
      const data = await filRes.json();
      state.filings = data.filings || [];
    }

    if (statsRes.ok) {
      const stats = await statsRes.json();
      document.getElementById("stat-summarized").textContent = stats.summarized;
      document.getElementById("stat-extracted").textContent = stats.extracted;
      document.getElementById("stat-pending").textContent = stats.pending;
    }

    // Sort companies: summarized first, then extracted, then pending
    state.companies.sort((a, b) => {
      const rank = { summarized: 1, extracted: 2, pending: 3, watching: 4 };
      return (rank[a.status] || 5) - (rank[b.status] || 5);
    });

    renderWatchlist();

    // Auto-select first summarized company, or first in list
    if (!state.selectedCompanyId && state.companies.length > 0) {
      const firstSummarized = state.companies.find((c) => c.status === "summarized");
      const target = firstSummarized || state.companies[0];
      await selectCompany(target.id);
    }
  } catch (err) {
    console.error("Error fetching pipeline data:", err);
  }
}

// Render Left Sidebar Watchlist
function renderWatchlist() {
  const container = document.getElementById("company-list");
  document.getElementById("watchlist-count").textContent = state.companies.length;

  container.innerHTML = state.companies
    .map((c) => {
      const isSelected = c.id === state.selectedCompanyId;
      const initials = getInitials(c.name);
      const dotColor = getStatusDotClass(c.status);
      const activeCls = isSelected
        ? "bg-surface-2 border-border shadow-xs text-text font-medium"
        : "bg-surface hover:bg-surface-2/60 border-transparent text-text-muted";

      return `
      <div 
        onclick="selectCompany(${c.id})"
        class="group p-2.5 rounded-lg border transition-all cursor-pointer flex items-center justify-between ${activeCls}"
      >
        <div class="flex items-center gap-3 min-w-0">
          <div class="w-8 h-8 rounded-md bg-surface-3 border border-border flex items-center justify-center font-mono text-xs font-semibold text-text shrink-0">
            ${initials}
          </div>
          <div class="min-w-0">
            <div class="text-xs font-semibold text-text truncate group-hover:text-accent transition-colors">
              ${c.name}
            </div>
            <div class="text-[11px] text-text-dim truncate">
              ${c.sector} · <span class="font-mono text-text-muted">${c.nse_symbol || c.scrip_code}</span>
            </div>
          </div>
        </div>
        <span class="w-2 h-2 rounded-full ${dotColor} shrink-0 ml-2"></span>
      </div>
    `;
    })
    .join("");
}

// Select a company and fetch real summary from GET /api/summaries/{filing_id}
async function selectCompany(companyId) {
  state.selectedCompanyId = companyId;
  renderWatchlist();

  const company = state.companies.find((c) => c.id === companyId);
  if (!company) return;

  // Header and Subline
  document.getElementById("main-company-name").textContent = company.name;
  const pill = getStatusPill(company.status);
  const pillEl = document.getElementById("main-status-pill");
  pillEl.textContent = pill.label;
  pillEl.className = `px-2.5 py-0.5 rounded-full text-xs font-medium ${pill.cls}`;

  const sublineEl = document.getElementById("main-subline");
  sublineEl.innerHTML = `
    <span class="font-medium text-text">${company.nse_symbol || company.scrip_code}</span>
    <span class="text-text-dim">·</span>
    <span>${company.sector}</span>
    <span class="text-text-dim">·</span>
    <span>${company.quarter || "Concall"}</span>
    <span class="text-text-dim">·</span>
    <span>filed ${company.call_date || "recently"} on ${company.source || "NSE"}</span>
  `;

  // Fetch real summary if filing exists
  let summary = null;
  state.activeFiling = null;
  state.activeSummary = null;

  if (company.latest_filing_id) {
    try {
      const res = await fetch(`/api/summaries/${company.latest_filing_id}`);
      if (res.ok) {
        summary = await res.json();
        state.activeSummary = summary;
        state.activeFiling = { id: company.latest_filing_id, source_url: company.source_url };
      }
    } catch (e) {
      console.warn(`No summary file found for filing #${company.latest_filing_id}:`, e);
    }
  }

  renderSummaryCards(summary, company);
}

// Render dynamic stacked summary cards using real JSON schema fields
function renderSummaryCards(summary, company) {
  // 1. TL;DR (tldr: list[str])
  const tldrContainer = document.getElementById("tldr-list");
  if (summary && summary.tldr && summary.tldr.length > 0) {
    tldrContainer.innerHTML = summary.tldr
      .map(
        (point) => `
      <li class="flex items-start gap-2">
        <span class="text-accent font-bold select-none">—</span>
        <span>${escapeHtml(point)}</span>
      </li>
    `
      )
      .join("");
  } else {
    tldrContainer.innerHTML = `
      <li class="text-text-dim italic">
        Concall filing is currently ${company.status}. Cleaned summary will stream here once Gemini map-reduce finishes.
      </li>
    `;
  }

  // 2. Key Metrics Called Out (key_metrics: list[{metric, value, context}])
  const metricsContainer = document.getElementById("metrics-grid");
  if (summary && summary.key_metrics && summary.key_metrics.length > 0) {
    metricsContainer.innerHTML = summary.key_metrics
      .map((km) => {
        const delta = km.context || "";
        const deltaColor =
          delta.includes("+") || delta.toLowerCase().includes("bps") || delta.toLowerCase().includes("growth")
            ? "text-accent"
            : delta.includes("-")
            ? "text-danger"
            : "text-text-dim";

        return `
        <div class="p-3.5 rounded-lg border border-border-soft bg-surface-2/40">
          <span class="text-[11px] text-text-muted font-medium">${escapeHtml(km.metric)}</span>
          <div class="font-mono text-lg font-semibold text-text mt-1">${escapeHtml(km.value)}</div>
          <span class="text-[11px] font-mono font-medium ${deltaColor}">${escapeHtml(delta)}</span>
        </div>
      `;
      })
      .join("");
  } else {
    // If no explicit metrics extracted, show empty state or fallback tile
    metricsContainer.innerHTML = `
      <div class="col-span-full p-4 rounded-lg bg-surface-2 text-center text-xs text-text-dim">
        No quantitative key metrics extracted for this filing.
      </div>
    `;
  }

  // 3. Guidance / Outlook (guidance: list[str])
  const guidanceContainer = document.getElementById("guidance-list");
  if (summary && summary.guidance && summary.guidance.length > 0) {
    guidanceContainer.innerHTML = summary.guidance
      .map(
        (g) => `
      <div class="pl-3 border-l-2 border-info text-xs text-text leading-relaxed">
        ${escapeHtml(g)}
      </div>
    `
      )
      .join("");
  } else {
    guidanceContainer.innerHTML = `
      <div class="pl-3 border-l-2 border-border text-xs text-text-dim italic">
        Management did not state explicit forward numerical guidance.
      </div>
    `;
  }

  // 4. Segment Performance (segment_performance: list[{segment, notes}])
  const segmentsContainer = document.getElementById("segments-list");
  if (summary && summary.segment_performance && summary.segment_performance.length > 0) {
    segmentsContainer.innerHTML = summary.segment_performance
      .map(
        (sp) => `
      <div class="py-2.5 flex items-center justify-between">
        <span class="font-medium text-text">${escapeHtml(sp.segment)}</span>
        <span class="text-text-muted text-right">${escapeHtml(sp.notes)}</span>
      </div>
    `
      )
      .join("");
  } else {
    segmentsContainer.innerHTML = `
      <div class="py-2.5 text-xs text-text-dim text-center">
        No individual segment breakdown cited in summary notes.
      </div>
    `;
  }

  // 5. Notable Q&A (notable_qa: list[{question, answer, asked_by}])
  const qaContainer = document.getElementById("qa-list");
  if (summary && summary.notable_qa && summary.notable_qa.length > 0) {
    qaContainer.innerHTML = summary.notable_qa
      .map(
        (qa, i) => `
      <div class="space-y-1.5 pb-3 border-b border-border-soft last:border-0 last:pb-0">
        <h3 class="font-semibold text-xs text-text">
          ${escapeHtml(qa.question)}
        </h3>
        <p class="text-xs text-text-muted leading-relaxed">
          ${escapeHtml(qa.answer)}
        </p>
        ${
          qa.asked_by
            ? `<div class="text-[11px] text-text-dim font-medium">Asked by ${escapeHtml(qa.asked_by)}</div>`
            : ""
        }
      </div>
    `
      )
      .join("");
  } else {
    qaContainer.innerHTML = `
      <div class="text-xs text-text-dim italic">
        Detailed Q&A interactions will be displayed here once processed.
      </div>
    `;
  }

  // 6. Risks / Concerns Flagged (risks: list[str])
  const risksContainer = document.getElementById("risks-list");
  if (summary && summary.risks && summary.risks.length > 0) {
    risksContainer.innerHTML = summary.risks
      .map(
        (r) => `
      <li class="flex items-start gap-2">
        <span class="text-danger font-bold select-none">·</span>
        <span>${escapeHtml(r)}</span>
      </li>
    `
      )
      .join("");
  } else {
    risksContainer.innerHTML = `
      <li class="flex items-start gap-2 text-text-muted">
        <span class="text-danger font-bold select-none">·</span>
        <span>No specific risk flags noted by management.</span>
      </li>
    `;
  }
}

// Setup Event Listeners
function setupEventListeners() {
  // View source PDF: opens raw source_url or local streamed PDF
  document.getElementById("view-pdf-btn").addEventListener("click", () => {
    const comp = state.companies.find((c) => c.id === state.selectedCompanyId);
    if (comp?.source_url) {
      window.open(comp.source_url, "_blank");
    } else if (comp?.latest_filing_id) {
      window.open(`/api/filings/${comp.latest_filing_id}/pdf`, "_blank");
    } else {
      alert("No PDF document available for this filing yet.");
    }
  });

  // Export JSON: downloads current summary's raw JSON
  document.getElementById("export-json-btn").addEventListener("click", () => {
    const comp = state.companies.find((c) => c.id === state.selectedCompanyId);
    if (!comp) return;

    const dataToExport = state.activeSummary || {
      company: comp.fullName || comp.name,
      nse_symbol: comp.nse_symbol,
      scrip_code: comp.scrip_code,
      quarter: comp.quarter,
      status: comp.status,
    };

    const blob = new Blob([JSON.stringify(dataToExport, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${comp.nse_symbol || "concall"}_summary.json`;
    a.click();
    URL.revokeObjectURL(url);
  });

  // Add Company Button
  document.getElementById("add-company-btn").addEventListener("click", () => {
    const symbol = prompt("Enter NSE Symbol to monitor (e.g. RELIANCE, TCS, BAJFINANCE):");
    if (symbol && symbol.trim()) {
      const clean = symbol.trim().toUpperCase();
      const newComp = {
        id: state.companies.length + 100,
        name: clean,
        sector: "Equities",
        nse_symbol: clean,
        scrip_code: "",
        status: "pending",
        quarter: "Q2 FY26",
        call_date: "Upcoming",
        source: "NSE",
      };
      state.companies.unshift(newComp);
      renderWatchlist();
      selectCompany(newComp.id);
    }
  });
}

// Setup WebSocket Connection to /ws/summaries
function setupWebSocket() {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${protocol}//${window.location.host}/ws/summaries`;
  const wsBox = document.getElementById("ws-sample-payload");

  try {
    const socket = new WebSocket(wsUrl);

    socket.onopen = () => {
      console.log("Connected to /ws/summaries WebSocket");
    };

    socket.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data);
        if (wsBox) {
          wsBox.textContent = JSON.stringify(payload, null, 2);
        }

        if (payload.event === "new_summary") {
          // Prepend a line to the footer ticker
          prependTickerEvent(payload.company || "Company", payload.quarter || "Concall");

          // Refresh pipeline and companies data
          fetchPipelineData();
        }
      } catch (err) {
        console.error("Error parsing WebSocket event:", err);
      }
    };

    socket.onclose = () => {
      setTimeout(setupWebSocket, 4000);
    };
  } catch (err) {
    console.warn("WebSocket init exception:", err);
  }
}

// Prepend dynamic event into the looping footer ticker
function prependTickerEvent(company, quarter) {
  const ticker = document.getElementById("ticker-content");
  if (!ticker) return;

  const item = document.createElement("span");
  item.className = "inline-flex items-center gap-1.5 mx-6";
  item.innerHTML = `
    <span class="w-2 h-2 rounded-full bg-accent shrink-0"></span>
    <span class="font-medium text-text">${escapeHtml(company)}</span>
    <span class="text-text-dim">·</span>
    <span>${escapeHtml(quarter)} new summary ready</span>
  `;
  ticker.prepend(item);
}

// Helper: Escape HTML to prevent XSS
function escapeHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function updateLastSyncTime() {
  const el = document.getElementById("last-sync-time");
  if (el) el.textContent = `Last sync ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
}

// Initialize on DOM load
document.addEventListener("DOMContentLoaded", initApp);
