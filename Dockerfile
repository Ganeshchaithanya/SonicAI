# syntax=docker/dockerfile:1.7
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=3000
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 fonts-noto-core espeak-ng \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --no-create-home sonic \
    && install -d -m 0755 /opt/sonic
ADD --checksum=sha256:422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898 https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin /opt/sonic/ggml-base-q5_1.bin
RUN chmod 0444 /opt/sonic/ggml-base-q5_1.bin
ENV SONIC_WHISPER_MODEL=/opt/sonic/ggml-base-q5_1.bin
COPY sonic ./sonic
COPY frontend ./frontend
USER sonic
RUN test -r /opt/sonic/ggml-base-q5_1.bin
EXPOSE 3000
CMD ["python", "-m", "sonic.preview", "--host", "0.0.0.0"]
