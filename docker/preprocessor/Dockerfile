FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    HOME=/tmp \
    SAL_USE_VCLPLUGIN=svp

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        libreoffice-writer \
        libreoffice-core \
        fonts-noto-core \
        fonts-noto-ui-core \
        fonts-hosny-amiri \
        locales; \
    apt-get install -y --no-install-recommends fonts-vazirmatn \
        || echo "fonts-vazirmatn is not in this Debian suite; Noto and Amiri remain installed"; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY templates ./templates

RUN uv sync --frozen --no-dev

# The uv base image may set an entrypoint. Compose commands call `uv run` themselves.
ENTRYPOINT []
CMD ["uv", "run", "audit-prep", "--help"]
