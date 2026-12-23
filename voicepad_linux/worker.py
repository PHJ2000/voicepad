"""Offline recognizer process. A native CUDA error cannot take down the editor."""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

from .core import BOOST_FLOOR, BOOST_LIMIT, LANGUAGES, PROFILES, RATE, model_dir
from .protocol import read_request


def emit(kind: str, **values):
    print(json.dumps(dict(event=kind, **values), ensure_ascii=False), flush=True)


def gpu_ready():
    import ctypes

    import ctranslate2 as ct

    try:
        if not ct.get_cuda_device_count():
            return False
        for lib in ("libcublas.so.12", "libcudnn.so.9"):
            ctypes.CDLL(lib)
        return "int8_float16" in ct.get_supported_compute_types("cuda")
    except (OSError, RuntimeError, ValueError):
        return False


def open_engine(profile, device):
    from faster_whisper import WhisperModel

    if profile not in PROFILES or device not in ("auto", "cpu"):
        raise ValueError("설정을 확인하세요.")
    use_gpu = device == "auto" and gpu_ready()
    path = model_dir() / profile
    if not (path / "model.bin").is_file():
        raise FileNotFoundError("설치된 모델을 찾을 수 없습니다.")
    options = {
        "device": "cuda" if use_gpu else "cpu",
        "compute_type": "int8_float16" if use_gpu else "int8",
        "cpu_threads": min(6, os.cpu_count() or 2),
        "num_workers": 1,
        "local_files_only": True,
    }
    return WhisperModel(str(path), **options), options


def dictate(engine, pcm: bytes, language: str, *, draft=False, words="", boost=False):
    import numpy as np

    if language not in LANGUAGES or len(pcm) % 2:
        raise ValueError("입력 설정을 확인하세요.")
    if len(pcm) < RATE // 3:
        return ""
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    peak = np.max(np.abs(samples))
    if peak < (BOOST_FLOOR if boost else 0.0006):
        return ""
    if boost and peak < BOOST_LIMIT:
        # One gain per clip preserves dynamics across breaths. Suppress a
        # constant device offset before applying the bounded gain and VAD.
        samples -= samples.mean()
        peak = np.max(np.abs(samples))
        if peak < BOOST_FLOOR:
            return ""
        samples *= min(128, 0.2 / peak)
    # A preview is intentionally inexpensive. It is never appended to the final text.
    options = {
        "language": None if language == "auto" else language,
        "beam_size": 1 if draft else 3,
        "best_of": 1,
        "without_timestamps": True,
        "condition_on_previous_text": False,
        "temperature": 0.0,
        "vad_filter": True,
        "vad_parameters": {
            "min_silence_duration_ms": 550,
            "speech_pad_ms": 300,
            "min_speech_duration_ms": 100,
        },
    }
    if words.strip():
        options["hotwords"] = words.strip()[:180]
    segments, _info = engine.transcribe(samples, **options)
    return " ".join(" ".join(seg.text.strip() for seg in segments).split())


def serve():
    from faster_whisper.vad import get_vad_model

    from voicepad_captions import transcribe

    profile, device = sys.argv[1:]
    engine, opts = open_engine(profile, device)
    get_vad_model()
    if opts["device"] == "cuda":
        # Initialize lazy GPU kernels without having to record any sound.
        import numpy as np

        segments, _ = engine.transcribe(
            np.zeros(RATE // 2, dtype=np.float32),
            language="ko",
            beam_size=1,
            temperature=0.0,
            max_new_tokens=2,
            without_timestamps=True,
            vad_filter=False,
        )
        list(segments)
    emit(
        "ready", profile=profile, device=opts["device"], precision=opts["compute_type"]
    )
    pipe = sys.stdin.buffer
    while packet := read_request(pipe):
        job, pcm = packet
        del packet
        start = time.perf_counter()
        try:
            if job["op"] == "pcm":
                text = dictate(
                    engine,
                    pcm,
                    job["language"],
                    draft=job["draft"],
                    words=job["words"],
                    boost=job.get("boost", False),
                )
                emit("complete", text=text, latency=time.perf_counter() - start)
                del text
            elif job["op"] == "file":
                cues = transcribe(
                    Path(job["path"]),
                    language=job["language"],
                    engine=engine,
                    offline=True,
                    progress=lambda text, percent: emit(
                        "progress", text=text, percent=percent
                    ),
                )
                emit(
                    "complete",
                    cues=[asdict(c) for c in cues],
                    latency=time.perf_counter() - start,
                )
                del cues
            else:
                raise ValueError("잘못된 작업입니다.")
        except RuntimeError:
            # Restart without CUDA when a driver fails in the middle of inference.
            if opts["device"] == "cuda":
                raise
            emit("error", text="음성 인식에 실패했어요. 다른 모델을 시도하세요.")
        except (OSError, ValueError, EOFError):
            emit(
                "error",
                text="음성을 찾지 못했어요. 오디오 형식과 선택한 언어를 확인하세요.",
            )
        finally:
            del job, pcm


if __name__ == "__main__":
    os.environ["HF_HUB_OFFLINE"] = os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        serve()
    except Exception as exc:  # noqa: BLE001 - report only exception type across the process boundary
        # Native error paths must not log user prompts, audio, paths or transcripts.
        emit("crash", reason=type(exc).__name__)
        sys.exit(1)
