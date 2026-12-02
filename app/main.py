"""Asistente de Reuniones (Acta IA) — API + frontend estático.
Ejecutar: uvicorn app.main:app --host 0.0.0.0 --port 8077
"""
import json
import mimetypes
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import auth, export, jobs, live, llm, mailer, store

APP_DIR = Path(__file__).resolve().parent
COOKIE = "ar_session"
MAX_PART = 16 * 1024 * 1024
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".ogg", ".opus", ".webm", ".flac", ".aac", ".mp4", ".mkv", ".mov", ".wma",
             ".amr", ".3gp"}
PUBLIC_API = ("/api/login", "/api/health", "/api/logout")

mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/ogg", ".opus")

app = FastAPI(title="Acta IA")


@app.middleware("http")
async def auth_mw(request: Request, call_next):
    p = request.url.path
    request.state.user = auth.read_session(request.cookies.get(COOKIE))
    if p.startswith("/api/") and p not in PUBLIC_API and not p.startswith("/api/share/"):
        if not request.state.user:
            return JSONResponse({"detail": "no autorizado"}, status_code=401)
    return await call_next(request)


@app.on_event("startup")
def _startup():
    auth.ensure_admin()
    # reuniones antiguas sin dueño → del administrador
    for m in store.list_meetings():
        if not m.get("owner"):
            store.update_meta(m["id"], owner="admin")
    jobs.start()
    live.start()


def _user(request: Request):
    return request.state.user


def _admin(request: Request):
    u = _user(request)
    if not u or u["role"] != "admin":
        raise HTTPException(403, "Solo para administradores")
    return u


def _need(mid, request: Request):
    if not store.exists(mid):
        raise HTTPException(404, "Reunión no encontrada")
    meta = store.get_meta(mid)
    if not auth.can_access(_user(request), meta):
        raise HTTPException(404, "Reunión no encontrada")
    return meta


def _slug(text, default="reunion"):
    t = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return (re.sub(r"[^\w-]+", "_", t).strip("_") or default)[:60]


def _attach(name):
    return {"Content-Disposition": f"attachment; filename=\"{_slug(name)}\"; filename*=UTF-8''{quote(name)}"}


# ------------------------------------------------------------ sesión / usuarios
@app.post("/api/login")
async def login(request: Request):
    body = await request.json()
    res = auth.login(str(body.get("username", "")), str(body.get("password", "")))
    if not res:
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    username, tok = res
    r = JSONResponse({"ok": True, "user": auth.public_user(username, auth.users()[username])})
    secure = request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
    r.set_cookie(COOKIE, tok, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=secure)
    return r


@app.post("/api/logout")
def logout():
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE)
    return r


@app.get("/api/health")
def health():
    return {"ok": True, "auth": True, "llm": llm.health(), "queue": jobs.Q.qsize(), "smtp": mailer.configured()}


@app.get("/api/me")
def me(request: Request):
    return _user(request)


