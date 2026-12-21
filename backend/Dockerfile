FROM python:3.11-slim

WORKDIR /app

# System deps: libpq for asyncpg
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --default-timeout=300 --retries 10 -r requirements.txt

COPY . .

# Download embedding model at build time so first run is instant
# Pre-download deferred to Phase 4 (hf_cache volume persists it; avoids build-time hf_xet/network stalls)
# RUN HF_HUB_DOWNLOAD_TIMEOUT=300 python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"

EXPOSE 8000
CMD ["uvicorn", "api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--reload"]
