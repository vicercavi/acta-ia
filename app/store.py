"""Almacenamiento en disco: una carpeta por reunión con meta.json, audio, transcript.json, summary.json."""
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DATA_DIR", BASE / "data"))
MEET = DATA / "meetings"
UPLOADS = DATA / "uploads"
MEET.mkdir(parents=True, exist_ok=True)
UPLOADS.mkdir(parents=True, exist_ok=True)

_lock = threading.RLock()
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def new_id(prefix="m"):
    return f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:5]}"


def valid_id(mid: str) -> bool:
    return bool(ID_RE.match(mid or ""))


def mdir(mid: str) -> Path:
    if not valid_id(mid):
        raise ValueError("id inválido")
    return MEET / mid


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def exists(mid: str) -> bool:
    return valid_id(mid) and (mdir(mid) / "meta.json").exists()


def create(mid: str, **meta):
    with _lock:
        d = mdir(mid)
        d.mkdir(parents=True, exist_ok=True)
        base = {
            "id": mid,
            "title": meta.pop("title", None) or "Reunión sin título",
            "created": time.time(),
            "status": "new",
            "progress": 0.0,
            "stage": "",
            "duration": None,
        }
        base.update(meta)
        write_json(d / "meta.json", base)
        return base


def get_meta(mid: str):
    return read_json(mdir(mid) / "meta.json")


def update_meta(mid: str, **kw):
    with _lock:
        m = get_meta(mid) or {"id": mid}
        m.update(kw)
        m["updated"] = time.time()
        write_json(mdir(mid) / "meta.json", m)
        return m


def list_meetings():
    out = []
    for d in MEET.iterdir():
        if d.is_dir():
            m = read_json(d / "meta.json")
            if m:
                out.append(m)
    out.sort(key=lambda m: m.get("created", 0), reverse=True)
    return out


def get_transcript(mid):
    return read_json(mdir(mid) / "transcript.json")


def save_transcript(mid, tr):
    write_json(mdir(mid) / "transcript.json", tr)


def get_summary(mid):
    return read_json(mdir(mid) / "summary.json")


def save_summary(mid, s):
    write_json(mdir(mid) / "summary.json", s)


def audio_path(mid):
    m = get_meta(mid) or {}
    a = m.get("audio")
    return (mdir(mid) / a) if a else None
