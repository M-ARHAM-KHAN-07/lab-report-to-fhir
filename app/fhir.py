"""Step 3: checked rows -> a FHIR R4 transaction Bundle (Patient, DiagnosticReport, Observations).

Rows that passed every check, or that a reviewer confirmed, become `final` Observations. Rows still
waiting for review are exported as `preliminary` with the open issues in a note, and the
DiagnosticReport stays `preliminary` until nothing is pending.
"""
import uuid

LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"
INTERP = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
INTERP_TEXT = {"H": "High", "L": "Low", "": "Normal"}
NS = uuid.UUID("6f1c2a52-6f0e-4b8a-9b1d-3c1a0e5a7d10")


def _id(*parts) -> str:
    """Stable ids: the same report always produces the same Bundle."""
    return str(uuid.uuid5(NS, "|".join(str(p) for p in parts)))


def _qty(value, unit, ucum: bool, comparator=None) -> dict:
    q = {"value": value, "unit": unit}
    if comparator:
        q["comparator"] = comparator
    if ucum:
        q |= {"system": UCUM, "code": unit}
    return q


def observation(r: dict, subject: str, effective: str | None, key: str) -> dict:
    coded = r["loinc"] is not None
    code = {"text": r["printed"]["name"]}
    if coded:
        code["coding"] = [{"system": LOINC, "code": r["loinc"], "display": r["display"]}]
    obs = {
        "resourceType": "Observation",
        "id": _id(key, "obs", r["index"]),
        "status": "preliminary" if r["status"] == "review" else "final",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                  "code": "laboratory", "display": "Laboratory"}]}],
        "code": code,
        "subject": {"reference": subject},
    }
    if effective:
        obs["effectiveDateTime"] = effective

    # Value in the canonical unit when the test and unit are known, otherwise as printed.
    if r["canonical_value"] is not None:
        obs["valueQuantity"] = _qty(r["canonical_value"], r["canonical_unit"], True, r["comparator"])
        rng = r["canonical_range"]
        unit = r["canonical_unit"]
    elif r["value"] is not None:
        obs["valueQuantity"] = _qty(r["value"], r["printed"]["unit"] or "", False, r["comparator"])
        rng = r["range"]
        unit = r["printed"]["unit"] or ""
    else:
        obs["valueString"] = str(r["printed"]["value"])
        rng, unit = None, ""

    if rng:
        rr = {"text": r["printed"]["reference_range"]}
        if rng[0] is not None:
            rr["low"] = _qty(rng[0], unit, r["canonical_value"] is not None)
        if rng[1] is not None:
            rr["high"] = _qty(rng[1], unit, r["canonical_value"] is not None)
        obs["referenceRange"] = [rr]
    if r["value"] is not None and r["range"]:
        f = r["flag"]
        obs["interpretation"] = [{"coding": [{"system": INTERP, "code": f or "N", "display": INTERP_TEXT[f]}]}]

    notes = []
    if r["converted"]:
        notes.append(f'Reported as {r["printed"]["value"]} {r["printed"]["unit"]}; converted to {r["canonical_unit"]}.')
    if r["status"] == "review":
        notes += ["Needs review: " + i["message"] for i in r["issues"]]
    elif r["status"] == "confirmed":
        notes.append("Confirmed by reviewer: " + "; ".join(i["message"] for i in r["issues"]))
    if notes:
        obs["note"] = [{"text": n} for n in notes]
    return obs


def bundle(checked: dict) -> dict:
    p, rep = checked["patient"], checked["report"]
    key = f'{p.get("mrn")}|{p.get("name")}|{rep.get("collected")}|{rep.get("lab")}'
    pid = _id(key, "patient")
    subject = f"urn:uuid:{pid}"

    patient = {"resourceType": "Patient", "id": pid}
    if p.get("mrn"):
        patient["identifier"] = [{"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                                                       "code": "MR"}]}, "value": p["mrn"]}]
    if p.get("name"):
        parts = p["name"].split()
        patient["name"] = [{"text": p["name"], "family": parts[-1], "given": parts[:-1]}]
    if p.get("dob"):
        patient["birthDate"] = p["dob"]
    if (p.get("sex") or "").upper()[:1] in ("F", "M"):
        patient["gender"] = {"F": "female", "M": "male"}[p["sex"].upper()[0]]

    observations = [observation(r, subject, rep.get("collected"), key) for r in checked["rows"]]
    report = {
        "resourceType": "DiagnosticReport",
        "id": _id(key, "report"),
        "status": "final" if checked["summary"]["ready"] else "preliminary",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0074", "code": "LAB",
                                  "display": "Laboratory"}]}],
        "code": {"coding": [{"system": LOINC, "code": "11502-2", "display": "Laboratory report"}]},
        "subject": {"reference": subject},
        "result": [{"reference": f"urn:uuid:{o['id']}"} for o in observations],
    }
    if rep.get("collected"):
        report["effectiveDateTime"] = rep["collected"]
    if rep.get("lab"):
        report["performer"] = [{"display": rep["lab"]}]

    entries = [patient, report, *observations]
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [{"fullUrl": f"urn:uuid:{r['id']}", "resource": r,
                   "request": {"method": "POST", "url": r["resourceType"]}} for r in entries],
    }
