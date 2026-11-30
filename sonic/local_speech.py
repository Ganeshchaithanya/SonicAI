"""Bounded keyless microphone recognition for the packaged SonicAI service."""

import os
import wave
from collections import deque
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import monotonic

from fastapi import HTTPException

decoder_lock = Lock()
decoder = None
recent_audio = deque()
LANGUAGE_MODELS = {"hi": "speech-hi", "kn": "speech-kn.bin", "ta": "speech-ta", "te": "speech-te.bin"}


def model_path():
    location = os.getenv("SONIC_WHISPER_MODEL")
    try:
        if location and os.access(location, os.R_OK) and Path(location).is_file():
            return Path(location)
    except OSError:
        pass
    return None


def release_decoder():
    """Release Whisper before loading the sentence encoder under decoder_lock."""
    global decoder
    decoder = None


def microphone_pcm(audio, mime):
    try:
        if mime != "audio/wav":
            raise ValueError("Expected WAV")
        with wave.open(BytesIO(audio)) as wav:
            frames = wav.getnframes()
            detail = (wav.getnchannels(), wav.getsampwidth(), wav.getframerate())
            if detail != (1, 2, 16_000) or not 0 < frames <= 240_000:
                raise ValueError("Invalid recording format or duration")
            samples = wav.readframes(frames)
            if len(samples) != frames * 2:
                raise ValueError("Incomplete PCM")
            return samples
    except (wave.Error, EOFError, ValueError) as exc:
        raise HTTPException(422, "Record a short 16 kHz microphone clip.") from exc


def load_decoder(path, beam):
    if path.is_dir():
        import onnx_asr
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        return onnx_asr.load_model("nemo-conformer-ctc", path, quantization="int8", sess_options=options,
                                   providers=["CPUExecutionProvider"])
    from pywhispercpp.model import Model

    return Model(str(path), n_threads=2, context_params={"use_gpu": False}, params_sampling_strategy=int(beam),
                 beam_search={"beam_size": 3, "patience": -1.0}, print_progress=False, print_realtime=False)


def transcribe_locally(audio, mime, language):
    global decoder
    import numpy as np

    path = model_path()
    if path is None:
        raise HTTPException(503, "Microphone transcription is unavailable.")
    pcm = microphone_pcm(audio, mime)
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    peak = np.max(np.abs(samples))
    if peak < 0.003:
        raise HTTPException(422, "No speech was detected")
    code = language.split("-")[0]
    model_name = LANGUAGE_MODELS.get(code)
    alternate = path.with_name(model_name) if model_name else None
    compact = alternate is not None and (alternate / "model.int8.onnx").is_file()
    localized = compact or alternate is not None and alternate.is_file()
    if localized and alternate is not None:
        path = alternate
    # Trim only the outer silence and leave short margins around the initial and final sounds.
    frame_size = 320
    frames = np.pad(samples, (0, (-len(samples)) % frame_size)).reshape(-1, frame_size)
    active = np.flatnonzero(np.max(np.abs(frames), axis=1) >= min(0.014, peak * 0.2))
    margin = 2_400 if localized and code == "kn" else 3_200
    samples = samples[max(0, active[0] * frame_size - margin):(active[-1] + 1) * frame_size + margin]
    if not decoder_lock.acquire(timeout=3):
        raise HTTPException(503, "Microphone transcription is busy. Try again.")
    try:
        current = monotonic()
        while recent_audio and recent_audio[0] + 60 <= current:
            recent_audio.popleft()
        if len(recent_audio) >= 36:
            raise HTTPException(429, "Microphone transcription is busy. Try again.")
        recent_audio.append(current)
        if decoder is None or decoder[0] != path:
            from .voice_knowledge import encoder

            release_decoder()
            encoder.cache_clear()
            decoder = (path, load_decoder(path, beam=localized and code == "kn"))
        if compact:
            text = decoder[1].recognize(samples)
        else:
            # A little trailing silence helps Whisper keep short commands intact.
            silence = 4_800 if localized and code == "kn" else 4_000
            samples = np.pad(samples, (0, max(silence, 24_000 - len(samples))))
            audio_context = min(1500, max(256, ((len(samples) + 319) // 320 + 95) // 32 * 32))
            segments = decoder[1].transcribe(samples, language=code, no_context=True, audio_ctx=audio_context,
                                             suppress_blank=True, temperature_inc=0.0)
            text = " ".join(segment.text.strip() for segment in segments).lstrip(" .\u200c\ufeff")
    except (ImportError, RuntimeError, OSError, ValueError, AttributeError) as exc:
        raise HTTPException(503, "Microphone transcription is unavailable.") from exc
    finally:
        decoder_lock.release()
    if not any(character.isalnum() for character in text) or text.startswith(("[", "(", "♪")):
        raise HTTPException(422, "No speech was detected")
    return text[:4000]
