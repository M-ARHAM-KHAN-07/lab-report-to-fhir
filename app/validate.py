"""Step 2: check every transcribed row with deterministic rules.

Confidence comes from these checks, not from the model's opinion of itself. A row is sent to human
review when any check fails:
  unknown_test     the test name is not in the catalog (kept, never dropped)
  fuzzy_match      the name was matched approximately: a person should confirm the mapping
  unparsed_value   the value is not a number (or "<0.01"-style number)
  unknown_unit     the unit spelling is not recognised
  unit_mismatch    a known unit that does not fit this test (e.g. "%" for sodium)
  implausible      outside the physiological range for the test: almost surely misread or a typo
  flag_mismatch    the printed H/L flag contradicts the printed reference range
Report-level checks: missing name, date of birth or collection date, unreadable dates, and a date of
birth after the collection date.
"""
import re
from datetime import date, datetime

from app.catalog import TESTS, match_test, norm_unit

DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%d %b %Y", "%d-%b-%Y", "%b %d, %Y", "%d %B %Y", "%B %d, %Y", "%m-%d-%Y"]


def parse_date(text: str | None) -> str | None:
    """Printed date -> ISO date. Slashed dates are read as US (MM/DD/YYYY)."""
    if not text:
        return None
    t = " ".join(str(text).replace(".", "").split())
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(t, f).date().isoformat()
        except ValueError:
            pass
    return None


def parse_value(text) -> tuple[str | None, float | None]:
    """'132' -> (None, 132.0); '<0.01' -> ('<', 0.01); '1,200' -> (None, 1200.0); 'see note' -> (None, None)."""
    t = str(text or "").strip().replace(",", "").replace("≤", "<=").replace("≥", ">=")
    m = re.fullmatch(r"([<>]=?)?\s*(\d+(?:\.\d+)?)", t)
    if not m:
        return None, None
    return m.group(1), float(m.group(2))


def parse_range(text) -> tuple[float | None, float | None] | None:
    """'70-99' -> (70, 99); '<200' -> (None, 200); '>40' -> (40, None); unreadable -> None."""
    t = str(text or "").strip().replace("–", "-").replace("—", "-").replace(" ", "")
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)", t):
        return float(m.group(1)), float(m.group(2))
    if m := re.fullmatch(r"<=?(\d+(?:\.\d+)?)", t):
        return None, float(m.group(1))
    if m := re.fullmatch(r">=?(\d+(?:\.\d+)?)", t):
        return float(m.group(1)), None
    return None


def norm_flag(text) -> str:
    t = re.sub(r"[^A-Z]", "", str(text or "").upper())
    if t in ("H", "HH", "HI", "HIGH", "A"):
        return "H"
    if t in ("L", "LL", "LO", "LOW"):
        return "L"
    return ""


def compute_flag(value: float, rng: tuple | None) -> str | None:
    if rng is None:
        return None
    low, high = rng
    if low is not None and value < low:
        return "L"
    if high is not None and value > high:
        return "H"
    return ""


def sig_figs(text) -> int:
    """Significant figures of a printed number: '5.95' -> 3, '88' -> 2, '0.40' -> 2 (at least 2)."""
    digits = re.sub(r"[^0-9.]", "", str(text or "")).lstrip("0.").replace(".", "")
    return max(len(digits), 2)


def round_sig(x: float, sig: int) -> float:
    """Round to `sig` significant figures, so a converted value keeps the precision it was printed with."""
    if x == 0:
        return 0.0
    from math import floor, log10

    return round(x, sig - 1 - floor(log10(abs(x))))


ISSUE_TEXT = {
    "unknown_test": "Test not in the catalog: map it to a code or confirm as-is",
    "fuzzy_match": "Test name matched approximately: confirm the mapping",
    "unparsed_value": "Value is not a number",
    "unknown_unit": "Unit not recognised",
    "unit_mismatch": "Unit does not fit this test",
    "implausible": "Value outside the physiological range: likely misread or a typo",
    "flag_mismatch": "Printed flag contradicts the reference range",
    "missing_name": "Patient name missing",
    "missing_dob": "Date of birth missing",
    "missing_collected": "Collection date missing",
    "bad_date": "A date could not be read",
    "dob_after_collected": "Date of birth is after the collection date",
}


