"""Transcripción con faster-whisper (Whisper large-v3, pesos abiertos) en GPU."""
import os
import re
import threading

import numpy as np

SR = 16000
MODEL_PATH = os.environ.get("WHISPER_MODEL", "large-v3")
LANG = os.environ.get("WHISPER_LANG", "es")

_model = None
_batched = None
_init_lock = threading.Lock()
GPU_LOCK = threading.Lock()  # una inferencia ASR a la vez

# Alucinaciones típicas de Whisper en silencios / ruido
HALLU = [
    "subtítulos realizados por", "subtitulos realizados por", "amara.org", "suscríbete",
    "gracias por ver", "subtítulos por la comunidad", "¡gracias por ver el video!",
    "mira el siguiente video", "transcripción realizada por",
]


def get_model():
    global _model, _batched
    with _init_lock:
        if _model is None:
            from faster_whisper import BatchedInferencePipeline, WhisperModel
            _model = WhisperModel(MODEL_PATH, device="cuda", compute_type="float16")
            _batched = BatchedInferencePipeline(model=_model)
    return _model, _batched


# Mejora para salas: quita retumbe grave, reduce ruido de fondo y normaliza dinámicamente el volumen
# (sube a quien habla lejos/bajo sin saturar a quien está cerca del micrófono).
ENHANCE = os.environ.get("AUDIO_ENHANCE",
                         "highpass=f=90,lowpass=f=7600,afftdn=nf=-25,dynaudnorm=f=200:g=11:p=0.9:m=20")
VAD = {"threshold": 0.35, "min_silence_duration_ms": 600, "speech_pad_ms": 300}


def _ffmpeg(args, data=None, timeout=3600):
    import subprocess
    ff = os.environ.get("FFMPEG", "ffmpeg")
    return subprocess.run([ff, "-nostdin", "-loglevel", "error", *args], input=data, capture_output=True,
                          timeout=timeout)


def decode(path: str, enhance=True) -> np.ndarray:
    """Decodifica cualquier audio/video a float32 mono 16 kHz usando ffmpeg (con mejora de voz)."""
    af = ["-af", ENHANCE] if enhance and ENHANCE else []
    r = _ffmpeg(["-i", path, "-vn", "-ac", "1", "-ar", str(SR), *af, "-f", "s16le", "-"])
    if (r.returncode != 0 or not r.stdout) and af:
        r = _ffmpeg(["-i", path, "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"])
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("ffmpeg no pudo decodificar el audio: " + r.stderr.decode(errors="ignore")[-400:])
    return np.frombuffer(r.stdout, dtype="<i2").astype(np.float32) / 32768.0


def enhance_array(audio: np.ndarray) -> np.ndarray:
    if not ENHANCE or not len(audio):
        return audio
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    r = _ffmpeg(["-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", "-", "-af", ENHANCE, "-f", "s16le", "-"],
                data=pcm, timeout=120)
    if r.returncode != 0 or not r.stdout:
        return audio
    return np.frombuffer(r.stdout, dtype="<i2").astype(np.float32) / 32768.0


def _is_hallucination(text: str) -> bool:
    t = text.strip().lower()
    if not t or len(t) < 2:
        return True
    if any(h in t for h in HALLU):
        return True
    # repeticiones absurdas ("no no no no no no ...")
    words = re.findall(r"\w+", t)
    if len(words) >= 8 and len(set(words)) <= 2:
        return True
    return False


def split_sentences(seg, max_len=12.0, hard_len=20.0):
    """Divide un segmento de Whisper en frases usando las marcas de tiempo por palabra."""
    words = getattr(seg, "words", None)
    if not words:
        return [{"start": seg.start, "end": seg.end, "text": seg.text.strip()}]
    out, cur = [], []

    def flush():
        if cur:
            text = "".join(w.word for w in cur).strip()
            if text:
                out.append({"start": cur[0].start, "end": cur[-1].end, "text": text})
        cur.clear()

    for w in words:
        cur.append(w)
        dur = cur[-1].end - cur[0].start
        tok = w.word.strip()
        end_sent = tok[-1:] in (".", "?", "!", "…") and len(cur) >= 3
        soft = tok[-1:] in (",", ";", ":") and dur >= max_len
        if end_sent or soft or dur >= hard_len:
            flush()
    flush()
    return out


def transcribe_file_audio(audio: np.ndarray, prompt: str = None, progress=None, on_segment=None):
    """Transcripción completa de alta calidad (batched). Devuelve lista de segmentos."""
    _, batched = get_model()
    dur = len(audio) / SR
    out = []
    with GPU_LOCK:
        kwargs = dict(language=LANG, batch_size=16, beam_size=5, vad_filter=True, word_timestamps=True,
                      vad_parameters=VAD)
        if prompt:
            kwargs["initial_prompt"] = prompt
        try:
            segments, _info = batched.transcribe(audio, **kwargs)
        except TypeError:
            kwargs.pop("initial_prompt", None)
            segments, _info = batched.transcribe(audio, **kwargs)
        for s in segments:
            if _is_hallucination(s.text):
                continue
            for p in split_sentences(s):
                seg = {"id": len(out), "start": round(p["start"], 2), "end": round(p["end"], 2), "text": p["text"]}
                out.append(seg)
                if on_segment:
                    on_segment(seg, out)
            if progress and dur:
                progress(min(0.999, s.end / dur))
    return out


def transcribe_window(audio: np.ndarray, offset: float, prompt: str = None):
    """Transcripción de una ventana (modo en vivo). Tiempos absolutos con offset."""
    model, _ = get_model()
    out = []
    audio = enhance_array(audio)
    with GPU_LOCK:
        segments, _info = model.transcribe(
            audio, language=LANG, beam_size=5, vad_filter=True, vad_parameters=VAD,
            condition_on_previous_text=False, initial_prompt=prompt or None, word_timestamps=True,
        )
        for s in segments:
            if _is_hallucination(s.text):
                continue
            for p in split_sentences(s):
                out.append({"start": round(p["start"] + offset, 2), "end": round(p["end"] + offset, 2), "text": p["text"]})
    return out
