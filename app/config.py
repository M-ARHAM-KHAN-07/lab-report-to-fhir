"""All settings in one place, read from the .env file."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
SAMPLES_DIR = DATA_DIR / "reports"   # synthetic lab report images
TRUTH_DIR = DATA_DIR / "truth"       # ground truth for each report (what is printed on it)
CACHE_DIR = DATA_DIR / "cache"       # cached model output, so the evaluation is repeatable and cheap

# LLM with vision (any OpenAI-compatible API: Groq, OpenAI, Ollama...)
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
VISION_MODEL = os.getenv("VISION_MODEL", "qwen/qwen3.8-27b")

MAX_UPLOAD_MB = 8
MAX_IMAGE_SIDE = 1800  # longer side sent to the model, in pixels

# Public demo
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() in ("1", "true", "yes")
RATE_LIMIT = int(os.getenv("RATE_LIMIT", 20))  # extractions per visitor per hour (demo mode only)
