FROM mcr.microsoft.com/playwright/python:v1.50.0-jammy

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY pyproject.toml README.md ./
COPY src ./src
COPY config ./config
COPY catalogue ./catalogue

RUN pip install --upgrade pip && pip install . fastapi uvicorn python-docx httpx

EXPOSE 8000
CMD ["a11y-audit", "serve", "--host", "0.0.0.0", "--port", "8000", "--db", "/data/audit.db"]
