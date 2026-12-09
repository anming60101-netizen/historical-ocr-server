FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends \
  tesseract-ocr tesseract-ocr-chi-tra tesseract-ocr-chi-tra-vert \
  tesseract-ocr-script-hant tesseract-ocr-script-hant-vert \
  libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN python -m compileall -q app
# Optional PaddleOCR and Kraken packages/models require a larger deployment image,
# verified compatible weights, and sufficient RAM before enabling those backends.
EXPOSE 10000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1"]
