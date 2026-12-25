# uv is pinned for reproducible builds and must equal the minimum version allowed
# by the root pyproject.toml [tool.uv] required-version range.
# Run 'uv run --no-project scripts/tasks.py check-uv-version' to verify the policy.
# The Docker Hub mirror is used instead of GHCR because Renovate can read release
# timestamps only from Docker Hub, which the uv update cooldown requires.
#
# Build context MUST be the repository root because the workspace lockfile lives at the
# repository root. Build with:
#   docker build -f src/api/Dockerfile -t aks-chaos-lab:local .
FROM astral/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS builder

# Copy uv binary from the uv image
COPY --from=uv /uv /uvx /bin/

WORKDIR /app

# Copy workspace metadata required to resolve from the workspace lock.
# Members are listed individually so Docker layer caching invalidates only when
# the relevant manifest changes.
COPY pyproject.toml uv.lock ./
COPY src/api/pyproject.toml ./src/api/
COPY src/external-sli-publisher/pyproject.toml ./src/external-sli-publisher/
COPY scripts/approved_index_config.py ./scripts/
COPY scripts/public_lock.py ./scripts/

# Export only the API package's locked dependencies, then resolve the artifacts
# through the package index configured for this build environment.
ENV UV_LINK_MODE=copy
ARG UV_INDEX_MODE=public
ARG UV_INDEX_CONFIG_SHA256=public
RUN --mount=type=cache,id=uv-${UV_INDEX_MODE}-${UV_INDEX_CONFIG_SHA256},target=/root/.cache/uv \
    --mount=type=secret,id=uv-config,target=/root/.config/uv/uv.toml,required=false \
    approved_index_path=; \
    case "$UV_INDEX_MODE" in \
      public) \
        test "$UV_INDEX_CONFIG_SHA256" = public \
        && test ! -e /root/.config/uv/uv.toml \
        ;; \
      approved-index) \
        test -e /root/.config/uv/uv.toml \
        && printf '%s  %s\n' "$UV_INDEX_CONFIG_SHA256" /root/.config/uv/uv.toml \
          | sha256sum -c - \
        && python scripts/approved_index_config.py /root/.config/uv/uv.toml \
        && approved_index_path=/root/.config/uv/uv.toml \
        ;; \
      *) \
        echo "error: UV_INDEX_MODE must be public or approved-index" >&2; \
        exit 1 \
        ;; \
    esac \
    && if [ -n "$approved_index_path" ]; then export UV_CONFIG_FILE="$approved_index_path"; fi \
    && python scripts/public_lock.py lock pyproject.toml uv.lock \
    && uv export --quiet --frozen --package aks-chaos-lab-api --no-dev \
      --no-emit-workspace --no-emit-index-url \
      --output-file /tmp/requirements.txt \
    && python scripts/public_lock.py requirements /tmp/requirements.txt \
    && uv venv /app/.venv \
    && uv pip sync --require-hashes /tmp/requirements.txt \
      --python /app/.venv/bin/python --compile-bytecode \
    && rm -f /tmp/requirements.txt /tmp/uv.toml

FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS runtime

WORKDIR /app

# Create non-root user before copying runtime artifacts
RUN groupadd -g 10001 app && \
    useradd -r -u 10001 -g app app

# Copy only the built virtualenv and application code (exclude uv, lockfiles, and build scripts)
COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app src/api/app ./app

ENV PORT=8000
EXPOSE 8000

USER app:app

# Add virtual environment to PATH
ENV PATH="/app/.venv/bin:$PATH"

# Run with uvicorn directly (not uv run)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--loop", "uvloop", "--http", "httptools", "--timeout-graceful-shutdown", "30"]
