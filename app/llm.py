"""Resumen y preguntas sobre la reunión con un LLM de pesos abiertos servido por Ollama."""
import json
import os
import re

import httpx

OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("LLM_MODEL", "qwen3:30b-a3b-instruct-2507-q4_K_M")
BLOCK_SECONDS = 20       # agrupación de segmentos para el contexto del LLM
MAP_WINDOW = 15 * 60     # tamaño de cada bloque del map (segundos)


# ----------------------------------------------------------------- utilidades
def fmt_ts(sec: float, long: bool = None) -> str:
    sec = max(0, int(sec or 0))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if long or h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def transcript_lines(segments, long=False, t0=None, t1=None):
    """Agrupa segmentos en bloques de ~20 s: "[MM:SS] Hablante: texto"."""
    lines, cur = [], None
    for s in segments:
        if t0 is not None and s["end"] < t0:
            continue
        if t1 is not None and s["start"] >= t1:
            break
        spk = s.get("speaker") or ""
        if cur and cur["spk"] == spk and s["start"] - cur["start"] < BLOCK_SECONDS:
            cur["text"] += " " + s["text"]
        else:
            if cur:
                lines.append(cur)
            cur = {"start": s["start"], "spk": spk, "text": s["text"]}
    if cur:
        lines.append(cur)
    out = []
    for l in lines:
        who = f" {l['spk']}:" if l["spk"] else ""
        out.append(f"[{fmt_ts(l['start'], long)}]{who} {l['text'].strip()}")
    return "\n".join(out)


def est_tokens(text: str) -> int:
    return int(len(text) / 3.2) + 1