@app.post("/api/me/password")
async def change_password(request: Request):
    u = _user(request)
    body = await request.json()
    if not auth.login(u["username"], str(body.get("current", ""))):
        raise HTTPException(400, "La contraseña actual no es correcta")
    try:
        auth.update_user(u["username"], password=str(body.get("new", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    # nueva sesión (la anterior queda invalidada)
    _, tok = auth.login(u["username"], str(body["new"]))
    r = JSONResponse({"ok": True})
    r.set_cookie(COOKIE, tok, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                 secure=request.headers.get("x-forwarded-proto") == "https")
    return r


@app.get("/api/users")
def list_users(request: Request):
    _admin(request)
    counts = {}
    for m in store.list_meetings():
        counts[m.get("owner")] = counts.get(m.get("owner"), 0) + 1
    return [{**auth.public_user(k, d), "meetings": counts.get(k, 0)} for k, d in sorted(auth.users().items())]


@app.post("/api/users")
async def create_user(request: Request):
    _admin(request)
    b = await request.json()
    try:
        return auth.create_user(str(b.get("username", "")).strip().lower(), str(b.get("password", "")),
                                name=str(b.get("name", "")).strip(), role=b.get("role", "user"),
                                email=str(b.get("email", "")).strip())
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.patch("/api/users/{username}")
async def patch_user(username: str, request: Request):
    _admin(request)
    b = await request.json()
    try:
        return auth.update_user(username, password=b.get("password"), name=b.get("name"), email=b.get("email"),
                                role=b.get("role"))
    except KeyError:
        raise HTTPException(404, "Usuario no encontrado")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/users/{username}")
def del_user(username: str, request: Request):
    u = _admin(request)
    if username == u["username"]:
        raise HTTPException(400, "No puedes eliminar tu propio usuario")
    try:
        auth.delete_user(username)
    except KeyError:
        raise HTTPException(404, "Usuario no encontrado")
    except ValueError as e:
        raise HTTPException(400, str(e))
    for m in store.list_meetings():  # sus reuniones pasan al administrador
        if m.get("owner") == username:
            store.update_meta(m["id"], owner=u["username"])
    return {"ok": True}


# ------------------------------------------------------------------ reuniones
@app.get("/api/meetings")
def meetings(request: Request):
    u = _user(request)
    return [m for m in store.list_meetings() if auth.can_access(u, m)]


@app.get("/api/meetings/{mid}")
def meeting(mid: str, request: Request):
    return _need(mid, request)


@app.patch("/api/meetings/{mid}")
async def patch_meeting(mid: str, request: Request):
    _need(mid, request)
    body = await request.json()
    upd = {}
    if "title" in body:
        upd["title"] = str(body["title"])[:200]
        upd["auto_title"] = False
    if "context" in body:
        upd["context"] = str(body["context"])[:2000]
    return store.update_meta(mid, **upd)


@app.delete("/api/meetings/{mid}")
def delete_meeting(mid: str, request: Request):
    _need(mid, request)
    for s in auth.shares_for(mid):
        auth.revoke_share(s["token"])
    shutil.rmtree(store.mdir(mid), ignore_errors=True)
    return {"ok": True}


@app.get("/api/meetings/{mid}/transcript")
def transcript(mid: str, request: Request):
    _need(mid, request)
    return store.get_transcript(mid) or {"segments": []}


@app.put("/api/meetings/{mid}/transcript")
async def put_transcript(mid: str, request: Request):
    _need(mid, request)
    body = await request.json()
    tr = store.get_transcript(mid) or {}
    segs = []
    for s in body.get("segments", []):
        text = str(s.get("text", "")).strip()
        if not text:
            continue
        segs.append({"id": len(segs), "start": float(s["start"]), "end": float(s["end"]), "text": text,
                     **({"speaker": str(s["speaker"])[:60]} if s.get("speaker") else {})})
    tr["segments"] = segs
    if "speakers" in body:
        tr["speakers"] = body["speakers"]
    tr["edited"] = True
    tr["edited_at"] = time.time()
    store.save_transcript(mid, tr)
    return {"ok": True, "n": len(segs)}


@app.get("/api/meetings/{mid}/summary")
def summary(mid: str, request: Request):
    _need(mid, request)
    s = store.get_summary(mid) or {}
    s.pop("_notas", None)
    return s


@app.post("/api/meetings/{mid}/summarize")
def resummarize(mid: str, request: Request):
    _need(mid, request)
    jobs.enqueue("summarize", mid)
    return {"ok": True}


@app.post("/api/meetings/{mid}/retranscribe")
def retranscribe(mid: str, request: Request):
    _need(mid, request)
    jobs.enqueue("process", mid)
    return {"ok": True}


@app.post("/api/meetings/{mid}/ask")
async def ask(mid: str, request: Request):
    meta = _need(mid, request)
    body = await request.json()
    q = str(body.get("question", "")).strip()
    if not q:
        raise HTTPException(400, "Pregunta vacía")
    tr = store.get_transcript(mid) or {}
    segs = tr.get("segments") or []
    if not segs:
        raise HTTPException(409, "La reunión aún no tiene transcripción")
    summ = store.get_summary(mid)

    def gen():
        try:
            for piece in llm.ask_stream(segs, tr.get("duration") or meta.get("duration"), q, summ,
                                        body.get("history")):
                yield f"data: {json.dumps({'t': piece}, ensure_ascii=False)}\n\n"
        except Exception as e:  # noqa
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        yield "data: {\"done\": true}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- audio (Range)
def _serve_audio(path: Path, request: Request):
    if not path or not path.exists():
        raise HTTPException(404, "Audio no disponible")
    size = path.stat().st_size
    ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    rng = request.headers.get("range")
    if not rng:
        return FileResponse(path, media_type=ctype, headers={"Accept-Ranges": "bytes"})
    m = re.match(r"bytes=(\d*)-(\d*)", rng)
    if not m:
        raise HTTPException(416)
    a = int(m.group(1)) if m.group(1) else None
    b = int(m.group(2)) if m.group(2) else None
    if a is None:
        a, b = size - (b or 0), size - 1
    b = min(size - 1, b if b is not None else size - 1, a + 8 * 1024 * 1024 - 1)
    if a > b or a >= size:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    length = b - a + 1

    def it():
        with open(path, "rb") as f:
            f.seek(a)
            left = length
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    return StreamingResponse(it(), status_code=206, media_type=ctype, headers={
        "Content-Range": f"bytes {a}-{b}/{size}", "Accept-Ranges": "bytes", "Content-Length": str(length)})


@app.get("/api/meetings/{mid}/audio")
def audio(mid: str, request: Request):
    _need(mid, request)
    return _serve_audio(store.audio_path(mid), request)


# ------------------------------------------------------- subida por partes
@app.post("/api/uploads")
async def upload_init(request: Request):
    body = await request.json()
    name = os.path.basename(str(body.get("filename", "audio")))
    ext = os.path.splitext(name)[1].lower()
    if ext not in AUDIO_EXT:
        raise HTTPException(400, f"Formato no soportado: {ext}")
    mid = store.new_id("m")
    store.create(mid, title=body.get("title") or os.path.splitext(name)[0].replace("_", " "),
                 source="upload", original_name=name, context=str(body.get("context", ""))[:2000],
                 auto_title=not body.get("title"), status="uploading", stage="Subiendo audio",
                 audio=f"audio{ext}", size=int(body.get("size") or 0), owner=_user(request)["username"])
    return {"id": mid}


@app.put("/api/uploads/{mid}/{idx}")
async def upload_part(mid: str, idx: int, request: Request):
    meta = _need(mid, request)
    if meta.get("status") != "uploading":
        raise HTTPException(409, "La subida ya fue cerrada")
    data = await request.body()
    if len(data) > MAX_PART:
        raise HTTPException(413, "Parte demasiado grande")
    d = store.mdir(mid) / "parts"
    d.mkdir(exist_ok=True)
    tmp = d / f".{idx:05d}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, d / f"{idx:05d}.part")
    return {"ok": True}


@app.post("/api/uploads/{mid}/complete")
async def upload_complete(mid: str, request: Request):
    meta = _need(mid, request)
    body = await request.json()
    n = int(body.get("parts", 0))
    d = store.mdir(mid) / "parts"
    miss = [i for i in range(n) if not (d / f"{i:05d}.part").exists()]
    if miss:
        return {"ok": False, "missing": miss}
    out = store.mdir(mid) / meta["audio"]
    with open(out, "wb") as f:
        for i in range(n):
            with open(d / f"{i:05d}.part", "rb") as p:
                shutil.copyfileobj(p, f)
    shutil.rmtree(d, ignore_errors=True)
    store.update_meta(mid, size=out.stat().st_size)
    jobs.enqueue("process", mid)
    return {"ok": True, "id": mid}


# ------------------------------------------------------------- grabación en vivo
LIVE_RE = re.compile(r"^live-[A-Za-z0-9_-]{4,70}$")


def _live_meta(sid, request, title=None):
    if not LIVE_RE.match(sid):
        raise HTTPException(400, "id de sesión inválido")
    if not store.exists(sid):
        store.create(sid, title=title or f"Grabación {time.strftime('%d/%m/%Y %H:%M')}", source="live",
                     status="recording", stage="Grabando", auto_title=not title, owner=_user(request)["username"])
    return _need(sid, request)


@app.post("/api/live/{sid}/start")
async def live_start(sid: str, request: Request):
    body = await request.json()
    m = _live_meta(sid, request, body.get("title"))
    if body.get("context"):
        store.update_meta(sid, context=str(body["context"])[:2000])
    return m


@app.put("/api/live/{sid}/chunk/{seq}")
async def live_chunk(sid: str, seq: int, request: Request):
    meta = _live_meta(sid, request, request.query_params.get("title"))
    data = await request.body()
    if len(data) > MAX_PART or len(data) % 2:
        raise HTTPException(400, "chunk inválido")
    held = False
    done = meta.get("assembled_seq")
    if done is None:  # reuniones antiguas: lo ya recibido es lo finalizado
        rec = live.received(sid)
        done = rec[-1] if rec else -1
    if meta.get("finished") and seq > int(done):
        # Continuación de una grabación ya finalizada: se reabre (si no se está procesando aún).
        if jobs.busy(sid):
            held = True  # se guarda; se integrará al volver a finalizar
        else:
            live.reopen(sid)
    live.save_chunk(sid, seq, data)
    store.update_meta(sid, last_chunk=time.time())
    return {"ok": True, "held": held}


@app.get("/api/live/{sid}/status")
def live_status(sid: str, request: Request):
    if not store.exists(sid):
        return {"exists": False, "received": []}
    meta = _need(sid, request)
    rec = live.received(sid)
    return {"exists": True, "received": rec, "next_seq": (rec[-1] + 1) if rec else 0,
            "seconds": live.chunks_seconds(sid), "busy": jobs.busy(sid), "meta": meta}


@app.post("/api/live/{sid}/finish")
async def live_finish(sid: str, request: Request):
    meta = _need(sid, request)
    body = await request.json()
    rec = live.received(sid)
    last = int(body.get("last_seq", rec[-1] if rec else -1))
    miss = live.missing(sid, last)
    if miss:
        return {"ok": False, "missing": miss}
    if meta.get("finished"):
        done = meta.get("assembled_seq")
        if done is None or last <= int(done):
            return {"ok": True}          # ya finalizada con todo este audio
        if jobs.busy(sid):
            return {"ok": False, "busy": True}  # aún procesando la parte anterior: reintentar
        live.reopen(sid)
    store.update_meta(sid, finished=True)
    jobs.enqueue("finalize_live", sid)
    return {"ok": True}


# ------------------------------------------------------------------ exportar
PARTS = {"acta": ("acta",), "transcripcion": ("transcripcion",), "completo": ("acta", "transcripcion")}


async def _export_file(meta, s, tr, fmt, parts):
    parts_t = PARTS.get(parts, PARTS["completo"])
    title = s.get("titulo") or meta.get("title") or "reunion"
    label = {"acta": "Acta", "transcripcion": "Transcripcion", "completo": "Acta_y_transcripcion"}.get(parts, "Acta")
    if fmt == "docx":
        data = await run_in_threadpool(export.build_docx, meta, s, tr, parts_t)
        mt = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif fmt == "pdf":
        data = await run_in_threadpool(export.build_pdf, meta, s, tr, parts_t)
        mt = "application/pdf"
    else:
        raise HTTPException(400, "Formato no soportado")
    return Response(data, media_type=mt, headers=_attach(f"{label} - {title}.{fmt}"))


@app.get("/api/meetings/{mid}/export.{fmt}")
async def export_any(mid: str, fmt: str, request: Request, parts: str = "completo"):
    meta = _need(mid, request)
    s = store.get_summary(mid) or {}
    tr = store.get_transcript(mid) or {}
    if fmt == "md":
        return _export_md(meta, s, tr)
    if fmt == "srt":
        return _export_srt(meta, tr)
    return await _export_file(meta, s, tr, fmt, parts)


def _export_md(meta, s, tr):
    long = (tr.get("duration") or 0) >= 3600
    L = [f"# {s.get('titulo') or meta.get('title')}", ""]
    if s:
        L += [f"**Tipo:** {s.get('tipo_reunion','')}  ", f"**Duración:** {llm.fmt_ts(tr.get('duration') or 0, True)}", "",
              f"> {s.get('tldr','')}", "", "## Resumen ejecutivo", s.get("resumen_ejecutivo", ""), "",
              f"**Objetivo:** {s.get('objetivo','')}", ""]
        if s.get("participantes"):
            L += ["## Participantes"] + [f"- **{p['nombre']}** — {p['rol']}" for p in s["participantes"]] + [""]
        L.append("## Temas tratados")
        for t in s.get("temas", []):
            L += [f"### {t['titulo']} `[{t['inicio']}–{t['fin']}]`", t.get("resumen", "")]
            L += [f"- {p}" for p in t.get("puntos_clave", [])] + [""]
        if s.get("decisiones"):
            L += ["## Decisiones"] + [f"- {d['decision']} `[{d['t']}]`" for d in s["decisiones"]] + [""]
        if s.get("tareas"):
            L += ["## Plan de acción", "| Tarea | Responsable | Plazo | Prioridad | Min. |", "|---|---|---|---|---|"]
            L += [f"| {t['tarea']} | {t['responsable']} | {t['plazo']} | {t['prioridad']} | {t['t']} |" for t in s["tareas"]] + [""]
        for key, title, f in [("datos_clave", "Datos clave", "dato"), ("riesgos", "Riesgos y alertas", "riesgo"),
                              ("pendientes", "Temas pendientes", "pregunta")]:
            if s.get(key):
                L += [f"## {title}"] + [f"- {x[f]} `[{x['t']}]`" for x in s[key]] + [""]
        if s.get("citas"):
            L += ["## Citas destacadas"] + [f"> “{c['cita']}” — {c['quien']} `[{c['t']}]`\n" for c in s["citas"]]
        if s.get("proximos_pasos"):
            L += ["## Próximos pasos"] + [f"{i+1}. {p}" for i, p in enumerate(s["proximos_pasos"])] + [""]
    L += ["## Transcripción", ""]
    for seg in tr.get("segments", []):
        who = f"**{seg['speaker']}:** " if seg.get("speaker") else ""
        L.append(f"`[{llm.fmt_ts(seg['start'], long)}]` {who}{seg['text']}  ")
    return PlainTextResponse("\n".join(L), media_type="text/markdown; charset=utf-8",
                             headers=_attach(f"{meta.get('title', 'reunion')}.md"))


def _export_srt(meta, tr):
    def t(x):
        ms = int(round(x * 1000))
        h, r = divmod(ms, 3600000)
        m, r = divmod(r, 60000)
        s, ms = divmod(r, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    out = []
    for i, s in enumerate(tr.get("segments", []), 1):
        out += [str(i), f"{t(s['start'])} --> {t(s['end'])}", s["text"], ""]
    return PlainTextResponse("\n".join(out), media_type="application/x-subrip",
                             headers=_attach(f"{meta.get('title', 'reunion')}.srt"))


# ------------------------------------------------- publicar (enlace con token)
def _share_view(tok, d):
    return {"token": tok, "path": f"/s/{tok}", "created": d["created"], "expires": d.get("expires"),
            "transcript": d.get("transcript"), "audio": d.get("audio"), "views": d.get("views", 0), "by": d.get("by")}


@app.get("/api/meetings/{mid}/shares")
def list_shares(mid: str, request: Request):
    _need(mid, request)
    return [_share_view(s["token"], s) for s in auth.shares_for(mid)]


@app.post("/api/meetings/{mid}/shares")
async def new_share(mid: str, request: Request):
    meta = _need(mid, request)
    if not store.get_summary(mid):
        raise HTTPException(409, "La reunión aún no tiene acta")
    b = await request.json()
    days = int(b.get("expires_days") or 0)
    tok, d = auth.create_share(mid, _user(request)["username"], include_transcript=b.get("transcript", False),
                               include_audio=b.get("audio", True), expires_days=max(0, min(days, 365)))
    store.update_meta(mid, shared=True)
    return _share_view(tok, d) | {"title": meta.get("title")}


@app.delete("/api/shares/{tok}")
def del_share(tok: str, request: Request):
    d = auth.get_share(tok)
    if d:
        _need(d["mid"], request)
    auth.revoke_share(tok)
    return {"ok": True}


@app.post("/api/shares/{tok}/email")
async def email_share(tok: str, request: Request):
    d = auth.get_share(tok)
    if not d:
        raise HTTPException(404, "Enlace no válido")
    meta = _need(d["mid"], request)
    b = await request.json()
    base = str(b.get("base") or "").rstrip("/")
    url = f"{base}/s/{tok}"
    u = _user(request)
    subject, text, html = mailer.compose(meta, store.get_summary(d["mid"]) or {}, url, str(b.get("message", "")),
                                         sender_name=u.get("name"))
    to = [x.strip() for x in re.split(r"[,;\s]+", str(b.get("to", ""))) if "@" in x]
    if not mailer.configured() or b.get("mode") == "mailto":
        return {"sent": False, "subject": subject, "body": text, "to": to}
    if not to:
        raise HTTPException(400, "Indica al menos un correo válido")
    try:
        await run_in_threadpool(mailer.send, to, subject, text, html, u.get("email") or None)
    except Exception as e:  # noqa
        raise HTTPException(502, f"No se pudo enviar el correo: {e}")
    return {"sent": True, "to": to}


# --- acceso público con token ---
def _share_or_404(tok):
    d = auth.get_share(tok)
    if not d:
        raise HTTPException(404, "Este enlace no existe, fue revocado o ha vencido")
    return d


@app.get("/api/share/{tok}")
def share_data(tok: str):
    d = auth.get_share(tok, count=True)
    if not d:
        raise HTTPException(404, "Este enlace no existe, fue revocado o ha vencido")
    meta = store.get_meta(d["mid"])
    s = store.get_summary(d["mid"]) or {}
    s.pop("_notas", None)
    out = {"meta": {k: meta.get(k) for k in ("title", "created", "duration", "source")}, "summary": s,
           "audio": bool(d.get("audio") and store.audio_path(d["mid"])), "transcript": None,
           "expires": d.get("expires")}
    if d.get("transcript"):
        tr = store.get_transcript(d["mid"]) or {}
        out["transcript"] = {"segments": tr.get("segments", []), "duration": tr.get("duration")}
    return out


@app.get("/api/share/{tok}/audio")
def share_audio(tok: str, request: Request):
    d = _share_or_404(tok)
    if not d.get("audio"):
        raise HTTPException(403, "Audio no incluido en este enlace")
    return _serve_audio(store.audio_path(d["mid"]), request)


@app.get("/api/share/{tok}/export.{fmt}")
async def share_export(tok: str, fmt: str, parts: str = "acta"):
    d = _share_or_404(tok)
    if not d.get("transcript"):
        parts = "acta"
    meta = store.get_meta(d["mid"])
    return await _export_file(meta, store.get_summary(d["mid"]) or {}, store.get_transcript(d["mid"]) or {}, fmt, parts)


# ------------------------------------------------------------------ frontend
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")


@app.get("/sw.js")
def sw():
    return FileResponse(APP_DIR / "static" / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/s/{tok}")
def share_page(tok: str):
    return FileResponse(APP_DIR / "static" / "share.html", headers={"Cache-Control": "no-cache",
                                                                    "X-Robots-Tag": "noindex"})


@app.get("/")
def index():
    return FileResponse(APP_DIR / "static" / "index.html", headers={"Cache-Control": "no-cache"})
