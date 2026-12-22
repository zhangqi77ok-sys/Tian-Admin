FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY services/iot-service/pyproject.toml /app/services/iot-service/pyproject.toml
COPY services/iot-service/src /app/services/iot-service/src
COPY libs/tian-auth-sdk /app/libs/tian-auth-sdk

RUN uv pip install --system --no-cache /app/libs/tian-auth-sdk /app/services/iot-service

RUN useradd --create-home --shell /bin/bash --uid 10002 tian \
    && mkdir -p /app/data/iot-plugins \
    && chown -R tian:tian /app/data
USER tian

EXPOSE 8002
CMD ["uvicorn", "iot_service.main:app", "--host", "0.0.0.0", "--port", "8002"]
