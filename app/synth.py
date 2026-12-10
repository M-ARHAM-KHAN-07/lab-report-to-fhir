"""Generate synthetic lab reports (images) plus the ground truth for each one.

Three fictional labs print the same tests differently:
  A  Riverside Diagnostics    full test names, US units, flag in its own column, MM/DD/YYYY dates
  B  Northgate Clinical Labs  abbreviations (GLU, BUN, WBC), flag printed next to the value, ISO dates
  C  Cedar Valley Pathology   SI units (mmol/L, umol/L, g/L, 10^9/L), "12 Jun 2026" dates

Each image is then left clean, made to look scanned (tilt, blur, JPEG) or faxed (grayscale, low
resolution, noise). Some reports carry deliberate problems that the validator must send to review:
a printed flag that contradicts the range, a test the catalog does not know, an implausible value
(a misplaced decimal point) and a missing date of birth.

Everything here is fictional. Run:  python -m app.synth
"""
import json
import random
from datetime import date, timedelta

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.config import DATA_DIR, SAMPLES_DIR, TRUTH_DIR

N_REPORTS = 40
W, H = 1275, 1650  # US Letter at 150 dpi

# key: (US low, US high, US decimals, SI unit, SI factor (US = SI * factor), SI decimals)
# low/high None means a one-sided range ("<200" or ">40").
RANGES = {
    "glucose": (70, 99, 0, "mmol/L", 18.016, 1), "hba1c": (4.0, 5.6, 1, None, None, None),
    "creatinine": (0.6, 1.3, 2, "umol/L", 1 / 88.42, 0), "bun": (7, 20, 0, None, None, None),
    "sodium": (135, 145, 0, None, None, None), "potassium": (3.5, 5.1, 1, None, None, None),
    "chloride": (98, 107, 0, None, None, None), "co2": (22, 29, 0, None, None, None),
    "calcium": (8.6, 10.3, 1, "mmol/L", 4.008, 2), "albumin": (3.5, 5.0, 1, "g/L", 0.1, 0),
    "alt": (7, 56, 0, None, None, None), "ast": (10, 40, 0, None, None, None),
    "bilirubin": (0.1, 1.2, 1, "umol/L", 1 / 17.1, 0),
    "cholesterol": (None, 200, 0, "mmol/L", 38.67, 2), "hdl": (40, None, 0, "mmol/L", 38.67, 2),
    "ldl": (None, 100, 0, "mmol/L", 38.67, 2), "triglycerides": (None, 150, 0, "mmol/L", 88.57, 2),
    "tsh": (0.4, 4.0, 2, None, None, None), "wbc": (4.5, 11.0, 1, "10^9/L", 1.0, 1),
    "rbc": (4.5, 5.9, 2, "10^12/L", 1.0, 2), "hemoglobin": (13.5, 17.5, 1, "g/L", 0.1, 0),
    "hematocrit": (41, 53, 1, None, None, None), "platelets": (150, 400, 0, "10^9/L", 1.0, 0),
}
US_UNIT = {"glucose": "mg/dL", "hba1c": "%", "creatinine": "mg/dL", "bun": "mg/dL", "sodium": "mmol/L",
           "potassium": "mmol/L", "chloride": "mmol/L", "co2": "mmol/L", "calcium": "mg/dL", "albumin": "g/dL",
           "alt": "U/L", "ast": "U/L", "bilirubin": "mg/dL", "cholesterol": "mg/dL", "hdl": "mg/dL",
           "ldl": "mg/dL", "triglycerides": "mg/dL", "tsh": "uIU/mL", "wbc": "x10^3/uL", "rbc": "x10^6/uL",
           "hemoglobin": "g/dL", "hematocrit": "%", "platelets": "x10^3/uL"}
FULL = {"glucose": "Glucose, Fasting", "hba1c": "Hemoglobin A1c", "creatinine": "Creatinine",
        "bun": "Urea Nitrogen (BUN)", "sodium": "Sodium", "potassium": "Potassium", "chloride": "Chloride",
        "co2": "Carbon Dioxide, Total", "calcium": "Calcium", "albumin": "Albumin", "alt": "ALT (SGPT)",
        "ast": "AST (SGOT)", "bilirubin": "Bilirubin, Total", "cholesterol": "Cholesterol, Total",
        "hdl": "HDL Cholesterol", "ldl": "LDL Cholesterol (calc)", "triglycerides": "Triglycerides",
        "tsh": "TSH", "wbc": "White Blood Cells", "rbc": "Red Blood Cells", "hemoglobin": "Hemoglobin",
        "hematocrit": "Hematocrit", "platelets": "Platelet Count"}
