"""Phase 3: critic LLM loop for failed verifications.

When Stage 4 verification fails, the critic reviews the field, the
extractor's answer, and the same retrieved chunks, and decides one of:

  - "null"   : field isn't in chunks; extractor hallucinated
  - "accept" : value is right, citation is paraphrased
  - "retry"  : correct value is in the chunks but the extractor grabbed
               the wrong row — the critic gives specific guidance

Up to CRITIC_MAX_RETRIES attempts. If still failing, the field is nulled.
"""
from __future__ import annotations

import json
from typing import Literal, Optional

from pydantic import BaseModel
from rich.console import Console

from datasheet_agent import config
from datasheet_agent.llm import get_extraction_llm
from datasheet_agent.schema import FieldExtraction
from datasheet_agent.verifier import verify_citation

console = Console()


# ---------- Critic output schema ----------

class CriticDecision(BaseModel):
    action: Literal["null", "accept", "retry"]
    reason: str
    guidance: Optional[str] = None


# ---------- Prompts ----------

CRITIC_PROMPT_TEMPLATE = """You are a critical reviewer of datasheet extractions. A previous extraction failed verification: the quoted citation was not found verbatim in the retrieved text.

FIELD BEING EXTRACTED: {display_name}

ORIGINAL ATTEMPT:
  value: {value}
  unit: {unit}
  citation: "{citation_text}"
  confidence: {confidence}

VERIFICATION FAILURE: citation not found in retrieved text (match score: {match_score:.0%}).

RETRIEVED TEXT CHUNKS:
---
{context}
---

Decide one of three actions:

1. "null"   — The field is NOT present in the chunks. The extractor invented or confused a value. The honest answer is null.

2. "accept" — The value IS supported by the chunks, but the extractor paraphrased the quote instead of copying verbatim. The source text actually supports the value, just with different wording.

3. "retry"  — The chunks contain the correct answer, but the extractor picked the wrong value (e.g., grabbed Signal noise instead of System accuracy, or Reference condition instead of Operating range). Give specific guidance for a second attempt.

RULES:
- Prefer "null" over "retry" when you cannot locate the correct value in the chunks.
- Prefer "retry" over "accept" when a different nearby number might be the real answer.
- Only return "accept" when you can point to the exact supporting text in the chunks.

Return ONLY valid JSON:
{{"action": "null" | "accept" | "retry", "reason": "brief explanation", "guidance": "specific instruction for retry, or null if action is not retry"}}"""


RETRY_EXTRACTION_PROMPT_TEMPLATE = """You are extracting the value of "{display_name}" from a datasheet.

A previous extraction attempt failed verification. Here is critic feedback:

PREVIOUS ATTEMPT:
  value: {previous_value}
  citation: "{previous_citation}"

CRITIC GUIDANCE:
{guidance}

Now re-extract the field, following the critic's guidance precisely.

CRITICAL RULES:
1. Copy the citation VERBATIM from the excerpts below. Do not paraphrase.
2. If the field is not present in the excerpts, return null — do not invent.
3. Pay attention to which row of a specs table you are reading. "System accuracy" and "Signal noise" are different fields. "Reference condition" and "Operating range" are different fields.
4. If the critic guidance tells you a specific row, section, or label to look at, go to that exact spot in the excerpts. Do not re-search the whole datasheet.

Excerpts from the datasheet:
---
{context}
---

Return only JSON:
{{"value": "...", "unit": "...", "citation_text": "...", "confidence": "high|medium|low", "notes": "..."}}"""


# ---------- Helpers ----------

def _format_context(nodes) -> str:
    return "\n---\n".join(node.node.get_content() for node in nodes)


def _call_critic(field, extraction: FieldExtraction, nodes, match_score: float) -> CriticDecision:
    prompt = CRITIC_PROMPT_TEMPLATE.format(
        display_name=field.display_name,
        value=extraction.value or "null",
        unit=extraction.unit or "",
        citation_text=extraction.citation_text or "",
        confidence=extraction.confidence,
        match_score=match_score,
        context=_format_context(nodes),
    )
    llm = get_extraction_llm()
    raw = llm.complete(prompt).text.strip()
    try:
        return CriticDecision(**json.loads(raw))
    except (json.JSONDecodeError, ValueError) as e:
        console.log(f"[yellow]critic parse error: {e}; raw: {raw[:200]}[/yellow]")
        return CriticDecision(action="null", reason=f"critic response invalid: {e}")


