FROM python:3.11-slim AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        pkg-config \
        libpoppler-cpp-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY polaris ./polaris

RUN pip install --no-cache-dir --prefix=/install .


FROM python:3.11-slim

# poppler-utils provides /usr/bin/pdftotext used by parsers and PDF-image detection.
# libpoppler-cpp0v5 is the runtime ABI needed by the Python pdftotext binding.
# lnav is the TUI log viewer used by 'polaris logs view'.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        lnav \
        poppler-utils \
        libpoppler-cpp0v5 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

WORKDIR /app
# alembic.ini and migrations live at WORKDIR so 'polaris run' (via Config("alembic.ini")) finds them.
COPY alembic.ini ./
COPY migrations ./migrations

ENV PYTHONUNBUFFERED=1
ENV DATA_DIR=/data
# faster-whisper model cache lives on the persistent volume so it isn't re-downloaded per container.
ENV STT_MODEL_DIR=/data/whisper_models

VOLUME ["/data"]

ENTRYPOINT ["polaris"]
CMD ["run"]
