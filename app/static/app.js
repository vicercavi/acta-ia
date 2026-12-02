/* Acta IA — frontend (vanilla JS) */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const main = $('#main');
const S = { meetings: [], cur: null, pollT: null, local: [], me: null, health: {} };
/* esc, fmt, parseTs, tsBtn, durTxt, dateTxt, md, summaryHTML → common.js */
function toast(msg, ms = 3000) { const t = document.createElement('div'); t.className = 'toast'; t.textContent = msg; document.body.append(t); setTimeout(() => t.remove(), ms); }
function go(h) { if (location.hash === h) route(); else location.hash = h; $('#side').classList.remove('open'); }
const STATUS = {
  new: ['Nuevo', ''], uploading: ['Subiendo', 'info'], queued: ['En cola', 'info'], transcribing: ['Transcribiendo', 'warn'],
  summarizing: ['Resumiendo', 'acc'], waiting_llm: ['Esperando LLM', 'info'], ready: ['Listo', 'ok'], error: ['Error', 'bad'], recording: ['Grabando', 'rec'],
};
const statusChip = m => { const [t, c] = STATUS[m.status] || [m.status, '']; const busy = ['queued', 'transcribing', 'summarizing', 'uploading'].includes(m.status); return `<span class="chip ${c}">${m.status === 'recording' ? '<span class="dot pulse"></span>' : ''}${t}${busy && m.progress ? ' ' + Math.round(m.progress * 100) + '%' : ''}</span>`; };

/* ---------------- API ---------------- */
async function api(path, opts = {}) {
  const o = { ...opts, headers: { ...(opts.json !== undefined ? { 'Content-Type': 'application/json' } : {}), ...(opts.headers || {}) } };
  if (opts.json !== undefined) o.body = JSON.stringify(opts.json);
  const r = await fetch(path, o);
  if (r.status === 401) { showLogin(); throw new Error('no autorizado'); }
  if (!r.ok) { let d = r.statusText; try { d = (await r.json()).detail || d; } catch { } throw new Error(d); }
  const ct = r.headers.get('content-type') || '';
  return ct.includes('json') ? r.json() : r.text();
}
function showLogin() {
  if ($('.overlay')) return;
  const o = document.createElement('div'); o.className = 'overlay';
  o.innerHTML = `<form class="card login"><div class="brand" style="padding:0 0 14px"><div class="logo">🎙</div><div>Acta IA<small>Asistente de reuniones</small></div></div>
    <label class="lbl">Usuario</label><input class="input" name="u" autocomplete="username" autocapitalize="none" autofocus>
    <label class="lbl">Contraseña</label><input class="input" type="password" name="p" autocomplete="current-password">
    <button class="btn primary" style="width:100%;margin-top:16px">Entrar</button><p class="hint" id="lerr" style="color:var(--bad)"></p></form>`;
  document.body.append(o);
  $('form', o).onsubmit = async e => {
    e.preventDefault();
    const r = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: e.target.u.value, password: e.target.p.value }) });
    if (r.ok) { o.remove(); boot(); } else $('#lerr', o).textContent = 'Usuario o contraseña incorrectos';
  };
}
window.addEventListener('need-login', showLogin);

/* ---------------- sidebar ---------------- */
async function loadList() {
  try { S.meetings = await api('/api/meetings'); } catch { }
  try { S.local = await LocalDB.sessions(); } catch { S.local = []; }
  renderList();
}
function renderList() {
  const q = ($('#q').value || '').toLowerCase();
  const cur = S.cur?.id;
  const pend = S.local.filter(s => !s.finished);
  let h = '';
  if (pend.length) {
    h += `<h4>Pendientes de envío</h4>` + pend.map(s => {
      const st = Uploader.stats[s.sid];
      return `<div class="item" onclick="go('#/local')"><div class="t">${esc(s.title || 'Grabación local')}</div><div class="m"><span class="chip warn">⏳ ${st ? st.pending + ' chunks por enviar' : 'en dispositivo'}</span></div></div>`;
    }).join('');
  }
  const ms = S.meetings.filter(m => !q || (m.title || '').toLowerCase().includes(q));
  h += `<h4>Reuniones (${ms.length})</h4>`;
  h += ms.map(m => `<div class="item ${m.id === cur ? 'active' : ''}" onclick="go('#/m/${m.id}')">
      <div class="t">${esc(m.title)}</div>
      <div class="m">${statusChip(m)}<span>${dateTxt(m.created)}</span>${m.duration ? `<span>· ${durTxt(m.duration)}</span>` : ''}</div></div>`).join('')
    || '<div class="empty">Aún no hay reuniones</div>';
  if (S.local.length) h += `<h4 style="cursor:pointer" onclick="go('#/local')">Copias en este dispositivo (${S.local.length}) ›</h4>`;
  $('#list').innerHTML = h;
}
function netState() { $('#netstate').innerHTML = navigator.onLine ? '<span class="chip ok"><span class="dot"></span>En línea</span>' : '<span class="chip bad"><span class="dot"></span>Sin conexión</span>'; }
addEventListener('online', netState); addEventListener('offline', netState);
function toggleTheme() {
  const r = document.documentElement, dark = matchMedia('(prefers-color-scheme: dark)').matches;
  const cur = r.dataset.theme || (dark ? 'dark' : 'light'); r.dataset.theme = cur === 'dark' ? 'light' : 'dark';
  try { localStorage.setItem('theme', r.dataset.theme); } catch { }
}
try { const t = localStorage.getItem('theme'); if (t) document.documentElement.dataset.theme = t; } catch { }

/* ---------------- player ---------------- */
const P = {
  a: $('#audio'), mid: null, topics: [], dur: 0,
  load(mid, dur) {
    if (this.mid === mid) return;
    this.mid = mid; this.dur = dur || 0; this.a.src = `/api/meetings/${mid}/audio`; $('#player').hidden = false; this.ui();
  },
  hide() { this.a.pause(); this.mid = null; $('#player').hidden = true; },
  seek(t, play = true) { if (!this.mid) return; this.a.currentTime = Math.max(0, t - 0.3); if (play) this.a.play().catch(() => { }); },
  toggle() { this.a.paused ? this.a.play().catch(() => { }) : this.a.pause(); },
  skip(d) { this.a.currentTime = Math.max(0, this.a.currentTime + d); },
  setTopics(topics) {
    this.topics = topics || [];
    const d = this.duration(); const colors = ['#6366f1', '#a855f7', '#ec4899', '#f59e0b', '#10b981', '#06b6d4', '#3b82f6', '#ef4444'];
    $('#planes').innerHTML = !d ? '' : this.topics.map((t, i) => {
      const a = parseTs(t.inicio) || 0, b = Math.max(a + 1, parseTs(t.fin) || a);
      return `<div class="lane" title="${esc(t.titulo)}" style="position:absolute;left:${a / d * 100}%;width:${(b - a) / d * 100}%;background:${colors[i % colors.length]}"></div>`;
    }).join('');
  },
  duration() { return isFinite(this.a.duration) && this.a.duration ? this.a.duration : this.dur; },
  ui() {
    const t = this.a.currentTime, d = this.duration(), long = d >= 3600;
    $('#ptime').textContent = `${fmt(t, long)} / ${fmt(d, long)}`;
    const pct = d ? t / d * 100 : 0; $('#pfill').style.width = pct + '%'; $('#phead').style.left = pct + '%';
    $('#pplay').textContent = this.a.paused ? '▶' : '❚❚';
    const tp = this.topics.find(x => t >= (parseTs(x.inicio) || 0) && t < (parseTs(x.fin) || 0) + 1);
    $('#ptopic').textContent = tp ? '◆ ' + tp.titulo : '';
    if (S.cur && S.cur.tab === 'transcripcion') highlightSeg(t);
  },
};
['timeupdate', 'play', 'pause', 'loadedmetadata'].forEach(e => P.a.addEventListener(e, () => { P.ui(); if (e === 'loadedmetadata') P.setTopics(P.topics); }));
$('#ptrack').addEventListener('click', e => { const r = e.currentTarget.getBoundingClientRect(); P.seek((e.clientX - r.left) / r.width * P.duration(), !P.a.paused); });
document.addEventListener('click', e => { const b = e.target.closest('.ts'); if (b) { e.preventDefault(); P.seek(+b.dataset.t); } });
document.addEventListener('keydown', e => {
  if (!P.mid || e.target.closest('input,textarea,[contenteditable="true"]')) return;
  if (e.code === 'Space') { e.preventDefault(); P.toggle(); }
  if (e.code === 'ArrowLeft') P.skip(-5); if (e.code === 'ArrowRight') P.skip(5);
});