def _retry_extraction(field, nodes, previous: FieldExtraction, guidance: str) -> FieldExtraction:
    prompt = RETRY_EXTRACTION_PROMPT_TEMPLATE.format(
        display_name=field.display_name,
        previous_value=previous.value or "null",
        previous_citation=previous.citation_text or "",
        guidance=guidance,
        context=_format_context(nodes),
    )
    llm = get_extraction_llm()
    raw = llm.complete(prompt).text.strip()
    try:
        return FieldExtraction(**json.loads(raw))
    except (json.JSONDecodeError, ValueError) as e:
        console.log(f"[red]retry parse error: {e}[/red]")
        return FieldExtraction(
            value=None, citation_text=None, confidence="low",
            notes=f"retry JSON parse error: {e}",
        )


# ---------- Orchestrator ----------

def extract_with_critic(
    field,
    initial_extraction: FieldExtraction,
    nodes,
    initial_verification,
) -> tuple[FieldExtraction, object, dict]:
    """Run the critic loop on an already-attempted extraction that failed verification.

    Returns (extraction, verification, critic_meta).
    """
    extraction = initial_extraction
    verification = initial_verification
    attempts = 0
    decisions = []

    for attempt_idx in range(config.CRITIC_MAX_RETRIES):
        attempts += 1
        match_score = getattr(verification, "match_score", 0.0)
        decision = _call_critic(field, extraction, nodes, match_score)
        decisions.append({
            "attempt": attempt_idx + 1,
            "action": decision.action,
            "reason": decision.reason[:200],
            "guidance": (decision.guidance or "")[:200],
        })
        console.log(
            f"    critic #{attempt_idx + 1}: [bold]{decision.action}[/bold] — {decision.reason[:80]}"
        )
        if decision.action == "null":

            # Sanity check: does the citation have ANY overlap with the chunks?
            # If so, the critic is being too conservative — downgrade instead of nulling.
            citation_tokens = set(
                t for t in (extraction.citation_text or "").lower().split()
                if len(t) > 3
            )
            chunk_text = " ".join(n.node.get_content() for n in nodes).lower()
            overlap = sum(1 for t in citation_tokens if t in chunk_text)
            overlap_ratio = overlap / max(len(citation_tokens), 1)

            if overlap_ratio >= 0.5 and extraction.value is not None:
                # Critic said null but there's real overlap — probably a paraphrase case.
                extraction = FieldExtraction(
                    value=extraction.value,
                    unit=extraction.unit,
                    citation_text=extraction.citation_text,
                    confidence="low",
                    notes=f"[critic null overruled, token overlap {overlap_ratio:.0%}] {decision.reason}",
                )
                break
            else:
                # Genuinely absent — proceed with null.
                extraction = FieldExtraction(
                    value=None, citation_text=None, confidence="low",
                    notes=f"[critic null after {attempts} attempt(s), overlap {overlap_ratio:.0%}] {decision.reason}",
                )
                verification = verify_citation(extraction, nodes)
                break

        '''if decision.action == "null":
            extraction = FieldExtraction(
                value=None, citation_text=None, confidence="low",
                notes=f"[critic null after {attempts} attempt(s)] {decision.reason}",
            )
            verification = verify_citation(extraction, nodes)
            break '''

        if decision.action == "accept":
            extraction = FieldExtraction(
                value=extraction.value,
                unit=extraction.unit,
                citation_text=extraction.citation_text,
                confidence=extraction.confidence,
                notes=f"[critic accepted paraphrased after {attempts} attempt(s)] {decision.reason}",
            )
            break  # keep failed verification but preserve the value

        if decision.action == "retry":
            if not decision.guidance:
                console.log("[yellow]critic said 'retry' but gave no guidance; stopping[/yellow]")
                break
            extraction = _retry_extraction(field, nodes, extraction, decision.guidance)
            verification = verify_citation(extraction, nodes)
            if verification.verified:
                extraction = FieldExtraction(
                    value=extraction.value,
                    unit=extraction.unit,
                    citation_text=extraction.citation_text,
                    confidence=extraction.confidence,
                    notes=f"[critic retry {attempts} succeeded] {extraction.notes or ''}".strip(),
                )
                break
            # else: loop and critic will review the new attempt
    else:
        # loop exhausted without breaking: still unverified → null it
        if not verification.verified:
            extraction = FieldExtraction(
                value=None, citation_text=None, confidence="low",
                notes=f"[critic exhausted {attempts} retries, nulled]",
            )
            verification = verify_citation(extraction, nodes)

    return extraction, verification, {"attempts": attempts, "decisions": decisions}