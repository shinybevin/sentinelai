FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY dashboard ./dashboard
COPY config ./config

ENV PYTHONUNBUFFERED=1
ENV PORT=8080

CMD ["sh", "-c", "if [ \"$SERVICE_ROLE\" = \"worker\" ]; then exec uvicorn app.worker:app --host 0.0.0.0 --port 8080; else exec uvicorn app.ui:app --host 0.0.0.0 --port 8080; fi"]