/* ---------------- router ---------------- */
async function route() {
  clearTimeout(S.pollT); stopLivePoll();
  const h = location.hash || '#/';
  let m;
  if (m = h.match(/^#\/m\/([\w-]+)(?:\/(\w+))?/)) return viewMeeting(m[1], m[2]);
  S.cur = null; renderList();
  if (REC.state !== 'idle' && h !== '#/grabar') { /* sigue grabando en segundo plano */ }
  if (h === '#/grabar') return viewRecord();
  if (h === '#/subir') return viewUpload();
  if (h === '#/local') return viewLocal();
  if (h === '#/usuarios') return viewUsers();
  P.hide(); viewHome();
}
addEventListener('hashchange', route);

/* ---------------- home ---------------- */
function viewHome() {
  main.innerHTML = `<div class="wrap">
  <button class="btn sm menu-btn" onclick="$('#side').classList.toggle('open')">☰ Reuniones</button>
  <div class="hero"><h1>Tus reuniones, transcritas y resumidas.<br><span style="color:var(--accent)">Sin enviar datos a terceros.</span></h1>
  <p>Graba en vivo o sube una grabación. Whisper large-v3 transcribe, un LLM de pesos abiertos (Qwen3) redacta el acta y puedes preguntarle a la reunión: qué se dijo, quién, en qué minuto, y escucharlo al instante.</p></div>
  <div class="big-actions">
    <div class="big" onclick="go('#/grabar')"><div class="bi" style="background:var(--rec)">●</div><h2>Grabar en vivo</h2><p>Se guarda en tu dispositivo y, si hay internet, se envía por partes para transcribir en tiempo real. Si se corta la conexión, no se pierde nada.</p></div>
    <div class="big" onclick="go('#/subir')"><div class="bi" style="background:var(--accent)">⇪</div><h2>Subir grabación</h2><p>m4a, mp3, wav, ogg, webm, mp4… de cualquier duración. Se sube por partes y se procesa en el servidor GPU.</p></div>
  </div>
  <div class="features">
    <div class="feat"><b>📋 Acta ejecutiva</b>TL;DR, agenda cronológica, decisiones, plan de acción con responsables, riesgos, datos clave y citas.</div>
    <div class="feat"><b>💬 Pregúntale a la reunión</b>“¿Qué se acordó sobre el presupuesto?” y la respuesta llega con el minuto exacto para escucharlo.</div>
    <div class="feat"><b>✏️ Transcripción editable</b>Corrige nombres o palabras, sigue el audio en tiempo real y exporta a Markdown o SRT.</div>
  </div></div>`;
}

/* ---------------- subir ---------------- */
function viewUpload() {
  P.hide();
  main.innerHTML = `<div class="wrap" style="max-width:760px">
  <button class="btn sm menu-btn" onclick="$('#side').classList.toggle('open')">☰</button>
  <h1 class="mtitle" style="margin:10px 0 18px">Subir grabación</h1>
  <label class="drop" id="drop"><div class="bi">🎧</div><b>Arrastra el archivo aquí o haz clic para elegir</b><div class="hint">m4a · mp3 · wav · ogg · opus · webm · flac · mp4 · mov</div>
  <input type="file" id="file" accept="audio/*,video/*,.m4a,.opus,.amr" hidden></label>
  <div id="fileinfo" class="hint" style="margin-top:10px"></div>
  <label class="lbl">Título (opcional — si lo dejas vacío, la IA propone uno)</label><input class="input" id="title" placeholder="Ej.: Reunión de avances con Presidencia">
  <label class="lbl">Contexto y vocabulario (opcional)</label>
  <textarea class="input" id="context" rows="3" placeholder="Nombres, siglas o términos que aparecerán: Ana Pérez, Gerencia, POA, licitación…"></textarea>
  <p class="hint">Ayuda a que la transcripción escriba bien nombres propios y siglas, y le da contexto al resumen.</p>
  <div style="margin-top:18px;display:flex;gap:10px;align-items:center"><button class="btn primary" id="go" disabled>Subir y procesar</button><div class="grow" style="flex:1"><div class="progress" hidden id="upb"><i style="width:0"></i></div></div><span id="upt" class="hint"></span></div>
  </div>`;
  const drop = $('#drop'), inp = $('#file'); let file = null;
  const pick = f => { file = f; $('#fileinfo').textContent = f ? `${f.name} · ${(f.size / 1048576).toFixed(1)} MB` : ''; $('#go').disabled = !f; };
  inp.onchange = () => pick(inp.files[0]);
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); pick(e.dataTransfer.files[0]); };
  $('#go').onclick = async () => {
    $('#go').disabled = true; $('#upb').hidden = false;
    try {
      const { id } = await api('/api/uploads', { method: 'POST', json: { filename: file.name, size: file.size, title: $('#title').value.trim(), context: $('#context').value.trim() } });
      const PART = 8 * 1024 * 1024, n = Math.ceil(file.size / PART); let done = 0; const t0 = Date.now();
      const sendPart = async i => {
        for (let k = 0; k < 5; k++) {
          try { const r = await fetch(`/api/uploads/${id}/${i}`, { method: 'PUT', body: file.slice(i * PART, (i + 1) * PART) }); if (r.ok) return; } catch { }
          await new Promise(r => setTimeout(r, 1500 * (k + 1)));
        }
        throw new Error('No se pudo subir la parte ' + i);
      };
      let next = 0;
      const workers = Array.from({ length: 3 }, async () => {
        while (next < n) {
          const i = next++; await sendPart(i); done++;
          const pct = done / n; $('#upb i').style.width = pct * 100 + '%';
          const mbps = (done * PART / 1048576) / ((Date.now() - t0) / 1000);
          $('#upt').textContent = `${Math.round(pct * 100)}% · ${mbps.toFixed(1)} MB/s`;
        }
      });
      await Promise.all(workers);
      const r = await api(`/api/uploads/${id}/complete`, { method: 'POST', json: { parts: n } });
      if (!r.ok) throw new Error('Faltan partes: ' + r.missing);
      toast('Archivo subido. Procesando…'); await loadList(); go('#/m/' + id);
    } catch (e) { toast('Error: ' + e.message, 6000); $('#go').disabled = false; }
  };
}

