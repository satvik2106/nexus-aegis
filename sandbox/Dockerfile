# Sandbox runner: talks to the Docker engine. Reachable only from the backend on an internal network.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY runner.py .
RUN useradd --create-home --uid 10001 runner
USER runner
CMD ["uvicorn", "runner:app", "--host", "0.0.0.0", "--port", "8200"]
