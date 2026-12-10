"""The lab tests this pipeline knows: LOINC code, canonical UCUM unit, accepted unit spellings,
unit conversions and a "physiologically plausible" window used to catch misread values.

A test that is not in this catalog is never dropped: it is kept and sent to human review.
"""
import re
from difflib import SequenceMatcher

# Each entry:
#   loinc, display      the LOINC code and its short name
#   unit                canonical UCUM unit the FHIR output uses
#   aliases             names labs print for this test (matched after normalising case and punctuation)
#   convert             other units -> factor that converts them to the canonical unit
#   plausible           (low, high) in the canonical unit; outside this the value is almost surely misread
TESTS = {
    # --- Diabetes ---
    "glucose": dict(loinc="2345-7", display="Glucose [Mass/volume] in Serum or Plasma", unit="mg/dL",
                    aliases=["glucose", "glucose fasting", "fasting glucose", "glu", "fasting blood sugar", "fbs",
                             "glucose serum"],
                    convert={"mmol/L": 18.016}, plausible=(10, 1500)),
    "hba1c": dict(loinc="4548-4", display="Hemoglobin A1c/Hemoglobin.total in Blood", unit="%",
                  aliases=["hemoglobin a1c", "hba1c", "a1c", "glycated hemoglobin", "glycohemoglobin"],
                  convert={}, plausible=(3, 20)),
    # --- Kidney / electrolytes ---
    "creatinine": dict(loinc="2160-0", display="Creatinine [Mass/volume] in Serum or Plasma", unit="mg/dL",
                       aliases=["creatinine", "creat", "creatinine serum", "cr"],
                       convert={"umol/L": 1 / 88.42}, plausible=(0.1, 25)),
    "bun": dict(loinc="3094-0", display="Urea nitrogen [Mass/volume] in Serum or Plasma", unit="mg/dL",
                aliases=["bun", "urea nitrogen", "blood urea nitrogen", "urea nitrogen bun"],
                convert={}, plausible=(1, 200)),
    "sodium": dict(loinc="2951-2", display="Sodium [Moles/volume] in Serum or Plasma", unit="mmol/L",
                   aliases=["sodium", "na", "sodium serum"], convert={"mEq/L": 1.0}, plausible=(100, 180)),
    "potassium": dict(loinc="2823-3", display="Potassium [Moles/volume] in Serum or Plasma", unit="mmol/L",
                      aliases=["potassium", "k", "potassium serum"], convert={"mEq/L": 1.0}, plausible=(1.5, 9)),
    "chloride": dict(loinc="2075-0", display="Chloride [Moles/volume] in Serum or Plasma", unit="mmol/L",
                     aliases=["chloride", "cl"], convert={"mEq/L": 1.0}, plausible=(70, 140)),
    "co2": dict(loinc="2028-9", display="Carbon dioxide, total [Moles/volume] in Serum or Plasma", unit="mmol/L",
                aliases=["carbon dioxide", "co2", "bicarbonate", "total co2", "carbon dioxide total"],
                convert={"mEq/L": 1.0}, plausible=(5, 50)),
    "calcium": dict(loinc="17861-6", display="Calcium [Mass/volume] in Serum or Plasma", unit="mg/dL",
                    aliases=["calcium", "ca", "calcium serum"], convert={"mmol/L": 4.008}, plausible=(4, 16)),
    # --- Liver ---
    "albumin": dict(loinc="1751-7", display="Albumin [Mass/volume] in Serum or Plasma", unit="g/dL",
                    aliases=["albumin", "alb"], convert={"g/L": 0.1}, plausible=(1, 7)),
    "alt": dict(loinc="1742-6", display="Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
                unit="U/L", aliases=["alt", "alt sgpt", "sgpt", "alanine aminotransferase"],
                convert={"IU/L": 1.0}, plausible=(1, 5000)),
    "ast": dict(loinc="1920-8", display="Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
                unit="U/L", aliases=["ast", "ast sgot", "sgot", "aspartate aminotransferase"],
                convert={"IU/L": 1.0}, plausible=(1, 5000)),
    "bilirubin": dict(loinc="1975-2", display="Bilirubin.total [Mass/volume] in Serum or Plasma", unit="mg/dL",
                      aliases=["bilirubin total", "total bilirubin", "bilirubin", "t bili", "tbil"],
                      convert={"umol/L": 1 / 17.1}, plausible=(0.05, 40)),
    # --- Lipids ---
    "cholesterol": dict(loinc="2093-3", display="Cholesterol [Mass/volume] in Serum or Plasma", unit="mg/dL",
                        aliases=["cholesterol total", "total cholesterol", "cholesterol", "chol"],
                        convert={"mmol/L": 38.67}, plausible=(50, 700)),
    "hdl": dict(loinc="2085-9", display="Cholesterol in HDL [Mass/volume] in Serum or Plasma", unit="mg/dL",
                aliases=["hdl cholesterol", "hdl", "hdl c", "cholesterol hdl"],
                convert={"mmol/L": 38.67}, plausible=(5, 200)),
    "ldl": dict(loinc="13457-7", display="Cholesterol in LDL [Mass/volume] in Serum or Plasma by calculation",
                unit="mg/dL", aliases=["ldl cholesterol calc", "ldl cholesterol", "ldl", "ldl c", "ldl calculated"],
                convert={"mmol/L": 38.67}, plausible=(5, 500)),
    "triglycerides": dict(loinc="2571-8", display="Triglyceride [Mass/volume] in Serum or Plasma", unit="mg/dL",
                          aliases=["triglycerides", "triglyceride", "trig", "tg"],
                          convert={"mmol/L": 88.57}, plausible=(10, 5000)),
    # --- Thyroid ---
    "tsh": dict(loinc="3016-3", display="Thyrotropin [Units/volume] in Serum or Plasma", unit="m[IU]/L",
                aliases=["tsh", "thyroid stimulating hormone", "thyrotropin"],
                convert={"uIU/mL": 1.0}, plausible=(0.005, 150)),
    # --- Complete blood count ---
    "wbc": dict(loinc="6690-2", display="Leukocytes [#/volume] in Blood by Automated count", unit="10*3/uL",
                aliases=["wbc", "white blood cells", "white blood cell count", "leukocytes", "wbc count"],
                convert={"10*9/L": 1.0}, plausible=(0.1, 200)),
    "rbc": dict(loinc="789-8", display="Erythrocytes [#/volume] in Blood by Automated count", unit="10*6/uL",
                aliases=["rbc", "red blood cells", "red blood cell count", "erythrocytes", "rbc count"],
                convert={"10*12/L": 1.0}, plausible=(0.5, 9)),
    "hemoglobin": dict(loinc="718-7", display="Hemoglobin [Mass/volume] in Blood", unit="g/dL",
                       aliases=["hemoglobin", "hgb", "hb", "haemoglobin"], convert={"g/L": 0.1}, plausible=(2, 25)),
    "hematocrit": dict(loinc="4544-3", display="Hematocrit [Volume Fraction] of Blood by Automated count", unit="%",
                       aliases=["hematocrit", "hct", "haematocrit"], convert={}, plausible=(5, 75)),
    "platelets": dict(loinc="777-3", display="Platelets [#/volume] in Blood by Automated count", unit="10*3/uL",
                      aliases=["platelets", "platelet count", "plt", "platelet"],
                      convert={"10*9/L": 1.0}, plausible=(1, 2000)),
}

