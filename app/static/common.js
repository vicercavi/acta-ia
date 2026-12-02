/* Utilidades y vista del acta compartidas por la app y la página pública (/s/<token>). */
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
function fmt(sec, long) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60, p = n => String(n).padStart(2, '0');
  return (h || long) ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}
function parseTs(t) {
  if (typeof t === 'number') return t;
  const m = String(t || '').match(/(\d+):(\d{1,2})(?::(\d{1,2}))?/);
  if (!m) return null;
  return m[3] !== undefined ? (+m[1]) * 3600 + (+m[2]) * 60 + (+m[3]) : (+m[1]) * 60 + (+m[2]);
}
let TS_ENABLED = true; // en la página pública sin audio, las marcas no son clicables
const tsBtn = (t, label) => {
  const s = parseTs(t); if (s == null) return '';
  return TS_ENABLED ? `<button class="ts" data-t="${s}" title="Escuchar desde aquí">${esc(label || t)}</button>` : `<span class="ts off">${esc(label || t)}</span>`;
};
const durTxt = s => !s ? '—' : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round(s % 3600 / 60)} min` : `${Math.max(1, Math.round(s / 60))} min`;
const dateTxt = ts => new Date(ts * 1000).toLocaleString('es-PE', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });

/* markdown mínimo + marcas de tiempo clicables */
function md(src) {
  const inline = s => esc(s)
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/(^|[^*])\*(?!\s)(.+?)\*/g, '$1<i>$2</i>').replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\[(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*[-–]\s*(\d{1,2}:\d{2}(?::\d{2})?))?\]/g, (_, a, b) => tsBtn(a) + (b ? ' – ' + tsBtn(b) : ''));
  const lines = String(src).split('\n'); let out = '', list = null;
  const close = () => { if (list) { out += `</${list}>`; list = null; } };
  for (const l of lines) {
    let m;
    if (m = l.match(/^\s*[-*•]\s+(.*)/)) { if (list !== 'ul') { close(); out += '<ul>'; list = 'ul'; } out += `<li>${inline(m[1])}</li>`; }
    else if (m = l.match(/^\s*\d+[.)]\s+(.*)/)) { if (list !== 'ol') { close(); out += '<ol>'; list = 'ol'; } out += `<li>${inline(m[1])}</li>`; }
    else if (m = l.match(/^\s*>\s?(.*)/)) { close(); out += `<blockquote>${inline(m[1])}</blockquote>`; }
    else if (m = l.match(/^#{1,4}\s+(.*)/)) { close(); out += `<p><b>${inline(m[1])}</b></p>`; }
    else if (l.trim()) { close(); out += `<p>${inline(l)}</p>`; }
    else close();
  }
  close(); return out;
}

/* ---------- Acta compacta ---------- */
function summaryHTML(s, meta) {
  const L = a => Array.isArray(a) ? a : [];
  const lvl = v => ({ alta: 'bad', media: 'warn', baja: '' }[String(v).toLowerCase()] ?? '');
  const people = L(s.participantes);
  const list = (items, icon, cls, main, sub) => items.length ? `<ul class="list-clean">${items.map(x => `<li><span class="ix ${typeof cls === 'function' ? cls(x) : cls}">${icon}</span><div class="tx">${esc(main(x))}${sub && sub(x) ? `<small>${esc(sub(x))}</small>` : ''}</div>${tsBtn(x.t)}</li>`).join('')}</ul>` : '';
  const card = (icon, title, body, extra = '') => body ? `<div class="card ${extra}"><h3><span class="ic">${icon}</span>${title}</h3>${body}</div>` : '';
  const distinct = (a, b) => { a = String(a || '').toLowerCase().trim(); const bb = String(b || '').toLowerCase().trim(); return !bb || a.includes(bb) || bb.includes(a) ? '' : b; };
  const dec = list(L(s.decisiones), '✓', 'ok', d => d.decision, d => distinct(d.decision, d.contexto));
  const datos = list(L(s.datos_clave), '#', 'info', d => d.dato);
  const riesgos = list(L(s.riesgos), '!', r => lvl(r.impacto) || 'warn', r => r.riesgo);
  const pend = list(L(s.pendientes), '?', 'acc', r => r.pregunta);
  const tasks = L(s.tareas).length ? `<div class="tasks-wrap"><table class="tasks"><thead><tr><th>Tarea</th><th>Responsable</th><th>Plazo</th><th></th></tr></thead><tbody>
    ${L(s.tareas).map(t => `<tr><td data-l="Tarea">${esc(t.tarea)}${t.prioridad ? ` <span class="chip ${lvl(t.prioridad)}">${esc(t.prioridad)}</span>` : ''}</td><td data-l="Responsable"><b>${esc(t.responsable)}</b></td><td data-l="Plazo">${esc(t.plazo)}</td><td>${tsBtn(t.t)}</td></tr>`).join('')}</tbody></table></div>` : '';
  return `<div class="stack">
  <div class="sum-hero">
    <div class="tags"><span class="chip acc">${esc(s.tipo_reunion || 'Reunión')}</span>${s.clima?.tono ? `<span class="chip" title="${esc(s.clima.descripcion || '')}">${esc(s.clima.tono)}</span>` : ''}<span class="chip">${durTxt(meta?.duration)}</span>${L(s.etiquetas).map(t => `<span class="chip">#${esc(t)}</span>`).join('')}</div>
    <div class="tldr">${esc(s.tldr)}</div>
    ${s.resumen_ejecutivo ? `<p class="exec">${esc(s.resumen_ejecutivo)}</p>` : ''}
    ${people.length ? `<div class="people-line"><b>Participantes:</b> ${people.map(p => `<span title="${esc(p.rol)}">${esc(p.nombre)}</span>`).join(' · ')}</div>` : ''}
  </div>
  <div class="stats">
    <div class="stat"><b>${L(s.temas).length}</b><span>Temas</span></div>
    <div class="stat"><b>${L(s.decisiones).length}</b><span>Decisiones</span></div>
    <div class="stat"><b>${L(s.tareas).length}</b><span>Tareas</span></div>
    <div class="stat"><b>${L(s.riesgos).length}</b><span>Riesgos</span></div>
  </div>
  ${card('✅', 'Decisiones', dec)}
  ${card('📌', 'Plan de acción', tasks)}
  ${card('🗂', 'Agenda', L(s.temas).length ? `<div class="agenda">${L(s.temas).map(t => `
    <details class="topic ${esc(String(t.importancia || '').toLowerCase())}"><summary>${tsBtn(t.inicio)}<span class="tt">${esc(t.titulo)}</span>${t.importancia === 'alta' ? '<span class="chip bad">clave</span>' : ''}</summary>
    <div class="tbody"><p>${esc(t.resumen)}</p>${L(t.puntos_clave).length ? `<ul>${L(t.puntos_clave).map(p => `<li>${esc(p)}</li>`).join('')}</ul>` : ''}</div></details>`).join('')}</div>` : '')}
  <div class="grid2">${card('🔢', 'Datos clave', datos)}${card('⚠️', 'Riesgos', riesgos)}${card('❓', 'Pendientes', pend)}${L(s.proximos_pasos).length ? card('🚀', 'Próximos pasos', `<ol class="steps">${L(s.proximos_pasos).map(p => `<li>${esc(p)}</li>`).join('')}</ol>`) : ''}</div>
  ${L(s.citas).length ? card('💬', 'Citas', `<div class="stack" style="gap:8px">${L(s.citas).map(c => `<div class="quote"><q>${esc(c.cita)}</q><div>${tsBtn(c.t)}</div></div>`).join('')}</div>`) : ''}
  <p class="hint" style="text-align:center">Acta generada con IA (${esc(s._modelo || 'LLM local')} + Whisper large-v3). Verifica lo importante escuchando el audio.</p>
  </div>`;
}