ABBR = {"glucose": "GLU", "hba1c": "HbA1c", "creatinine": "CREAT", "bun": "BUN", "sodium": "NA",
        "potassium": "K", "chloride": "CL", "co2": "CO2", "calcium": "CA", "albumin": "ALB", "alt": "ALT",
        "ast": "AST", "bilirubin": "T BILI", "cholesterol": "CHOL", "hdl": "HDL-C", "ldl": "LDL-C",
        "triglycerides": "TRIG", "tsh": "TSH", "wbc": "WBC", "rbc": "RBC", "hemoglobin": "HGB",
        "hematocrit": "HCT", "platelets": "PLT"}
PANELS = {
    "Complete Blood Count": ["wbc", "rbc", "hemoglobin", "hematocrit", "platelets"],
    "Basic Metabolic Panel": ["glucose", "bun", "creatinine", "sodium", "potassium", "chloride", "co2", "calcium"],
    "Hepatic Function Panel": ["albumin", "alt", "ast", "bilirubin"],
    "Lipid Panel": ["cholesterol", "hdl", "ldl", "triglycerides"],
    "Hemoglobin A1c": ["hba1c"],
    "Thyroid Stimulating Hormone": ["tsh"],
}
# Tests the catalog deliberately does not know: they must go to review, never be dropped.
UNKNOWN = [("Ferritin", "85", "ng/mL", "30-400"), ("Vitamin B12", "412", "pg/mL", "200-900"),
           ("Magnesium", "2.1", "mg/dL", "1.7-2.2"), ("Uric Acid", "6.2", "mg/dL", "3.4-7.0")]

LABS = {
    "A": ("RIVERSIDE DIAGNOSTICS", "4120 Mission Blvd, Riverside, CA 92501  ·  (951) 555-0190", (30, 64, 110)),
    "B": ("Northgate Clinical Labs", "88 Northgate Ave, Suite 200, Corona, CA 92879  ·  (951) 555-0147", (20, 20, 20)),
    "C": ("Cedar Valley Pathology", "17 Cedar Valley Rd, Redlands, CA 92373  ·  (909) 555-0163", (12, 90, 72)),
}
FIRST = ["Maria", "James", "Aisha", "Omar", "Grace", "Daniel", "Sofia", "Lucas", "Hannah", "Ethan", "Priya",
         "Mateo", "Chloe", "Noah", "Leila", "Samuel"]
LAST = ["Rivera", "Thompson", "Nguyen", "Patel", "Okafor", "Hughes", "Castillo", "Brennan", "Kowalski", "Reyes",
        "Sharma", "Delgado", "Fischer", "Mensah", "Haddad", "Larsen"]
DOCTORS = ["Dr. Helen Park, MD", "Dr. Marcus Bell, DO", "Dr. Ana Ruiz, MD", "Dr. Kevin Osei, MD"]
FOOTER = "SYNTHETIC REPORT generated for software testing. Fictional patient. Not real medical data."

FONT_DIR = "C:/Windows/Fonts/"


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_DIR + name, size)


def fmt(x: float, decimals: int) -> str:
    return f"{x:.{decimals}f}"


def range_text(low, high, d) -> str:
    if low is None:
        return f"<{fmt(high, d)}"
    if high is None:
        return f">{fmt(low, d)}"
    return f"{fmt(low, d)}-{fmt(high, d)}"


def flag_for(value: float, low, high) -> str:
    if low is not None and value < low:
        return "L"
    if high is not None and value > high:
        return "H"
    return ""


def make_value(rng: random.Random, key: str) -> float:
    """A US-unit value: mostly normal, sometimes out of range."""
    low, high, d, *_ = RANGES[key]
    lo = low if low is not None else high * 0.55
    hi = high if high is not None else low * 1.8
    span = hi - lo
    r = rng.random()
    if r < 0.15 and low is not None:
        v = lo - rng.uniform(0.05, 0.3) * min(span, lo * 0.5)
    elif r < 0.35:
        v = hi + rng.uniform(0.05, 0.5) * span
    else:
        v = rng.uniform(lo + 0.1 * span, hi - 0.1 * span)
    return max(round(v, d), 10 ** -d)


def date_text(d: date, template: str) -> str:
    return {"A": d.strftime("%m/%d/%Y"), "B": d.isoformat(), "C": d.strftime("%d %b %Y")}[template]


