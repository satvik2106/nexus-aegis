FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY sim ./sim
RUN useradd --create-home --uid 10001 sim
USER sim
CMD ["python", "-m", "sim"]
