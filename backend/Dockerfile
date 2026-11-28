# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements-lock.txt ./
RUN pip install --no-cache-dir -r requirements-lock.txt

ARG INSTALL_KAREN=false
ARG KAREN_OFFLINE=false

COPY requirements-karen-lock.txt ./

RUN --mount=type=bind,source=.,target=/build-context,readonly \
    --mount=type=cache,target=/root/.cache/pip \
    if [ "$INSTALL_KAREN" = "true" ]; then \
      if [ "$KAREN_OFFLINE" = "true" ]; then \
        pip install --no-index \
          --find-links=/build-context/karen-wheelhouse \
          -c requirements-lock.txt \
          -r requirements-karen-lock.txt; \
      else \
        pip install --timeout 120 --retries 10 \
          -c requirements-lock.txt \
          -r requirements-karen-lock.txt; \
      fi && pip check; \
    fi

RUN useradd --create-home appuser && \
    mkdir -p /app/model-cache && \
    chown appuser:appuser /app/model-cache

# Copy only runtime application files and model verifier.
COPY --chown=appuser:appuser app/ ./app/
COPY --chown=appuser:appuser scripts/verify_karen_model.py ./scripts/verify_karen_model.py

USER appuser

# Optional production model preparation.
# Runtime inference remains strictly offline.
ARG PRELOAD_KAREN_MODEL=false

RUN if [ "$PRELOAD_KAREN_MODEL" = "true" ]; then \
      test "$INSTALL_KAREN" = "true" && \
      HF_HUB_DISABLE_TELEMETRY=1 python -c 'from fastembed import TextEmbedding; model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5", cache_dir="/app/model-cache", threads=2, providers=["CPUExecutionProvider"]); vector = next(iter(model.embed(["Karen build verification"]))); assert vector.shape == (384,)' && \
      HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 python -c 'from fastembed import TextEmbedding; model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5", cache_dir="/app/model-cache", threads=2, providers=["CPUExecutionProvider"], local_files_only=True); vector = next(iter(model.embed(["Karen offline verification"]))); assert vector.shape == (384,); print("KAREN_OFFLINE_MODEL: PASS")'; \
    fi



# Reject unexpected embedding model revisions or artifacts.
RUN if [ "$PRELOAD_KAREN_MODEL" = "true" ]; then \
      python /app/scripts/verify_karen_model.py; \
    fi

EXPOSE 10000

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