def issue(code: str, extra: str = "") -> dict:
    return {"code": code, "message": ISSUE_TEXT[code] + (f" ({extra})" if extra else "")}


def check_row(i: int, r: dict) -> dict:
    printed = {k: r.get(k) for k in ("name", "value", "unit", "reference_range", "flag")}
    key, how = match_test(printed["name"] or "")
    test = TESTS.get(key)
    comparator, value = parse_value(printed["value"])
    rng = parse_range(printed["reference_range"])
    unit = norm_unit(printed["unit"] or "")
    issues = []

    if key is None:
        issues.append(issue("unknown_test", printed["name"] or "blank"))
    elif how == "fuzzy":
        issues.append(issue("fuzzy_match", f'"{printed["name"]}" -> {test["display"]}'))
    if value is None:
        issues.append(issue("unparsed_value", repr(printed["value"])))

    factor = None
    if test:
        if unit is None:
            issues.append(issue("unknown_unit", printed["unit"] or "blank"))
        elif unit == test["unit"]:
            factor = 1.0
        elif unit in test["convert"]:
            factor = test["convert"][unit]
        else:
            issues.append(issue("unit_mismatch", f'{printed["unit"]} for {key}'))

    canonical = None
    if value is not None and factor is not None:
        canonical = value if factor == 1.0 else round_sig(value * factor, sig_figs(printed["value"]))
        lo, hi = test["plausible"]
        if not lo <= canonical <= hi:
            issues.append(issue("implausible", f"{canonical:g} {test['unit']}"))

    flag_printed = norm_flag(printed["flag"])
    flag_computed = compute_flag(value, rng) if value is not None else None
    if flag_computed is not None and flag_computed != flag_printed:
        issues.append(issue("flag_mismatch", f"printed '{flag_printed or 'none'}', range says '{flag_computed or 'normal'}'"))

    def conv(x):
        if x is None or factor is None:
            return None
        return x if factor == 1.0 else round_sig(x * factor, 3)

    return {
        "index": i, "printed": printed, "test": key, "match": how,
        "loinc": test["loinc"] if test else None, "display": test["display"] if test else None,
        "comparator": comparator, "value": value,
        "unit": unit or printed["unit"], "canonical_value": canonical,
        "canonical_unit": test["unit"] if test else None,
        "converted": factor not in (None, 1.0),
        "range": rng, "canonical_range": (conv(rng[0]), conv(rng[1])) if rng else None,
        "flag": flag_printed if flag_computed is None else flag_computed,
        "issues": issues, "status": "review" if issues else "ok",
    }


def validate(transcription: dict, confirmed: set[int] = frozenset()) -> dict:
    """Transcription -> checked rows + report-level issues. Rows in `confirmed` were approved by a reviewer."""
    p = transcription.get("patient") or {}
    rep = transcription.get("report") or {}
    report_issues = []

    dob, collected = parse_date(p.get("dob")), parse_date(rep.get("collected"))
    if not p.get("name"):
        report_issues.append(issue("missing_name"))
    if not p.get("dob"):
        report_issues.append(issue("missing_dob"))
    if not rep.get("collected"):
        report_issues.append(issue("missing_collected"))
    for label, raw, parsed in (("DOB", p.get("dob"), dob), ("collected", rep.get("collected"), collected)):
        if raw and not parsed:
            report_issues.append(issue("bad_date", f"{label}: {raw}"))
    if dob and collected and date.fromisoformat(dob) > date.fromisoformat(collected):
        report_issues.append(issue("dob_after_collected"))

    rows = [check_row(i, r) for i, r in enumerate(transcription.get("results") or [])]
    for r in rows:
        if r["status"] == "review" and r["index"] in confirmed:
            r["status"] = "confirmed"
    pending = sum(r["status"] == "review" for r in rows)
    return {
        "patient": {"name": p.get("name"), "dob": dob, "sex": p.get("sex"), "mrn": p.get("mrn")},
        "report": {"lab": rep.get("lab"), "collected": collected, "reported": parse_date(rep.get("reported")),
                   "ordering": rep.get("ordering")},
        "report_issues": report_issues,
        "rows": rows,
        "summary": {"rows": len(rows), "ok": sum(r["status"] == "ok" for r in rows), "review": pending,
                    "confirmed": sum(r["status"] == "confirmed" for r in rows),
                    "ready": pending == 0 and not report_issues},
    }