def ctx_for(*texts, extra=3000):
    n = sum(est_tokens(t) for t in texts) + extra
    n = ((n // 4096) + 1) * 4096
    return max(8192, min(n, 131072))


def chat(messages, fmt=None, num_ctx=16384, temperature=0.2, num_predict=6000):
    payload = {
        "model": MODEL, "messages": messages, "stream": False, "keep_alive": "60m",
        "options": {"num_ctx": num_ctx, "temperature": temperature, "num_predict": num_predict,
                    "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05},
    }
    if fmt is not None:
        payload["format"] = fmt
    r = httpx.post(f"{OLLAMA}/api/chat", json=payload, timeout=httpx.Timeout(1800, connect=10))
    r.raise_for_status()
    content = r.json()["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()


def chat_stream(messages, num_ctx=16384, temperature=0.3):
    payload = {
        "model": MODEL, "messages": messages, "stream": True, "keep_alive": "60m",
        "options": {"num_ctx": num_ctx, "temperature": temperature, "num_predict": 3000,
                    "top_p": 0.8, "top_k": 20},
    }
    with httpx.stream("POST", f"{OLLAMA}/api/chat", json=payload,
                      timeout=httpx.Timeout(900, connect=10)) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            d = json.loads(line)
            piece = d.get("message", {}).get("content", "")
            if piece:
                yield piece
            if d.get("done"):
                break


def _json(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        return json.loads(m.group(0)) if m else {}


def chat_json(messages, schema, num_ctx, num_predict=6000, tag="llm"):
    """Llamada con salida JSON por esquema; si sale inválida/truncada, reintenta pidiendo concisión."""
    last = None
    for attempt in range(3):
        msgs = messages if attempt == 0 else messages + [{"role": "user", "content":
               "IMPORTANTE: sé más conciso (frases cortas, sin repetir) para que el JSON quepa completo."}]
        raw = chat(msgs, fmt=schema, num_ctx=num_ctx, temperature=0.2 + 0.2 * attempt,
                   num_predict=num_predict + 4000 * attempt)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            last = e
            try:
                dbg = os.path.join(os.environ.get("DATA_DIR", os.path.expanduser("~/asistente_reunion/data")),
                                   f"llm_fail_{tag}_{attempt}.txt")
                with open(dbg, "w", encoding="utf-8") as f:
                    f.write(raw)
            except Exception:
                pass
    raise last


def health():
    try:
        r = httpx.get(f"{OLLAMA}/api/tags", timeout=5)
        names = [m["name"] for m in r.json().get("models", [])]
        return {"ok": MODEL in names or any(n.startswith(MODEL) for n in names), "models": names, "model": MODEL}
    except Exception as e:  # noqa
        return {"ok": False, "error": str(e), "model": MODEL}


# ------------------------------------------------------------------- esquemas
S = {"type": "string"}
TS = {"type": "string", "description": "marca de tiempo tal como aparece en la transcripción, p.ej. 12:34 o 1:02:03"}


def arr(props, mx=10):
    return {"type": "array", "maxItems": mx,
            "items": {"type": "object", "properties": props, "required": list(props)}}


def sarr(mx=6):
    return {"type": "array", "items": S, "maxItems": mx}


MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "temas": arr({"titulo": S, "inicio": TS, "fin": TS, "resumen": S, "puntos": sarr(6)}, 6),
        "decisiones": arr({"decision": S, "t": TS}, 8),
        "tareas": arr({"tarea": S, "responsable": S, "plazo": S, "t": TS}, 8),
        "datos": arr({"dato": S, "t": TS}, 8),
        "citas": {**arr({"cita": S, "quien": S, "t": TS}, 3), "minItems": 1},
        "riesgos": arr({"texto": S, "t": TS}, 5),
        "preguntas_abiertas": arr({"texto": S, "t": TS}, 5),
        "personas": arr({"nombre": S, "rol": S}, 12),
    },
    "required": ["temas", "decisiones", "tareas", "datos", "citas", "riesgos", "preguntas_abiertas", "personas"],
}

LEVEL = {"type": "string", "enum": ["alta", "media", "baja"]}
FINAL_SCHEMA = {
    "type": "object",
    "properties": {
        "titulo": S,
        "tipo_reunion": S,
        "tldr": S,
        "resumen_ejecutivo": S,
        "objetivo": S,
        "participantes": arr({"nombre": S, "rol": S}, 12),
        "temas": arr({"titulo": S, "inicio": TS, "fin": TS, "resumen": S,
                      "puntos_clave": sarr(3), "importancia": LEVEL}, 8),
        "decisiones": arr({"decision": S, "contexto": S, "t": TS}, 6),
        "tareas": arr({"tarea": S, "responsable": S, "plazo": S, "prioridad": LEVEL, "t": TS}, 8),
        "datos_clave": arr({"dato": S, "t": TS}, 5),
        "riesgos": arr({"riesgo": S, "impacto": LEVEL, "t": TS}, 4),
        "pendientes": arr({"pregunta": S, "t": TS}, 4),
        "citas": arr({"cita": S, "quien": S, "t": TS}, 3),
        "proximos_pasos": sarr(4),
        "clima": {"type": "object", "properties": {"tono": S, "descripcion": S}, "required": ["tono", "descripcion"]},
        "etiquetas": sarr(5),
    },
    "required": ["titulo", "tipo_reunion", "tldr", "resumen_ejecutivo", "objetivo", "participantes", "temas",
                 "decisiones", "tareas", "datos_clave", "riesgos", "pendientes", "citas", "proximos_pasos",
                 "clima", "etiquetas"],
}

SYS_BASE = (
    "Eres un secretario técnico experto en actas de reuniones institucionales en español (Perú). "
    "Trabajas SOLO con lo que dice la transcripción: no inventes nombres, cifras, fechas ni acuerdos. "
    "La transcripción es automática y puede tener errores de reconocimiento: interpreta con sentido común "
    "(nombres propios, siglas, instituciones) pero sin agregar información. "
    "Cada línea empieza con una marca de tiempo [MM:SS] o [H:MM:SS]; cuando se pida un campo 't', 'inicio' o 'fin', "
    "copia EXACTAMENTE una marca de tiempo existente (sin corchetes) del momento en que se dice. "
    "La transcripción NO identifica a los hablantes: no atribuyas una frase a una persona salvo que sea evidente "
    "por el contexto (p.ej. alguien se presenta o le responden por su nombre); si no, usa 'Participante'. "
    "Que alguien sea nombrado no significa que esté hablando. "
    "Escribe en español claro, concreto y profesional."
)

MAP_PROMPT = """Fragmento {i} de {n} de la reunión (de {a} a {b}).
{ctx}
Extrae notas detalladas de ESTE fragmento en JSON:
- temas: cada tema o asunto tratado (título corto y descriptivo, inicio/fin, resumen de 2-4 frases y puntos concretos: quién propone qué, argumentos, números).
- decisiones: lo que quedó decidido/aprobado explícitamente.
- tareas: compromisos o encargos (qué, responsable si se menciona o "No definido", plazo si se menciona o "No definido").
- datos: cifras, montos, fechas, plazos, metas, nombres de proyectos o documentos mencionados.
- citas: 1-3 frases textuales relevantes, COPIADAS LITERALMENTE de la transcripción (sin cambiar palabras), con su marca de tiempo.
- riesgos: problemas, preocupaciones, bloqueos o alertas.
- preguntas_abiertas: dudas o temas que quedaron sin resolver.
- personas: personas o áreas mencionadas o que participan (con su rol si se deduce).
Si una lista no aplica, déjala vacía.

TRANSCRIPCIÓN DEL FRAGMENTO:
{text}"""

REDUCE_PROMPT = """Estas son las notas de los {n} fragmentos (en orden cronológico, cada uno con su campo _rango) de una reunión de {dur} de duración.
{ctx}
REGLAS DE CONSOLIDACIÓN:
- La agenda (temas) debe cubrir TODA la reunión, de 00:00 hasta el final ({dur}); incluye temas de TODOS los fragmentos.
- Fusiona elementos repetidos entre fragmentos (mismo tema, misma decisión o misma tarea dicha dos veces) en uno solo.
- participantes: lista ÚNICA de PERSONAS (no instituciones ni áreas), sin nombres repetidos ni variantes del mismo nombre.
- importancia de los temas: distribúyela con criterio (alta solo para lo central o con decisiones; media/baja para lo demás).
- citas: copia LITERALMENTE frases de las citas de las notas (no las parafrasees).
Con las notas elabora un ACTA BREVE (se lee en 1-2 minutos) en JSON:
- titulo: título descriptivo (máx. 10 palabras).
- tipo_reunion: p.ej. "Reunión de avance", "Comité", "Coordinación técnica".
- tldr: 2 frases como máximo: qué se trató y qué se resolvió.
- resumen_ejecutivo: UN párrafo de máximo 80 palabras.
- objetivo: una frase.
- participantes: personas identificadas con su rol en 2-4 palabras (si no se sabe, "No identificado").
- temas: 4 a 7 bloques AMPLIOS en orden cronológico que cubran de 00:00 al final ({dur}); resumen de UNA frase; máximo 3 puntos clave de una línea; importancia alta/media/baja.
- decisiones: solo acuerdos firmes (máx. 6), contexto en pocas palabras.
- tareas: plan de acción (máx. 8): tarea en una línea, responsable, plazo, prioridad.
- datos_clave: máx. 5 cifras/fechas importantes.
- riesgos: máx. 4. pendientes: máx. 4.
- citas: máx. 3 citas textuales destacadas.
- proximos_pasos: máx. 4, accionables.
- clima: tono en 1-2 palabras y una frase corta.
- etiquetas: máx. 5 palabras clave.
Prioriza lo importante y omite lo trivial. No repitas información entre secciones. No inventes nada que no esté en las notas.

NOTAS:
{notes}"""


def summarize(segments, duration, context="", progress=None):
    long = (duration or 0) >= 3600
    ctx = f"Contexto proporcionado por el usuario: {context}\n" if context else ""
    total = segments[-1]["end"] if segments else 0
    n = max(1, int(total // MAP_WINDOW) + (1 if total % MAP_WINDOW > 120 or total < MAP_WINDOW else 0))
    win = total / n if n else total
    notes = []
    for i in range(n):
        a, b = i * win, (i + 1) * win if i < n - 1 else total + 1
        text = transcript_lines(segments, long, a, b)
        if not text.strip():
            continue
        prompt = MAP_PROMPT.format(i=i + 1, n=n, a=fmt_ts(a, long), b=fmt_ts(b, long), ctx=ctx, text=text)
        res = chat_json([{"role": "system", "content": SYS_BASE}, {"role": "user", "content": prompt}],
                        MAP_SCHEMA, num_ctx=ctx_for(prompt, extra=7000), num_predict=5000, tag=f"map{i}")
        res["_rango"] = f"{fmt_ts(a, long)} - {fmt_ts(b, long)}"
        notes.append(res)
        if progress:
            progress((i + 1) / (n + 1), f"Analizando bloque {i + 1} de {n}")
    notes_txt = json.dumps(notes, ensure_ascii=False)
    prompt = REDUCE_PROMPT.format(n=len(notes), dur=fmt_ts(duration or total, long), ctx=ctx, notes=notes_txt)
    if progress:
        progress(n / (n + 1), "Redactando acta final")
    msgs = [{"role": "system", "content": SYS_BASE}, {"role": "user", "content": prompt}]
    final = chat_json(msgs, FINAL_SCHEMA, num_ctx=ctx_for(prompt, extra=12000), num_predict=9000, tag="final")
    final["temas"] = _fix_agenda(final.get("temas") or [], notes, total, long)
    final = _postprocess(final, notes)
    final["citas"] = _verify_quotes(final.get("citas"), notes, segments, long)
    final["_modelo"] = MODEL
    final["_notas"] = notes
    return final


def _norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", "", s).strip()


def _secs(t):
    p = [int(x) for x in re.findall(r"\d+", str(t or ""))[:3]] or [0]
    return p[0] * 3600 + p[1] * 60 + p[2] if len(p) == 3 else (p[0] * 60 + p[1] if len(p) == 2 else p[0])


def _dedupe(items, key, thresh=0.8):
    from difflib import SequenceMatcher
    out = []
    for it in items or []:
        k = _norm(it.get(key) if isinstance(it, dict) else it)
        if not k:
            continue
        if any(SequenceMatcher(None, k, _norm(o.get(key) if isinstance(o, dict) else o)).ratio() >= thresh for o in out):
            continue
        out.append(it)
    return out


def _fix_agenda(temas, notes, total, long):
    """Garantiza que la agenda cubra toda la reunión: rellena huecos > 8 min con los temas extraídos
    en ese bloque, elimina duplicados por inicio y ajusta cada fin al inicio del siguiente."""
    temas = sorted([t for t in temas if t.get("titulo")], key=lambda t: _secs(t.get("inicio")))
    # quitar temas que empiezan casi al mismo tiempo (duplicados/solapados)
    clean = []
    for t in temas:
        if clean and _secs(t.get("inicio")) - _secs(clean[-1].get("inicio")) < 45:
            continue
        clean.append(t)
    starts = [_secs(t.get("inicio")) for t in clean]
    for n in notes:
        for t in n.get("temas") or []:
            s0 = _secs(t.get("inicio"))
            prev = max([s for s in starts if s <= s0] or [-1e9])
            nxt = min([s for s in starts if s > s0] or [total])
            if s0 - prev > max(600, total / 5) and nxt - s0 > 180:  # hueco grande sin tema
                res = re.split(r"(?<=[.!?])\s", t.get("resumen", "").strip())[0]
                clean.append({"titulo": t.get("titulo", ""), "inicio": t.get("inicio"), "fin": t.get("fin"),
                              "resumen": res, "puntos_clave": (t.get("puntos") or [])[:3],
                              "importancia": "media"})
                starts.append(s0)
    clean.sort(key=lambda t: _secs(t.get("inicio")))
    for i, t in enumerate(clean):
        t["fin"] = clean[i + 1]["inicio"] if i + 1 < len(clean) else fmt_ts(total, long)
    return clean


def _verify_quotes(final_quotes, notes, segments, long, keep=3):
    """Solo conserva citas que realmente aparecen en la transcripción (coincidencia aproximada),
    con el texto y el minuto reales del segmento."""
    from difflib import SequenceMatcher
    cands = list(final_quotes or [])
    for n in notes:
        cands += n.get("citas") or []
    out, used = [], set()
    for c in cands:
        q = _norm(c.get("cita"))
        if len(q) < 15:
            continue
        t = _secs(c.get("t"))
        near = [i for i, s in enumerate(segments) if abs(s["start"] - t) <= 120] or range(len(segments))
        best, bi = 0.0, None
        for i in near:
            win = _norm(" ".join(s["text"] for s in segments[i:i + 3]))
            m = SequenceMatcher(None, q, win, autojunk=False).find_longest_match(0, len(q), 0, len(win))
            r = m.size / len(q)
            if r > best:
                best, bi = r, i
        if bi is None or best < 0.6 or bi in used:
            continue
        used.update(range(bi - 1, bi + 2))
        # texto literal: los segmentos que cubren la cita
        text = " ".join(s["text"] for s in segments[bi:bi + 3])
        if len(text) > 260:
            text = segments[bi]["text"]
        out.append({"cita": text, "quien": c.get("quien") or "Participante", "t": fmt_ts(segments[bi]["start"], long)})
        if len(out) >= keep:
            break
    return sorted(out, key=lambda x: _secs(x["t"]))


def _postprocess(f, notes):
    # participantes únicos (prefiere el rol más informativo)
    people = {}
    for p in f.get("participantes") or []:
        k = _norm(p.get("nombre"))
        if not k:
            continue
        old = people.get(k)
        if not old or (_norm(old.get("rol")) in ("", "no identificado", "no definido") and p.get("rol")):
            people[k] = p
    f["participantes"] = list(people.values())
    for key, fld in (("decisiones", "decision"), ("tareas", "tarea"), ("datos_clave", "dato"),
                     ("riesgos", "riesgo"), ("pendientes", "pregunta"), ("citas", "cita")):
        f[key] = sorted(_dedupe(f.get(key), fld), key=lambda x: _secs(x.get("t")))
    f["proximos_pasos"] = _dedupe(f.get("proximos_pasos"), None) if f.get("proximos_pasos") else []
    f["temas"] = sorted(f.get("temas") or [], key=lambda t: _secs(t.get("inicio")))
    return compact(f)


def _first_sentence(text, max_chars=220):
    text = str(text or "").strip()
    first = re.split(r"(?<=[.!?])\s+", text)[0]
    return first if len(first) <= max_chars else first[:max_chars].rsplit(" ", 1)[0] + "…"


def compact(f):
    """Plantilla breve: 1 frase por tema, máx. 3 puntos, roles cortos."""
    for t in f.get("temas") or []:
        t["resumen"] = _first_sentence(t.get("resumen"))
        t["puntos_clave"] = (t.get("puntos_clave") or [])[:3]
    for p in f.get("participantes") or []:
        rol = re.sub(r"\s*\(.*?\)", "", str(p.get("rol") or "")).strip()
        p["rol"] = rol if len(rol) <= 40 else rol[:40].rsplit(" ", 1)[0] + "…"
    for d in f.get("decisiones") or []:
        if _norm(d.get("contexto")) and (_norm(d["contexto"]) in _norm(d.get("decision"))
                                         or _norm(d.get("decision")) in _norm(d["contexto"])):
            d["contexto"] = ""
    return f


# ------------------------------------------------------------------ preguntas
QA_SYS = (
    "Eres el asistente de una reunión. Respondes preguntas usando EXCLUSIVAMENTE la transcripción con marcas de tiempo "
    "que se te entrega (y el resumen como apoyo). Reglas:\n"
    "1) Cita siempre el momento exacto con la marca de tiempo entre corchetes, p.ej. [12:34] o [1:05:20], copiándola de la transcripción. "
    "Si algo se dijo en varios momentos, menciona cada uno.\n"
    "2) Cuando pregunten qué se dijo o quién lo dijo, incluye la frase textual entre comillas.\n"
    "3) Si la información no está en la reunión, dilo claramente; no inventes.\n"
    "3b) La transcripción no identifica hablantes: no digas quién dijo algo salvo que el contexto lo deje claro "
    "(p.ej. le responden por su nombre); si no es claro, indícalo ('un participante dice…').\n"
    "4) Responde en español, en formato Markdown breve (viñetas cuando ayuden)."
)


def _retrieve(segments, question, long, budget_tokens=60000):
    """Si la transcripción es muy larga, selecciona ventanas relevantes por coincidencia de palabras."""
    full = transcript_lines(segments, long)
    if est_tokens(full) <= budget_tokens:
        return full
    stop = set("de la que el en y a los se del las un por con no una su para es al lo como más o pero sus le ya fue este".split())
    q = [w for w in re.findall(r"\w+", question.lower()) if len(w) > 2 and w not in stop]
    lines = full.split("\n")
    scored = []
    for i, l in enumerate(lines):
        low = l.lower()
        sc = sum(low.count(w[:6]) for w in q)
        scored.append((sc, i))
    keep = set()
    for sc, i in sorted(scored, reverse=True)[:120]:
        if sc <= 0:
            break
        keep.update(range(max(0, i - 2), min(len(lines), i + 3)))
    sel = [lines[i] if i in keep else None for i in range(len(lines))]
    out, gap = [], False
    for l in sel:
        if l is None:
            if not gap:
                out.append("[...]")
            gap = True
        else:
            out.append(l)
            gap = False
    return "\n".join(out)


def ask_stream(segments, duration, question, summary=None, history=None):
    long = (duration or 0) >= 3600
    tr = _retrieve(segments, question, long)
    summ = ""
    if summary:
        summ = f"Título: {summary.get('titulo','')}\nTL;DR: {summary.get('tldr','')}\n"
    sys = QA_SYS + "\n\nRESUMEN:\n" + summ + "\nTRANSCRIPCIÓN:\n" + tr
    msgs = [{"role": "system", "content": sys}]
    for h in (history or [])[-6:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            msgs.append({"role": h["role"], "content": h["content"][:4000]})
    msgs.append({"role": "user", "content": question})
    yield from chat_stream(msgs, num_ctx=ctx_for(sys, extra=6000))
