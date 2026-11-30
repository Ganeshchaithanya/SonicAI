FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=3000
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 fonts-noto-core espeak-ng \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --no-create-home sonic
COPY sonic ./sonic
COPY frontend ./frontend
USER sonic
EXPOSE 3000
CMD ["python", "-m", "sonic.preview", "--host", "0.0.0.0"]