/* ---------------- grabar en vivo ---------------- */
let liveT = null;
function stopLivePoll() { clearInterval(liveT); liveT = null; }
function viewRecord() {
  P.hide();
  main.innerHTML = `<div class="wrap">
  <button class="btn sm menu-btn" onclick="$('#side').classList.toggle('open')">☰</button>
  <div class="recwrap">
    <div class="card recpanel">
      <div id="resumebox"></div>
      <div id="recform">
        <div id="newfields"><input class="input" id="rtitle" placeholder="Título de la reunión (opcional)">
        <textarea class="input" id="rctx" rows="2" style="margin-top:8px" placeholder="Participantes, siglas, vocabulario (opcional)"></textarea></div>
        <select class="input" id="rmode" style="margin-top:8px" title="Modo de micrófono">
          <option value="room">🏛 Sala de reunión (varias personas, voces lejanas)</option>
          <option value="near">🎧 Cercano (una persona / auriculares)</option>
        </select>
      </div>
      <button class="recbtn" id="recbtn" title="Grabar">●</button>
      <div class="clock" id="clock">00:00</div>
      <div class="meter" id="meter">${'<i></i>'.repeat(28)}</div>
      <div style="display:flex;gap:8px;justify-content:center"><button class="btn sm" id="pausebtn" hidden>❚❚ Pausar</button></div>
      <div class="statusgrid">
        <div>Conexión<b id="s_net">—</b></div><div>Guardado local<b id="s_local">—</b></div>
        <div>Enviados al servidor<b id="s_sent">—</b></div><div>Transcripción<b id="s_tr">—</b></div>
      </div>
      <p class="hint" style="margin-top:12px">Mantén esta pestaña abierta y la pantalla encendida. El audio se guarda en el dispositivo cada 10 s; si se corta internet se envía cuando vuelva.</p>
      <details class="tips"><summary>💡 Consejos para captar bien una sala</summary><ul>
        <li>Pon el celular en el <b>centro de la mesa</b>, boca arriba, con el micrófono inferior libre (sin funda gruesa ni papeles encima).</li>
        <li>Apóyalo sobre un paño o libreta para evitar golpes y vibraciones de la mesa.</li>
        <li>Para salas medianas (8–20 personas) usa un <b>micrófono externo omnidireccional</b> o de conferencia (USB-C/Lightning o un parlante-micrófono tipo «speakerphone»): mejora mucho las voces lejanas.</li>
        <li>Pide que hablen de a uno y cerca de la mesa; cierra ventanas y apaga ventiladores si es posible.</li>
        <li>Activa el modo «No molestar» para que notificaciones no interrumpan.</li></ul></details>
    </div>
    <div class="card"><h3><span class="ic">✍</span>Transcripción en vivo <span class="chip" id="livechip">en espera</span></h3><div class="livefeed segs" id="feed"><div class="empty">Pulsa ● para empezar. El texto aparecerá aquí con ~15 s de retraso.</div></div></div>
  </div></div>`;
  const bars = $$('#meter i');
  const paint = () => {
    const on = REC.state === 'recording';
    $('#recbtn').classList.toggle('on', on); $('#recbtn').textContent = on ? '■' : '●'; $('#recbtn').title = on ? 'Detener' : 'Grabar';
    $('#recform').style.display = on ? 'none' : ''; $('#pausebtn').hidden = !on; $('#pausebtn').textContent = REC.paused ? '▶ Reanudar' : '❚❚ Pausar';
    $('#clock').textContent = fmt(REC.state === 'idle' && S.resume ? (S.resumeSecs || 0) : (REC.seconds || 0));
    const lv = REC.level || 0; bars.forEach((b, i) => { const k = Math.sin((i / bars.length) * Math.PI); b.style.height = 4 + lv * 42 * k * (0.6 + Math.random() * 0.4) + 'px'; });
    $('#s_net').textContent = navigator.onLine ? '🟢 En línea' : '🔴 Sin conexión';
    const st = REC.sid && Uploader.stats[REC.sid];
    $('#s_local').textContent = REC.sid ? `✓ ${REC.seq || 0} bloques` : '—';
    $('#s_sent').textContent = st ? `${st.total - st.pending} / ${st.total}` : '—';
  };
  const off1 = REC.on(() => { if (!$('#recbtn')) return off1(); paint(); });
  const off2 = Uploader.on(() => { if (!$('#recbtn')) return off2(); paint(); });
  paint();
  $('#pausebtn').onclick = () => REC.pause(!REC.paused);
  if (REC.state === 'idle') paintResume();
  $('#recbtn').onclick = async () => {
    if (REC.state === 'idle') {
      try { localStorage.setItem('rec-mode', $('#rmode').value); } catch { }
      const resume = S.resume || null;
      try { await REC.start($('#rtitle').value.trim(), $('#rctx').value.trim(), resume); }
      catch (e) { toast('No se pudo grabar: ' + e.message, 14000); return; }
      S.resume = null; $('#resumebox').innerHTML = '';
      if (resume) toast('Continuando la grabación: lo nuevo se agrega al final de la misma reunión.', 5000);
      $('#livechip').outerHTML = '<span class="chip rec" id="livechip"><span class="dot pulse"></span>grabando</span>';
      $('#feed').innerHTML = '<div class="empty">Escuchando…</div>';
      startLivePoll(REC.sid); loadList();
    } else if (REC.state === 'recording') {
      if (!confirm('¿Detener la grabación y generar el acta?\n\nPodrás continuarla después desde la reunión con «Continuar grabación».')) return;
      const sid = await REC.stop(); stopLivePoll();
      toast(navigator.onLine ? 'Grabación terminada. Enviando lo pendiente y procesando…' : 'Guardado en el dispositivo. Se enviará cuando vuelva la conexión.', 5000);
      await loadList();
      if (navigator.onLine) setTimeout(() => go('#/m/' + sid), 1200); else go('#/local');
    }
  };
  if (REC.state === 'recording') startLivePoll(REC.sid);
}
/* Continuar grabaciones: interrumpidas (se cerró la página, se cayó el celular) o ya detenidas. */
async function interruptedSessions() {
  const ss = await LocalDB.sessions().catch(() => []);
  return ss.filter(s => !s.stopped && !s.finished && !(REC.sid === s.sid && REC.state !== 'idle')).sort((a, b) => b.created - a.created);
}
async function resumeInfo(sid) {
  let title = '', secs = 0;
  const loc = await LocalDB.getSession(sid).catch(() => null);
  if (loc) { title = loc.title; secs = (await LocalDB.chunks(sid)).reduce((s, c) => s + c.data.byteLength / 2, 0) / 16000; }
  if (navigator.onLine) try { const j = await api(`/api/live/${sid}/status`); if (j.exists) { title = j.meta?.title || title; secs = Math.max(secs, j.seconds || 0); } } catch { }
  return { title: title || 'Grabación', secs };
}
function continueRec(sid) { S.resume = sid; go('#/grabar'); if (location.hash === '#/grabar') viewRecord(); }
async function finishLive(sid) {
  if (!confirm('¿Finalizar esta grabación y generar el acta con lo grabado hasta ahora?')) return;
  const loc = await LocalDB.getSession(sid).catch(() => null);
  if (loc) { loc.stopped = true; await LocalDB.putSession(loc); Uploader.kick(); }
  else await api(`/api/live/${sid}/finish`, { method: 'POST', json: {} });
  toast('Finalizando y generando el acta…'); setTimeout(() => go('#/m/' + sid), 800);
}
async function paintResume() {
  const box = $('#resumebox'); if (!box) return;
  if (S.resume) {
    const { title, secs } = await resumeInfo(S.resume); S.resumeSecs = secs;
    if (!$('#resumebox') || REC.state !== 'idle') return;
    box.innerHTML = `<div class="banner resume"><div class="grow"><b>▶ Continuar «${esc(title)}»</b><div class="hint">Lleva ${fmt(secs)} grabados. Pulsa ● y lo nuevo se agregará al final de la misma reunión.</div></div><button class="btn sm ghost" onclick="S.resume=null;viewRecord()">Nueva grabación</button></div>`;
    $('#newfields').style.display = 'none'; $('#clock').textContent = fmt(secs);
    return;
  }
  $('#newfields').style.display = '';
  const ss = await interruptedSessions();
  if (!$('#resumebox') || REC.state !== 'idle') return;
  box.innerHTML = ss.map(s => `<div class="banner resume"><div class="grow"><b>⚠ Grabación interrumpida: ${esc(s.title || 'Grabación')}</b><div class="hint">${new Date(s.created).toLocaleString('es-PE')} · ${fmt((s.lastSeq + 1) * 10)} guardados en este dispositivo</div></div>
    <button class="btn sm primary" onclick="continueRec('${s.sid}')">▶ Continuar</button><button class="btn sm" onclick="finishLive('${s.sid}')">■ Finalizar</button></div>`).join('');
}
function startLivePoll(sid) {
  stopLivePoll();
  const tick = async () => {
    if (!navigator.onLine || !$('#feed')) { $('#s_tr') && ($('#s_tr').textContent = navigator.onLine ? '—' : 'pausada (offline)'); return; }
    try {
      const tr = await api(`/api/meetings/${sid}/transcript`);
      const segs = tr.segments || [], tail = tr.tail || [];
      if (!segs.length && !tail.length) return;
      const feed = $('#feed'); const atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
      feed.innerHTML = segs.map(s => `<div class="seg"><span class="muted" style="font:12px var(--mono)">${fmt(s.start)}</span><div>${esc(s.text)}</div></div>`).join('')
        + tail.map(s => `<div class="seg tail"><span class="muted" style="font:12px var(--mono)">${fmt(s.start)}</span><div>${esc(s.text)}…</div></div>`).join('');
      if (atBottom) feed.scrollTop = feed.scrollHeight;
      $('#s_tr').textContent = `${segs.length} frases · ${fmt(tr.duration || 0)}`;
    } catch { }
  };
  liveT = setInterval(tick, 3000); tick();
}
window.addEventListener('live-finished', () => loadList());
window.addEventListener('beforeunload', e => { if (REC.state === 'recording') { e.preventDefault(); e.returnValue = ''; } });
// Si la página se oculta o se cierra (celular bloqueado, cambio de app), guarda ya el audio pendiente (<10 s).
document.addEventListener('visibilitychange', () => { if (document.hidden && REC.state === 'recording') REC._flush(); });
window.addEventListener('pagehide', () => { if (REC.state === 'recording') REC._flush(); });

