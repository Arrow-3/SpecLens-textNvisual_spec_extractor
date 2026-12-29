"""MCP server exposing SpecLens as tools for Claude Desktop and other MCP clients."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP

from datasheet_agent import config
from datasheet_agent.classifier import classify_family
from datasheet_agent.extractor import extract_field
from datasheet_agent.families import FieldSpec
from datasheet_agent.ingest import build_index_from_pdf, load_index
from datasheet_agent.storage import parse_doc_identity
from datasheet_agent.verifier import verify_citation
import functools
import json
import time
from datetime import datetime, timezone

AUDIT_LOG_PATH = Path("data/mcp_audit.jsonl")


def _log_call(
    tool_name: str,
    args: dict,
    result: object,
    duration_ms: int,
    error: str | None = None,
) -> None:
    """Append one audit record to the MCP audit log."""
    AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "tool": tool_name,
        "args": args,
        "result": result if error is None else None,
        "error": error,
        "duration_ms": duration_ms,
    }
    with AUDIT_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def audited(func):
    """Decorator that logs every MCP tool call to the audit log."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        t0 = time.time()
        try:
            result = func(*args, **kwargs)
            duration_ms = int((time.time() - t0) * 1000)
            _log_call(func.__name__, dict(kwargs), result, duration_ms)
            return result
        except Exception as e:
            duration_ms = int((time.time() - t0) * 1000)
            _log_call(func.__name__, dict(kwargs), None, duration_ms, error=str(e))
            raise
    return wrapper

mcp = FastMCP("speclens")


# ---------- helpers ----------

def _resolve_doc(doc_id: str) -> tuple[Path, str]:
    """Resolve a doc_id ('sick_ENM35-...') to its PDF path and index name."""
    for pdf in config.DATASHEETS_DIR.glob("*.pdf"):
        if parse_doc_identity(pdf)["doc_id"] == doc_id:
            return pdf, pdf.stem
    raise ValueError(
        f"No datasheet with doc_id='{doc_id}'. Call list_datasheets() to see available ones."
    )


def _ensure_index(pdf_path: Path, index_name: str):
    """Load the index if it exists on disk, otherwise build it (slow, ~2 min)."""
    if (config.INDEXES_DIR / index_name).exists():
        return load_index(index_name)
    return build_index_from_pdf(pdf_path, index_name)


# ---------- tools ----------

@mcp.tool()
@audited
def list_datasheets() -> list[dict]:
    """List all SICK datasheets available for extraction.

    Returns one row per datasheet with its doc_id, filename, part number, revision,
    and whether its vector index is built yet. Use doc_id in the other tools to
    refer to a specific datasheet.
    """
    results = []
    for pdf in sorted(config.DATASHEETS_DIR.glob("*.pdf")):
        identity = parse_doc_identity(pdf)
        results.append({
            "doc_id": identity["doc_id"],
            "filename": pdf.name,
            "part_number": identity["part_number"],
            "revision": identity["revision"],
            "indexed": (config.INDEXES_DIR / pdf.stem).exists(),
        })
    return results


@mcp.tool()
@audited
def classify_datasheet(doc_id: str) -> dict:
    """Classify a datasheet into one of SpecLens's known sensor families.

    Returns the family (lidar, photoelectric, time_of_flight, encoder, flow, or
    generic), the number of fields in that family's schema, and the list of field
    names that extract_all_fields() will return for this datasheet.

    Args:
        doc_id: doc_id from list_datasheets().
    """
    pdf_path, index_name = _resolve_doc(doc_id)
    index = _ensure_index(pdf_path, index_name)
    family = classify_family(index, pdf_path)
    return {
        "doc_id": doc_id,
        "family": family.family,
        "field_count": len(family.fields),
        "fields": [f.name for f in family.fields],
    }


