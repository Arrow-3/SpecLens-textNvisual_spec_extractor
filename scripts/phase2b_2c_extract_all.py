"""Phase 2b/2c: family-aware extraction over all datasheets, with versioned storage."""
from __future__ import annotations
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rich.console import Console
from rich.table import Table

from datasheet_agent import config
from datasheet_agent.ingest import build_index_from_pdf, load_index
from datasheet_agent.classifier import classify_family
from datasheet_agent.extractor import extract_field
from datasheet_agent.verifier import verify_citation
from datasheet_agent.storage import make_run, save_extraction, PROMPT_VERSION, SCHEMA_VERSION
from datasheet_agent.critic import extract_with_critic

console = Console()


def build_run_config() -> dict:
    return {
        "llm": "llama3.1:8b",
        "embed_model": "nomic-embed-text",
        "chunk_size": getattr(config, "CHUNK_SIZE", 512),
        "chunk_overlap": getattr(config, "CHUNK_OVERLAP", 64),
        "top_k": getattr(config, "RETRIEVAL_TOP_K", 5), # was TOP_K
        "temperature": 0.0,
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "critic_enabled": getattr(config, "ENABLE_CRITIC", False),    # NEW
        "critic_max_retries": getattr(config, "CRITIC_MAX_RETRIES", 0),  # NEW
    }


def process_pdf(pdf_path: Path, run_id: str, run_dir: Path) -> None:
    console.rule(f"[bold cyan]{pdf_path.name}")

    index_name = pdf_path.stem
    persist_dir = config.INDEXES_DIR / index_name
    if persist_dir.exists():
        console.log("loading existing index")
        index = load_index(index_name)
    else:
        index = build_index_from_pdf(pdf_path, index_name)

    family = classify_family(index, pdf_path)
    console.log(f"extracting {len(family.fields)} fields for family [bold]{family.family}[/bold]")

    table = Table(show_lines=True)
    table.add_column("Field", style="bold")
    table.add_column("Value")
    table.add_column("Unit")
    table.add_column("Conf.")
    table.add_column("Verified", style="green")
    table.add_column("Citation", overflow="fold", max_width=45)

    rows = []
    verified_count = 0
    for field in family.fields:
        console.log(f"  extracting {field.name}...")
        extraction, nodes = extract_field(index, field)
        verification = verify_citation(extraction, nodes)

        # Phase 3: critic loop on failed verifications
        if config.ENABLE_CRITIC and not verification.verified and extraction.value is not None:
            extraction, verification, _critic_meta = extract_with_critic(
                field, extraction, nodes, verification
            )

        rows.append((field.name, extraction, verification))
        if verification.verified:
            verified_count += 1
            
        citation = extraction.citation_text or "—"
        if len(citation) > 100:
            citation = citation[:100] + "..."
        mark = "✓" if verification.verified else "✗"
        table.add_row(
            field.display_name,
            extraction.value or "—",
            extraction.unit or "",
            extraction.confidence,
            f"{mark} ({verification.match_score:.0%})",
            citation,
        )  

    '''for field in family.fields:
        console.log(f"  extracting {field.name}...")
        extraction, nodes = extract_field(index, field)
        verification = verify_citation(extraction, nodes)
        rows.append((field.name, extraction, verification))
        if verification.verified:
            verified_count += 1

        citation = extraction.citation_text or "—"
        if len(citation) > 100:
            citation = citation[:100] + "..."
        mark = "✓" if verification.verified else "✗"
        table.add_row(
            field.display_name,
            extraction.value or "—",
            extraction.unit or "",
            extraction.confidence,
            f"{mark} ({verification.match_score:.0%})",
            citation,
        ) '''

    console.print(table)
    console.log(f"[bold]verified: {verified_count}/{len(family.fields)} fields[/bold]")

    saved = save_extraction(run_id, run_dir, pdf_path, family, rows)
    console.log(f"saved → {saved}")


def main() -> None:
    pdfs = sorted(config.DATASHEETS_DIR.glob("*.pdf"))
    if not pdfs:
        console.print("[red]No PDFs in data/datasheets/[/red]")
        return

    run_id, run_dir = make_run(build_run_config())
    console.log(f"run [bold]{run_id}[/bold] · processing {len(pdfs)} datasheets")

    for pdf in pdfs:
        process_pdf(pdf, run_id, run_dir)

    console.log(f"[bold green]done[/bold green] · results in {run_dir}")


if __name__ == "__main__":
    main()