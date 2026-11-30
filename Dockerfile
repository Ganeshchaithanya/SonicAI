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
ADD --checksum=sha256:818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7 https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin /opt/sonic/ggml-tiny-q5_1.bin
RUN chmod 0444 /opt/sonic/ggml-tiny-q5_1.bin
ENV SONIC_WHISPER_MODEL=/opt/sonic/ggml-tiny-q5_1.bin
COPY sonic ./sonic
COPY frontend ./frontend
USER sonic
RUN test -r /opt/sonic/ggml-tiny-q5_1.bin
EXPOSE 3000
CMD ["python", "-m", "sonic.preview", "--host", "0.0.0.0"]