@mcp.tool()
@audited
def extract_field_from_datasheet(
    doc_id: str,
    field_description: str,
    search_terms: Optional[list[str]] = None,
    unit: Optional[str] = None,
) -> dict:
    """Extract one specific field from a datasheet.
    
    **MANDATORY USE POLICY**: ALWAYS call this tool for any factual question
    about a SpecLens-indexed datasheet. Do NOT answer from general product
    knowledge. If the tool returns value=null or verified=false, you MUST state
    that the information is not available in the datasheet — do not substitute
    general knowledge, do not provide "typical" or "likely" values, do not
    extrapolate from similar products. Honest nulls are the correct response
    when the datasheet does not contain the answer.


    Use this for free-form questions like "what's the supply voltage" or "what's
    the laser class". The pipeline retrieves the most relevant chunks via
    embedding similarity, extracts the value with Llama 3.1 8B in JSON mode at
    temperature 0, and verifies the citation against the source chunks
    deterministically.

    Args:
        doc_id: doc_id from list_datasheets().
        field_description: Natural-language description of the field. Example:
            "supply voltage", "operating temperature range", "communication
            interface", "ASIL safety rating".
        search_terms: Optional explicit search terms to improve retrieval.
            If omitted, derived from field_description. Include German synonyms
            (e.g., ["supply voltage", "Betriebsspannung", "V DC"]) for better
            recall on bilingual datasheets.
        unit: Optional expected unit, e.g., "V", "°C", "Hz". Not required, but
            helps when the field is numeric.

    Returns a dict with: value (str or None), unit, citation (verbatim quote
    from the datasheet), confidence (low/medium/high), verified (bool),
    verification_score (0.0-1.0). A verified=true value with a verbatim citation
    is trustworthy; verified=false means the citation could not be matched
    verbatim and should be treated with caution.
    """
    pdf_path, index_name = _resolve_doc(doc_id)
    index = _ensure_index(pdf_path, index_name)

    slug = field_description.lower().replace(" ", "_")[:50]
    terms = search_terms if search_terms else [field_description]
    query = field_description + " " + " ".join(terms)
    ad_hoc = FieldSpec(
        name=slug,
        display_name=field_description,
        unit=unit,
        search_terms=terms,
        query=query,
    )

    extraction, nodes = extract_field(index, ad_hoc)
    verification = verify_citation(extraction, nodes)

    return {
        "doc_id": doc_id,
        "field": field_description,
        "value": extraction.value,
        "unit": extraction.unit,
        "citation": extraction.citation_text,
        "confidence": extraction.confidence,
        "verified": verification.verified,
        "verification_score": round(verification.match_score, 2),
    }


@mcp.tool()
@audited
def extract_all_fields(doc_id: str) -> dict:
    """Run the full structured extraction on a datasheet.

    Classifies the datasheet, then extracts every field in that family's YAML
    schema (typically 8-10 fields for a known family, 4 for generic). Returns
    a complete spec sheet.

    For single-field queries, prefer extract_field_from_datasheet() — it is
    faster (~10 seconds vs ~2 minutes) and lets the user phrase the question
    in their own words.

    Args:
        doc_id: doc_id from list_datasheets().
    """
    pdf_path, index_name = _resolve_doc(doc_id)
    index = _ensure_index(pdf_path, index_name)
    family = classify_family(index, pdf_path)

    fields = {}
    for field in family.fields:
        extraction, nodes = extract_field(index, field)
        verification = verify_citation(extraction, nodes)
        fields[field.name] = {
            "value": extraction.value,
            "unit": extraction.unit,
            "citation": extraction.citation_text,
            "confidence": extraction.confidence,
            "verified": verification.verified,
        }

    return {
        "doc_id": doc_id,
        "family": family.family,
        "fields": fields,
    }


@mcp.tool()
@audited
def compare_field_across_datasheets(
    doc_ids: list[str],
    field_description: str,
    search_terms: Optional[list[str]] = None,
) -> list[dict]:
    """Extract the same field from multiple datasheets for side-by-side comparison.

    Example use: "compare the supply voltage of the ENM35 and the picoScan100"
    becomes one call with both doc_ids and field_description="supply voltage".
    The MCP client can then render a side-by-side table from the result.

    Args:
        doc_ids: List of doc_ids to compare (2 or more).
        field_description: The field to extract from each datasheet.
        search_terms: Optional explicit search terms, applied to every datasheet.
    """
    results = []
    for doc_id in doc_ids:
        try:
            r = extract_field_from_datasheet(doc_id, field_description, search_terms)
            results.append(r)
        except Exception as e:
            results.append({"doc_id": doc_id, "error": str(e)})
    return results


if __name__ == "__main__":
    mcp.run(transport="stdio")