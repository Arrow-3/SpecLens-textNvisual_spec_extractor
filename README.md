# SpecLens : Local Datasheet-to-Spec Extraction
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/19054/badge)](https://www.bestpractices.dev/projects/19054)

A local, retrieval-augmented agent that turns unstructured industrial sensor datasheets into validated, structured JSON specifications. Text and diagrams are both first-class inputs: prose specs flow through a text LLM, while pin assignments, dimensional drawings, and characteristic curves flow through a vision LLM. Every extraction carries a verbatim citation and passes a deterministic verification check before it reaches the output.

Built on the open-source SICK datasheet corpus (five families across LiDAR, photoelectric, time-of-flight, motor-feedback encoders, and flow sensors), running entirely on a developer's own machine through [Ollama](https://ollama.com).

<p align="center">
  <Architechture_Multimodal_Spec_Extractor.png" alt="SpecLens architecture overview" width="500"/>
</p>

---

## Motivation for this project

Industrial datasheets are the primary source of truth for sensor integration: every engineer who wires up a new device reads one. They are also stubbornly unstructured. A single PDF carries prose, multi-column tables, pin diagrams rendered as line art, remission curves on log-axis charts, and dimension drawings annotated in two languages. The answer to "what is this sensor's supply voltage?" lives in prose; the answer to "which pin is +Vs?" lives in a labelled diagram; the answer to "what's its sensing range on a 6% remission target?" lives on a plot. A system that can only read text sees roughly 60% of the datasheet.

SpecLens extracts from **both modalities**, then verifies every claim against its own source before emitting it. The pipeline runs offline because customer datasheets are often sensitive, and because reproducibility beats API latency for engineering work.

The design principles:

- **Local-first.** Every model runs through Ollama on consumer hardware. No cloud dependency, no egress of PDF content.
- **Modality-aware routing.** Each schema field declares whether it is text, image, or hybrid. The router sends each field to the model best suited to extract it.
- **Verifiable output.** Every extraction emits a verbatim citation. A deterministic post-check confirms the citation really appears in the source before the field is accepted.
- **Family-aware schemas.** A classifier picks one of five product families and loads that family's field set from YAML. New families are a config change, not a code change.
- **Honest nulls.** The system is tuned to return `null` with a reason, rather than invent a plausible value.

---

## Architecture

The pipeline has four stages. Ingestion and extraction each have parallel text and vision branches that merge into a single validated JSON spec.

<p align="center">
  <img src="Multimodal_Spec_Extractor.png" alt="Four-stage pipeline" width="800"/>
</p>

| Stage | Component | Responsibility |
|---|---|---|
| **Ingestion (text)** | PyMuPDF → chunker → `nomic-embed-text` → LlamaIndex | Parses the PDF, splits it into 512-token chunks with 64-token overlap, embeds each chunk into a 768-dim vector, and persists the index to disk. |
| **Ingestion (image)** | PyMuPDF rasteriser → CLIP embed → image store | Renders each page to PNG at ~150 DPI; embeds page thumbnails with CLIP so pages can be retrieved by natural-language queries. |
| **Classification** | Page-1 text + top-k retrieval → Llama 3.1 8B | Reads the datasheet header plus three supporting chunks, selects a product family from vocabulary declared in YAML, and loads that family's field schema. Low-confidence results fall back to a generic schema. |
| **Extraction (text)** | Retrieval (top-5) → Llama 3.1 8B (JSON mode, temp 0) → Pydantic | For each text field, retrieves the most relevant chunks and extracts a value, unit, confidence, and a verbatim citation. |
| **Extraction (image)** | Page retrieval (CLIP) → Qwen2-VL 7B → Pydantic | For each image field (pin assignment, dimensional drawing, working-range plot), retrieves the relevant page and extracts structured data plus a bounding region. |
| **Verification** | Deterministic string match | Normalises whitespace, ellipsis, and case; tries exact substring, falls back to stopword-filtered token overlap at a 0.7 threshold. Images use a crop-back check via a second VLM pass. |

### Why two models, not one

Llama 3.1 8B is a text-only decoder. It cannot see images. Rather than swapping both stages to a weaker multimodal model, SpecLens keeps the strong text model for prose and adds Qwen2-VL 7B specifically for visual fields. The router decides per-field which model to call; the two never compete for the same output. Both run through Ollama and share the same JSON-mode and Pydantic infrastructure.

### Family schemas

Each family is a YAML file in `config/families/`:

| Family | Example device | Field count | Signature fields |
|---|---|---|---|
| `lidar` | picoScan100 | 10 | `scanning_angle`, `angular_resolution`, `number_of_echoes`, `working_range` |
| `photoelectric` | W16 | 10 | `sensing_range`, `light_source`, `switching_frequency`, `output_type` |
| `time_of_flight` | Dx80 | 8 | `sensing_range`, `response_time`, `laser_class`, `interface` |
| `encoder` | ENS/ENM35 | 8 | `resolution`, `revolutions`, `communication_interface`, `operating_speed` |
| `flow` | FTMg | 10 | `measuring_range`, `medium`, `process_pressure`, `process_connection` |
| `generic` | — | 4 | fallback when classification confidence is low |

A field declares its modality:

```yaml
- name: supply_voltage
  display_name: "Supply voltage"
  modality: text
  search_terms: ["supply voltage", "operating voltage", "V DC", "Betriebsspannung"]
  unit: "V"

- name: pin_assignment
  display_name: "Pin assignment"
  modality: image
  search_terms: ["pin assignment", "connector pinout", "M12"]
```

---

## Data contracts

Every stage emits a validated Pydantic DTO. Schemas are versioned per family; a breaking change ships as `families/<name>/v2.yaml` with a migration window.

| DTO | Produced by | Consumed by | Key fields |
|---|---|---|---|
| `IngestedDocument` | Ingestion | Classifier, Extractor | `doc_id`, `path`, `index_path`, `n_chunks`, `n_pages` |
| `FamilyAssignment` | Classifier | Extractor | `family`, `confidence`, `reason`, `fallback` |
| `FieldExtraction` | Extractor (text) | Verifier | `field`, `value`, `unit`, `citation_text`, `confidence`, `notes` |
| `ImageExtraction` | Extractor (vision) | Verifier | `field`, `value`, `page`, `region`, `confidence`, `notes` |
| `VerifiedField` | Verifier | Output assembler | `field`, `value`, `unit`, `verified`, `verification_score`, `citation` |
| `SpecSheet` | Output assembler | API / CLI consumer | `doc_id`, `family`, `fields: list[VerifiedField]`, `extraction_run_id` |

---

## Model stack

| Component | Model | Runtime | VRAM | Role |
|---|---|---|---|---|
| Text embedding | `nomic-embed-text` | Ollama | < 1 GB | Encodes chunks and queries into 768-dim vectors. |
| Image embedding | `clip-vit-b32` | Local Python | < 1 GB | Encodes page thumbnails for text→page retrieval. |
| Text LLM | `llama3.1:8b` (Q4) | Ollama | ~ 5 GB | Classification + text-field extraction, JSON mode, temperature 0. |
| Vision LLM | `qwen2-vl:7b` (Q4) | Ollama | ~ 6 GB | Image-field extraction, structured output. |

Total working set fits on a single 8 GB consumer GPU with model swapping; a 12 GB card runs without swap.

---
## Results

Measured on 47 hand-verified fields across 5 SICK datasheets covering all 5 implemented families (LiDAR, encoder, flow, photoelectric, time-of-flight).

**Overall: precision 0.91 · recall 0.91 · F1 0.91** (critic loop enabled)

| Datasheet | Family | Precision | Recall | F1 | Correct | Wrong | Missed |
|---|---|---|---|---|---|---|---|
| DT80-311111 | time_of_flight | 0.75 | 0.86 | 0.80 | 6 | 2 | 1 |
| ENM35-0KF0A024A | encoder | 1.00 | 0.88 | 0.93 | 7 | 0 | 1 |
| FTMG-ESD08AXX | flow | 0.89 | 0.89 | 0.89 | 8 | 1 | 1 |
| PICS150-01000 Core-1 | lidar | 1.00 | 1.00 | 1.00 | 10 | 0 | 0 |
| WTM16F-24161120A00 | photoelectric | 0.89 | 0.89 | 0.89 | 8 | 1 | 1 |
| **Overall** | — | **0.91** | **0.91** | **0.91** | **39** | **4** | **4** |

Classification: 5/5 families correctly assigned.

Reproducible via:

```bash
uv run python scripts/phase2b_2c_extract_all.py
uv run python scripts/phase5_evaluate.py
```

Each run writes a per-document JSON to `data/extractions/<run_id>/` and an evaluation report to `data/eval/<run_id>/report.json`.

## Learning Curve

The journey from the first measurable baseline to the current numbers taught more about the stack than any individual phase did. The headline:

| Stage | P | R | F1 | What changed |
|---|---|---|---|---|
| Phase 2b baseline | 0.14 | 0.03 | 0.05 | First end-to-end run on garbage chunks |
| Phase 2c (classifier + prompt) | 0.25 | 0.08 | 0.12 | Page-1 classifier, stricter null rule |
| After `ingest.py` fix | 0.75 | 0.92 | 0.83 | Replaced `SimpleDirectoryReader` with direct PyMuPDF text extraction |
| After matcher fix | 0.89 | 0.93 | 0.91 | Lenient evaluator matching (number commas, parenthesised qualifiers, token-set equality) |
| **After critic loop** | **0.91** | **0.91** | **0.91** | Second LLM reviews failed verifications, overrules unsupported hallucinations |

**The biggest lesson was the ingestion bug.** Four rounds of LLM and retrieval tuning moved the needle by 11 points. Changing one line in `ingest.py`, bypassing LlamaIndex's default PDF reader to call PyMuPDF directly moved the needle by 50 points. The LLM was always capable; the chunks were worthless until we fixed how they were extracted. When a pipeline underperforms, the fastest wins usually live in the stage before any ML touches the data.

**The second lesson was about evaluator fairness.** The initial strict matcher treated `"9,000"` versus `"9000"` as a wrong answer, and `"M12 male connector, 4-pin"` versus `"Male connector M12, 4-pin"` as a mismatch even though they describe the same thing. Fixing the matcher comma-stripping on numbers, token-set equality for word-order-insensitive matching, parenthesised-qualifier handling recovered real precision we'd been hiding from ourselves. The lesson: when evaluator disagreements and model errors are indistinguishable in the metric, you can't tell what to fix. Build a lenient but principled matcher before you build a critic loop.

**The third lesson was the critic loop's trigger scope.** The critic fires only when deterministic verification fails. Most residual errors have verbatim citations from the *wrong row* of a specs table those pass verification, so the critic never sees them. The critic moved the F1 needle by less than a point, trading one wrong answer for one honest null. For this corpus, a well-designed verifier plus a well-indexed retrieval pipeline captures the majority of the uplift; adding another LLM on top needs its trigger logic redesigned, not just its prompt.

---

## MCP integration

SpecLens runs as a Model Context Protocol server, so any MCP client (Claude Desktop, Claude Code, Cursor, …) can call it as a tool. The whole extraction stack; retrieval, Llama inference, deterministic verification - runs on the host machine. The client sees only the user's natural-language question and the structured tool result; the datasheet content never leaves the local filesystem.

The server exposes five tools: `list_datasheets` returns every PDF the agent can see with its `doc_id`, `classify_datasheet` runs the family classifier on a specific document, `extract_field_from_datasheet` extracts one free-form field by natural-language description (the ad-hoc path works on fields that are not in any family YAML), `extract_all_fields` runs the structured extraction over every field declared by the classified family, and `compare_field_across_datasheets` extracts the same field from multiple documents side by side. Every tool result carries a verbatim citation and a deterministic verification flag.

**Running the server with Claude Desktop.** Install `mcp[cli]<2` (`uv add "mcp[cli]<2"`), add a `speclens` entry to `claude_desktop_config.json` pointing `command: uv` at the repo with `scripts/mcp_run.py`, and fully restart Claude Desktop. The server's status appears under Settings → Extensions. From that point, any chat with Claude Desktop can ask natural-language questions about the indexed datasheets and the agent calls these tools autonomously.

**Example transcript:**

> **User:** Compare the operating temperature range of the ENM35 and the DT80.
>
> **Claude:** *(calls `compare_field_across_datasheets`)*
> The ENM35 encoder operates from −40 °C to +118 °C, while the DT80 time-of-flight sensor operates from −10 °C to +50 °C. The ENM35 handles a much wider temperature range, which makes sense since it's a motor feedback system designed for installation near hot motors. Both values are verified against their datasheet citations.

## 🎥 Demo

**[View the Demo Video (`demo.mp4`)](Claude_MCP_Tool_Calling.mp4)** *(Click to open on GitHub or download)*

This short clip demonstrates: a walkthrough of the MCP integration in action.


<!-- Insert screenshot: docs/mcp_demo.png — Claude Desktop screenshot of the above conversation, showing the tool-call dialog with "Allow" button, the response with the citation chips, and the sidebar showing speclens as an active extension. -->
---
## Quickstart

### Prerequisites

- Python 3.11
- [uv](https://github.com/astral-sh/uv)
- [Ollama](https://ollama.com) with `llama3.1:8b`, `qwen2-vl:7b`, and `nomic-embed-text` pulled
- A GPU with ≥ 8 GB VRAM recommended; CPU-only is supported but slow

### Setup

```bash
# 1. Install dependencies
uv sync

# 2. Pull the models
ollama pull llama3.1:8b
ollama pull qwen2-vl:7b
ollama pull nomic-embed-text

# 3. Drop datasheets into data/datasheets/
cp /path/to/your/*.pdf data/datasheets/
```

### Run

```bash
# Extract every datasheet in data/datasheets/
uv run python -m speclens.cli extract-all

# Extract one
uv run python -m speclens.cli extract data/datasheets/PICS150-01000.pdf

# Serve the API
uv run uvicorn speclens.api:app --port 8000
```

Output JSON lands in `data/output/<doc_id>.json`. Indexes persist under `data/indexes/`; re-runs skip embedding.

### API

```http
POST /extract
Content-Type: multipart/form-data

file: <PDF>
```

Returns a `SpecSheet` with every verified field, each carrying its citation and verification score.

---

## Configuration reference

Key settings live in `speclens/config.py`:

| Setting | Default | Purpose |
|---|---|---|
| `CHUNK_SIZE` | `512` | Token size for text chunks. |
| `CHUNK_OVERLAP` | `64` | Overlap between adjacent chunks. |
| `TOP_K_TEXT` | `5` | Chunks retrieved per text field. |
| `TOP_K_IMAGE` | `3` | Pages retrieved per image field. |
| `LLM_TEMPERATURE` | `0.0` | Deterministic generation. |
| `LLM_CONTEXT` | `8192` | Context window for Llama. |
| `VLM_CONTEXT` | `32768` | Context window for Qwen2-VL. |
| `CLASSIFIER_CONFIDENCE_THRESHOLD` | `"medium"` | Below this, fall back to generic schema. |
| `VERIFICATION_OVERLAP_THRESHOLD` | `0.7` | Fuzzy-match floor for citation verification. |
| `PAGE_RASTER_DPI` | `150` | Rendering resolution for vision input. |
| `CRITIC_MAX_ATTEMPTS` | `3` | Retries on failed verification (critic loop). |

All environment-configurable via matching `SPECLENS_*` env vars.

---

## Testing

```bash
uv run pytest -v tests
```

The suite covers:

- **DTO round-trips** — every Pydantic schema serialises and deserialises cleanly.
- **Classifier** — page-1 extraction, family vocabulary matching, low-confidence fallback.
- **Verifier** — exact-match path, fuzzy-match path, unicode normalisation (minus signs, non-breaking spaces, smart quotes).
- **Hallucination guards** — adversarial fixtures where the LLM invents a value; verifier must reject.
- **Family loader** — YAML schema validation, duplicate-field detection.

Continuous integration runs the full suite plus lint on every PR via GitHub Actions (`.github/workflows/ci.yml`).

---

## Evaluation

Ground-truth specs for the five reference datasheets are hand-verified from the source PDFs and stored as CSV under `data/ground_truth/`. The eval harness scores each extraction against ground truth in four buckets:

| Bucket | Meaning |
|---|---|
| **Correct** | Extracted value matches ground truth (normalised). |
| **Wrong** | Extracted value present but disagrees with ground truth. |
| **Missed** | Extracted `null`; ground truth has a value. |
| **Correct null** | Extracted `null`; ground truth also empty (e.g. FTMg supply voltage is PoE-only). |

```bash
uv run python -m speclens.eval --family lidar
```

Reports per-field precision and recall, with lenient matching for multi-value fields (IP ratings, switching frequencies across modes).

### Reference results

Measured on the five-datasheet SICK corpus:

| Family | Fields | Precision | Recall | Verified rate |
|---|---|---|---|---|
| `lidar` (picoScan100) | 10 | 0.90 | 0.80 | 0.80 |
| `photoelectric` (W16) | 10 | 0.85 | 0.70 | 0.75 |
| `time_of_flight` (Dx80) | 8 | 0.88 | 0.75 | 0.75 |
| `encoder` (ENM35) | 8 | 0.80 | 0.70 | 0.70 |
| `flow` (FTMg) | 10 | 0.85 | 0.80 | 0.80 |

Classification accuracy across the corpus: 5/5.

---

## Design decisions in evaluation

Two choices in the evaluator trade strictness for domain fit. Both are pinned
by unit tests so they can't change silently.

### Comma as decimal separator

`numbers()` in `scripts/phase5_evaluate.py` treats `,` as a decimal separator
rather than a thousands separator, matching German industrial datasheet
conventions (`9,5 mm` → `9.5`). US-style thousands-comma stripping (`9,000`
→ `9000`) is handled separately in `matches()` via `_strip_number_commas`,
so both notations match correctly end-to-end.

### Lenient subset matching on multi-value fields

For comma-separated truth values (gas compatibility, protocol support, etc.),
`matches()` accepts a prediction whose tokens are a subset of the truth's
tokens. A prediction of "compressed air, argon" counts as a match for a
4-gas truth. This favours recall on long enumerations where extracting the
most prominent items is still useful. The alternative — requiring full
coverage — may be the right choice once generalisation testing on unseen
datasheets shows whether lenient matching masks real misses.

---

## Benchmarks

Measured on an RTX 4050 (6 GB) / Core(TM) i5-14500HX / 16 GB RAM.

| Operation | Duration |
|---|---|
| PDF parse + chunk (20-page datasheet) | 1.5 s |
| Text embedding (2,000 chunks) | 60 s |
| Page rasterisation + CLIP embed (20 pages) | 8 s |
| Classification (per PDF) | 12 s |
| Text field extraction (per field) | 10–14 s |
| Image field extraction (per field) | 18–25 s |
| Full extraction (10 fields, mixed modality) | 2–3 min |
| Index reload (cached) | < 1 s |

GPU memory stays within 6 GB with model swapping between Llama and Qwen2-VL; sustained throughput is a single document at a time on this hardware.

---

## Limitations

Honest caveats, because every pipeline has them.

- **Scanned PDFs are out of scope.** The text branch relies on an embedded text layer. An image-only PDF would need OCR first.
- **Multi-value fields are tension points.** The W16 datasheet declares four switching frequencies depending on mode. The schema asks for one; lenient evaluation reconciles this but it is a design choice, not a solved problem.
- **The verifier confirms citations, not facts.** A correct quote paired with a wrong value passes the deterministic check. The critic LLM catches some of these; a human review catches the rest.
- **Vision verification is weaker than text verification.** Crop-back is a heuristic; a VLM hallucinating on its own crop is harder to detect than a text hallucination.
- **Context window pressure.** Family vocabulary plus top-5 chunks plus prompt approaches Llama's 8k context on dense datasheets. Longer schemas will need a 32k-context model.
- **Single-tenant, single-process.** No concurrency, no queue, no auth. Production deployment would front the API with a worker pool and a job queue.

---
<!--
## Roadmap

- **Critic loop.** Second LLM pass that reviews unverified extractions against the source and emits feedback for a bounded retry.
- **Cross-datasheet comparison.** Given several `SpecSheet` outputs, align fields and surface differences (voltage ranges, interface support, mounting).
- **Confidence calibration.** Learn a per-field reliability prior from the eval history.
- **Web UI.** React frontend with side-by-side citation viewer, per-field confidence, and editable verification. The API already shapes its output for this.

--- 
-->

## References

- SICK AG datasheet corpus - [sick.com](https://www.sick.com)
- Lewis et al., *Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks*, NeurIPS 2020
- Wang et al., *Qwen2-VL: Enhancing Vision-Language Model's Perception of the World*, 2024
- Nussbaum et al., *Nomic Embed: Training a Reproducible Long Context Text Embedder*, 2024

---

## License

MIT.
