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
LANGUAGE_MODELS = {"hi": "speech-hi.bin", "kn": "speech-kn.bin", "ta": "speech-ta.bin", "te": "speech-te.bin"}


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
    # Trim only the outer silence and leave short margins around the initial and final sounds.
    frame_size = 320
    frames = np.pad(samples, (0, (-len(samples)) % frame_size)).reshape(-1, frame_size)
    active = np.flatnonzero(np.max(np.abs(frames), axis=1) >= min(0.014, peak * 0.2))
    samples = samples[max(0, active[0] * frame_size - 3_200):(active[-1] + 1) * frame_size + 3_200]
    code = language.split("-")[0]
    model_name = LANGUAGE_MODELS.get(code)
    localized = model_name is not None and path.with_name(model_name).is_file()
    if localized:
        path = path.with_name(model_name)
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
            from pywhispercpp.model import Model
            from .voice_knowledge import encoder

            release_decoder()
            encoder.cache_clear()
            # Only Kannada benefits from a small beam here. Greedy decoding keeps larger models within memory.
            beam = int(localized and code == "kn")
            decoder = (path, Model(str(path), n_threads=2, context_params={"use_gpu": False},
                                   params_sampling_strategy=beam, beam_search={"beam_size": 3, "patience": -1.0},
                                   print_progress=False, print_realtime=False))
        # A little trailing silence helps the decoder keep short commands intact.
        samples = np.pad(samples, (0, max(4000, 24000 - len(samples))))
        # Whisper's encoder consumes 320 samples per audio position. Limit the context to this clip.
        audio_context = min(1500, max(256, ((len(samples) + 319) // 320 + 95) // 32 * 32))
        segments = decoder[1].transcribe(samples, language=code, no_context=True, audio_ctx=audio_context,
                                         no_timestamps=localized and code == "hi", suppress_blank=True,
                                         temperature_inc=0.0)
        text = " ".join(segment.text.strip() for segment in segments).lstrip(" .\u200c\ufeff")
    except (ImportError, RuntimeError, OSError, ValueError, AttributeError) as exc:
        raise HTTPException(503, "Microphone transcription is unavailable.") from exc
    finally:
        decoder_lock.release()
    if not any(character.isalnum() for character in text) or text.startswith(("[", "(", "♪")):
        raise HTTPException(422, "No speech was detected")
    return text[:4000]
