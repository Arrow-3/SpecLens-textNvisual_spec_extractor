"""Phase 5: score an extraction run against hand-verified ground truth."""
from __future__ import annotations
import csv
import json
import re
import sys
import unicodedata
from pathlib import Path

from rich.console import Console
from rich.table import Table

GT_DIR = Path("data/ground_truth")
EXTRACTIONS_DIR = Path("data/extractions")
EVAL_DIR = Path("data/eval")
BUCKETS = ("correct", "wrong", "missed", "correct_null")

console = Console()


def norm(s) -> str:
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s)).lower()
    s = (s.replace("…", "...").replace("−", "-").replace("–", "-")
          .replace("\u00a0", " ").replace("°", ""))
    s = re.sub(r"\s*(\.\.\.|to)\s*", "...", s)
    return re.sub(r"\s+", "", s)


def numbers(s) -> set[str]:
    return set(re.findall(r"-?\d+(?:\.\d+)?", norm(s).replace(",", ".")))


def is_empty(v) -> bool:
    return v is None or norm(v) in ("", "null", "none", "n/a", "-", "—")

import re

def _strip_number_commas(s: str) -> str:
    """80,000 → 80000, 1,000 → 1000."""
    return re.sub(r"(\d),(\d)", r"\1\2", s)


def _strip_parenthesised(s: str) -> str:
    """Remove '(air quality ISO...)' kind of qualifiers."""
    return re.sub(r"\s*\([^)]*\)", "", s).strip()


def matches(pred, truth) -> bool:
    """Lenient match: commas in numbers, multi-value, word order, qualifiers."""
    p_raw = _strip_number_commas(str(pred))
    t_raw = _strip_number_commas(str(truth))
    p = norm(p_raw)

    # 1. Any truth alternative contained in or containing prediction
    for alt in re.split(r"[|;/]", t_raw):
        a = norm(alt)
        if a and (a in p or p in a):
            return True

    # 2. Comma-separated multi-value: each truth item must appear in prediction
    truth_items = [v.strip() for v in t_raw.split(",") if v.strip()]
    if len(truth_items) >= 2:
        if all(norm(v) in p for v in truth_items):
            return True

    # 3. After stripping parenthesised qualifiers in both
    p_noq = norm(_strip_parenthesised(p_raw))
    t_noq = norm(_strip_parenthesised(t_raw))
    if t_noq and (t_noq in p_noq or p_noq in t_noq):
        return True

    # 4. Token-set equality (ignores word order)
    pt = set(re.findall(r"[a-z0-9]+", p_raw.lower()))
    tt = set(re.findall(r"[a-z0-9]+", t_raw.lower()))
    if tt and tt == pt:
        return True

    # 5. Number-set containment as final fallback
    pn, tn = numbers(p_raw), numbers(t_raw)
    return bool(pn) and pn <= tn

"""def matches(pred, truth) -> bool:
    # Lenient match: any alternative contained, or all predicted numbers in truth.
    p = norm(pred)
    for alt in re.split(r"[|;/]", str(truth)):
        a = norm(alt)
        if a and (a in p or p in a):
            return True
    pn, tn = numbers(pred), numbers(truth)
    return bool(pn) and pn <= tn """


def load_truth(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        value_col = "expected_value" if "expected_value" in reader.fieldnames else "value"
        return {
            row["field"].strip(): (row.get(value_col) or "").strip()
            for row in reader if row.get("field")
        }


def find_ground_truth(result: dict) -> Path | None:
    for name in (result["doc_id"], result["part_number"]):
        candidate = GT_DIR / f"{name}.csv"
        if candidate.exists():
            return candidate
    return None


def ratios(c: dict) -> tuple[float, float]:
    hit, wrong, missed = c["correct"], c["wrong"], c["missed"]
    precision = hit / (hit + wrong) if hit + wrong else 0.0
    recall = hit / (hit + missed) if hit + missed else 0.0
    return precision, recall


def latest_run() -> Path:
    runs = sorted(p for p in EXTRACTIONS_DIR.glob("run_*") if p.is_dir())
    if not runs:
        raise SystemExit("no runs found in data/extractions")
    return runs[-1]


def evaluate(run_dir: Path) -> None:
    console.rule(f"[bold cyan]evaluating {run_dir.name}")
    totals = dict.fromkeys(BUCKETS, 0)
    per_doc = {}

    for out_file in sorted(run_dir.glob("*.json")):
        if out_file.name == "run_manifest.json":
            continue
        result = json.loads(out_file.read_text(encoding="utf-8"))
        gt_file = find_ground_truth(result)
        if gt_file is None:
            console.log(f"[yellow]no ground truth for {result['doc_id']}, skipping[/yellow]")
            continue

        truth = load_truth(gt_file)
        pred = result["fields"]
        counts = dict.fromkeys(BUCKETS, 0)
        fields_report = {}

        table = Table(title=f"{result['doc_id']} · {result['family']}", show_lines=True)
        for col in ("Field", "Predicted", "Ground truth", "Bucket"):
            table.add_column(col, overflow="fold")

        for field, true_val in truth.items():
            p = pred.get(field, {}).get("value")
            if is_empty(true_val):
                bucket = "correct_null" if is_empty(p) else "wrong"
            elif is_empty(p):
                bucket = "missed"
            else:
                bucket = "correct" if matches(p, true_val) else "wrong"
            counts[bucket] += 1
            fields_report[field] = {"predicted": p, "truth": true_val, "bucket": bucket}
            table.add_row(field, str(p or "—"), true_val or "—", bucket)

        console.print(table)
        prec, rec = ratios(counts)
        console.log(f"{result['doc_id']}: precision {prec:.2f} · recall {rec:.2f} · {counts}")
        per_doc[result["doc_id"]] = {"counts": counts, "precision": prec, "recall": rec, "fields": fields_report}
        for k in BUCKETS:
            totals[k] += counts[k]

    prec, rec = ratios(totals)
    console.rule("overall")
    console.log(f"precision {prec:.2f} · recall {rec:.2f} · {totals}")

    report_dir = EVAL_DIR / run_dir.name
    report_dir.mkdir(parents=True, exist_ok=True)
    report = {"run_id": run_dir.name, "totals": totals, "precision": prec, "recall": rec, "per_doc": per_doc}
    (report_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    console.log(f"report → {report_dir / 'report.json'}")


if __name__ == "__main__":
    target = EXTRACTIONS_DIR / sys.argv[1] if len(sys.argv) > 1 else latest_run()
    evaluate(target)