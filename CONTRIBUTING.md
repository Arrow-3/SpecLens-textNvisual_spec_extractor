# Contributing to SpecLens

Thanks for your interest. SpecLens is a local-first, retrieval-augmented extraction pipeline for industrial sensor datasheets. Contributions in any of these areas are welcome: new sensor families, improved retrieval heuristics, additional MCP tools, test coverage on edge cases, and documentation.

## Development setup

### Prerequisites

- Python 3.11
- [uv](https://docs.astral.sh/uv/) for dependency management
- [Ollama](https://ollama.com/) with `llama3.1:8b` and `nomic-embed-text` pulled
- Docker Desktop (optional, for the containerised runtime)
- At least one PDF datasheet in `data/datasheets/`

### Clone and install

```bash
git clone https://github.com/Arrow-3/datasheet-to-spec-agent.git
cd datasheet-to-spec-agent
uv sync
ollama pull llama3.1:8b
ollama pull nomic-embed-text
```

### Running the pipeline natively

```bash
# Full structured extraction over all datasheets in data/datasheets/
uv run python scripts/phase2b_2c_extract_all.py

# Score the latest run against ground-truth CSVs
uv run python scripts/phase5_evaluate.py
```

Each run writes a versioned JSON output to `data/extractions/<run_id>/` and an evaluation report to `data/eval/<run_id>/report.json`. Both are gitignored — they're runtime artefacts, not source.

### Running the pipeline in Docker

```bash
docker compose up -d --build
docker exec speclens uv run python scripts/phase2b_2c_extract_all.py
```

The container reaches your host's native Ollama via `host.docker.internal`.

### Running the MCP server

```bash
# Native
uv run python scripts/mcp_run.py

# Or via Docker (claim already running)
docker exec -i speclens uv run python scripts/mcp_run.py
```

Then configure Claude Desktop per `docs/mcp-setup.md`.

## Project layout

```
src/datasheet_agent/
├── config.py          # Global pipeline parameters
├── ingest.py          # PyMuPDF text extraction + LlamaIndex chunking
├── classifier.py      # Family classification from page 1 + retrieval
├── families.py        # YAML loader for family schemas
├── extractor.py       # Per-field retrieval + Llama 3.1 extraction
├── verifier.py        # Deterministic string-matching verification
├── critic.py          # Phase 3 critic LLM loop
├── storage.py         # Versioned run IDs, manifest, output JSON
├── llm.py             # Ollama client configuration
├── schema.py          # Pydantic DTOs
└── mcp_server.py      # MCP tools for Claude Desktop

scripts/
├── phase2b_2c_extract_all.py   # Batch extraction entry point
├── phase5_evaluate.py          # Ground-truth scoring entry point
└── mcp_run.py                  # MCP server launcher

config/families/        # YAML schemas per sensor family
data/
├── datasheets/         # Input PDFs (checked in for reproducibility)
├── ground_truth/       # Hand-verified CSVs
├── indexes/            # Built vector indexes (gitignored)
├── extractions/        # Run outputs (gitignored)
├── eval/               # Evaluation reports (gitignored)
└── mcp_audit.jsonl     # MCP tool-call audit log (gitignored)
```

## How to add a new sensor family

No code change required — add a YAML file under `config/families/`:

```yaml
# config/families/pressure.yaml
family: pressure
display_name: Pressure sensor
classifier_hints:
  - "pressure sensor"
  - "Drucksensor"
  - "process pressure"
fields:
  - name: measuring_range
    display_name: Measuring range
    unit: bar
    search_terms: ["measuring range", "pressure range", "Messbereich"]
  - name: accuracy
    display_name: Measurement accuracy
    unit: "%"
    search_terms: ["accuracy", "Genauigkeit"]
  # ...
```

The classifier picks up new families automatically via `families.load_non_generic_families()`. No restart needed for batch runs; for the MCP server, restart Claude Desktop so it re-reads the YAML.

## How to add a new MCP tool

Add a function with `@mcp.tool()` and `@audited` decorators in `src/datasheet_agent/mcp_server.py`. The docstring is read by MCP clients to decide when to call it — make it precise and include a "mandatory use policy" line for industrial deployments.

```python
@mcp.tool()
@audited
def my_new_tool(doc_id: str, extra_arg: str) -> dict:
    """One-sentence summary of what this tool does.

    **MANDATORY USE POLICY**: ALWAYS call this tool for <specific question type>.
    Do not answer from general knowledge if the tool returns null or unverified.

    Args:
        doc_id: ...
        extra_arg: ...
    """
    ...
```

## Style

- Format Python with `ruff` and type-check with `mypy` before committing.
- Keep public functions small and typed.
- Pydantic v2 for all data crossing boundaries (LLM output, tool returns, JSON storage).
- Audit-log every new MCP tool with the `@audited` decorator.

## Pull-request workflow

1. Fork the repo.
2. Create a branch from `master`: `git checkout -b feat/pressure-family`.
3. Make your change. Include a measurable result where applicable (e.g. "adds pressure family, F1 0.85 on 2 hand-verified test PDFs").
4. Update the README if you've added capability.
5. Open a PR. Describe what changed, why, and any tradeoffs.
6. CI must pass (unit tests, lint).

## Reporting issues

Use [GitHub Issues](../../issues). For reproducible bugs, include:

- Operating system and Python version
- Ollama version and loaded models
- Whether you're running natively or via Docker
- The exact command you ran
- Relevant lines from `data/mcp_audit.jsonl` or the terminal output

## Code of conduct

Be kind, specific, and direct. This project is small enough that a message in an issue reaches the maintainer directly.