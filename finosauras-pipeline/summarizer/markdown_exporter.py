"""
Markdown report generator for concall transcript summaries.
Converts structured ConcallSummary Pydantic instances into clean, publication-ready Markdown documents.
"""

from summarizer.schemas import ConcallSummary


def format_summary_markdown(summary: ConcallSummary) -> str:
    """Formats a ConcallSummary object into clean human-readable Markdown."""
    lines: list[str] = []

    # Title & Metadata
    company_title = summary.company or summary.nse_symbol or "Company"
    quarter_str = summary.quarter or ""
    lines.append(f"# Earnings Call Summary: {company_title} ({quarter_str})")
    lines.append("")

    meta_parts: list[str] = []
    if summary.nse_symbol:
        meta_parts.append(f"**NSE:** `{summary.nse_symbol}`")
    if summary.scrip_code:
        meta_parts.append(f"**BSE:** `{summary.scrip_code}`")
    if summary.call_date:
        meta_parts.append(f"**Call Date:** {summary.call_date}")
    if summary.source:
        meta_parts.append(f"**Source:** {summary.source}")
    if summary.grounding and summary.grounding.overall_sentiment:
        meta_parts.append(f"**Executive Sentiment:** {summary.grounding.overall_sentiment}")
    if summary.source_url:
        meta_parts.append(f"[Official Filing Document]({summary.source_url})")

    lines.append(" | ".join(meta_parts))
    lines.append("")
    lines.append("---")
    lines.append("")

    # TL;DR Executive Takeaways
    lines.append("## ⚡ Executive TL;DR")
    if summary.tldr:
        for bullet in summary.tldr:
            lines.append(f"- {bullet}")
    else:
        lines.append("*No high-level takeaways recorded.*")
    lines.append("")

    # Key Quantitative Metrics
    lines.append("## 📊 Key Reported Metrics")
    if summary.key_metrics:
        lines.append("| Metric | Reported Value | Context / YoY / QoQ |")
        lines.append("| :--- | :--- | :--- |")
        for km in summary.key_metrics:
            lines.append(f"| **{km.metric}** | `{km.value}` | {km.context} |")
    else:
        lines.append("*No quantitative metrics highlighted in management remarks.*")
    lines.append("")

    # Management Commentary
    lines.append("## 🎙️ Management Commentary")
    if summary.management_commentary:
        for comment in summary.management_commentary:
            lines.append(f"- {comment}")
    else:
        lines.append("*No detailed management commentary extracted.*")
    lines.append("")

    # Guidance & Outlook
    lines.append("## 🎯 Forward Guidance & Outlook")
    if summary.guidance:
        for g in summary.guidance:
            lines.append(f"- {g}")
    else:
        lines.append("*Management did not provide explicit forward-looking guidance on this call.*")
    lines.append("")

    # Segment Performance
    if summary.segment_performance:
        lines.append("## 🏢 Segment Performance")
        for seg in summary.segment_performance:
            lines.append(f"### {seg.segment}")
            lines.append(seg.notes)
            lines.append("")

    # Notable Q&A
    if summary.notable_qa:
        lines.append("## 💬 Notable Q&A Highlights")
        for i, qa in enumerate(summary.notable_qa, 1):
            asked_by = f" *(Asked by: {qa.asked_by})*" if qa.asked_by else ""
            lines.append(f"#### Q{i}: {qa.question}{asked_by}")
            lines.append(f"**Management:** {qa.answer}")
            lines.append("")

    # Risks and Headwinds
    if summary.risks:
        lines.append("## ⚠️ Risks & Industry Headwinds")
        for r in summary.risks:
            lines.append(f"- {r}")
        lines.append("")

    # Grounding & Audit Footnote
    lines.append("---")
    note = summary.grounding.grounding_note if summary.grounding else "Strictly grounded extraction."
    tone = summary.grounding.guidance_tone if summary.grounding else "Neutral"
    lines.append(f"**Audit & Grounding Note:** {note} | **Guidance Tone:** {tone}")
    lines.append("")

    return "\n".join(lines)
