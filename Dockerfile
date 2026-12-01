# Pinned by digest (2026-11, supply chain): a tag is whatever the registry
# serves that day. The document worker and broker images use the same one;
# Dependabot proposes a new digest (.github/dependabot.yml).
FROM python:3.14-slim@sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f

WORKDIR /app

# Install system deps for ChromaDB + sentence-transformers + healthchecks
# git is required by the git_* tools (git_status/push/commit/...) — without it
# every git tool fails with FileNotFoundError inside the container. (Audit D1.)
#
# Document Intelligence system deps: without a font, ReportLab falls back to
# Helvetica (zero Arabic glyphs); without LibreOffice, the good DOCX->PDF
# shaping route is never attempted. Together that meant every Arabic PDF this
# image produced came out blank behind a warning string nobody reads.
# Tesseract + the ara traineddata restores the OCR recovery tier; ClamAV
# restores the quarantine scan.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    git \
    libpq5 \
    # NOT `fonts-noto-naskh-arabic` — no such package on Debian/Ubuntu. apt
    # exits 100 on an unknown name, so naming it here would fail the whole
    # image build (it already killed CI's Tests job on every run since
    # 30398512). The Naskh faces ship inside fonts-noto-core.
    fonts-noto-core \
    fonts-dejavu-core \
    libreoffice-writer \
    libreoffice-calc \
    tesseract-ocr \
    tesseract-ocr-ara \
    tesseract-ocr-eng \
    clamav \
    clamav-freshclam \
    && rm -rf /var/lib/apt/lists/*

# Fetch ClamAV signatures at BUILD time.
#
# The `clamav` package ships the scanner and no virus database. Without one,
# `clamscan` exits with an error — and `scan_if_configured` treats an error as
# "skipped" under the default (`malware_scan=auto`, `fail_closed=false`), so
# every upload passed a scan that never ran, behind an INFO log (audit
# 2026-09-16 F-8). The image advertised malware scanning and did not do it.
#
# `|| true`: freshclam needs network, and a mirror hiccup must not fail the
# build. The entrypoint starts freshclam's daemon, which refreshes them 12
# times a day as the user Kazma runs as (the folders are handed to it below);
# readiness reports `malware.available` and the signatures' age, so a gap is
# visible rather than silent. Until 2026-11 this comment said the entrypoint
# refreshed them, and it did not: a container scanned with its build day's
# signatures for as long as it ran (FA-232).
RUN freshclam --quiet || true

# Copy monorepo
COPY . .

# Install with RAG + Postgres extras (one runtime owner)
# document-platform brings pymupdf + pypdfium2, without which convert and
# redact return 503 in a container that otherwise reports healthy.
# Every file from uv.lock, checked against its hash (2026-11-16; it was
# `pip install -e ".[...]"`, whatever PyPI served at build time). uv comes
# from its own image, pinned by digest like the base image.
# --only-binary: wheels only (every locked package has one for this image's
# Python); a package that stops shipping one fails the build, never runs
# its setup.py here (SonarCloud review, 2026-11-16).
COPY --from=ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 /uv /usr/local/bin/uv
RUN uv export --locked --no-emit-project --format requirements-txt \
        --extra rag --extra postgres --extra document-platform --group build \
        -o /tmp/kazma-requirements.txt \
    && pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/kazma-requirements.txt \
    && pip install --no-cache-dir --no-deps --no-build-isolation -e . \
    && rm /tmp/kazma-requirements.txt

# Create non-root user for security (least-privilege)
RUN groupadd -g 10001 kazma \
    && useradd -r -u 10001 -g kazma -m -d /home/kazma -s /bin/bash kazma \
    && mkdir -p /app/kazma-data /home/kazma/.kazma/vector_memory /var/lib/clamav /var/log/clamav \
    && chown -R kazma:kazma /app /home/kazma /var/lib/clamav /var/log/clamav \
    && chmod +x /app/scripts/docker-entrypoint.sh

USER kazma

EXPOSE 8000
# The port the server below listens on, for every command run inside the
# container (kazma tui, kazma ask): server_port() is the one answer.
ENV KAZMA_PORT=8000
# The projects folder's default (where Kazma creates and clones projects):
# the home folder of a container is gone with it, so a folder on the data
# volume (kazma_data, /app/kazma-data). Kazma's data folder is not its
# install's code (store_registry.is_kazma_install_path); the setting
# workspace.home still wins.
ENV KAZMA_WORKSPACE_HOME=/app/kazma-data/workspace

# --host 0.0.0.0 is required inside Docker so the port mapping
# (ports: 8000:8000) actually reaches the service. Docker's network
# isolation provides the security boundary; 127.0.0.1 inside a
# container means only the container itself can reach the port.
ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]
CMD ["python", "-m", "uvicorn", "kazma_ui.app:create_app", "--factory", "--no-proxy-headers", "--no-server-header", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "15", "--ws-ping-interval", "20", "--ws-ping-timeout", "20"]
