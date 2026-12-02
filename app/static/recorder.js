/* Grabación local-first:
 *  - El audio se captura como PCM 16 kHz mono y se guarda en IndexedDB en chunks de 10 s (nunca se pierde).
 *  - Un "uploader" envía los chunks pendientes al servidor cuando hay conexión (reintenta solo).
 *  - El servidor transcribe en vivo; al terminar, ensambla y genera transcripción completa + resumen.
 */
const REC_SR = 16000, CHUNK_SEC = 10;

const LocalDB = {
  db: null,
  open() {
    if (this.db) return Promise.resolve(this.db);
    return new Promise((res, rej) => {
      const r = indexedDB.open('acta-ia', 1);
      r.onupgradeneeded = () => {
        const db = r.result;
        db.createObjectStore('sessions', { keyPath: 'sid' });
        const c = db.createObjectStore('chunks', { keyPath: ['sid', 'seq'] });
        c.createIndex('sid', 'sid');
      };
      r.onsuccess = () => { this.db = r.result; res(this.db); };
      r.onerror = () => rej(r.error);
    });
  },
  async tx(store, mode, fn) {
    const db = await this.open();
    return new Promise((res, rej) => {
      const t = db.transaction(store, mode); const s = t.objectStore(store);
      let out; const r = fn(s); if (r) r.onsuccess = () => { out = r.result; };
      t.oncomplete = () => res(out); t.onerror = () => rej(t.error); t.onabort = () => rej(t.error);
    });
  },
  putSession(s) { return this.tx('sessions', 'readwrite', st => st.put(s)); },
  getSession(sid) { return this.tx('sessions', 'readonly', st => st.get(sid)); },
  sessions() { return this.tx('sessions', 'readonly', st => st.getAll()); },
  putChunk(c) { return this.tx('chunks', 'readwrite', st => st.put(c)); },
  chunks(sid) { return this.tx('chunks', 'readonly', st => st.index('sid').getAll(IDBKeyRange.only(sid))); },
  async delSession(sid) {
    const db = await this.open();
    await new Promise((res, rej) => {
      const t = db.transaction(['sessions', 'chunks'], 'readwrite');
      t.objectStore('sessions').delete(sid);
      t.objectStore('chunks').delete(IDBKeyRange.bound([sid, 0], [sid, Infinity]));
      t.oncomplete = res; t.onerror = () => rej(t.error);
    });
  },
};

/* Remuestreador con filtro anti-aliasing (FIR sinc con ventana de Blackman), con estado entre bloques.
   Evita los "pitidos" (aliasing) que aparecen al bajar de 44.1/48 kHz a 16 kHz sin filtrar. */
class Resampler {
  constructor(from, to) {
    this.from = from; this.to = to; this.ratio = from / to; this.pos = 0;
    const taps = 64, fc = 0.92 * (to / 2) / from; // corte ~7.4 kHz
    this.h = new Float32Array(taps + 1); let sum = 0;
    for (let i = 0; i <= taps; i++) {
      const m = i - taps / 2, w = 0.42 - 0.5 * Math.cos(2 * Math.PI * i / taps) + 0.08 * Math.cos(4 * Math.PI * i / taps);
      this.h[i] = (m === 0 ? 2 * fc : Math.sin(2 * Math.PI * fc * m) / (Math.PI * m)) * w; sum += this.h[i];
    }
    for (let i = 0; i <= taps; i++) this.h[i] /= sum;
    this.hist = new Float32Array(taps);
  }
  process(x) {
    if (this.from === this.to) return x;
    const T = this.hist.length, buf = new Float32Array(T + x.length);
    buf.set(this.hist); buf.set(x, T);
    const out = [];
    // posición (en muestras de entrada, relativa a x) de la próxima muestra de salida
    while (this.pos < x.length) {
      const c = this.pos + T, i0 = Math.floor(c), fr = c - i0;
      const f = k => { let s = 0; const base = k - T; for (let j = 0; j <= T; j++) { const idx = base + j; if (idx >= 0 && idx < buf.length) s += buf[idx] * this.h[j]; } return s; };
      const a = f(i0), b = i0 + 1 < buf.length ? f(i0 + 1) : a;
      out.push(a + (b - a) * fr);
      this.pos += this.ratio;
    }
    this.pos -= x.length;
    this.hist = buf.slice(buf.length - T);
    return Float32Array.from(out);
  }
}
function toInt16(f32) {
  const o = new Int16Array(f32.length);
  for (let i = 0; i < f32.length; i++) { const v = Math.max(-1, Math.min(1, f32[i])); o[i] = v < 0 ? v * 0x8000 : v * 0x7fff; }
  return o;
}

