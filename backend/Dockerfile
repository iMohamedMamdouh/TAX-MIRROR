FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

# Poppler (pdftotext/pdftoppm) + Tesseract (ara+eng) for the corpus and OCR, ffmpeg (audio duration / decoding),
# WeasyPrint libs for PDF.
RUN apt-get update && apt-get install -y --no-install-recommends \
        poppler-utils tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng ffmpeg \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-dev.txt requirements-ml.txt ./
ARG INSTALL_DEV=false
ARG INSTALL_ML=true
RUN if [ "$INSTALL_DEV" = "true" ]; then pip install -r requirements-dev.txt; else pip install -r requirements.txt; fi
# CPU-only torch keeps the image ~2 GB smaller than the default CUDA wheels.
RUN if [ "$INSTALL_ML" = "true" ]; then \
        pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements-ml.txt; \
    fi
# Model weights live in a volume (HF_HOME) so they download once, not per build.
ENV HF_HOME=/models
# Refuse decompression bombs inside OpenCV too (uploads are also checked from their headers first).
ENV OPENCV_IO_MAX_IMAGE_PIXELS=50000000

COPY . .

# /data/corpus, /data/tts-cache: production volumes (docker-compose.prod.yml); created here so the volume belongs to app.
RUN useradd --create-home --uid 1000 app && mkdir -p /models /data/corpus /data/tts-cache && chown -R app /app /models /data
USER app

EXPOSE 8000
CMD ["gunicorn", "app.main:app", "-k", "uvicorn.workers.UvicornWorker", "-w", "2", "-b", "0.0.0.0:8000", "--timeout", "120"]
