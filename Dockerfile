FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HF_HOME=/app/hf
WORKDIR /app
COPY pyproject.toml ./
COPY gishem ./gishem
COPY ahi ./ahi
COPY db ./db
COPY data ./data
# the whisper model is baked in so the first voice note on stage does not wait for a download
RUN pip install -e . \
 && python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')" \
 && useradd --system --uid 10001 ahi
# the model is baked in at build time: no hub lookups (and permission noise) per voice note
ENV HF_HUB_OFFLINE=1
USER ahi
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
CMD ["sh", "-c", "python -m ahi.cli init && python -m ahi.serve"]
