# ── Build stage ───────────────────────────────
FROM python:3.12-slim AS base

# Prevent Python from writing .pyc / buffering stdout
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install system dependencies (needed by newspaper3k / lxml)
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        gcc \
        libxml2-dev \
        libxslt1-dev \
        libffi-dev \
        && rm -rf /var/lib/apt/lists/*

# Install Python deps first (cache-friendly)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create logs directory
RUN mkdir -p /app/logs /app/credentials

# Default command: start scheduler
CMD ["python", "-m", "autoblog.main"]

# ── One-shot run ──────────────────────────────
# docker run --env-file .env autoblog python -m autoblog.main --run-now