/* ---------------- copias locales ---------------- */
async function viewLocal() {
  P.hide();
  const ss = (await LocalDB.sessions()).sort((a, b) => b.created - a.created);
  main.innerHTML = `<div class="wrap" style="max-width:820px"><button class="btn sm menu-btn" onclick="$('#side').classList.toggle('open')">☰</button>
  <h1 class="mtitle" style="margin:10px 0 6px">Grabaciones en este dispositivo</h1>
  <p class="hint">Copia de seguridad local de tus grabaciones en vivo (IndexedDB del navegador). Las pendientes se envían automáticamente al recuperar conexión.</p>
  <div class="stack" style="margin-top:16px">${ss.map(s => {
    const st = Uploader.stats[s.sid];
    return `<div class="card" style="display:flex;gap:12px;align-items:center;flex-wrap:wrap"><div style="flex:1;min-width:200px"><b>${esc(s.title || 'Grabación')}</b><div class="hint">${new Date(s.created).toLocaleString('es-PE')} · ${s.lastSeq + 1} bloques de 10 s</div></div>
    ${s.finished ? '<span class="chip ok">Enviada</span>' : s.stopped ? `<span class="chip warn">Pendiente ${st ? '(' + st.pending + ')' : ''}</span>` : (REC.sid === s.sid && REC.state === 'recording' ? '<span class="chip rec">Grabando</span>' : '<span class="chip warn">Interrumpida</span>')}
    ${!(REC.sid === s.sid && REC.state === 'recording') && REC.state === 'idle' ? `<button class="btn sm primary" onclick="continueRec('${s.sid}')">▶ Continuar</button>` : ''}
    ${!s.finished && !s.stopped && !(REC.sid === s.sid && REC.state === 'recording') ? `<button class="btn sm" onclick="finishOrphan('${s.sid}')">Enviar y finalizar</button>` : ''}
    ${s.finished ? `<button class="btn sm" onclick="go('#/m/${s.sid}')">Abrir</button>` : ''}
    <button class="btn sm" onclick="dlLocal('${s.sid}')">⬇ WAV</button>
    <button class="btn sm danger" onclick="delLocal('${s.sid}', ${!!s.finished})">Borrar copia</button></div>`;
  }).join('') || '<div class="empty">No hay grabaciones locales.</div>'}</div></div>`;
}
async function finishOrphan(sid) { const s = await LocalDB.getSession(sid); s.stopped = true; await LocalDB.putSession(s); Uploader.kick(); toast('Enviando…'); setTimeout(viewLocal, 1500); }
async function dlLocal(sid) { const b = await localSessionWav(sid); const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = sid + '.wav'; a.click(); }
async function delLocal(sid, finished) { if (!confirm(finished ? '¿Borrar la copia local? (la reunión sigue en el servidor)' : 'Esta grabación NO se ha enviado al servidor. ¿Borrarla definitivamente?')) return; await LocalDB.delSession(sid); await loadList(); viewLocal(); }

