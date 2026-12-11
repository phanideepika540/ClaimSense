# One image for every ClaimSense process: the API, the data access boundary (M4) and the mock client systems.
# Which one runs is chosen by the command (see compose.yaml / the ECS task definitions).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src:/app

WORKDIR /app

# Dependencies first, so code edits don't reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Code and the data it needs. No .env, no .runtime, no docs (see .dockerignore).
COPY src ./src
COPY mock_systems ./mock_systems
COPY data ./data
COPY M2-design/contracts ./M2-design/contracts

# Run as a non-root user; .runtime is the only place it writes.
RUN useradd --create-home --uid 10001 claimsense \
    && mkdir -p /app/.runtime \
    && chown -R claimsense /app/.runtime
USER claimsense

EXPOSE 8000 8101 8102 8103
CMD ["python", "-m", "claimsense.api", "--host", "0.0.0.0", "--port", "8000"]
