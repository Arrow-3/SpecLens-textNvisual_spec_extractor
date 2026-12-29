"""Stable IDs, run IDs, and versioned output storage."""
from __future__ import annotations
import hashlib, json, re
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = Path("data")
EXTRACTIONS_DIR = DATA_DIR / "extractions"

VENDOR = "sick"
PROMPT_VERSION = "extraction_prompt_v3"
SCHEMA_VERSION = "v1"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_doc_identity(pdf_path: Path) -> dict:
    """'DT80-311111_1118113_en.pdf' -> part, revision, language, doc_id."""
    parts = pdf_path.stem.split("_")
    part_number = parts[0]
    revision = parts[1] if len(parts) > 1 else "r0"
    language = parts[2] if len(parts) > 2 else "en"
    return {
        "vendor": VENDOR,
        "part_number": part_number,
        "revision": revision,
        "language": language,
        "doc_id": f"{VENDOR}_{part_number}_rev{revision}",
        "sha256": file_sha256(pdf_path),
    }


def make_run(config: dict) -> tuple[str, Path]:
    """Create a run ID from timestamp + config hash, write the manifest."""
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:4]
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    run_id = f"run_{ts}_{config_hash}"
    run_dir = EXTRACTIONS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=False)          # never overwrite
    manifest = {"run_id": run_id, "created_utc": ts, **config}
    (run_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return run_id, run_dir


def save_extraction(run_id: str, run_dir: Path, pdf_path: Path, family, rows) -> Path:
    """rows: list of (field_name, extraction, verification)."""
    identity = parse_doc_identity(pdf_path)
    out = {
        "run_id": run_id,
        **identity,
        "family": family.family,
        "schema_version": f"{family.family}_{SCHEMA_VERSION}",
        "prompt_version": PROMPT_VERSION,
        "fields": {
            name: {
                "value": ext.value,
                "unit": ext.unit,
                "citation": ext.citation_text,
                "confidence": ext.confidence,
                "verified": bool(getattr(ver, "verified", False)),
            }
            for name, ext, ver in rows
        },
    }
    path = run_dir / f"{identity['doc_id']}.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return path