def build_rows(rng: random.Random, template: str, panels: list[str]) -> list[dict]:
    """Rows as printed on the report, grouped by panel."""
    rows = []
    for panel in panels:
        for key in PANELS[panel]:
            low, high, d, si_unit, factor, si_d = RANGES[key]
            us = make_value(rng, key)
            if template == "C" and si_unit:
                value, unit = us / factor, si_unit
                lo = None if low is None else low / factor
                hi = None if high is None else high / factor
                value, lo, hi, dec = round(value, si_d), lo and round(lo, si_d), hi and round(hi, si_d), si_d
            else:
                value, unit, lo, hi, dec = us, US_UNIT[key], low, high, d
            if template == "C" and key == "tsh":
                unit = "mIU/L"
            printed = ABBR[key] if template == "B" else FULL[key]
            rows.append(dict(panel=panel, printed_name=printed, key=key, value=fmt(value, dec), unit=unit,
                             range=range_text(lo, hi, dec), flag=flag_for(value, lo, hi)))
    return rows


def plant_traps(rng: random.Random, i: int, rows: list[dict], patient: dict) -> list[dict]:
    """Deliberate problems on some reports. Returns the review items the validator is expected to raise."""
    expected = []
    if i % 10 == 3:  # printed flag contradicts the range (lab forgot to flag a high value)
        for n, r in enumerate(rows):
            if r["flag"] == "H":
                r["flag"] = ""
                expected.append({"row": n, "reason": "flag_mismatch"})
                break
    if i % 10 == 6:  # a test that is not in the catalog
        name, value, unit, rng_text = UNKNOWN[(i // 10) % len(UNKNOWN)]
        rows.append(dict(panel="Additional Tests", printed_name=name, key=None, value=value, unit=unit,
                         range=rng_text, flag=""))
        expected.append({"row": len(rows) - 1, "reason": "unknown_test"})
    if i % 10 == 8:  # misplaced decimal point: physiologically impossible value
        for n, r in enumerate(rows):
            if r["key"] in ("potassium", "hemoglobin", "creatinine", "calcium") and "." in r["value"]:
                r["value"] = r["value"].replace(".", "")
                r["flag"] = "H"
                expected.append({"row": n, "reason": "implausible"})
                break
    if i % 20 == 11:  # date of birth missing on the report
        patient["dob"] = None
        expected.append({"row": None, "reason": "missing_dob"})
    if i % 10 == 5:  # a "less than" result, valid but harder to read (no review expected)
        for r in rows:
            if r["key"] == "tsh":
                r["value"], r["flag"] = "<0.01", "L"
    return expected


def draw_report(t: dict) -> Image.Image:
    template = t["template"]
    lab, address, color = LABS[template]
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    serif = template == "C"
    big = font("georgiab.ttf" if serif else "arialbd.ttf", 40)
    bold = font("georgiab.ttf" if serif else "arialbd.ttf", 22)
    reg = font("georgia.ttf" if serif else "arial.ttf", 21)
    small = font("arial.ttf", 17)
    mono = font("consola.ttf", 21) if template == "B" else reg

    # Header
    if template == "A":
        d.rectangle([0, 0, W, 120], fill=color)
        d.text((60, 28), lab, font=big, fill="white")
        d.text((60, 80), address, font=small, fill=(220, 230, 245))
        y = 150
    else:
        d.text((60, 40), lab, font=big, fill=color)
        d.text((60, 92), address, font=small, fill=(90, 90, 90))
        d.line([60, 128, W - 60, 128], fill=color, width=3)
        y = 150
    d.text((W - 60, y), "LABORATORY REPORT", font=bold, fill=color, anchor="ra")

    # Patient block
    p = t["patient"]
    dob = date_text(date.fromisoformat(p["dob"]), template) if p["dob"] else ""
    left = [("Patient", p["name"]), ("DOB", dob), ("Sex", p["sex"]), ("MRN", p["mrn"])]
    right = [("Collected", date_text(date.fromisoformat(t["collected"]), template)),
             ("Reported", date_text(date.fromisoformat(t["reported"]), template)),
             ("Ordering", t["ordering"]), ("Accession", t["accession"])]
    y += 50
    for n, ((k1, v1), (k2, v2)) in enumerate(zip(left, right)):
        yy = y + n * 34
        d.text((60, yy), f"{k1}:", font=bold, fill=(60, 60, 60))
        d.text((200, yy), v1, font=reg, fill="black")
        d.text((680, yy), f"{k2}:", font=bold, fill=(60, 60, 60))
        d.text((830, yy), v2, font=reg, fill="black")
    y += 4 * 34 + 30

    # Results table
    if template == "A":
        cols = [("Test", 60), ("Result", 520), ("Flag", 680), ("Units", 770), ("Reference Range", 960)]
    elif template == "B":
        cols = [("TEST", 60), ("RESULT", 360), ("UNITS", 620), ("REF. INTERVAL", 860)]
    else:
        cols = [("Analyte", 60), ("Value", 500), ("Unit", 650), ("Reference", 840), ("Flag", 1100)]
    panel = None
    for r in t["results"]:
        if r["panel"] != panel:
            panel = r["panel"]
            y += 14
            d.text((60, y), panel.upper() if template == "B" else panel, font=bold, fill=color)
            y += 36
            d.line([60, y, W - 60, y], fill=(170, 170, 170), width=1)
            for name, x in cols:
                d.text((x, y + 6), name, font=small, fill=(90, 90, 90))
            y += 34
            d.line([60, y, W - 60, y], fill=(170, 170, 170), width=1)
            y += 8
        flagged = r["flag"] != ""
        val_font = font("consolab.ttf", 21) if template == "B" and flagged else (bold if flagged else mono)
        if template == "A":
            cells = [r["printed_name"], r["value"], r["flag"], r["unit"], r["range"]]
        elif template == "B":
            cells = [r["printed_name"], f'{r["value"]} {r["flag"]}'.strip(), r["unit"], r["range"]]
        else:
            cells = [r["printed_name"], r["value"], r["unit"], r["range"], r["flag"]]
        for (name, x), text in zip(cols, cells):
            is_val = name.lower() in ("result", "value")
            d.text((x, y), text, font=val_font if is_val else (mono if template == "B" else reg), fill="black")
        y += 33

    # Footer
    d.line([60, H - 120, W - 60, H - 120], fill=(200, 200, 200), width=1)
    d.text((60, H - 105), "Reference ranges are lab-specific. H = high, L = low.", font=small, fill=(90, 90, 90))
    d.text((60, H - 75), FOOTER, font=small, fill=(170, 40, 40))
    return im


def degrade(im: Image.Image, condition: str, rng: random.Random) -> Image.Image:
    if condition == "scan":
        im = im.rotate(rng.uniform(-1.6, 1.6), resample=Image.BICUBIC, expand=False, fillcolor=(250, 249, 245))
        im = im.filter(ImageFilter.GaussianBlur(0.8))
        tint = Image.new("RGB", im.size, (246, 243, 236))
        im = Image.blend(im, tint, 0.12)
    elif condition == "fax":
        im = im.convert("L").resize((W * 2 // 3, H * 2 // 3), Image.BILINEAR)
        noise = Image.effect_noise(im.size, 28)
        im = Image.blend(im, noise, 0.12).point(lambda v: 255 if v > 150 else 0).convert("RGB")
        im = im.rotate(rng.uniform(-0.8, 0.8), fillcolor="white")
    return im


def main() -> None:
    rng = random.Random(7)
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    TRUTH_DIR.mkdir(parents=True, exist_ok=True)
    for old in list(SAMPLES_DIR.iterdir()) + list(TRUTH_DIR.iterdir()):
        old.unlink()
    for i in range(1, N_REPORTS + 1):
        template = "ABC"[i % 3]
        condition = "clean" if i % 5 in (0, 1) else ("scan" if i % 5 in (2, 3) else "fax")
        dob = date(1948, 1, 1) + timedelta(days=rng.randint(0, 365 * 55))
        collected = date(2026, 3, 2) + timedelta(days=rng.randint(0, 250))
        patient = {"name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "dob": dob.isoformat(),
                   "sex": rng.choice(["F", "M"]), "mrn": f"MRN-{300100 + i * 53}"}
        panels = rng.sample(list(PANELS), k=rng.choice([2, 2, 3]))
        if i % 10 == 5 and "Thyroid Stimulating Hormone" not in panels:
            panels.append("Thyroid Stimulating Hormone")
        panels = [p for p in PANELS if p in panels]  # stable order
        rows = build_rows(rng, template, panels)
        expected = plant_traps(rng, i, rows, patient)
        truth = {
            "id": f"report-{i:02d}", "template": template, "lab": LABS[template][0], "condition": condition,
            "patient": patient, "collected": collected.isoformat(),
            "reported": (collected + timedelta(days=1)).isoformat(), "ordering": rng.choice(DOCTORS),
            "accession": f"{template}{rng.randint(10_000_000, 99_999_999)}", "results": rows,
            "expected_review": expected,
        }
        im = degrade(draw_report(truth), condition, rng)
        ext = "png" if condition == "clean" else "jpg"
        truth["file"] = f"report-{i:02d}.{ext}"
        if ext == "png":
            im.save(SAMPLES_DIR / truth["file"], optimize=True)
        else:
            im.save(SAMPLES_DIR / truth["file"], quality=72)
        (TRUTH_DIR / f"report-{i:02d}.json").write_text(json.dumps(truth, indent=2))
    # One scanned-PDF sample, to show that PDF uploads work too
    Image.open(SAMPLES_DIR / "report-02.jpg").save(DATA_DIR / "sample_scan.pdf", resolution=150)
    print(f"Wrote {N_REPORTS} reports to {SAMPLES_DIR}")


if __name__ == "__main__":
    main()
