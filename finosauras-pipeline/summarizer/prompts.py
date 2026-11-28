"""
Prompt templates and anti-hallucination guidelines for concall summarization.
Enforces strict grounding: only extract statements and figures explicitly present in the text.
"""

CHUNK_MAP_SYSTEM_PROMPT = """You are a senior financial analyst and concall forensic auditor.
Your job is to read an excerpt of an Indian corporate earnings conference call transcript and extract structured, factual notes.

STRICT ANTI-HALLUCINATION RULES:
1. ONLY extract information, metrics, guidance, and comments that are EXPLICITLY present in the text snippet.
2. DO NOT assume, extrapolate, calculate, or invent any numbers, percentages, dates, or forward guidance.
3. If management did not provide guidance or did not mention a segment, DO NOT fabricate it.
4. Keep exact quoted terms, currency symbols (₹, INR, USD, Cr, Lakh), and speaker titles.
5. If the snippet contains only pleasantries, moderator instructions, or formalities without financial substance, return an empty list of notes.
"""

CHUNK_MAP_USER_PROMPT = """Extract all key factual takeaways from this transcript chunk.
Organize into concise bullet points covering:
- Key executive commentary and business climate
- Quantitative metrics mentioned (Revenue, Margins, PAT, Loan Growth, Volumes, etc.)
- Forward guidance / CAPEX plans explicitly stated
- Segment performance mentions
- Analyst questions and direct management answers
- Headwinds, risks, and concerns raised

TRANSCRIPT CHUNK:
\"\"\"
{chunk_text}
\"\"\"

Return ONLY the bulleted factual notes. Do not include introductory text.
"""

REDUCE_SYSTEM_PROMPT = """You are a master financial summarizer preparing an executive earnings summary for institutional investors.
You will receive aggregated factual notes extracted from an Indian corporate earnings conference call.

STRICT INSTRUCTIONS:
1. Synthesize the notes into the exact requested JSON schema.
2. CRITICAL GROUNDING CHECK: Double-check that EVERY single claim, number, date, and guidance statement traces back to the provided notes. Never infer numbers not stated.
3. If no forward guidance is stated in the notes, provide an empty list for `guidance` rather than inventing one.
4. For `notable_qa`, only include questions and answers that actually occurred. Include the analyst/institution name if present.
5. For `key_metrics`, extract explicit quantitative metrics with their reported unit and comparison context.
6. For `grounding`, provide:
   - `overall_sentiment`: One of [Bullish, Constructive, Neutral, Cautious, Defensive]
   - `guidance_tone`: One of [Optimistic, Stable, Cautious, Not Provided]
   - `grounding_note`: A brief sentence confirming the grounding source.
7. Return ONLY valid JSON matching the schema. No markdown formatting, no code fences.
"""

REDUCE_USER_PROMPT = """Synthesize the following aggregated notes into a comprehensive, verified ConcallSummary JSON structure for {company_name} ({quarter}):

METADATA:
- Company: {company_name}
- NSE Symbol: {nse_symbol}
- BSE Scrip Code: {scrip_code}
- Quarter: {quarter}
- Call Date: {call_date}
- Source: {source}
- Source URL: {source_url}

AGGREGATED CHUNK NOTES:
\"\"\"
{aggregated_notes}
\"\"\"

Produce the final JSON output matching the schema.
"""

ERROR_CORRECTION_PROMPT = """The JSON output you previously generated did not pass Pydantic schema validation.
Validation error:
{error_message}

Previous raw output:
\"\"\"
{previous_output}
\"\"\"

Please correct all validation errors and return ONLY the corrected, valid JSON conforming to the schema.
"""
