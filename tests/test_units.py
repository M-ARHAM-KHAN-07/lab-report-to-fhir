"""Fast checks with no LLM calls: catalog mapping, parsing, validation rules and FHIR output.

Run:  python -m tests.test_units
"""
import json
from datetime import date

from fhir.resources.R4B.bundle import Bundle

from app.catalog import match_test, norm_unit
from app.config import TRUTH_DIR
from app.fhir import bundle
from app.synth import date_text
from app.validate import parse_date, parse_range, parse_value, validate

FAILS = []


def check(name: str, ok: bool, info: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {info}" if info else ""))
    if not ok:
        FAILS.append(name)


def as_printed(truth: dict) -> dict:
    """Ground truth -> what a perfect transcription of the printed report would be."""
    t, p = truth["template"], truth["patient"]
    return {
        "patient": {"name": p["name"], "dob": date_text(date.fromisoformat(p["dob"]), t) if p["dob"] else None,
                    "sex": p["sex"], "mrn": p["mrn"]},
        "report": {"lab": truth["lab"], "collected": date_text(date.fromisoformat(truth["collected"]), t),
                   "reported": date_text(date.fromisoformat(truth["reported"]), t), "ordering": truth["ordering"]},
        "results": [{"name": r["printed_name"], "value": r["value"], "unit": r["unit"],
                     "reference_range": r["range"], "flag": r["flag"] or None} for r in truth["results"]],
    }


def raised(checked: dict) -> list[tuple]:
    """Review items as (row, reason) pairs, comparable with the ground truth's expected_review."""
    items = [(None, i["code"]) for i in checked["report_issues"]]
    items += [(r["index"], i["code"]) for r in checked["rows"] for i in r["issues"]]
    return sorted(items, key=str)


def main() -> None:
    # --- Catalog mapping ---
    check("exact alias: 'Glucose, Fasting'", match_test("Glucose, Fasting") == ("glucose", "exact"))
    check("abbreviation: 'T BILI'", match_test("T BILI") == ("bilirubin", "exact"))
    check("punctuation ignored: 'ALT (SGPT)'", match_test("ALT (SGPT)") == ("alt", "exact"))
    check("fuzzy: 'Hemoglobin A1C %' style typo", match_test("Hemoglobn A1c") == ("hba1c", "fuzzy"))
    check("short names never fuzzy-matched", match_test("KK")[0] is None)
    check("unknown test stays unknown", match_test("Ferritin") == (None, "none"))
    check("unit spellings -> UCUM", [norm_unit(u) for u in ("mg/dl", "x10^3/uL", "uIU/mL", "mIU/L", "μmol/L")]
          == ["mg/dL", "10*3/uL", "uIU/mL", "m[IU]/L", "umol/L"])

    # --- Parsers ---
    check("dates in all three lab formats",
          [parse_date(x) for x in ("07/26/2026", "2026-07-26", "26 Jul 2026")] == ["2026-07-26"] * 3)
    check("values with comparators", [parse_value(x) for x in ("132", "<0.01", "1,200", "see note")]
          == [(None, 132.0), ("<", 0.01), (None, 1200.0), (None, None)])
    check("one- and two-sided ranges", [parse_range(x) for x in ("70-99", "<200", ">40", "3.5–5.1", "n/a")]
          == [(70, 99), (None, 200), (40, None), (3.5, 5.1), None])

    # --- Unit conversion to the canonical unit ---
    si = validate({"patient": {"name": "A B", "dob": "1990-01-01"}, "report": {"collected": "2026-01-02"},
                   "results": [{"name": "Glucose", "value": "5.5", "unit": "mmol/L", "reference_range": "3.9-5.5"},
                               {"name": "Creatinine", "value": "88", "unit": "umol/L", "reference_range": "53-115"}]})
    g, c = si["rows"]
    check("glucose mmol/L -> mg/dL", g["canonical_value"] == 99.0 and g["canonical_unit"] == "mg/dL", str(g["canonical_value"]))
    check("creatinine umol/L -> mg/dL", abs(c["canonical_value"] - 0.995) < 0.01, str(c["canonical_value"]))
    check("clean SI report needs no review", si["summary"]["ready"])

    # --- The validator raises exactly the planted problems, nothing else (all 40 reports) ---
    wrong, n_expected, n_rows = [], 0, 0
    for path in sorted(TRUTH_DIR.glob("*.json")):
        truth = json.loads(path.read_text())
        expected = sorted(((e["row"], e["reason"]) for e in truth["expected_review"]), key=str)
        got = raised(validate(as_printed(truth)))
        n_expected += len(expected)
        n_rows += len(truth["results"])
        if got != expected:
            wrong.append(f"{truth['id']}: expected {expected}, got {got}")
    check(f"perfect transcription: {n_expected} planted problems caught, 0 false alarms in {n_rows} rows",
          not wrong, "; ".join(wrong[:3]))

    # --- FHIR output ---
    truth = json.loads((TRUTH_DIR / "report-06.json").read_text())  # has an unknown test
    checked = validate(as_printed(truth))
    b = bundle(checked)
    try:
        Bundle.model_validate(b)
        check("Bundle passes FHIR schema validation (fhir.resources)", True)
    except Exception as e:  # noqa: BLE001
        check("Bundle passes FHIR schema validation (fhir.resources)", False, str(e)[:300])
    res = [e["resource"] for e in b["entry"]]
    report = next(r for r in res if r["resourceType"] == "DiagnosticReport")
    obs = [r for r in res if r["resourceType"] == "Observation"]
    check("report with a pending review stays preliminary", report["status"] == "preliminary")
    check("unknown test exported uncoded, as preliminary",
          any("coding" not in o["code"] and o["status"] == "preliminary" for o in obs))
    confirmed = validate(as_printed(truth), confirmed={r["index"] for r in checked["rows"] if r["status"] == "review"})
    check("after the reviewer confirms, the report is final", bundle(confirmed)["entry"][1]["resource"]["status"] == "final")
    check("same input -> same Bundle ids", bundle(checked) == b)

    print(f"\n{'All unit checks passed.' if not FAILS else f'{len(FAILS)} failed: {FAILS}'}")
    raise SystemExit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