/* ---------------- reunión ---------------- */
async function viewMeeting(id, tab) {
  tab = tab || (S.cur?.id === id ? S.cur.tab : 'resumen');
  if (S.cur?.id !== id) S.cur = { id, tab, meta: null, tr: null, sum: null };
  S.cur.tab = tab; renderList();
  let meta;
  try { meta = await api(`/api/meetings/${id}`); } catch (e) { main.innerHTML = `<div class="wrap"><div class="empty">${esc(e.message)}</div></div>`; return; }
  S.cur.meta = meta;
  const ready = meta.status === 'ready';
  const [tr, sum] = await Promise.all([
    api(`/api/meetings/${id}/transcript`).catch(() => ({ segments: [] })),
    ready || meta.status === 'error' ? api(`/api/meetings/${id}/summary`).catch(() => ({})) : Promise.resolve(S.cur.sum || {}),
  ]);
  S.cur.tr = tr; S.cur.sum = sum;
  if (meta.audio && meta.status !== 'uploading' && meta.status !== 'recording') { P.load(id, meta.duration); P.setTopics(sum.temas || []); } else P.hide();
  renderMeeting();
  if (!['ready', 'error'].includes(meta.status)) S.pollT = setTimeout(() => S.cur?.id === id && viewMeeting(id, S.cur.tab), meta.status === 'recording' ? 4000 : 3000);
}
function renderMeeting() {
  const { meta: m, tr, sum, tab } = S.cur;
  const segs = tr.segments || [];
  const busy = !['ready', 'error'].includes(m.status);
  const prevScroll = main.scrollTop;
  const recHere = REC.sid === m.id && REC.state !== 'idle';
  const elsewhere = m.source === 'live' && m.status === 'recording' && !recHere && m.last_chunk && (Date.now() / 1000 - m.last_chunk) < 60;
  const orphan = m.source === 'live' && m.status === 'recording' && !recHere && !elsewhere;
  const canContinue = m.source === 'live' && !recHere && !elsewhere && ['ready', 'error', 'waiting_llm', 'recording'].includes(m.status);
  const key = `${m.id}|${tab}|${m.status}|${orphan}${recHere}|${tab === 'transcripcion' ? segs.length : ''}|${!!sum.tldr}`;
  const typing = ($('#tq') && $('#tq').value) || (tab === 'preguntar' && $('#chatlog'));
  if ($('#tabbody') && (S.cur._key === key || (typing && S.cur._key?.split('|')[2] === m.status))) {
    const b = $('.banner .progress i'); if (b) b.style.width = Math.round((m.progress || 0) * 100) + '%';
    const bt = $('.banner b'); if (bt && busy) bt.textContent = m.stage || '';
    const bh = $('.banner > .hint'); if (bh) bh.textContent = Math.round((m.progress || 0) * 100) + '%';
    return;
  }
  S.cur._key = key;
  main.innerHTML = `<div class="wrap">
  <button class="btn sm menu-btn" onclick="$('#side').classList.toggle('open')">☰ Reuniones</button>
  <div class="mhead"><div style="flex:1;min-width:260px">
    <h1 class="mtitle" contenteditable="true" spellcheck="false" id="mtitle">${esc(m.title)}</h1>
    <div class="mmeta">${statusChip(m)}<span>📅 ${dateTxt(m.created)}</span><span>⏱ ${durTxt(m.duration)}</span><span>${m.source === 'live' ? '🎙 Grabación en vivo' : '⇪ ' + esc(m.original_name || 'Archivo')}</span>${tr.edited ? '<span class="chip">✏️ editada</span>' : ''}</div>
  </div>
  <div class="mactions">
    ${canContinue ? `<button class="btn sm" onclick="continueRec('${m.id}')" title="Seguir grabando en esta misma reunión">🎙 <span class="hide-sm">Continuar grabación</span></button>` : ''}
    <button class="btn sm primary" onclick="openShare()" ${sum.tldr ? '' : 'disabled'}>↗ Publicar y enviar</button>
    <details class="dd"><summary class="btn sm">⬇ Exportar</summary><div class="dd-menu">
      ${exportLinks(`/api/meetings/${m.id}`, true)}
    </div></details>
    <button class="btn sm" onclick="regen()" ${busy ? 'disabled' : ''} title="Regenerar resumen">↻ <span class="hide-sm">Regenerar</span></button>
    <button class="btn sm danger" onclick="delMeeting()" title="Eliminar">🗑</button>
  </div></div>
  ${orphan ? `<div class="banner resume"><div class="grow"><b>⚠ Grabación detenida sin finalizar</b><div class="hint">Se interrumpió (se cerró la página o se cortó la conexión). Puedes seguir grabando en esta misma reunión o finalizarla con lo que hay (${durTxt(m.duration)}).</div></div><button class="btn sm primary" onclick="continueRec('${m.id}')">▶ Continuar</button><button class="btn sm" onclick="finishLive('${m.id}')">■ Finalizar</button></div>`
  : recHere ? `<div class="banner resume"><div class="grow"><b>● Grabando en este dispositivo</b></div><button class="btn sm" onclick="go('#/grabar')">Ir a la grabadora</button></div>`
  : busy ? `<div class="banner"><div class="spinner"></div><div class="grow"><b>${esc(m.stage || STATUS[m.status]?.[0] || '')}</b><div class="progress"><i style="width:${Math.round((m.progress || 0) * 100)}%"></i></div></div><span class="hint">${Math.round((m.progress || 0) * 100)}%</span></div>` : ''}
  ${m.status === 'error' ? `<div class="banner" style="background:var(--bad-soft)"><b>⚠️ Error:</b> <span class="grow">${esc(m.error || '')}</span><button class="btn sm" onclick="api('/api/meetings/${m.id}/retranscribe',{method:'POST'}).then(()=>viewMeeting('${m.id}'))">Reintentar</button></div>` : ''}
  <div class="tabs">
    <button class="tab ${tab === 'resumen' ? 'active' : ''}" onclick="go('#/m/${m.id}/resumen')">📋 Resumen</button>
    <button class="tab ${tab === 'transcripcion' ? 'active' : ''}" onclick="go('#/m/${m.id}/transcripcion')">📝 Transcripción <span class="chip">${segs.length}</span></button>
    <button class="tab ${tab === 'preguntar' ? 'active' : ''}" onclick="go('#/m/${m.id}/preguntar')">💬 Preguntar</button>
  </div>
  <div id="tabbody"></div></div>`;
  const tt = $('#mtitle');
  tt.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); tt.blur(); } };
  tt.onblur = async () => { const t = tt.textContent.trim(); if (t && t !== m.title) { await api(`/api/meetings/${m.id}`, { method: 'PATCH', json: { title: t } }); m.title = t; loadList(); } };
  if (tab === 'resumen') renderSummary(); else if (tab === 'transcripcion') renderTranscript(); else renderAsk();
  main.scrollTop = prevScroll;
}
function exportLinks(base, withTranscript) {
  const rows = [['acta', 'Acta (resumen)']];
  if (withTranscript) rows.push(['transcripcion', 'Transcripción'], ['completo', 'Acta + transcripción']);
  return rows.map(([p, l]) => `<div class="dd-row"><span>${l}</span><a class="btn sm" href="${base}/export.pdf?parts=${p}">PDF</a><a class="btn sm" href="${base}/export.docx?parts=${p}">Word</a></div>`).join('')
    + (withTranscript ? `<div class="dd-row"><span>Otros</span><a class="btn sm" href="${base}/export.md">MD</a><a class="btn sm" href="${base}/export.srt">SRT</a></div>` : '');
}
document.addEventListener('click', e => { $$('details.dd[open]').forEach(d => { if (!d.contains(e.target)) d.open = false; }); });

