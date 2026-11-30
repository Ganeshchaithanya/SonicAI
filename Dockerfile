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
ADD --checksum=sha256:ba23017f6972afaebdf7eb8c308606bd55609072057ee1578d62801ee18bc46e https://huggingface.co/ukta-app/indic-whisper-ggml/resolve/a3d637b/ggml-kn-base.bin /opt/sonic/speech-kn.bin
ADD --checksum=sha256:574b09d7c61b6b0fd92d85f919bb8d8d6a0b62a57f776f1a3a7644ecad8ff889 https://huggingface.co/ukta-app/indic-whisper-ggml/resolve/a3d637b/ggml-te-base.bin /opt/sonic/speech-te.bin
ADD --checksum=sha256:cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30 https://huggingface.co/ukta-app/indic-whisper-ggml/resolve/a3d637b/LICENSE /opt/sonic/indic-speech-LICENSE
ADD --checksum=sha256:c2044177b6d44494fe40be755466845a4c7bd1b5a5d1f6a15b33b2b4ba6011cd https://huggingface.co/OpenVoiceOS/ai4bharat-indicconformer-hi-onnx/resolve/8960b86/model.int8.onnx /opt/sonic/speech-hi/model.int8.onnx
ADD --checksum=sha256:152e58dc9469feb8f74fb006245616ad7cd91b3f7a5ace72ec53f970db10c981 https://huggingface.co/OpenVoiceOS/ai4bharat-indicconformer-hi-onnx/resolve/8960b86/vocab.txt /opt/sonic/speech-hi/vocab.txt
ADD --checksum=sha256:4bfb1d53736f8b675b784d6ece61f5b8e7ae73ca2c0ed4c232e9135ac44ab909 https://huggingface.co/OpenVoiceOS/ai4bharat-indicconformer-hi-onnx/resolve/8960b86/config.json /opt/sonic/speech-hi/config.json
ADD --checksum=sha256:b96af48383b0bd4b31014cddf3810e253c89865776264562a88926bfec339b48 https://huggingface.co/OpenVoiceOS/ai4bharat-indicconformer-ta-onnx/resolve/10e4394/model.int8.onnx /opt/sonic/speech-ta/model.int8.onnx
ADD --checksum=sha256:f5a7955261f7eb7156521eecaf17a89521a507d2b740a3a60a2e6f6fb9b3ad36 https://huggingface.co/OpenVoiceOS/ai4bharat-indicconformer-ta-onnx/resolve/10e4394/vocab.txt /opt/sonic/speech-ta/vocab.txt
ADD --checksum=sha256:4bfb1d53736f8b675b784d6ece61f5b8e7ae73ca2c0ed4c232e9135ac44ab909 https://huggingface.co/OpenVoiceOS/ai4bharat-indicconformer-ta-onnx/resolve/10e4394/config.json /opt/sonic/speech-ta/config.json
ADD --checksum=sha256:e5bc20552aeac6e99c3d2811f90695868e9918d9b8e0c69ebd70828f7dfda60f https://raw.githubusercontent.com/AI4Bharat/IndicConformerASR/master/LICENSE /opt/sonic/indicconformer-LICENSE
ADD --checksum=sha256:dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88 https://huggingface.co/intfloat/multilingual-e5-small/resolve/main/onnx/model_qint8_avx512_vnni.onnx /opt/sonic/model.onnx
ADD --checksum=sha256:cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865 https://huggingface.co/intfloat/multilingual-e5-small/resolve/main/onnx/sentencepiece.bpe.model /opt/sonic/sentencepiece.bpe.model
RUN chmod 0444 /opt/sonic/ggml-base-q5_1.bin /opt/sonic/speech-*.bin /opt/sonic/speech-*/* /opt/sonic/model.onnx /opt/sonic/sentencepiece.bpe.model
ENV SONIC_WHISPER_MODEL=/opt/sonic/ggml-base-q5_1.bin SONIC_QUESTION_MODEL=/opt/sonic
COPY sonic ./sonic
COPY frontend ./frontend
RUN python -m sonic.voice_knowledge
USER sonic
RUN test -r /opt/sonic/ggml-base-q5_1.bin && test -r /opt/sonic/model.onnx && test -r /opt/sonic/sentencepiece.bpe.model
EXPOSE 3000
CMD ["python", "-m", "sonic.preview", "--host", "0.0.0.0"]