function micHelp(e) {
  switch (e && e.name) {
    case 'NotFoundError': return 'no se detecta ningún micrófono en este equipo. Conecta uno (o unos audífonos con micrófono), revisa que esté habilitado en la configuración de sonido del sistema y vuelve a intentar. Si estás en una PC sin micrófono, graba desde el celular.';
    case 'NotAllowedError': case 'SecurityError': return 'el permiso del micrófono está bloqueado. Toca el candado junto a la dirección → Micrófono → Permitir, y recarga. En Windows revisa también Configuración → Privacidad → Micrófono.';
    case 'NotReadableError': return 'el micrófono está siendo usado por otra aplicación (Zoom, Teams, etc.) o el sistema lo bloqueó. Ciérrala y vuelve a intentar.';
    default: return (e && e.message) || String(e);
  }
}

class Recorder {
  constructor() { this.state = 'idle'; this.listeners = new Set(); this.level = 0; }
  on(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); }
  emit() { for (const f of this.listeners) try { f(this); } catch (e) { console.error(e); } }

  /* resumeSid: continúa una grabación existente (interrumpida o ya terminada) en la misma reunión:
     los bloques nuevos siguen la numeración y el reloj continúa desde donde quedó. */
  async start(title, context, resumeSid) {
    if (this.state !== 'idle') return;
    const d = new Date(), p = n => String(n).padStart(2, '0');
    this.sid = resumeSid || `live-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}-${Math.random().toString(36).slice(2, 7)}`;
    let seq0 = 0, samples0 = 0, prev = null;
    if (resumeSid) {
      prev = await LocalDB.getSession(resumeSid);
      const loc = await LocalDB.chunks(resumeSid);
      for (const c of loc) { seq0 = Math.max(seq0, c.seq + 1); }
      samples0 = loc.reduce((s, c) => s + c.data.byteLength / 2, 0);
      if (navigator.onLine) {
        try {  // el servidor puede tener más (p. ej. se grabó en otro dispositivo o se borró la copia local)
          const r = await fetch(`/api/live/${resumeSid}/status`);
          if (r.ok) { const j = await r.json(); if (j.next_seq > seq0) { seq0 = j.next_seq; samples0 = Math.max(samples0, Math.round(j.seconds * REC_SR)); }
            title = title || j.meta?.title; context = context || j.meta?.context; }
        } catch { }
      }
      title = title || prev?.title; context = context || prev?.context;
    }
    // Para reuniones en sala: SIN supresión de ruido ni cancelación de eco (en celulares generan pitidos
    // y atenúan a quien habla lejos). La ganancia automática sí ayuda a captar voces lejanas.
    let room = true; try { room = localStorage.getItem('rec-mode') !== 'near'; } catch { }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia)
      throw new Error('este navegador no permite grabar aquí (se requiere HTTPS y un navegador actualizado).');
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: {
        channelCount: 1, echoCancellation: !room, noiseSuppression: !room, autoGainControl: true } });
    } catch (e) {
      // Algunos dispositivos rechazan las restricciones: reintentar con lo mínimo.
      if (e.name === 'NotFoundError' || e.name === 'OverconstrainedError' || e.name === 'NotReadableError') {
        try { this.stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (e2) { e = e2; }
      }
      if (!this.stream) throw new Error(micHelp(e));
    }
    this.ctx = new AudioContext(); // frecuencia nativa; remuestreo propio con anti-aliasing
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.resampler = new Resampler(this.ctx.sampleRate, REC_SR);
    await this.ctx.audioWorklet.addModule('/static/pcm-worklet.js');
    this.node = new AudioWorkletNode(this.ctx, 'pcm-capture');
    this.analyser = this.ctx.createAnalyser(); this.analyser.fftSize = 512;
    const mute = this.ctx.createGain(); mute.gain.value = 0;
    src.connect(this.node); src.connect(this.analyser); this.node.connect(mute); mute.connect(this.ctx.destination);
    this.buf = []; this.bufN = 0; this.seq = seq0; this.samples = samples0; this.paused = false;
    this.node.port.onmessage = e => this._frame(e.data);
    this.session = { sid: this.sid, title: title || '', context: context || '', created: prev?.created || Date.now(),
      lastSeq: seq0 - 1, stopped: false, finished: false, sent: [], parts: (prev?.parts || (resumeSid ? 1 : 0)) + 1 };
    Uploader.started.delete(this.sid);
    await LocalDB.putSession(this.session);
    this.state = 'recording';
    try { this.wake = await navigator.wakeLock?.request('screen'); } catch { }
    this._meter();
    Uploader.kick();
    this.emit();
  }
  _frame(f32) {
    const x = this.resampler.process(f32);
    this.buf.push(x); this.bufN += x.length; this.samples += x.length;
    if (this.bufN >= REC_SR * CHUNK_SEC) this._flush();
  }
  async _flush() {
    if (!this.bufN) return;
    const all = new Float32Array(this.bufN); let o = 0;
    for (const b of this.buf) { all.set(b, o); o += b.length; }
    this.buf = []; this.bufN = 0;
    const seq = this.seq++;
    const pcm = toInt16(all);
    await LocalDB.putChunk({ sid: this.sid, seq, data: pcm.buffer, sent: false });
    this.session.lastSeq = seq; await LocalDB.putSession(this.session);
    Uploader.kick(); this.emit();
  }
  _meter() {
    const data = new Uint8Array(this.analyser.fftSize);
    const tick = () => {
      if (this.state === 'idle') return;
      this.analyser.getByteTimeDomainData(data);
      let s = 0; for (const v of data) { const x = (v - 128) / 128; s += x * x; }
      this.level = this.paused ? 0 : Math.min(1, Math.sqrt(s / data.length) * 4);
      this.emit(); requestAnimationFrame(tick);
    };
    tick();
  }
  pause(v) { this.paused = v; this.node?.port.postMessage({ paused: v }); this.emit(); }
  get seconds() { return this.samples / REC_SR; }
  async stop() {
    if (this.state !== 'recording') return;
    this.state = 'stopping'; this.emit();
    await new Promise(r => setTimeout(r, 250));
    await this._flush();
    this.stream.getTracks().forEach(t => t.stop());
    try { await this.ctx.close(); } catch { }
    try { await this.wake?.release(); } catch { }
    this.session.stopped = true; await LocalDB.putSession(this.session);
    const sid = this.sid;
    this.state = 'idle'; this.emit();
    Uploader.kick();
    return sid;
  }
}

