"""FastAPI app: lab report image -> checked rows -> FHIR Bundle, with a review step in between.

Run:   uvicorn app.main:app --reload
Then open http://localhost:8000 (UI) or http://localhost:8000/docs (API docs)
"""
import json
import time
from collections import defaultdict, deque

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from openai import RateLimitError
from pydantic import BaseModel

from app.config import DEMO_MODE, MAX_UPLOAD_MB, RATE_LIMIT, ROOT, SAMPLES_DIR, TRUTH_DIR, VISION_MODEL
from app.extract import extract
from app.fhir import bundle
from app.validate import validate

app = FastAPI(title="Lab Report to FHIR")
_calls: dict[str, deque] = defaultdict(deque)
ALLOWED = (".png", ".jpg", ".jpeg", ".webp", ".pdf")


def rate_limit(request: Request) -> None:
    if not DEMO_MODE:
        return
    ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0].strip()
    now, recent = time.time(), _calls[ip]
    while recent and now - recent[0] > 3600:
        recent.popleft()
    if len(recent) >= RATE_LIMIT:
        raise HTTPException(429, f"Demo limit reached ({RATE_LIMIT} uploads per hour).")
    recent.append(now)


def _samples() -> dict[str, dict]:
    out = {}
    for path in sorted(TRUTH_DIR.glob("*.json")):
        t = json.loads(path.read_text())
        out[t["id"]] = {"id": t["id"], "file": t["file"], "lab": t["lab"].title(), "condition": t["condition"],
                        "planted": [e["reason"] for e in t["expected_review"]]}
    return out


def _run(data: bytes, filename: str, use_cache: bool, source: dict) -> dict:
    try:
        transcription = extract(data, filename, use_cache=use_cache)
    except RateLimitError:
        raise HTTPException(429, "The vision model's free tier is busy. Try again in a minute.")
    except ValueError as e:
        raise HTTPException(422, f"Could not read the model's answer: {e}")
    checked = validate(transcription)
    return {"source": source, "transcription": transcription, "checked": checked, "bundle": bundle(checked)}


@app.get("/health")
def health():
    return {"status": "ok", "model": VISION_MODEL, "demo": DEMO_MODE, "samples": len(_samples())}


@app.get("/samples")
def samples():
    return list(_samples().values())


@app.get("/samples/{sample_id}/image")
def sample_image(sample_id: str):
    s = _samples().get(sample_id)
    if not s:
        raise HTTPException(404, "Unknown sample")
    return FileResponse(SAMPLES_DIR / s["file"])


@app.post("/extract/sample/{sample_id}")
def extract_sample(sample_id: str, request: Request):
    s = _samples().get(sample_id)
    if not s:
        raise HTTPException(404, "Unknown sample")
    path = SAMPLES_DIR / s["file"]
    data = path.read_bytes()
    # Samples are cached, so they only count against the demo limit when the model is actually called.
    return _run(data, path.name, use_cache=True, source={"kind": "sample", **s})


@app.post("/extract")
async def extract_upload(request: Request, file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(ALLOWED):
        raise HTTPException(415, f"Upload one of: {', '.join(ALLOWED)}")
    data = await file.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File larger than {MAX_UPLOAD_MB} MB")
    rate_limit(request)
    # Uploads are processed in memory and never written to disk (no cache).
    return _run(data, file.filename, use_cache=False, source={"kind": "upload", "file": file.filename})


class ReviewRequest(BaseModel):
    transcription: dict
    confirmed: list[int] = []


@app.post("/review")
def review(req: ReviewRequest):
    """Re-check a transcription after a reviewer edited it. No model call."""
    checked = validate(req.transcription, confirmed=set(req.confirmed))
    return {"checked": checked, "bundle": bundle(checked)}


@app.get("/eval")
def eval_results():
    path = ROOT / "docs" / "eval_results.json"
    if not path.exists():
        raise HTTPException(404, "Run python -m tests.test_eval first")
    return json.loads(path.read_text())


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")
