FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ .

COPY frontend /frontend

ENV HF_HOME=/app/.hf_cache
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

CMD ["python", "main.py", "--serve", "--host", "0.0.0.0", "--port", "8000", "--no-browser"]