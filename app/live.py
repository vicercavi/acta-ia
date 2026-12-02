"""Grabación en vivo: el navegador envía chunks PCM 16 kHz (int16) numerados; aquí se guardan,
se transcriben de forma incremental y al terminar se ensambla el audio completo."""
import os
import subprocess
import threading
import time
import traceback
import wave

import numpy as np

from . import asr, store

SR = 16000
MIN_WIN = 8.0     # segundos mínimos nuevos para lanzar una pasada
MAX_WIN = 28.0    # ventana máxima por pasada
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")

_state = {}
_slock = threading.Lock()


def cdir(mid):
    return store.mdir(mid) / "live"


def save_chunk(mid: str, seq: int, data: bytes):
    d = cdir(mid)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{seq:06d}.pcm"
    tmp = d / f".{seq:06d}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, p)


def received(mid):
    d = cdir(mid)
    if not d.exists():
        return []
    return sorted(int(p.stem) for p in d.glob("*.pcm"))


def contiguous(seqs):
    s, n = set(seqs), 0
    while n in s:
        n += 1
    return n


def missing(mid, last_seq):
    have = set(received(mid))
    return [i for i in range(last_seq + 1) if i not in have]


def _st(mid):
    with _slock:
        if mid not in _state:
            meta = store.get_meta(mid) or {}
            tr = store.get_transcript(mid) or {}
            _state[mid] = {"committed": meta.get("live_committed", 0.0), "segments": tr.get("segments", []),
                           "sizes": [], "busy": False}
        return _state[mid]


def _sizes(mid, st):
    n = contiguous(received(mid))
    d = cdir(mid)
    while len(st["sizes"]) < n:
        st["sizes"].append((d / f"{len(st['sizes']):06d}.pcm").stat().st_size // 2)
    return st["sizes"]


def _read(mid, sizes, t0, t1):
    s0, s1 = int(t0 * SR), int(t1 * SR)
    out, pos = [], 0
    d = cdir(mid)
    for i, n in enumerate(sizes):
        a, b = pos, pos + n
        pos = b
        if b <= s0:
            continue
        if a >= s1:
            break
        x = np.fromfile(d / f"{i:06d}.pcm", dtype="<i2")
        out.append(x[max(0, s0 - a):min(n, s1 - a)])
    if not out:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(out).astype(np.float32) / 32768.0


def step(mid):
    st = _st(mid)
    sizes = _sizes(mid, st)
    total = sum(sizes) / SR
    start = st["committed"]
    if total - start < MIN_WIN:
        store.update_meta(mid, duration=total)
        return
    end = min(total, start + MAX_WIN)
    audio = _read(mid, sizes, start, end)
    prompt = " ".join(s["text"] for s in st["segments"][-3:])[-200:]
    segs = asr.transcribe_window(audio, start, prompt=prompt)
    full = (end - start) >= MAX_WIN - 0.5
    commit, tail = [], []
    if len(segs) >= 2:
        commit, tail = segs[:-1], segs[-1:]
        new_c = max(commit[-1]["end"], tail[0]["start"] - 0.3)
    elif len(segs) == 1:
        if full or end - segs[0]["end"] > 2.0:
            commit, new_c = segs, segs[0]["end"]
        else:
            tail, new_c = segs, start
    else:
        new_c = end - 2.0 if (end - start) >= 15 else start
    for s in commit:
        s["id"] = len(st["segments"])
        st["segments"].append(s)
    st["committed"] = max(start, new_c)
    store.save_transcript(mid, {"segments": st["segments"], "tail": tail, "duration": total, "partial": True,
                                "live": True})
    store.update_meta(mid, live_committed=st["committed"], duration=total)


def loop():
    while True:
        try:
            for m in store.list_meetings():
                if m.get("status") == "recording" and m.get("source") == "live":
                    try:
                        step(m["id"])
                    except Exception:
                        traceback.print_exc()
        except Exception:
            traceback.print_exc()
        time.sleep(2)


def start():
    threading.Thread(target=loop, daemon=True, name="live").start()


def assemble(mid):
    """Concatena todos los chunks, guarda audio.wav (+ .m4a si hay ffmpeg) y devuelve float32."""
    seqs = received(mid)
    d = cdir(mid)
    pcm = np.concatenate([np.fromfile(d / f"{i:06d}.pcm", dtype="<i2") for i in seqs]) if seqs else np.zeros(0, "<i2")
    md = store.mdir(mid)
    wav = md / "audio.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    audio_name = "audio.wav"
    try:
        m4a = md / "audio.m4a"
        r = subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(wav),
                            "-af", "highpass=f=80,dynaudnorm=f=250:g=15:p=0.9", "-c:a", "aac", "-b:a", "64k",
                            "-movflags", "+faststart", str(m4a)], capture_output=True, timeout=1800)
        if r.returncode == 0 and m4a.exists() and m4a.stat().st_size > 0:
            audio_name = "audio.m4a"
            wav.unlink()
    except Exception:
        traceback.print_exc()
    with _slock:
        _state.pop(mid, None)
    store.update_meta(mid, audio=audio_name, duration=len(pcm) / SR,
                      assembled_seq=seqs[-1] if seqs else -1, assembled_dur=len(pcm) / SR)
    return pcm.astype(np.float32) / 32768.0


def chunks_seconds(mid):
    d = cdir(mid)
    return sum(p.stat().st_size for p in d.glob("*.pcm")) / 2 / SR if d.exists() else 0.0


def reopen(mid):
    """Vuelve a poner en grabación una reunión en vivo ya finalizada (se siguen agregando chunks).
    La transcripción en vivo continúa desde el final del audio ya ensamblado."""
    meta = store.get_meta(mid) or {}
    committed = meta.get("assembled_dur")
    if committed is None:
        committed = chunks_seconds(mid)
    with _slock:
        _state.pop(mid, None)
    store.update_meta(mid, finished=False, status="recording", stage="Grabando (continuación)", progress=0.0,
                      error=None, live_committed=float(committed), parts=int(meta.get("parts") or 1) + 1)