/* ---------- publicar y enviar ---------- */
function modal(html) {
  const o = document.createElement('div'); o.className = 'modal-bg';
  o.innerHTML = `<div class="modal card">${html}</div>`;
  o.addEventListener('click', e => { if (e.target === o) o.remove(); });
  document.body.append(o); return o;
}
async function openShare() {
  const id = S.cur.id;
  const o = modal(`<h3 style="margin:0 0 4px">Publicar acta</h3><p class="hint" style="margin:0 0 12px">Crea un enlace privado con token de acceso. Quien lo tenga podrá ver el acta (sin necesidad de usuario). Puedes revocarlo cuando quieras.</p>
    <label class="chk"><input type="checkbox" id="sh_audio" checked> Permitir escuchar el audio desde los minutos</label>
    <label class="chk"><input type="checkbox" id="sh_tr"> Incluir la transcripción completa</label>
    <label class="lbl">Vence en</label><select class="input" id="sh_exp"><option value="7">7 días</option><option value="30" selected>30 días</option><option value="90">90 días</option><option value="0">Nunca</option></select>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px"><button class="btn" data-x>Cancelar</button><button class="btn primary" id="sh_go">Crear enlace</button></div>
    <div id="sh_list" style="margin-top:14px"></div>`);
  $('[data-x]', o).onclick = () => o.remove();
  const renderList = async () => {
    const list = await api(`/api/meetings/${id}/shares`);
    $('#sh_list', o).innerHTML = list.length ? `<label class="lbl">Enlaces activos</label>` + list.map(s => `<div class="share-row"><code>${location.origin}${s.path}</code>
      <span class="hint">${s.views} vistas · ${s.expires ? 'vence ' + new Date(s.expires * 1000).toLocaleDateString('es-PE') : 'sin vencimiento'}${s.transcript ? ' · con transcripción' : ''}</span>
      <div class="row-actions"><button class="btn sm" data-copy="${location.origin}${s.path}">Copiar</button><button class="btn sm" data-mail="${s.token}">✉ Enviar</button><button class="btn sm danger" data-rev="${s.token}">Revocar</button></div></div>`).join('') : '';
    $$('[data-copy]', o).forEach(b => b.onclick = () => copyText(b.dataset.copy));
    $$('[data-mail]', o).forEach(b => b.onclick = () => { o.remove(); openEmail(b.dataset.mail); });
    $$('[data-rev]', o).forEach(b => b.onclick = async () => { if (!confirm('¿Revocar este enlace? Dejará de funcionar inmediatamente.')) return; await api(`/api/shares/${b.dataset.rev}`, { method: 'DELETE' }); renderList(); });
  };
  renderList();
  $('#sh_go', o).onclick = async () => {
    const s = await api(`/api/meetings/${id}/shares`, { method: 'POST', json: { audio: $('#sh_audio', o).checked, transcript: $('#sh_tr', o).checked, expires_days: +$('#sh_exp', o).value } });
    o.remove(); copyText(location.origin + s.path, false); openEmail(s.token, true);
  };
}
function copyText(t, notify = true) { navigator.clipboard?.writeText(t).then(() => notify && toast('Enlace copiado'), () => prompt('Copia el enlace:', t)); }
function openEmail(token, created) {
  const url = `${location.origin}/s/${token}`, smtp = S.health.smtp;
  const o = modal(`<h3 style="margin:0 0 4px">${created ? '✅ Enlace creado' : 'Enviar acta por correo'}</h3>
    <div class="share-row"><code>${esc(url)}</code><div class="row-actions"><button class="btn sm" id="em_copy">Copiar enlace</button><a class="btn sm" href="${url}" target="_blank">Abrir</a></div></div>
    <label class="lbl">Para (correos separados por coma)</label><input class="input" id="em_to" placeholder="persona@institucion.org, otra@institucion.org">
    <label class="lbl">Mensaje (opcional)</label><textarea class="input" id="em_msg" rows="3" placeholder="Hola, comparto el acta de la reunión…"></textarea>
    <p class="hint">${smtp ? 'Se enviará desde el servidor con el resumen y el enlace.' : 'Se abrirá tu aplicación de correo con el resumen y el enlace ya escritos.'}</p>
    <div style="display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap"><button class="btn" data-x>Cerrar</button>
    ${smtp ? '<button class="btn" id="em_client">Usar mi correo</button>' : ''}<button class="btn primary" id="em_send">✉ ${smtp ? 'Enviar' : 'Abrir correo'}</button></div>`);
  $('[data-x]', o).onclick = () => o.remove();
  $('#em_copy', o).onclick = () => copyText(url);
  const send = async mode => {
    const r = await api(`/api/shares/${token}/email`, { method: 'POST', json: { to: $('#em_to', o).value, message: $('#em_msg', o).value, base: location.origin, mode } });
    if (r.sent) { toast('Correo enviado a ' + r.to.join(', ')); o.remove(); return; }
    location.href = `mailto:${encodeURIComponent(r.to.join(','))}?subject=${encodeURIComponent(r.subject)}&body=${encodeURIComponent(r.body)}`;
  };
  $('#em_send', o).onclick = () => send(smtp ? 'smtp' : 'mailto').catch(e => toast('Error: ' + e.message, 5000));
  if ($('#em_client', o)) $('#em_client', o).onclick = () => send('mailto');
}

async function regen() { await api(`/api/meetings/${S.cur.id}/summarize`, { method: 'POST' }); toast('Regenerando el resumen…'); viewMeeting(S.cur.id); }
async function delMeeting() { if (!confirm('¿Eliminar esta reunión del servidor (audio, transcripción y resumen)?')) return; await api(`/api/meetings/${S.cur.id}`, { method: 'DELETE' }); P.hide(); await loadList(); go('#/'); }

/* ---------- resumen ---------- */
function renderSummary() {
  const s = S.cur.sum || {}, m = S.cur.meta, body = $('#tabbody');
  if (!s.tldr) {
    body.innerHTML = `<div class="card empty">${m.status === 'transcribing' ? 'Transcribiendo… el resumen se generará al terminar. Mientras, puedes ver la transcripción parcial.' : m.status === 'summarizing' ? 'La IA está redactando el acta…' : m.status === 'recording' ? 'Grabación en curso.' : 'Aún no hay resumen.'}</div>`;
    return;
  }
  body.innerHTML = summaryHTML(s, m);
}

