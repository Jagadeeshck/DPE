# syntax=docker/dockerfile:1
# DPE API, worker and scheduled worker images. Build one with --target api|worker|scheduled-worker.
# The default (last) target is `api`, which keeps the root docker-compose.yml working.
# Base images are pinned by digest. Update the digest and the tag comment together.
# python:3.11-slim
ARG PYTHON_IMAGE=python@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf
ARG TERRAFORM_VERSION=1.9.8
ARG TERRAFORM_SHA256_AMD64=186e0145f5e5f2eb97cbd785bc78f21bae4ef15119349f6ad4fa535b83b10df8
ARG TERRAFORM_SHA256_ARM64=f85868798834558239f6148834884008f2722548f84034c9b0f62934b2d73ebb

FROM ${PYTHON_IMAGE} AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
RUN python -m venv /opt/venv
COPY requirements.txt ./
RUN /opt/venv/bin/pip install -r requirements.txt

FROM ${PYTHON_IMAGE} AS terraform
ARG TARGETARCH
ARG TERRAFORM_VERSION
ARG TERRAFORM_SHA256_AMD64
ARG TERRAFORM_SHA256_ARM64
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/*
# The zip is verified against a pinned SHA-256 before it is unpacked.
RUN set -eu; \
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "$arch" in \
      amd64) sha="$TERRAFORM_SHA256_AMD64";; \
      arm64) sha="$TERRAFORM_SHA256_ARM64";; \
      *) echo "unsupported architecture $arch" >&2; exit 1;; \
    esac; \
    zip="terraform_${TERRAFORM_VERSION}_linux_${arch}.zip"; \
    curl -fsSLO "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/${zip}"; \
    echo "${sha}  ${zip}" | sha256sum -c -; \
    unzip -q "$zip" terraform -d /out; \
    /out/terraform version

FROM ${PYTHON_IMAGE} AS base
ARG VERSION=unknown
ARG VCS_REF=unknown
LABEL org.opencontainers.image.vendor="KJC InfoTech Limited" \
      org.opencontainers.image.licenses="LicenseRef-Proprietary" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.source="https://github.com/kjc-infotech/dpe"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PATH=/opt/venv/bin:$PATH \
    DPE_VERSION=${VERSION} \
    DPE_API_STATE_PATH=/tmp/dpe/state.json
RUN groupadd --system --gid 10001 dpe \
    && useradd --system --uid 10001 --gid dpe --no-create-home --shell /usr/sbin/nologin dpe
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY src ./src
COPY migrations ./migrations
COPY config ./config
COPY VERSION ./VERSION
COPY deploy/images/dpe_entry.py ./dpe_entry.py

FROM base AS worker
LABEL org.opencontainers.image.title="dpe-worker"
COPY --from=terraform /out/terraform /usr/local/bin/terraform
COPY terraform ./terraform
# /var/lib/dpe/auth holds the sign-in secrets (backend local-file) and one-time bootstrap passwords: mount it writable.
# /work holds the per-run working directories (including provider plugins): mount it writable.
RUN mkdir -p /work /var/lib/dpe/auth && chown 10001:10001 /work /var/lib/dpe/auth
ENV DPE_WORK_ROOT=/work \
    DPE_TERRAFORM_BIN=/usr/local/bin/terraform
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "/app/dpe_entry.py", "alive"]
CMD ["python", "/app/dpe_entry.py", "worker"]

FROM base AS scheduled-worker
LABEL org.opencontainers.image.title="dpe-scheduled-worker"
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "/app/dpe_entry.py", "alive"]
CMD ["python", "/app/dpe_entry.py", "scheduled"]

FROM base AS api
LABEL org.opencontainers.image.title="dpe-api"
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
CMD ["uvicorn", "dpe_api.app:app", "--host", "0.0.0.0", "--port", "8000"]
