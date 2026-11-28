"""
Pydantic schemas for structured concall transcript summaries.
Defines strict models matching the pipeline specification and adds section-level sentiment & grounding notes.
"""


from pydantic import BaseModel, Field


class SegmentPerformance(BaseModel):
    """Business/geographic segment financial or operational performance."""
    segment: str = Field(description="Name of the business line, vertical, or geographic unit")
    notes: str = Field(description="Operational highlights, revenue, margin commentary or performance details")


class KeyMetric(BaseModel):
    """Specific quantitative KPI or financial metric extracted from the call."""
    metric: str = Field(description="Name of the financial or operational metric, e.g. 'Net Interest Margin (NIM)'")
    value: str = Field(description="Exact reported value with units, e.g. '3.46%' or '₹18,125 Cr'")
    context: str = Field(description="Quarter-on-Quarter (QoQ), Year-on-Year (YoY) comparison or management context")


class NotableQA(BaseModel):
    """Key question-and-answer interaction between analysts and management."""
    question: str = Field(description="Specific question or concern raised during the Q&A session")
    answer: str = Field(description="Detailed response provided by executive management")
    asked_by: str | None = Field(default=None, description="Name of the analyst or financial institution asking")


class GroundingMetadata(BaseModel):
    """
    Schema improvement: Tracks section-level sentiment and factual grounding audit.
    Helps financial analysts assess management tone and auditability of the summary.
    """
    overall_sentiment: str = Field(
        default="Neutral",
        description="Assessed executive tone: Bullish, Constructive, Neutral, Cautious, or Defensive"
    )
    guidance_tone: str = Field(
        default="Neutral",
        description="Sentiment regarding forward guidance: Optimistic, Stable, Cautious, or Not Provided"
    )
    grounding_note: str = Field(
        default="Strictly extracted from transcript without external inference.",
        description="Audit note confirming that all claims and metrics trace directly to transcript quotes"
    )


class ConcallSummary(BaseModel):
    """Complete structured summary of an earnings concall transcript."""
    company: str = Field(description="Full legal or commercial name of the company")
    scrip_code: str | None = Field(default=None, description="BSE Scrip Code (e.g. 500180)")
    nse_symbol: str | None = Field(default=None, description="NSE Ticker Symbol (e.g. HDFCBANK)")
    quarter: str | None = Field(default=None, description="Financial reporting quarter (e.g. Q2FY25)")
    call_date: str | None = Field(default=None, description="Date of the earnings call in YYYY-MM-DD or DD-Mon-YYYY format")
    source: str = Field(default="NSE", description="Exchange source ('NSE' or 'BSE')")
    source_url: str | None = Field(default=None, description="URL of the raw announcement or filing")
    
    tldr: list[str] = Field(
        default_factory=list,
        description="3-5 executive summary bullet points capturing high-level call outcomes"
    )
    management_commentary: list[str] = Field(
        default_factory=list,
        description="Key remarks by CEO/CFO regarding industry environment, strategy, and operational performance"
    )
    guidance: list[str] = Field(
        default_factory=list,
        description="Forward-looking statements, target metrics, CAPEX guidance, or margin expectations"
    )
    segment_performance: list[SegmentPerformance] = Field(
        default_factory=list,
        description="Breakdown of performance across business segments and products"
    )
    key_metrics: list[KeyMetric] = Field(
        default_factory=list,
        description="Key reported numbers (Revenue, EBITDA, Net Profit, NIM, NPA, Order Book) stated by management"
    )
    notable_qa: list[NotableQA] = Field(
        default_factory=list,
        description="Selected important interactions from the Q&A session"
    )
    risks: list[str] = Field(
        default_factory=list,
        description="Headwinds, regulatory challenges, raw material inflation, or operational risks highlighted"
    )
    grounding: GroundingMetadata = Field(
        default_factory=GroundingMetadata,
        description="Factual grounding verification and executive sentiment analysis"
    )
