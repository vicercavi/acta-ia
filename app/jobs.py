"""Cola de trabajos pesados (transcribir, resumir, finalizar grabaciones en vivo)."""
import queue
import threading
import time
import traceback

from . import asr, llm, store, live

Q: "queue.Queue[tuple]" = queue.Queue()
_pending = set()
_plock = threading.Lock()


def busy(mid: str) -> bool:
    """¿Hay un trabajo en cola o en curso para esta reunión?"""
    with _plock:
        return any(m == mid for _, m in _pending)


def enqueue(kind: str, mid: str):
    # Mientras se está grabando (o continuando) una sesión en vivo, solo se admite finalizarla.
    if kind != "finalize_live" and (store.get_meta(mid) or {}).get("status") == "recording":
        return
    with _plock:
        if (kind, mid) in _pending:
            return
        _pending.add((kind, mid))
    store.update_meta(mid, status="queued", stage="En cola", progress=0.0, error=None)
    Q.put((kind, mid))


class Throttle:
    def __init__(self, mid, every=2.0):
        self.mid, self.every, self.t = mid, every, 0.0

    def __call__(self, **kw):
        now = time.time()
        if now - self.t >= self.every:
            self.t = now
            store.update_meta(self.mid, **kw)


def transcribe(mid: str, audio=None):
    meta = store.get_meta(mid)
    path = store.audio_path(mid)
    store.update_meta(mid, status="transcribing", stage="Decodificando audio", progress=0.0)
    if audio is None:
        audio = asr.decode(str(path))
    dur = len(audio) / asr.SR
    store.update_meta(mid, duration=dur, stage="Transcribiendo con Whisper large-v3")
    thr = Throttle(mid, 3.0)
    t0 = time.time()

    def on_seg(seg, allsegs):
        if len(allsegs) % 25 == 0:
            store.save_transcript(mid, {"segments": allsegs, "duration": dur, "partial": True})

    segs = asr.transcribe_file_audio(
        audio, prompt=meta.get("context") or None,
        progress=lambda p: thr(progress=p, stage="Transcribiendo con Whisper large-v3"),
        on_segment=on_seg,
    )
    old = store.get_transcript(mid) or {}
    store.save_transcript(mid, {"segments": segs, "duration": dur, "language": asr.LANG,
                                "speakers": old.get("speakers", {}), "edited": False,
                                "asr_model": "whisper-large-v3", "asr_seconds": round(time.time() - t0, 1)})
    return segs, dur


def summarize(mid: str):
    meta = store.get_meta(mid)
    tr = store.get_transcript(mid) or {}
    segs = tr.get("segments") or []
    if not segs:
        store.update_meta(mid, status="ready", stage="Sin voz detectada", progress=1.0)
        return
    if not llm.health().get("ok"):
        store.update_meta(mid, status="waiting_llm", stage="Transcripción lista · esperando al modelo de lenguaje",
                          progress=0.0)
        return
    store.update_meta(mid, status="summarizing", stage="Generando resumen", progress=0.0)
    t0 = time.time()
    s = llm.summarize(segs, tr.get("duration") or meta.get("duration"), meta.get("context") or "",
                      progress=lambda p, msg: store.update_meta(mid, progress=p, stage=msg))
    s["_segundos"] = round(time.time() - t0, 1)
    s["_generado"] = time.time()
    store.save_summary(mid, s)
    upd = {"status": "ready", "stage": "Listo", "progress": 1.0}
    if meta.get("auto_title", True) and s.get("titulo"):
        upd["title"] = s["titulo"]
    store.update_meta(mid, **upd)


def _run(kind, mid):
    if kind == "process":
        transcribe(mid)
        summarize(mid)
    elif kind == "summarize":
        summarize(mid)
    elif kind == "finalize_live":
        audio = live.assemble(mid)
        transcribe(mid, audio=audio)
        summarize(mid)


def worker():
    while True:
        kind, mid = Q.get()
        try:
            _run(kind, mid)
        except Exception as e:  # noqa
            traceback.print_exc()
            try:
                store.update_meta(mid, status="error", stage="Error", error=f"{type(e).__name__}: {e}")
            except Exception:
                pass
        finally:
            with _plock:
                _pending.discard((kind, mid))


def _llm_watch():
    while True:
        time.sleep(30)
        try:
            waiting = [m for m in store.list_meetings() if m.get("status") == "waiting_llm"]
            if waiting and llm.health().get("ok"):
                for m in waiting:
                    enqueue("summarize", m["id"])
        except Exception:
            traceback.print_exc()


def start():
    threading.Thread(target=worker, daemon=True, name="jobs").start()
    threading.Thread(target=_llm_watch, daemon=True, name="llm-watch").start()
    # reanudar trabajos interrumpidos
    for m in store.list_meetings():
        st = m.get("status")
        if st in ("queued", "transcribing"):
            enqueue("finalize_live" if m.get("source") == "live" and m.get("finished") else "process", m["id"])
        elif st == "summarizing":
            enqueue("summarize", m["id"])
