# ===========================================================================
# MeetingMind Backend — Multi-stage Production Dockerfile
#
# Produces a single image that can run:
#   api:      uvicorn app.main:app
#   worker:   celery -A app.tasks worker
#   migrate:  alembic upgrade head
#
# Build:  docker build -t meetingmind-api apps/backend
# ===========================================================================

# ---- Stage 1: dependency builder ------------------------------------------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && \
    apt-get install -y --no-install-recommends build-essential libpq-dev && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "poetry>=2.0,<3.0" poetry-plugin-export

WORKDIR /build

# Copy only dependency manifests first for layer caching
COPY pyproject.toml poetry.lock ./

# PyTorch wheel flavour. "cpu" (default) keeps the image small and runs anywhere; use a CUDA tag such as
# "cu126" for GPU hosts:  docker build --build-arg TORCH_VARIANT=cu126 ...
ARG TORCH_VARIANT=cpu
# false builds the slim image: no PyTorch, faster-whisper or pyannote, so speech-to-text must be hosted.
ARG LOCAL_AI=true

# Export locked deps, then install the torch stack separately from the PyTorch wheel index so the
# default image does not pull ~GBs of CUDA libraries (nvidia-*, triton) from PyPI.
RUN groups=""; [ "$LOCAL_AI" != "true" ] || groups="--with local-ai"; \
    poetry export $groups --format requirements.txt --without-hashes --output requirements.txt && \
    python -m venv /opt/venv && \
    if [ "$LOCAL_AI" = "true" ]; then \
        grep -iE '^(torch|torchaudio)==' requirements.txt > requirements-torch.txt && \
        /opt/venv/bin/pip install --no-cache-dir -r requirements-torch.txt \
            --index-url "https://download.pytorch.org/whl/${TORCH_VARIANT}" \
            --extra-index-url https://pypi.org/simple; \
    fi && \
    grep -viE '^(torch|torchaudio|nvidia-|triton)' requirements.txt > requirements-base.txt && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements-base.txt

# ---- Stage 2: runtime image ----------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# Runtime dependencies: libpq for asyncpg, ffmpeg for audio processing
RUN apt-get update && \
    apt-get install -y --no-install-recommends libpq5 ffmpeg curl && \
    rm -rf /var/lib/apt/lists/*

# Non-root user
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid appuser --shell /bin/bash --create-home appuser && \
    mkdir -p /home/appuser/.cache && chown -R appuser:appuser /home/appuser

# Copy virtualenv from builder
COPY --from=builder /opt/venv /opt/venv

# Copy application source and Alembic config
WORKDIR /app
COPY app/ ./app/
COPY migrations/ ./migrations/
COPY alembic.ini ./

# Ensure non-root ownership
RUN chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Default: run the API server
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