/* ---------- transcripción ---------- */
let segEls = [], segTimes = [], curSeg = -1, follow = true, editing = false;
function renderTranscript() {
  const tr = S.cur.tr, segs = tr.segments || [], long = (tr.duration || S.cur.meta.duration || 0) >= 3600, body = $('#tabbody');
  const live = S.cur.meta.status === 'recording' || S.cur.meta.status === 'transcribing';
  body.innerHTML = `<div class="tbar">
    <input class="input" id="tq" placeholder="Buscar en la transcripción…">
    <span class="hint" id="tqn"></span><button class="btn sm ghost" id="tqp">↑</button><button class="btn sm ghost" id="tqx">↓</button>
    <span style="flex:1"></span>
    <label class="hint" style="display:flex;gap:6px;align-items:center"><input type="checkbox" id="tfollow" ${follow ? 'checked' : ''}> Seguir audio</label>
    ${live ? '' : `<button class="btn sm" id="tedit">${editing ? '✕ Cancelar' : '✏️ Editar'}</button>`}
    ${editing ? '<button class="btn sm primary" id="tsave">Guardar cambios</button>' : ''}
  </div>
  ${editing ? '<p class="hint" style="margin:-4px 0 10px">Haz clic en cualquier frase para corregirla. Los cambios se usan para regenerar el resumen y responder preguntas.</p>' : ''}
  <div class="segs" id="segs">${segs.map((s, i) => `<div class="seg" data-i="${i}">${tsBtn(fmt(s.start, long))}<div><span class="tx" ${editing ? 'contenteditable="true"' : ''} spellcheck="${editing}">${s.speaker ? `<span class="spk">${esc(s.speaker)}</span>` : ''}${esc(s.text)}</span></div></div>`).join('')
    || `<div class="empty">${live ? 'La transcripción aparecerá aquí a medida que avance…' : 'Sin transcripción.'}</div>`}</div>`;
  segEls = $$('#segs .seg'); segTimes = segs.map(s => s.start); curSeg = -1;
  $('#tfollow').onchange = e => follow = e.target.checked;
  if ($('#tedit')) $('#tedit').onclick = () => { editing = !editing; renderTranscript(); };
  if ($('#tsave')) $('#tsave').onclick = saveTranscript;
  $('#segs').addEventListener('input', e => e.target.closest('.seg')?.classList.add('dirty'));
  // búsqueda
  let hits = [], hi = -1;
  const search = () => {
    const q = $('#tq').value.trim().toLowerCase();
    hits = []; hi = -1;
    segEls.forEach((el, i) => {
      const tx = $('.tx', el), s = segs[i];
      const base = (s.speaker ? `<span class="spk">${esc(s.speaker)}</span>` : '');
      if (!q || editing) { tx.innerHTML = base + esc(s.text); el.hidden = false; return; }
      const low = s.text.toLowerCase(); let idx = low.indexOf(q);
      if (idx < 0) { tx.innerHTML = base + esc(s.text); return; }
      let out = '', last = 0;
      while (idx >= 0) { out += esc(s.text.slice(last, idx)) + `<mark>${esc(s.text.slice(idx, idx + q.length))}</mark>`; last = idx + q.length; idx = low.indexOf(q, last); }
      tx.innerHTML = base + out + esc(s.text.slice(last)); hits.push(el);
    });
    $('#tqn').textContent = q ? `${hits.length} coincidencia${hits.length === 1 ? '' : 's'}` : '';
    if (hits.length) jump(1);
  };
  const jump = d => {
    if (!hits.length) return; $$('mark.cur').forEach(x => x.classList.remove('cur'));
    hi = (hi + d + hits.length) % hits.length; const el = hits[hi]; $('mark', el)?.classList.add('cur'); el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    $('#tqn').textContent = `${hi + 1} / ${hits.length}`;
  };
  let deb; $('#tq').oninput = () => { clearTimeout(deb); deb = setTimeout(search, 200); };
  $('#tq').onkeydown = e => { if (e.key === 'Enter') jump(e.shiftKey ? -1 : 1); };
  $('#tqp').onclick = () => jump(-1); $('#tqx').onclick = () => jump(1);
  if (P.mid) highlightSeg(P.a.currentTime);
}
function highlightSeg(t) {
  if (!segEls.length) return;
  let lo = 0, hi = segTimes.length - 1, k = -1;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (segTimes[mid] <= t + 0.2) { k = mid; lo = mid + 1; } else hi = mid - 1; }
  if (k === curSeg) return;
  segEls[curSeg]?.classList.remove('now'); curSeg = k;
  const el = segEls[k]; if (!el) return; el.classList.add('now');
  if (follow && !P.a.paused && !editing) el.scrollIntoView({ block: 'center', behavior: 'smooth' });
}
async function saveTranscript() {
  const segs = S.cur.tr.segments.map((s, i) => {
    const tx = $('.tx', segEls[i]).cloneNode(true); $$('.spk', tx).forEach(x => x.remove());
    return { ...s, text: tx.textContent.trim() };
  });
  try {
    await api(`/api/meetings/${S.cur.id}/transcript`, { method: 'PUT', json: { segments: segs } });
    editing = false; toast('Transcripción guardada. Puedes regenerar el resumen con los cambios.', 4500);
    viewMeeting(S.cur.id, 'transcripcion');
  } catch (e) { toast('Error al guardar: ' + e.message); }
}

/* ---------- preguntar ---------- */
const chatKey = id => 'chat:' + id;
function getChat(id) { try { return JSON.parse(localStorage.getItem(chatKey(id)) || '[]'); } catch { return []; } }
function setChat(id, c) { try { localStorage.setItem(chatKey(id), JSON.stringify(c.slice(-40))); } catch { } }
function citesFor(text) {
  const segs = S.cur.tr.segments || []; const long = (S.cur.tr.duration || 0) >= 3600;
  const seen = new Set(), out = [];
  for (const m of text.matchAll(/\[(\d{1,2}:\d{2}(?::\d{2})?)/g)) {
    const t = parseTs(m[1]); if (t == null || seen.has(t)) continue; seen.add(t);
    let k = segs.findIndex(s => s.end >= t); if (k < 0) continue;
    const snippet = segs.slice(k, k + 2).map(s => s.text).join(' ');
    out.push(`<div class="cite">${tsBtn(fmt(segs[k].start, long))}<div>${esc(snippet.length > 260 ? snippet.slice(0, 260) + '…' : snippet)}</div></div>`);
    if (out.length >= 6) break;
  }
  return out.length ? `<div class="cites"><span class="hint">Fragmentos citados — clic para escuchar</span>${out.join('')}</div>` : '';
}
function renderAsk() {
  const id = S.cur.id, body = $('#tabbody'), chat = getChat(id), segs = S.cur.tr.segments || [];
  const sug = ['¿Cuáles fueron los acuerdos principales?', '¿Qué tareas quedaron y quién es responsable?', '¿En qué minuto se habló de presupuesto?', '¿Qué preocupaciones o riesgos se mencionaron?', '¿Qué se dijo sobre los plazos?', 'Resume la postura de cada participante'];
  body.innerHTML = `<div class="chat" id="chatlog">${chat.length ? '' : `<div class="card"><h3><span class="ic">💬</span>Pregúntale a la reunión</h3><p class="hint" style="margin-top:-4px">Las respuestas citan el minuto exacto <span class="ts" data-t="0">00:00</span> — haz clic para escuchar ese momento.</p><div class="suggest">${sug.map(q => `<button>${esc(q)}</button>`).join('')}</div></div>`}</div>
  <form class="askbox" id="askf"><textarea id="askq" rows="1" placeholder="${segs.length ? 'Escribe tu pregunta… (Enter para enviar)' : 'Disponible cuando haya transcripción'}" ${segs.length ? '' : 'disabled'}></textarea>
  <button class="btn primary" ${segs.length ? '' : 'disabled'}>Preguntar</button>${chat.length ? '<button type="button" class="btn ghost sm" id="clr" title="Borrar conversación">🗑</button>' : ''}</form>`;
  const log = $('#chatlog');
  const add = (role, content) => { const d = document.createElement('div'); d.className = 'msg ' + (role === 'user' ? 'user' : 'bot'); d.innerHTML = `<div class="av">${role === 'user' ? 'Tú' : 'IA'}</div><div class="bubble md">${role === 'user' ? esc(content) : md(content) + citesFor(content)}</div>`; log.append(d); return $('.bubble', d); };
  chat.forEach(c => add(c.role, c.content));
  $$('.suggest button', log).forEach(b => b.onclick = () => { $('#askq').value = b.textContent; send(); });
  if ($('#clr')) $('#clr').onclick = () => { setChat(id, []); renderAsk(); };
  const q = $('#askq');
  q.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
  q.oninput = () => { q.style.height = 'auto'; q.style.height = Math.min(160, q.scrollHeight) + 'px'; };
  $('#askf').onsubmit = e => { e.preventDefault(); send(); };
  async function send() {
    const question = q.value.trim(); if (!question) return;
    $('.card', log)?.remove();
    q.value = ''; q.disabled = true;
    const history = getChat(id);
    add('user', question);
    const bub = add('assistant', ''); bub.innerHTML = '<div class="spinner"></div>';
    bub.scrollIntoView({ block: 'end', behavior: 'smooth' });
    let ans = '';
    try {
      const r = await fetch(`/api/meetings/${id}/ask`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question, history }) });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = '';
      for (; ;) {
        const { value, done } = await rd.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let k; while ((k = buf.indexOf('\n\n')) >= 0) {
          const line = buf.slice(0, k).replace(/^data:\s?/, ''); buf = buf.slice(k + 2);
          try { const d = JSON.parse(line); if (d.t) { ans += d.t; bub.innerHTML = md(ans); } if (d.error) throw new Error(d.error); } catch (e) { if (e.message && !e.message.includes('JSON')) throw e; }
        }
      }
      bub.innerHTML = md(ans) + citesFor(ans);
      setChat(id, [...history, { role: 'user', content: question }, { role: 'assistant', content: ans }]);
    } catch (e) { bub.innerHTML = `<p style="color:var(--bad)">Error: ${esc(e.message)}</p>`; }
    q.disabled = false; q.focus();
  }
}

