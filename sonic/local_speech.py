"""Bounded keyless microphone recognition for the packaged SonicAI service."""

import os
import sys
import wave
from collections import deque
from ctypes import CDLL
from io import BytesIO
from pathlib import Path
from subprocess import DEVNULL, PIPE, SubprocessError, run
from threading import Lock
from time import monotonic

from fastapi import HTTPException

decoder_lock = Lock()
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


def recognize_conformer(path, samples):
    import onnx_asr
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    options.add_session_config_entry("session.disable_prepacking", "1")
    model = onnx_asr.load_model("nemo-conformer-ctc", path, quantization="int8", sess_options=options,
                                providers=["CPUExecutionProvider"])
    return model.recognize(samples)


def recognize_whisper(path, code, samples, localized):
    import numpy as np
    from pywhispercpp.model import Model

    model = Model(str(path), n_threads=2, context_params={"use_gpu": False},
                  params_sampling_strategy=int(localized and code == "kn"),
                  beam_search={"beam_size": 3, "patience": -1.0},
                  print_progress=False, print_realtime=False)
    # Trailing silence helps Whisper keep short commands intact.
    silence = 4_800 if localized and code == "kn" else 4_000
    samples = np.pad(samples, (0, max(silence, 24_000 - len(samples))))
    audio_context = min(1500, max(256, ((len(samples) + 319) // 320 + 95) // 32 * 32))
    segments = model.transcribe(samples, language=code, no_context=True, audio_ctx=audio_context,
                                suppress_blank=True, temperature_inc=0.0)
    return " ".join(segment.text.strip() for segment in segments).lstrip(" .\u200c\ufeff")


def transcribe_locally(audio, mime, language):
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
        from .voice_knowledge import encoder

        encoder.cache_clear()
        if sys.platform == "linux":
            trim = getattr(CDLL(None), "malloc_trim", None)
            if trim is not None:
                trim(0)
        # The child releases all native speech allocations before another model can run.
        result = run([sys.executable, "-m", "sonic.local_speech", str(path), code, str(int(localized))],
                     input=samples.astype("<f4", copy=False).tobytes(), stdout=PIPE,
                     stderr=DEVNULL, timeout=25, check=True)
        text = result.stdout.decode("utf-8").strip()
    except (ImportError, RuntimeError, OSError, ValueError, AttributeError, SubprocessError) as exc:
        raise HTTPException(503, "Microphone transcription is unavailable.") from exc
    finally:
        decoder_lock.release()
    if not any(character.isalnum() for character in text) or text.startswith(("[", "(", "♪")):
        raise HTTPException(422, "No speech was detected")
    return text[:4000]


if __name__ == "__main__":
    import numpy as np

    model_path_arg, code_arg, localized_arg = sys.argv[1:]
    model_file = Path(model_path_arg)
    signal = np.frombuffer(sys.stdin.buffer.read(), dtype="<f4").copy()
    if model_file.is_dir():
        transcription = recognize_conformer(model_file, signal)
    else:
        transcription = recognize_whisper(model_file, code_arg, signal, localized_arg == "1")
    sys.stdout.buffer.write(transcription.encode("utf-8"))
