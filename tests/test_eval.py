"""Evaluation: run the vision model on all 40 synthetic reports and compare with the ground truth.

Measures
  - transcription accuracy per field (value, unit, range, flag) and per image condition
  - patient/report fields (name, date of birth, MRN, collection date)
  - LOINC mapping accuracy
  - review: planted problems caught, false alarms on correct rows, and, most importantly,
    how many of the model's own misreads were caught by the checks vs slipped through silently

Model output (with its original timing) is cached in data/cache, so re-runs are free and repeatable.
Pass --fresh to call the model again.

Run:  python -m tests.test_eval [--fresh]
"""
import json
import sys
import time
from collections import defaultdict
from statistics import mean

from openai import RateLimitError

from app.catalog import norm_name, norm_unit
from app.config import ROOT, SAMPLES_DIR, TRUTH_DIR, VISION_MODEL
from app.extract import extract
from app.validate import norm_flag, parse_date, validate

DOCS = ROOT / "docs"


def same_unit(a, b) -> bool:
    a, b = (a or "").strip(), (b or "").strip()
    return a == b or (norm_unit(a) is not None and norm_unit(a) == norm_unit(b))


def align(truth_rows: list[dict], got_rows: list[dict]) -> list[tuple[int, int | None]]:
    """Pair each truth row with the extracted row of the same (normalised) name, in order."""
    used, pairs = set(), []
    for ti, t in enumerate(truth_rows):
        match = next((gi for gi, g in enumerate(got_rows)
                      if gi not in used and norm_name(g.get("name") or "") == norm_name(t["printed_name"])), None)
        if match is not None:
            used.add(match)
        pairs.append((ti, match))
    return pairs


def pct(a: int, b: int) -> float:
    return round(100 * a / b, 1) if b else 100.0


def main(fresh: bool = False) -> None:
    totals = defaultdict(int)
    by_cond = defaultdict(lambda: defaultdict(int))
    ms, tokens, misses = [], [], []

    for path in sorted(TRUTH_DIR.glob("*.json")):
        truth = json.loads(path.read_text())
        image = SAMPLES_DIR / truth["file"]
        for attempt in range(8):  # free tiers allow few output tokens per minute: wait and retry
            try:
                out = extract(image.read_bytes(), image.name, use_cache=not fresh)
                break
            except RateLimitError:
                print(f"  rate limited on {truth['id']}, waiting 30 s", flush=True)
                time.sleep(30)
        else:
            raise SystemExit("Still rate limited after 8 attempts")
        print(f"{truth['id']} {truth['condition']:5} {'cached' if out['metrics']['cached'] else str(out['metrics']['ms']) + ' ms'}", flush=True)
        ms.append(out["metrics"]["ms"])  # timing of the original model call, also kept in the cache
        tokens.append(out["metrics"]["tokens"])
        checked = validate(out)
        cond = truth["condition"]

        # Patient / report fields
        p, tp = out.get("patient") or {}, truth["patient"]
        for field, ok in [("name", (p.get("name") or "").strip() == tp["name"]),
                          ("dob", parse_date(p.get("dob")) == tp["dob"]),
                          ("mrn", (p.get("mrn") or "").strip() == tp["mrn"]),
                          ("collected", checked["report"]["collected"] == truth["collected"])]:
            totals[f"hdr_{field}"] += ok
        totals["reports"] += 1

        # Rows
        got = out.get("results") or []
        pairs = align(truth["results"], got)
        totals["rows"] += len(truth["results"])
        totals["extra_rows"] += len(got) - sum(g is not None for _, g in pairs)
        expected = {(e["row"], e["reason"]) for e in truth["expected_review"]}
        planted_rows = {e["row"] for e in truth["expected_review"]}
        for ti, gi in pairs:
            t = truth["results"][ti]
            c = by_cond[cond]
            c["rows"] += 1
            if gi is None:
                totals["missed_rows"] += 1
                misses.append(f'{truth["id"]}: missed row "{t["printed_name"]}"')
                continue
            g, row = got[gi], checked["rows"][gi]
            fields = {
                "value": str(g.get("value") or "").strip() == t["value"],
                "unit": same_unit(g.get("unit"), t["unit"]),
                "range": str(g.get("reference_range") or "").replace(" ", "") == t["range"].replace(" ", ""),
                "flag": norm_flag(g.get("flag")) == t["flag"],
            }
            for f, ok in fields.items():
                totals[f"f_{f}"] += ok
            correct = all(fields.values())
            totals["found"] += 1
            totals["row_correct"] += correct
            c["correct"] += correct
            totals["loinc_ok"] += row["test"] == t["key"]

            # Review analysis
            flagged = row["status"] == "review"
            if ti in planted_rows:
                totals["planted_rows"] += 1
                totals["planted_caught"] += any((ti, i["code"]) in expected for i in row["issues"])
            elif not correct:
                totals["misreads"] += 1
                totals["misreads_caught"] += flagged
                if not flagged:
                    bad = {k: (g.get({"range": "reference_range"}.get(k, k)), t[k]) for k, ok in fields.items() if not ok}
                    misses.append(f'{truth["id"]} ({cond}): silent misread "{t["printed_name"]}" got/truth {bad}')
            else:
                totals["clean_rows"] += 1
                totals["false_alarms"] += flagged
        if (None, "missing_dob") in expected:
            totals["planted_rows"] += 1
            totals["planted_caught"] += any(i["code"] == "missing_dob" for i in checked["report_issues"])

    n, f = totals["rows"], totals["found"]
    results = {
        "model": VISION_MODEL,
        "reports": totals["reports"],
        "rows": n,
        "row_recall": pct(f, n),
        "extra_rows": totals["extra_rows"],
        "row_fully_correct": pct(totals["row_correct"], f),
        "field_accuracy": {k: pct(totals[f"f_{k}"], f) for k in ("value", "unit", "range", "flag")},
        "header_accuracy": {k: pct(totals[f"hdr_{k}"], totals["reports"]) for k in ("name", "dob", "mrn", "collected")},
        "loinc_mapping": pct(totals["loinc_ok"], f),
        "by_condition": {k: {"rows": v["rows"], "fully_correct": pct(v["correct"], v["rows"])}
                         for k, v in sorted(by_cond.items())},
        "review": {
            "planted_problems": totals["planted_rows"],
            "planted_caught": totals["planted_caught"],
            "model_misreads": totals["misreads"],
            "misreads_caught": totals["misreads_caught"],
            "false_alarm_rate": pct(totals["false_alarms"], totals["clean_rows"]),
        },
        "avg_ms_per_report_incl_rate_limit_waits": round(mean(ms)),
        "avg_tokens_per_report": round(mean(tokens)),
    }
    DOCS.mkdir(exist_ok=True)
    (DOCS / "eval_results.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
    if misses:
        print("\nDetails:\n  " + "\n  ".join(misses))


if __name__ == "__main__":
    main(fresh="--fresh" in sys.argv)
