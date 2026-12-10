"""Step 1: read the report image with a vision LLM.

The model is asked to *transcribe* only: copy names, values, units, ranges and flags exactly as
printed. It does not convert units, map codes, judge abnormal values or say how confident it is.
All of that is done afterwards by deterministic code (validate.py), which can be tested.
"""
import base64
import hashlib
import io
import json
import re

from PIL import Image, ImageOps

from app.config import CACHE_DIR, MAX_IMAGE_SIDE, VISION_MODEL
from app.llm import chat

PROMPT_VERSION = "v2"
MAX_OUTPUT_TOKENS = 900  # stays under the Groq free-tier limit of 1,000 output tokens per minute
PROMPT = """You are transcribing a laboratory report image into JSON.

Copy every value EXACTLY as printed. Do not convert units, do not fix typos, do not add tests that
are not printed, and do not compute flags yourself. If something is not printed, use null.

Return only this compact JSON object, with no spaces or line breaks:
{"patient":{"name":..,"dob":..,"sex":..,"mrn":..},"report":{"lab":..,"collected":..,"reported":..,"ordering":..},"results":[[name,value,unit,reference_range,flag],...]}

Rules:
- "results" has one array per printed test row, in the order printed: [name, value, unit, reference_range, flag].
  Skip section headings and column headers.
- "value" is the result exactly as printed, including "<" or ">" (e.g. "<0.01"). Do not include the flag in it.
- "flag" is the abnormal flag if printed (e.g. "H", "L", "HH", "LL"), otherwise null. It may be printed in its own column or right after the value.
- Dates exactly as printed (e.g. "07/26/2026", "2026-07-26" or "26 Jul 2026")."""


def to_images(data: bytes, filename: str) -> list[Image.Image]:
    """Uploaded bytes -> page images. PDFs are rendered page by page (first 2 pages)."""
    if filename.lower().endswith(".pdf") or data[:5] == b"%PDF-":
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        return [pdf[i].render(scale=150 / 72).to_pil() for i in range(min(len(pdf), 2))]
    im = Image.open(io.BytesIO(data))
    return [ImageOps.exif_transpose(im)]


def prepare(im: Image.Image) -> bytes:
    """Resize to a sensible size and encode as JPEG for the model."""
    im = im.convert("RGB")
    scale = MAX_IMAGE_SIDE / max(im.size)
    if scale < 1:
        im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def parse_json(text: str) -> dict:
    """The model's reply -> dict. Tolerates ```json fences and text around the object."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("model did not return JSON")
    body = text[start:end + 1]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        # Compact output sometimes drops the comma between rows: ...]["BUN"... -> ...],["BUN"...
        return json.loads(re.sub(r"\]\s*\[", "],[", body))


ROW_FIELDS = ("name", "value", "unit", "reference_range", "flag")


def rows_as_dicts(page: dict) -> dict:
    """The model returns rows as compact arrays (fewer output tokens); turn them into dicts."""
    rows = []
    for r in page.get("results") or []:
        if isinstance(r, list):
            r = dict(zip(ROW_FIELDS, [*r, None, None, None, None, None][:5]))
        rows.append({k: (None if r.get(k) in ("", None) else str(r.get(k))) for k in ROW_FIELDS})
    return page | {"results": rows}


def merge(pages: list[dict]) -> dict:
    """Multi-page report: patient/report fields from the first page that has them, results concatenated."""
    out = {"patient": {}, "report": {}, "results": []}
    for p in pages:
        for part in ("patient", "report"):
            for k, v in (p.get(part) or {}).items():
                out[part].setdefault(k, None)
                if out[part][k] in (None, "") and v not in (None, ""):
                    out[part][k] = v
        out["results"] += p.get("results") or []
    return out


def extract(data: bytes, filename: str, use_cache: bool = True) -> dict:
    """Image or PDF bytes -> transcription dict, plus timing/token metrics."""
    key = hashlib.sha256(data + f"{VISION_MODEL}|{PROMPT_VERSION}".encode()).hexdigest()[:24]
    cached = CACHE_DIR / f"{key}.json"
    if use_cache and cached.exists():
        out = json.loads(cached.read_text())
        out["metrics"]["cached"] = True
        return out

    pages, ms, tokens = [], 0, 0
    for im in to_images(data, filename):
        url = "data:image/jpeg;base64," + base64.b64encode(prepare(im)).decode()
        messages = [{"role": "user", "content": [{"type": "text", "text": PROMPT},
                                                 {"type": "image_url", "image_url": {"url": url}}]}]
        for attempt in range(2):  # one retry if the reply is not valid JSON
            reply = chat(messages, model=VISION_MODEL, max_tokens=MAX_OUTPUT_TOKENS)
            try:
                pages.append(rows_as_dicts(parse_json(reply["text"])))
                break
            except (ValueError, json.JSONDecodeError):
                if attempt:
                    raise
        ms += reply["ms"]
        tokens += reply["prompt_tokens"] + reply["completion_tokens"]

    out = merge(pages)
    out["metrics"] = {"model": VISION_MODEL, "pages": len(pages), "ms": ms, "tokens": tokens, "cached": False}
    if use_cache:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(out, indent=1))
    return out
