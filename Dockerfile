FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 zerox \
    && mkdir /data && chown zerox:zerox /data
COPY app ./app
COPY scripts/seed_demo.py ./scripts/seed_demo.py
COPY examples/incident-runbook.md ./examples/incident-runbook.md
COPY docs/phase2-query-trace.json ./docs/phase2-query-trace.json
USER zerox
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