# Unit spellings seen on printed reports -> UCUM code.
UNIT_SPELLINGS = {
    "mg/dl": "mg/dL", "mmol/l": "mmol/L", "umol/l": "umol/L", "µmol/l": "umol/L", "μmol/l": "umol/L",
    "meq/l": "mEq/L", "%": "%", "g/dl": "g/dL", "g/l": "g/L", "u/l": "U/L", "iu/l": "IU/L",
    "miu/l": "m[IU]/L", "uiu/ml": "uIU/mL", "µiu/ml": "uIU/mL", "μiu/ml": "uIU/mL", "mu/l": "m[IU]/L",
    "10^3/ul": "10*3/uL", "x10^3/ul": "10*3/uL", "10*3/ul": "10*3/uL", "k/ul": "10*3/uL", "thou/ul": "10*3/uL",
    "x10e3/ul": "10*3/uL", "10^9/l": "10*9/L", "x10^9/l": "10*9/L", "10*9/l": "10*9/L",
    "10^6/ul": "10*6/uL", "x10^6/ul": "10*6/uL", "10*6/ul": "10*6/uL", "m/ul": "10*6/uL", "mil/ul": "10*6/uL",
    "x10e6/ul": "10*6/uL", "10^12/l": "10*12/L", "x10^12/l": "10*12/L", "10*12/l": "10*12/L",
}


def norm_name(name: str) -> str:
    """'ALT (SGPT)' -> 'alt sgpt'; 'Glucose, Fasting' -> 'glucose fasting'."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", name.lower()).split())


ALIAS_INDEX = {alias: key for key, t in TESTS.items() for alias in t["aliases"]}


def match_test(printed_name: str) -> tuple[str | None, str]:
    """Map a printed test name to a catalog key. Returns (key, how): how is exact, fuzzy or none."""
    n = norm_name(printed_name)
    if n in ALIAS_INDEX:
        return ALIAS_INDEX[n], "exact"
    best, score = None, 0.0
    for alias, key in ALIAS_INDEX.items():
        s = SequenceMatcher(None, n, alias).ratio()
        if s > score:
            best, score = key, s
    # Short aliases ("k", "na", "cl") are never fuzzy-matched: too easy to confuse.
    if score >= 0.88 and len(n) > 3:
        return best, "fuzzy"
    return None, "none"


def norm_unit(printed_unit: str) -> str | None:
    """Printed unit -> UCUM code, or None if the spelling is unknown."""
    u = (printed_unit or "").strip().replace(" ", "").lower()
    return UNIT_SPELLINGS.get(u)