/* ---------------- arranque ---------------- */
function renderUser() {
  const u = S.me; if (!u) return;
  $('#userbox').innerHTML = `<details class="dd up"><summary class="btn ghost sm"><span class="avatar">${esc((u.name || u.username)[0].toUpperCase())}</span><span class="uname">${esc(u.name || u.username)}</span></summary><div class="dd-menu">
    <div class="hint" style="padding:4px 8px">${esc(u.username)} · ${u.role === 'admin' ? 'Administrador' : 'Usuario'}</div>
    ${u.role === 'admin' ? `<button class="dd-item" onclick="go('#/usuarios')">👥 Usuarios</button>` : ''}
    <button class="dd-item" onclick="changePassword()">🔑 Cambiar contraseña</button>
    <button class="dd-item" onclick="logout()">↩ Cerrar sesión</button></div></details>`;
}
async function logout() { await fetch('/api/logout', { method: 'POST' }); location.hash = '#/'; location.reload(); }
function changePassword() {
  const o = modal(`<h3 style="margin:0 0 10px">Cambiar contraseña</h3><form id="cpf">
    <label class="lbl">Contraseña actual</label><input class="input" type="password" name="c" autocomplete="current-password" required>
    <label class="lbl">Nueva contraseña (mín. 6)</label><input class="input" type="password" name="n" autocomplete="new-password" minlength="6" required>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px"><button type="button" class="btn" data-x>Cancelar</button><button class="btn primary">Guardar</button></div></form>`);
  $('[data-x]', o).onclick = () => o.remove();
  $('#cpf', o).onsubmit = async e => { e.preventDefault(); try { await api('/api/me/password', { method: 'POST', json: { current: e.target.c.value, new: e.target.n.value } }); toast('Contraseña actualizada'); o.remove(); } catch (er) { toast(er.message, 4000); } };
}

/* ---------------- usuarios (admin) ---------------- */
async function viewUsers() {
  P.hide();
  if (S.me?.role !== 'admin') { main.innerHTML = '<div class="wrap"><div class="empty">Solo para administradores.</div></div>'; return; }
  const users = await api('/api/users');
  main.innerHTML = `<div class="wrap" style="max-width:900px"><button class="btn sm menu-btn" onclick="$('#side').classList.toggle('open')">☰</button>
  <h1 class="mtitle" style="margin:10px 0 4px">Usuarios</h1><p class="hint" style="margin:0 0 16px">Cada usuario ve solo sus reuniones; los administradores ven todas.</p>
  <form class="card" id="nuf"><h3><span class="ic">＋</span>Nuevo usuario</h3><div class="form-grid">
    <div><label class="lbl">Usuario</label><input class="input" name="username" required pattern="[a-zA-Z0-9._\\-]{3,40}" autocapitalize="none" placeholder="jperez"></div>
    <div><label class="lbl">Nombre</label><input class="input" name="name" placeholder="Juan Pérez"></div>
    <div><label class="lbl">Correo</label><input class="input" name="email" type="email" placeholder="jperez@institucion.org"></div>
    <div><label class="lbl">Contraseña (mín. 6)</label><input class="input" name="password" required minlength="6" autocomplete="new-password"></div>
    <div><label class="lbl">Rol</label><select class="input" name="role"><option value="user">Usuario</option><option value="admin">Administrador</option></select></div>
    <div style="display:flex;align-items:flex-end"><button class="btn primary" style="width:100%">Crear usuario</button></div></div></form>
  <div class="card" style="margin-top:16px;padding:6px 8px"><div class="users">${users.map(u => `<div class="urow">
    <span class="avatar">${esc((u.name || u.username)[0].toUpperCase())}</span>
    <div class="uinfo"><b>${esc(u.name)}</b> <span class="chip ${u.role === 'admin' ? 'acc' : ''}">${u.role === 'admin' ? 'admin' : 'usuario'}</span><div class="hint">${esc(u.username)}${u.email ? ' · ' + esc(u.email) : ''} · ${u.meetings} reuniones · ${u.last_login ? 'último acceso ' + dateTxt(u.last_login) : 'sin acceso aún'}</div></div>
    <div class="row-actions"><button class="btn sm" onclick="resetPw('${u.username}')">🔑 Clave</button>
    <button class="btn sm" onclick="toggleRole('${u.username}','${u.role}')">${u.role === 'admin' ? 'Quitar admin' : 'Hacer admin'}</button>
    ${u.username !== S.me.username ? `<button class="btn sm danger" onclick="delUser('${u.username}')">🗑</button>` : ''}</div></div>`).join('')}</div></div></div>`;
  $('#nuf').onsubmit = async e => {
    e.preventDefault(); const f = Object.fromEntries(new FormData(e.target));
    try { await api('/api/users', { method: 'POST', json: f }); toast(`Usuario ${f.username} creado`); viewUsers(); } catch (er) { toast(er.message, 4000); }
  };
}
async function resetPw(u) { const p = prompt(`Nueva contraseña para ${u} (mín. 6 caracteres):`); if (!p) return; try { await api(`/api/users/${u}`, { method: 'PATCH', json: { password: p } }); toast('Contraseña cambiada'); } catch (e) { toast(e.message, 4000); } }
async function toggleRole(u, r) { try { await api(`/api/users/${u}`, { method: 'PATCH', json: { role: r === 'admin' ? 'user' : 'admin' } }); viewUsers(); } catch (e) { toast(e.message, 4000); } }
async function delUser(u) { if (!confirm(`¿Eliminar el usuario ${u}? Sus reuniones pasarán a tu cuenta.`)) return; try { await api(`/api/users/${u}`, { method: 'DELETE' }); viewUsers(); } catch (e) { toast(e.message, 4000); } }

async function boot() {
  netState();
  try { S.health = await (await fetch('/api/health')).json(); } catch { }
  const r = await fetch('/api/me').catch(() => null);
  if (r && r.status === 401) return showLogin();
  if (r && r.ok) { S.me = await r.json(); try { localStorage.setItem('me', JSON.stringify(S.me)); } catch { } }
  else { try { S.me = JSON.parse(localStorage.getItem('me')); } catch { } if (!S.me) return showLogin(); } // sin conexión
  renderUser();
  await loadList(); route(); Uploader.kick();
  interruptedSessions().then(ss => { if (ss.length && location.hash !== '#/grabar') toast(`Tienes ${ss.length === 1 ? 'una grabación interrumpida' : ss.length + ' grabaciones interrumpidas'}. Ve a «Grabar» para continuarla o finalizarla.`, 9000); });
  setInterval(() => { if (!S.cur || ['ready', 'error'].includes(S.cur.meta?.status)) loadList(); }, 15000);
  Uploader.on(() => renderList());
}
if ('serviceWorker' in navigator && location.protocol === 'https:') navigator.serviceWorker.register('/sw.js').catch(() => { });
boot();