const Uploader = {
  busy: false, timer: null, stats: {}, listeners: new Set(), started: new Set(),
  on(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); },
  emit() { for (const f of this.listeners) try { f(this); } catch (e) { console.error(e); } },
  kick() { clearTimeout(this.timer); this.timer = setTimeout(() => this.run(), 50); },
  async run() {
    if (this.busy) return; this.busy = true;
    try {
      const sessions = await LocalDB.sessions();
      for (const s of sessions) {
        if (s.finished) continue;
        const chunks = (await LocalDB.chunks(s.sid)).sort((a, b) => a.seq - b.seq);
        const pend = chunks.filter(c => !c.sent);
        this.stats[s.sid] = { total: chunks.length, pending: pend.length, online: navigator.onLine };
        this.emit();
        if (!navigator.onLine) continue;
        // asegura que la sesión exista con título
        if (!this.started.has(s.sid)) {
          const r = await fetch(`/api/live/${s.sid}/start`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: s.title, context: s.context }) });
          if (r.status === 401) { window.dispatchEvent(new Event('need-login')); return; }
          if (!r.ok) throw new Error('start ' + r.status);
          this.started.add(s.sid);
        }
        for (const c of pend) {
          const r = await fetch(`/api/live/${s.sid}/chunk/${c.seq}`, { method: 'PUT', headers: { 'Content-Type': 'application/octet-stream' }, body: c.data });
          if (!r.ok) throw new Error('chunk ' + r.status);
          c.sent = true; await LocalDB.putChunk(c);
          this.stats[s.sid].pending--; this.emit();
        }
        if (s.stopped) {
          const r = await fetch(`/api/live/${s.sid}/finish`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ last_seq: s.lastSeq }) });
          let j = await r.json();
          if (!j.ok && j.missing && j.missing.every(seq => !chunks.some(x => x.seq === seq))) {
            // faltan bloques que no existen en ningún lado (p. ej. copia local borrada): finalizar con lo que hay
            const r2 = await fetch(`/api/live/${s.sid}/finish`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ last_seq: Math.min(...j.missing) - 1, force: true }) });
            j = await r2.json();
          }
          if (j.ok) {
            const fresh = await LocalDB.getSession(s.sid);
            // si mientras tanto se reanudó la grabación, no marcarla como terminada
            if (fresh && fresh.stopped && fresh.lastSeq === s.lastSeq) { fresh.finished = true; fresh.finishedAt = Date.now(); await LocalDB.putSession(fresh); }
            window.dispatchEvent(new CustomEvent('live-finished', { detail: s.sid }));
          }
          else if (j.missing) {
            for (const seq of j.missing) { const c = chunks.find(x => x.seq === seq); if (c) { c.sent = false; await LocalDB.putChunk(c); } }
            this.kick();
          }
          else if (j.busy) setTimeout(() => this.kick(), 10000);  // procesando la parte anterior
        }
      }
    } catch (e) { console.warn('uploader', e); setTimeout(() => this.kick(), 4000); }
    finally { this.busy = false; this.emit(); }
  },
};
setInterval(() => Uploader.kick(), 8000);
window.addEventListener('online', () => Uploader.kick());

async function localSessionWav(sid) {
  const chunks = (await LocalDB.chunks(sid)).sort((a, b) => a.seq - b.seq);
  const n = chunks.reduce((s, c) => s + c.data.byteLength, 0);
  const buf = new ArrayBuffer(44 + n), v = new DataView(buf);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + n, true); w(8, 'WAVE'); w(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
  v.setUint16(22, 1, true); v.setUint32(24, REC_SR, true); v.setUint32(28, REC_SR * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, 'data'); v.setUint32(40, n, true);
  let o = 44; for (const c of chunks) { new Uint8Array(buf, o, c.data.byteLength).set(new Uint8Array(c.data)); o += c.data.byteLength; }
  return new Blob([buf], { type: 'audio/wav' });
}

const REC = new Recorder();
