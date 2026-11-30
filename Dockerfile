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
ADD --checksum=sha256:dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88 https://huggingface.co/intfloat/multilingual-e5-small/resolve/main/onnx/model_qint8_avx512_vnni.onnx /opt/sonic/model.onnx
ADD --checksum=sha256:cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865 https://huggingface.co/intfloat/multilingual-e5-small/resolve/main/onnx/sentencepiece.bpe.model /opt/sonic/sentencepiece.bpe.model
RUN chmod 0444 /opt/sonic/ggml-base-q5_1.bin /opt/sonic/model.onnx /opt/sonic/sentencepiece.bpe.model
ENV SONIC_WHISPER_MODEL=/opt/sonic/ggml-base-q5_1.bin SONIC_QUESTION_MODEL=/opt/sonic
COPY sonic ./sonic
COPY frontend ./frontend
RUN python -m sonic.voice_knowledge
USER sonic
RUN test -r /opt/sonic/ggml-base-q5_1.bin && test -r /opt/sonic/model.onnx && test -r /opt/sonic/sentencepiece.bpe.model
EXPOSE 3000
CMD ["python", "-m", "sonic.preview", "--host", "0.0.0.0"]
