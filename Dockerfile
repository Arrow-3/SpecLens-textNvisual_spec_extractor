# Dockerfile — SpecLens runtime image
FROM python:3.11-slim

# System deps for PyMuPDF
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libgl1 \
    && rm -rf /var/lib/apt/lists/*

# Install uv (fast Python package manager)
RUN pip install --no-cache-dir uv

WORKDIR /app

# Dependency layer — only re-runs when pyproject or lock changes
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project

# Source layer
COPY src ./src
COPY scripts ./scripts
COPY config ./config
RUN uv sync --frozen

# Keep the container alive so Claude Desktop can docker-exec into it
CMD ["tail", "-f", "/dev/null"]