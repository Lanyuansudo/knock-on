FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    EVENT_VAULT_PATH=/vault \
    KNOCK_BIND=0.0.0.0 \
    KNOCK_PORT=8765 \
    PYTHONPATH=/app/scripts

WORKDIR /app

COPY scripts/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY app /app/app
COPY scripts /app/scripts

USER 501:20

EXPOSE 8765

CMD ["python", "app/server.py"]
