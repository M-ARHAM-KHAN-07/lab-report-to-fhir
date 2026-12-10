# Build:  docker build -t lab-report-fhir .
# Run:    docker run -p 7860:7860 -e LLM_API_KEY=your_key lab-report-fhir
FROM python:3.11-slim

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1 DEMO_MODE=true RATE_LIMIT=20
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

COPY --chown=user app ./app
COPY --chown=user static ./static
COPY --chown=user data ./data
COPY --chown=user docs/eval_results.json ./docs/eval_results.json

EXPOSE 7860
# Sample reports are served from the cache, so they work even without an API key.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
