// core.js — shared live state + rendering helpers for /view and /console.
// One websocket per window; the server broadcasts session messages to every window and pushes a
// snapshot (telemetry, policy, metrics, structured agent events, ...) ~4x per second.

export const $ = id => document.getElementById(id);
export const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
export const pct = v => v == null ? '—' : (v * 100).toFixed(0) + '%';
export const f2 = v => v == null ? '—' : (+v).toFixed(2);
export const f1 = v => v == null ? '—' : (+v).toFixed(1);
export const shortModel = m => String(m || '').replace(/^openrouter:/, '').split('/').pop().replace('::reasoning=off', ' (no reasoning)');

// ----------------------------------------------------------------------------------- state
export const S = {
  presets: [], models: [], portfolio: [], defaultModel: '', keyEnv: false, reflexOn: true,
  mode: 'demo', phase: 'idle', scenario: '', replay: false,
  meta: {storms: [], events: [], horizon: 200},
  hist: {t: [], lam: [], ben: [], mal: [], q: [], con: [], ctg: [], u: []},
  telemetry: null, policy: null, stats: null, metrics: null, P: null,
  calendar: [], directives: [], injections: [], reflex: null,
  baselines: null, ghost: null, baseProgress: null,
  events: [], feed: [], pendingIntents: 0, lastStormEnd: null,
};
const subs = new Set();
export const subscribe = fn => subs.add(fn);
function notify(type, m) { subs.forEach(fn => { try { fn(type, m); } catch (e) { console.error(e); } }); }

function resetEpisode() {
  for (const k in S.hist) S.hist[k] = [];
  Object.assign(S, {meta: {storms: [], events: [], horizon: 200}, telemetry: null, policy: null, stats: null,
    metrics: null, P: null, calendar: [], directives: [], injections: [], reflex: null, baselines: null,
    ghost: null, baseProgress: null, events: [], feed: [], pendingIntents: 0});
}
function setGhost() {
  const b = S.baselines, g = b && b.arms && b.arms[b.ghost];
  if (!g || !g.series) { S.ghost = null; return; }
  const o = {t: [], lam: [], q: [], c: [], u: []};
  g.series.forEach(r => { o.t.push(r.t); o.lam.push(r.lam); o.q.push(r.q); o.c.push(r.c); o.u.push(r.u); });
  S.ghost = o;
}

// ----------------------------------------------------------------------------------- socket
let ws = null;
export function connect() {
  ws = new WebSocket((location.protocol === 'https:' ? 'wss' : 'ws') + '://' + location.host + '/ws');
  ws.onmessage = e => dispatch(JSON.parse(e.data));
  ws.onclose = () => { notify('disconnected'); setTimeout(connect, 1500); };
}
export function send(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }

export function dispatch(m) {
  switch (m.type) {
    case 'scenarios':
      Object.assign(S, {presets: m.presets || [], models: m.models || [], portfolio: m.portfolio || [],
        defaultModel: m.default_model, keyEnv: !!m.key_from_env});
      if ('reflex' in m) S.reflexOn = !!m.reflex;
      if (m.memory) S.memory = m.memory;
      if (m.forecaster) S.forecaster = m.forecaster;
      S.recordings = m.recordings || {};
      break;
    case 'recording_saved': S.recordings = {...(S.recordings || {}), [m.preset]: m.meta}; break;
    case 'replay_started': S.replay = true; S.scenario = m.scenario || S.scenario; break;
    case 'forecaster_state': S.forecaster = m.forecaster; break;
    case 'memory_state': S.memory = {...(S.memory || {}), ...m.memory}; break;
    case 'computing_baselines': resetEpisode(); S.mode = 'demo'; S.phase = 'computing'; S.baselines = {arms: {}, ghost: 'rule'}; break;
    case 'baseline_progress':
      if (m.arm) { S.baselines = S.baselines || {arms: {}, ghost: 'rule'}; S.baselines.arms[m.key] = m.arm; setGhost(); }
      S.baseProgress = {done: m.done, total: m.total, label: m.label}; break;
    case 'started': S.phase = 'running'; S.scenario = m.scenario || S.scenario; break;
    case 'stopped': S.phase = 'idle'; S.replay = false; break;
    case 'manual_started': resetEpisode(); S.mode = 'manual'; S.phase = 'running'; S.meta = {sliding: true, window: 120}; break;
    case 'intent_pending': S.pendingIntents++; break;
    case 'directive_proposed': S.pendingIntents = Math.max(0, S.pendingIntents - 1); break;
    case 'baselines_updated': S.baselines = m.baselines; setGhost(); break;
    case 'reflex_state': S.reflexOn = !!m.enabled; break;
    case 'snapshot': applySnapshot(m); break;
  }
  notify(m.type, m);
}

function pushTel(tel) {
  const H = S.hist;
  H.t.push(tel.t); H.lam.push(tel.lam);
  H.ben.push(tel.benign_rate ?? tel.lam); H.mal.push(tel.malicious_rate ?? 0);
  H.q.push(tel.queue_len); H.con.push(tel.c_online); H.ctg.push(tel.c_target); H.u.push(tel.utility);
}
function applySnapshot(m) {
  if (m.mode === 'manual') S.mode = 'manual'; else if (m.scenario) { S.mode = 'demo'; S.scenario = m.scenario; }
  S.replay = !!m.replay;
  if (m.meta) S.meta = m.meta;
  if (m.baselines && (!S.baselines || !Object.keys(S.baselines.arms || {}).length)) { S.baselines = m.baselines; setGhost(); }
  if (m.history && m.history.length) {
    for (const k in S.hist) S.hist[k] = [];
    for (const h of m.history) pushTel(h);
  }
  const tel = m.telemetry;
  if (tel) {
    const H = S.hist, n = H.t.length;
    if (!n || H.t[n - 1] < tel.t) {
      pushTel(tel);
      if (H.t.length > 2400) for (const k in H) H[k].shift();
    }
  }
  S.telemetry = tel || S.telemetry;
  if ('P' in m) S.P = m.P;
  for (const k of ['policy', 'stats', 'metrics', 'reflex', 'memory']) if (m[k]) S[k] = m[k];
  for (const k of ['calendar', 'directives', 'injections']) if (m[k]) S[k] = m[k];
  if (m.feed && m.feed.length) { S.feed.push(...m.feed); if (S.feed.length > 400) S.feed.splice(0, S.feed.length - 400); }
  if (m.events && m.events.length) {
    for (const e of m.events) { if (e.kind === 'episode') S.events = []; else S.events.push(e); }
    if (S.events.length > 1500) S.events.splice(0, S.events.length - 1500);
  }
  if (m.running && S.phase !== 'running' && S.phase !== 'computing') S.phase = 'running';   // late joiner
  if (!m.running && S.phase === 'running') S.phase = 'done';
  // a window opened after the episode ended: show it as complete (caption + summary), not idle
  if (!m.running && S.phase === 'idle' && m.history && m.history.length && m.metrics) S.phase = 'done';
}

export const now = () => (S.telemetry ? S.telemetry.t : 0);
export const inStorm = t => (S.meta.storms || []).some(([a, b]) => t >= a && t < b);

// ----------------------------------------------------------------------------------- timeline chart
// cfg: {series:[{key,color,width,fill,dash,label,fmt}], ghostKey, y0, y1, overlayMal, markers}
const MARK_LANE = 12;
export function markers() {
  const out = [];
  for (const e of S.events) {
    if (e.kind === 'decision' && e.data.trace) {
      const st = e.data.trace.storm_active;
      out.push({t: e.t, shape: 'diamond', color: st ? '#d1242f' : '#1f6fd1', label: 'Judge #' + e.data.trace.assessment + ': ' + (st ? 'storm, drop ' + f2(e.data.trace.malicious_drop_prob) : 'clear')});
    } else if (e.kind === 'reflex' && /ON/.test(e.label)) out.push({t: e.t, shape: 'tri', color: '#e0700f', label: 'Reflex: ' + e.label});
    else if (e.kind === 'reflex_review') out.push({t: e.t, shape: 'tri', color: e.data.confirmed ? '#d1242f' : '#0a8a2a', label: 'Reflex: ' + e.label});
    else if (e.kind === 'directive') out.push({t: e.t, shape: 'flag', color: '#6a4ce2', label: 'Directive: ' + e.label});
    else if (e.kind === 'visitor' && e.data.injection) out.push({t: e.data.injection.t_start, shape: 'bolt', color: '#c2362f', label: 'Visitor: ' + e.label});
  }
  return out.filter(m => m.t != null);
}

function xRange() {
  const H = S.hist, cur = H.t.length ? H.t[H.t.length - 1] : 0;
  if (S.meta.sliding) { const w = S.meta.window || 120; return [Math.max(0, cur - w), Math.max(w, cur)]; }
  return [0, Math.max(S.meta.horizon || 200, 1)];
}

export function drawTimeline(cv, cfg) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  if (!w || !h) return;
  cv.width = w * dpr; cv.height = h * dpr;
  const g = cv.getContext('2d'); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
  const H = S.hist, [xmin, xmax] = xRange();
  const top = cfg.markers ? MARK_LANE + 4 : 4, bot = h - 4;
  const X = t => (t - xmin) / ((xmax - xmin) || 1) * (w - 4) + 2;
  const vis = (xs, ys) => { const o = []; if (ys) for (let i = 0; i < ys.length; i++) if (xs[i] >= xmin && xs[i] <= xmax) o.push(ys[i]); return o; };
  const pool = [];
  cfg.series.forEach(s => pool.push(...vis(H.t, H[s.key])));
  if (cfg.ghostKey && S.ghost) pool.push(...vis(S.ghost.t, S.ghost[cfg.ghostKey]));
  const fc = cfg.forecast ? latestForecast() : null;
  if (fc && fc.path) pool.push(...fc.path.map(p => p.p90));
  const lo = cfg.y0 ?? Math.min(0, ...(pool.length ? pool : [0]));
  let hi = cfg.y1 ?? Math.max(...(pool.length ? pool : [1]), lo + 1) * 1.08; if (hi <= lo) hi = lo + 1;
  const Y = v => bot - (v - lo) / (hi - lo) * (bot - top);
  cv._map = {xmin, xmax, w, X, Y, lo, hi};
  // storm windows + scheduled events
  (S.meta.storms || []).forEach(([a, b]) => { g.fillStyle = 'rgba(209,36,47,.07)'; g.fillRect(X(a), top, Math.max(1, X(b) - X(a)), bot - top); });
  (S.meta.events || []).forEach(t => { g.strokeStyle = 'rgba(106,76,226,.6)'; g.setLineDash([4, 3]); g.lineWidth = 1.2;
    g.beginPath(); g.moveTo(X(t) + .5, top); g.lineTo(X(t) + .5, bot); g.stroke(); g.setLineDash([]); });
  // recessive grid
  g.strokeStyle = 'rgba(20,30,50,.07)'; g.lineWidth = 1;
  for (let i = 0; i <= 3; i++) { const y = top + (bot - top) * i / 3 + .5; g.beginPath(); g.moveTo(0, y); g.lineTo(w, y); g.stroke(); }
  const line = (xs, ys, col, wid, dash, fill) => {
    if (!ys || !ys.length) return;
    g.setLineDash(dash || []); g.beginPath();
    ys.forEach((v, i) => { const px = X(xs[i]), py = Y(v); i ? g.lineTo(px, py) : g.moveTo(px, py); });
    g.strokeStyle = col; g.lineWidth = wid; g.lineJoin = 'round'; g.stroke(); g.setLineDash([]);
    if (fill) { g.lineTo(X(xs[ys.length - 1]), Y(lo)); g.lineTo(X(xs[0]), Y(lo)); g.closePath();
      const gr = g.createLinearGradient(0, top, 0, bot); gr.addColorStop(0, col + '33'); gr.addColorStop(1, col + '00'); g.fillStyle = gr; g.fill(); }
  };
  if (cfg.ghostKey && S.ghost) line(S.ghost.t, S.ghost[cfg.ghostKey], '#9aa6b6', 1.5, [5, 3], false);
  cfg.series.forEach(s => line(H.t, H[s.key], s.color, s.width || 2, s.dash, s.fill));
  if (fc) drawForecast(g, fc, X, Y, top, bot, w);
  // decision markers lane
  if (cfg.markers) {
    g.fillStyle = 'rgba(20,30,50,.035)'; g.fillRect(0, 0, w, MARK_LANE + 2);
    for (const m of markers()) { if (m.t < xmin || m.t > xmax) continue; drawMarker(g, X(m.t), MARK_LANE / 2 + 1, m); }
  }
  // "now" cursor
  if (H.t.length && !S.meta.sliding) { const x = X(H.t[H.t.length - 1]); g.strokeStyle = 'rgba(20,30,50,.25)'; g.lineWidth = 1;
    g.beginPath(); g.moveTo(x + .5, top); g.lineTo(x + .5, bot); g.stroke(); }
  if (cv._hoverT != null) {   // crosshair
    const x = X(cv._hoverT); g.strokeStyle = 'rgba(20,30,50,.55)'; g.lineWidth = 1; g.setLineDash([2, 2]);
    g.beginPath(); g.moveTo(x + .5, 0); g.lineTo(x + .5, bot); g.stroke(); g.setLineDash([]);
  }
}
// latest judge forecast (get_forecast) while still relevant: {t0, cur, path:[{h,p10,p50,p90}]|null, linear:{h:v}}
export function latestForecast() {
  const e = [...S.events].reverse().find(e => e.kind === 'forecast');
  if (!e || e.data.t_now == null) return null;
  const t0 = +e.data.t_now;
  if (now() - t0 > 28) return null;            // stale: the forecast window has passed
  return {t0, cur: +e.data.current, path: e.data.path || null, linear: e.data.linear || {}, mode: e.data.mode, holding: !!e.data.holding};
}
function drawForecast(g, fc, X, Y, top, bot, w) {
  g.save(); g.beginPath(); g.rect(0, top, w, bot - top); g.clip();
  const lin = Object.entries(fc.linear).map(([h, v]) => [fc.t0 + +h, +v]).sort((a, b) => a[0] - b[0]);
  if (lin.length) {        // what the paper's linear fit says (grey, dotted)
    g.setLineDash([2, 3]); g.strokeStyle = '#7b8494'; g.lineWidth = 1.6; g.beginPath(); g.moveTo(X(fc.t0), Y(fc.cur));
    lin.forEach(([t, v]) => g.lineTo(X(t), Y(v))); g.stroke(); g.setLineDash([]);
  }
  if (fc.path) {           // learned model: 80% band + median (blue)
    const P = fc.path.slice().sort((a, b) => a.h - b.h);
    g.beginPath(); g.moveTo(X(fc.t0), Y(fc.cur));
    P.forEach(p => g.lineTo(X(fc.t0 + p.h), Y(p.p90)));
    P.slice().reverse().forEach(p => g.lineTo(X(fc.t0 + p.h), Y(p.p10)));
    // flat median = "no sign of a rise": the band's upper end is only the chance a surge starts -> fainter
    // plateau ("holding, end time unknown"): band only, no median — the model cannot time the end
    const calm = Math.abs(P[P.length - 1].p50 - fc.cur) < 5 || fc.holding;
    g.closePath(); g.fillStyle = calm ? 'rgba(29,95,174,.07)' : 'rgba(29,95,174,.16)'; g.fill();
    if (fc.holding) { g.restore(); return; }
    g.setLineDash([5, 3]); g.strokeStyle = '#1d5fae'; g.lineWidth = 2; g.beginPath(); g.moveTo(X(fc.t0), Y(fc.cur));
    P.forEach(p => g.lineTo(X(fc.t0 + p.h), Y(p.p50))); g.stroke(); g.setLineDash([]);
  }
  g.fillStyle = '#1d5fae'; g.beginPath(); g.arc(X(fc.t0), Y(fc.cur), 3, 0, 7); g.fill();
  g.restore();
}
function drawMarker(g, x, y, m) {
  g.fillStyle = m.color; g.strokeStyle = '#fff'; g.lineWidth = 1.5; g.beginPath();
  if (m.shape === 'diamond') { g.moveTo(x, y - 5); g.lineTo(x + 5, y); g.lineTo(x, y + 5); g.lineTo(x - 5, y); }
  else if (m.shape === 'tri') { g.moveTo(x, y - 5); g.lineTo(x + 5, y + 4); g.lineTo(x - 5, y + 4); }
  else if (m.shape === 'flag') { g.rect(x - 1, y - 6, 2, 12); g.moveTo(x + 1, y - 6); g.lineTo(x + 7, y - 3); g.lineTo(x + 1, y); }
  else { g.moveTo(x + 1, y - 6); g.lineTo(x - 4, y + 1); g.lineTo(x, y + 1); g.lineTo(x - 1, y + 6); g.lineTo(x + 4, y - 1); g.lineTo(x, y - 1); }
  g.closePath(); g.fill(); g.stroke();
}

// hover: crosshair + tooltip with the series values at t and any marker within ~2 s
export function attachHover(cv, tip, cfg, redraw) {
  const nearestIdx = (xs, t) => { let b = -1, bd = Infinity; for (let i = 0; i < xs.length; i++) { const d = Math.abs(xs[i] - t); if (d < bd) { bd = d; b = i; } } return b; };
  cv.addEventListener('mousemove', ev => {
    const m = cv._map; if (!m || !S.hist.t.length) return;
    const r = cv.getBoundingClientRect(), x = ev.clientX - r.left;
    const t = m.xmin + (x - 2) / (m.w - 4) * (m.xmax - m.xmin);
    const i = nearestIdx(S.hist.t, t); if (i < 0) return;
    const tt = S.hist.t[i]; cv._hoverT = tt;
    let html = `<b>t = ${tt.toFixed(0)} s</b>`;
    cfg.series.forEach(s => { const v = S.hist[s.key][i]; html += `<br>${s.label}: ${s.fmt ? s.fmt(v) : v}`; });
    if (cfg.ghostKey && S.ghost) { const j = nearestIdx(S.ghost.t, tt); if (j >= 0) html += `<br><span style="opacity:.75">rule-based: ${(+S.ghost[cfg.ghostKey][j]).toFixed(cfg.ghostKey === 'u' ? 2 : 0)}</span>`; }
    markers().filter(mk => Math.abs(mk.t - tt) <= 2.5).slice(0, 3).forEach(mk => { html += `<br><span style="color:${mk.color}">●</span> ${esc(mk.label).slice(0, 70)}`; });
    tip.innerHTML = html; tip.style.display = 'block';
    const host = tip.offsetParent || cv.parentElement, hr = host.getBoundingClientRect();
    let left = ev.clientX - hr.left + 14; if (left + tip.offsetWidth > hr.width) left = ev.clientX - hr.left - tip.offsetWidth - 14;
    tip.style.left = left + 'px'; tip.style.top = (cv.offsetTop + 6) + 'px';
    redraw();
  });
  cv.addEventListener('mouseleave', () => { cv._hoverT = null; tip.style.display = 'none'; redraw(); });
}

export const CHARTS = {
  lam: {title: 'Arrival rate λ (UEs/s)', series: [{key: 'lam', color: '#257de0', fill: true, label: 'total λ', fmt: v => (+v).toFixed(0)},
         {key: 'mal', color: '#ec4647', fill: true, width: 1.6, label: 'malicious', fmt: v => (+v).toFixed(0)}], ghostKey: null, y0: 0, markers: true, forecast: true,
        legend: '<span><i class="ln" style="background:#257de0"></i>total</span><span><i class="ln" style="background:#ec4647"></i>malicious share</span>'
          + '<span><i class="band"></i>judge forecast (80% band)</span><span><i class="dot"></i>linear fit</span>'},
  q:   {title: 'Queue (waiting UEs)', series: [{key: 'q', color: '#f2a600', fill: true, label: 'queue'}], ghostKey: 'q', y0: 0, markers: true,
        legend: '<span><i class="ln" style="background:#f2a600"></i>agentic</span><span><i class="dash"></i>rule-based</span>'},
  c:   {title: 'Servers', series: [{key: 'con', color: '#008a17', label: 'online'}, {key: 'ctg', color: '#98a3b5', dash: [4, 3], width: 1.4, label: 'commanded'}],
        ghostKey: 'c', y0: 0, markers: true,
        legend: '<span><i class="ln" style="background:#008a17"></i>online</span><span><i class="dash"></i>commanded / rule-based</span>'},
  u:   {title: 'Utility u(t)', series: [{key: 'u', color: '#6a4ce2', fill: true, label: 'utility', fmt: v => (+v).toFixed(2)}], ghostKey: 'u', y0: 0, y1: 1, markers: true,
        legend: '<span><i class="ln" style="background:#6a4ce2"></i>agentic</span><span><i class="dash"></i>rule-based</span>'},
};
export function chartHeadValue(key) {
  const t = S.telemetry; if (!t) return '—';
  if (key === 'lam') return t.lam.toFixed(0) + (t.malicious_rate > 0 ? `  (${t.malicious_rate.toFixed(0)} mal)` : '');
  if (key === 'q') return String(t.queue_len);
  if (key === 'c') return `${t.c_online} / ${t.c_target}`;
  return t.utility.toFixed(2);
}

// ----------------------------------------------------------------------------------- scoreboard
const ARMS = [['agentic', 'Agentic'], ['rule', 'Rule-based'], ['lyapunov', 'Lyapunov'], ['static', 'Static (c=8)']];
function armRow(key) {
  if (key === 'agentic') {
    const m = S.metrics || {};
    return {P: S.P, benign: m.benign_served, fp: m.benign_fp, srv: m.servers, filt: m.malicious_filtered, mo: m.mal_outcomes};
  }
  const a = S.baselines && S.baselines.arms && S.baselines.arms[key];
  return a ? {P: a.P, benign: a.benign_served, fp: a.benign_fp, srv: a.servers, filt: a.malicious_filtered, mo: a.mal_outcomes} : null;
}
export function renderScoreboard(el) {
  const rows = Object.fromEntries(ARMS.map(([k]) => [k, armRow(k)]));
  const bl = ['rule', 'lyapunov', 'static'].map(k => rows[k]).filter(Boolean);
  const best = (col, dir) => bl.reduce((m, r) => r[col] == null ? m : (m == null ? r[col] : (dir > 0 ? Math.max(m, r[col]) : Math.min(m, r[col]))), null);
  const win = (col, dir) => { const a = rows.agentic; const b = best(col, dir); return a && a[col] != null && b != null && (dir > 0 ? a[col] > b + 1e-9 : a[col] < b - 1e-9); };
  const stack = r => {
    const mo = r && r.mo; const tot = mo ? mo.filtered + mo.failed + mo.attached : 0;
    if (!tot) return '<div class="faint" style="font-size:11px;text-align:center">no botnet traffic</div>';
    const w = v => (100 * v / tot).toFixed(1) + '%';
    return `<div class="stack" title="botnet UEs: filtered ${mo.filtered} · failed ${mo.failed} · attached ${mo.attached}">`
      + `<span class="f" style="width:${w(mo.filtered)}"></span><span class="x" style="width:${w(mo.failed)}"></span><span class="a" style="width:${w(mo.attached)}"></span></div>`
      + `<div class="stacklbl"><span>${pct(mo.filtered / tot)} filtered</span><span>${pct(mo.failed / tot)}</span><span>${pct(mo.attached / tot)}</span></div>`;
  };
  let html = '<div class="hd l">Controller</div><div class="hd">Resilience P</div><div class="hd">Benign served</div><div class="hd">False pos.</div>'
    + '<div class="hd">Avg servers</div><div class="hd l">Botnet UEs: filtered / failed / attached</div>';
  for (const [k, label] of ARMS) {
    const r = rows[k], ag = k === 'agentic', cls = ag ? ' row-ag' : '';
    const sub = ag ? `<small>${S.reflexOn ? '+ reflex' : 'no reflex'}</small>` : (k === 'rule' ? '<small>calendar-blind</small>' : '');
    const c = (col, fmt, dir, extra = '') => `<div class="v${extra}${cls}${ag && dir && win(col, dir) ? ' win' : ''}">${r ? fmt(r[col]) : (S.phase === 'computing' ? '…' : '—')}</div>`;
    html += `<div class="arm${cls}">${label}${sub}</div>` + c('P', f2, +1, ' P') + c('benign', pct, +1) + c('fp', pct, -1) + c('srv', f1, 0)
      + `<div class="${cls.trim()}">${stack(r)}</div>`;
  }
  el.innerHTML = html;
}
export const SCORE_LEGEND = '<span><i style="background:var(--o-filtered)"></i>filtered by the defence</span>'
  + '<span><i style="background:var(--o-failed)"></i>failed (cell overloaded)</span><span><i style="background:var(--o-attached)"></i>attached (got through)</span>';

// ----------------------------------------------------------------------------------- lifecycle stages
// Live mapping of the run onto the paper's resilience lifecycle. Several stages can be active at
// once (they overlap in reality); the "primary" one is the most acute.
export function stages() {
  const t = now(), p = S.policy || {}, tel = S.telemetry, H = S.hist;
  const st = (S.meta.storms || []);
  const storm = inStorm(t);
  const recent = (kind, sec, pred = () => true) => S.events.some(e => e.kind === kind && e.t != null && t - e.t <= sec && t >= e.t && pred(e));
  const upcoming = (S.calendar || []).filter(e => e.t > t && e.t - t <= 70).sort((a, b) => a.t - b.t)[0];
  const reserveDue = p.event_time > 0 && p.reserve_servers > 1 && t < p.event_time + 2;
  const lastEnd = st.filter(([, b]) => b <= t).map(([, b]) => b).pop();
  const out = [];
  // Anticipate
  let ant = null;
  if (reserveDue) ant = `judge committed ${p.reserve_servers} servers for the event at t=${p.event_time.toFixed(0)} s`;
  else if (upcoming) ant = `'${upcoming.name}' on the calendar at t=${upcoming.t.toFixed(0)} s`;
  else if (recent('tool_call', 6, e => e.label === 'get_forecast')) ant = 'judge checking the load forecast';
  out.push({id: 'anticipate', name: 'Anticipate', active: !!ant, text: ant || 'watching calendar + forecast'});
  // Absorb
  let abs = null;
  if (storm && p.storm_active) abs = `filter dropping ${(p.malicious_drop_prob * 100).toFixed(0)}% of flagged UEs · queue ${tel ? tel.queue_len : 0}`;
  else if (storm) abs = `surge hitting the cell · queue ${tel ? tel.queue_len : 0}`;
  out.push({id: 'absorb', name: 'Absorb', active: !!abs, text: abs || 'no disturbance'});
  // Adapt
  let ada = null;
  const n = H.t.length;
  const scaling = n > 4 && H.ctg[n - 1] !== H.ctg[Math.max(0, n - 5)];
  if (recent('directive', 10)) ada = 'operator directive applied to the policy';
  else if (scaling) ada = `scaling servers ${H.ctg[Math.max(0, n - 5)]} → ${H.ctg[n - 1]}`;
  else if (recent('reflex', 6)) ada = 'Near-RT reflex adjusting the filter';
  else if (recent('decision', 5, e => e.data.trace && e.data.trace.tighten)) ada = 'judge retuned the Lyapunov weights';
  out.push({id: 'adapt', name: 'Adapt', active: !!ada, text: ada || 'policy steady'});
  // Recover
  let rec = null;
  if (!storm && lastEnd != null && t - lastEnd <= 30 && tel && (tel.queue_len > 3 || tel.utility < 0.9 || tel.c_online > tel.c_target))
    rec = tel.c_online > tel.c_target ? `standing capacity down ${tel.c_online} → ${tel.c_target}` : `draining backlog · utility ${tel.utility.toFixed(2)}`;
  out.push({id: 'recover', name: 'Recover', active: !!rec, text: rec || (lastEnd != null && !storm ? 'service restored' : '—')});
  // Evolve — cross-episode memory: recalled during the run, written by the post-episode review
  const done = S.phase === 'done', mem = S.memory, memOn = mem && mem.enabled && mem.on_this_episode !== false;
  const evo = [...S.events].reverse().find(e => e.kind === 'evolve');
  let evx = null, evActive = false;
  if (evo) { evx = `review: ${evo.label} for next time`; evActive = true; }
  else if (done) evx = memOn ? 'reviewing the episode…' : 'memory off — nothing carried over';
  else if (recent('tool_call', 8, e => e.label === 'get_lessons' && /lesson\(s\)/.test(e.data.summary || ''))) { evx = 'judge recalled a lesson from an earlier episode'; evActive = true; }
  else evx = !mem ? 'between episodes' : !memOn ? 'memory off' : `memory: ${mem.n} lesson(s) from ${mem.episodes} episode(s)`;
  out.push({id: 'evolve', name: 'Evolve', active: evActive, text: evx});
  const order = done ? ['evolve'] : ['absorb', 'adapt', 'recover', 'anticipate', 'evolve'];
  const prim = order.find(id => out.find(s => s.id === id).active);
  out.forEach(s => s.primary = s.id === prim);
  return out;
}
export function renderStages(el) {
  el.innerHTML = stages().map((s, i) => `<div class="stage${s.active ? ' active' : ''}${s.primary ? ' primary' : ''}">`
    + `<div class="nm"><i>${i + 1}</i>${s.name}</div><div class="tx" title="${esc(s.text)}">${esc(s.text)}</div></div>`).join('');
}

// ----------------------------------------------------------------------------------- decision cards
export function buildCards() {
  const cards = [], judge = {}, dirById = {};
  let openJudge = null;
  for (const e of S.events) {
    const d = e.data || {};
    if (e.kind === 'assess_start') { openJudge = {type: 'judge', n: d.n, t: e.t, model: d.model, tools: [], open: true}; judge[d.n] = openJudge; cards.push(openJudge); }
    else if (e.kind === 'tool_call') { if (openJudge && openJudge.open) openJudge.tools.push({name: e.label, ms: d.latency_ms, sum: d.summary, ok: d.ok}); }
    else if (e.kind === 'decision') {
      const tr = d.trace || {}; let c = judge[tr.assessment] || (openJudge && openJudge.open ? openJudge : null);
      if (!c) { c = {type: 'judge', n: tr.assessment, t: e.t, tools: []}; cards.push(c); }
      c.trace = tr; c.open = false; c.t = e.t;
    }
    else if (e.kind === 'assess_error') { const c = judge[d.n]; if (c) { c.error = d.error; c.open = false; } }
    else if (e.kind === 'reflex') cards.push({type: 'reflex', t: e.t, label: e.label, drop: d.drop, lam: d.lam});
    else if (e.kind === 'reflex_review') cards.push({type: 'reflex', t: e.t, label: e.label, review: true, confirmed: d.confirmed});
    else if (e.kind === 'visitor') cards.push({type: 'visitor', t: e.t, label: e.label, inj: d.injection});
    else if (e.kind === 'evolve') cards.push({type: 'evolve', t: e.t, label: e.label, lessons: d.lessons || []});
    else if (e.kind === 'intent') cards.push({type: 'directive', t: e.t, intent: e.label, status: 'grounding'});
    else if (['proposal', 'directive', 'rejected'].includes(e.kind) && d.directive) {
      const dd = d.directive;
      let c = dirById[dd.id] || cards.slice().reverse().find(x => x.type === 'directive' && x.status === 'grounding' && x.intent === dd.intent);
      if (!c) { c = {type: 'directive', t: e.t, intent: dd.intent}; cards.push(c); }
      Object.assign(c, {id: dd.id, summary: dd.summary, reasoning: dd.reasoning, status: dd.status});
      dirById[dd.id] = c;
    }
  }
  // directives' live status (approve/reject may come from another window)
  for (const dd of S.directives || []) if (dirById[dd.id]) dirById[dd.id].status = dd.status;
  return cards.reverse();
}

export function renderCard(c, opts = {}) {
  const big = opts.big ? ' big' : '', t = c.t != null ? `t=${(+c.t).toFixed(0)} s` : '';
  if (c.type === 'judge') {
    const tr = c.trace;
    const tools = c.tools.length ? `<div class="tools">${c.tools.map(x => `<div class="tool"><b${x.name === 'get_lessons' ? ' class="mem"' : ''}>${esc(x.name)}</b><span>${esc(x.sum || '')}</span><span>${x.ms ?? ''} ms</span></div>`).join('')}</div>` : '';
    if (!tr) return `<div class="dcard judge${big}"><div class="dh"><b>Non-RT judge · assessment #${c.n}</b><span class="pill info">LLM</span><span class="t">${t}</span></div>`
      + tools + (c.error ? `<div class="why" style="color:var(--crit)">⚠ ${esc(c.error)}</div>` : `<div class="thinking">reasoning over the telemetry window${c.tools.length ? '' : '…'}</div>`) + '</div>';
    const storm = tr.storm_active;
    const verdict = storm ? `<span class="pill on">● STORM · drop ${f2(tr.malicious_drop_prob)}</span>` : '<span class="pill ok">✓ clear</span>';
    const tune = tr.tighten ? `<span class="pill">V=${(+tr.lyapunov_V).toFixed(0)} W=${(+tr.lyapunov_W).toFixed(0)}</span>` : '';
    const crowd = tr.expected_attendance > 0 ? `<div class="crowd">crowd estimate <b>${(+tr.expected_attendance).toLocaleString()}</b> → reserve ${tr.held_reserve} servers @ t=${(+tr.held_event_time).toFixed(0)} s</div>` : '';
    const why = (tr.expected_attendance > 0 && tr.attendance_reasoning) ? tr.attendance_reasoning : tr.reasoning;
    return `<div class="dcard judge${storm ? ' storm' : ''}${big}"><div class="dh"><b>Non-RT judge · #${tr.assessment}</b>${verdict}${tune}`
      + `<span class="t">${t} · ${f1(tr.latency_s)} s LLM</span></div>${tools}<div class="why">${esc(why)}</div>${crowd}</div>`;
  }
  if (c.type === 'reflex') {
    const pill = c.review ? (c.confirmed ? '<span class="pill on">confirmed by judge</span>' : '<span class="pill ok">released by judge</span>') : '<span class="pill warn">⚡ no LLM</span>';
    return `<div class="dcard reflex${big}"><div class="dh"><b>Near-RT reflex</b>${pill}<span class="t">${t}</span></div><div class="why">${esc(c.label)}${c.lam ? ` · load ${c.lam} UEs/s` : ''}</div></div>`;
  }
  if (c.type === 'evolve') {
    const ls = c.lessons.slice(0, 3).map(l => `<div class="why" style="font-size:12.5px">${l.new ? '<b>new</b> · ' : 'updated · '}${esc(l.text)}</div>`).join('');
    return `<div class="dcard evolve${big}"><div class="dh"><b>Evolve · post-episode review</b><span class="pill mem">memory</span><span class="t">${t}</span></div>`
      + `<div class="why">${esc(c.label)} — the judge will read these next episode (get_lessons).</div>${ls}</div>`;
  }
  if (c.type === 'visitor') {
    const it = c.inj || {};
    const extra = it.kind === 'event' ? `<div class="crowd">${esc(it.venue)} · on the calendar for t=${it.t_start} s (true crowd hidden from the judge)</div>` : '';
    return `<div class="dcard visitor${big}"><div class="dh"><b>Visitor</b><span class="pill on">disturbance</span><span class="t">${t}</span></div><div class="why">${esc(c.label)} · t=${it.t_start}–${it.t_end} s</div>${extra}</div>`;
  }
  // directive
  const st = c.status || 'grounding';
  const pill = {grounding: '<span class="pill violet">grounding…</span>', pending: '<span class="pill violet">awaiting approval</span>',
    applied: '<span class="pill ok">✓ applied</span>', rejected: '<span class="pill on">✕ rejected</span>', expired: '<span class="pill">expired</span>'}[st] || '';
  const btns = (opts.actions && st === 'pending') ? `<div style="display:flex;gap:6px;margin-top:8px"><button class="btn ok" data-ap="${c.id}">Approve</button><button class="btn" data-rj="${c.id}" style="color:var(--crit)">Reject</button></div>` : '';
  return `<div class="dcard directive${st === 'pending' ? ' pending' : ''}${big}"><div class="dh"><b>SMO orchestrator${c.id ? ' · #' + c.id : ''}</b>${pill}<span class="t">${t}</span></div>`
    + `<div class="why" style="font-style:italic">“${esc(c.intent)}”</div>${c.summary ? `<div class="crowd">${esc(c.summary)}</div>` : ''}`
    + `${c.reasoning ? `<div class="why faint" style="font-size:11.5px">${esc(c.reasoning).slice(0, 320)}</div>` : ''}${btns}</div>`;
}

// ----------------------------------------------------------------------------------- misc UI
export function toast(msg) {
  let el = $('toast'); if (!el) { el = document.createElement('div'); el.id = 'toast'; el.className = 'toast'; document.body.appendChild(el); }
  el.textContent = msg; el.classList.add('show'); clearTimeout(toast._h); toast._h = setTimeout(() => el.classList.remove('show'), 4500);
}
export function clockText() {
  if (S.phase === 'computing') return S.baseProgress ? `baselines ${S.baseProgress.done}/${S.baseProgress.total}…` : 'computing baselines…';
  if (!S.telemetry) return S.phase === 'idle' ? 'idle' : '…';
  const t = S.telemetry.t, hz = S.meta.horizon;
  return `t = ${t.toFixed(0)} s` + (hz && !S.meta.sliding ? ` / ${hz.toFixed(0)} s` : '') + (S.phase === 'done' ? ' · complete' : '');
}
export function scenarioLabel() {
  if (S.mode === 'manual') return 'Manual sandbox';
  const p = S.presets.find(p => p.scenario === S.scenario);
  const names = {llm_compare: 'Botnet storm + scheduled event', event_heavy: 'Scheduled event', single_ramp: 'Benign surge (ramp)',
    single_storm: 'Benign surge (step)', multi_storm_ramp: 'Multi-storm', free_play: 'Free play'};
  return names[S.scenario] || (p ? p.label : '');
}
export function feedClass(l) { return l.includes('[Orchestrator]') ? 'orch' : l.includes('[Non-RT]') ? 'nonrt' : (l.includes('[Near-RT]') || l.includes('[Fast]')) ? 'near' : 'sys'; }

// ----------------------------------------------------------------------------------- guided stories
// Each booth story is a list of steps whose trigger time is DERIVED from what actually happened
// (agent events + telemetry), not from a fixed clock, so captions stay true even when the LLM is
// slower or decides differently. The caption shown is the most recently triggered step.
export const CROWD_CUE = 'A legitimate crowd is leaving the arena next door right now — it started at t=20 s. Put it on the event calendar: it is not an attack, so do not filter it, and protect service quality.';
export const STORY_OF = {llm_compare: 'botnet', event_heavy: 'event', crowd_story: 'crowd', free_play: 'free'};
const evFind = pred => S.events.find(e => { try { return pred(e); } catch { return false; } }) || null;
const evT = pred => { const e = evFind(pred); return e ? e.t : null; };
const histT = pred => { const H = S.hist; for (let i = 0; i < H.t.length; i++) if (pred(i)) return H.t[i]; return null; };
const isDec = (e, storm) => e.kind === 'decision' && e.data.trace && (storm == null || !!e.data.trace.storm_active === storm);
const num = v => (+v).toLocaleString();

// the first get_lessons call that returned lessons of a given kind ('event' | 'attack' | 'legitimate')
const recallOf = (tag, before = Infinity) => evFind(e => e.kind === 'tool_call' && e.label === 'get_lessons' && e.t <= before + 0.5
  && new RegExp('\\([^)]*' + tag).test(e.data.summary || ''));
function estimateStep() {
  const e = evFind(x => isDec(x) && x.data.trace.expected_attendance > 0);
  const cal = (S.calendar || [])[0];
  if (!e) return {text: 'The judge reads the event calendar to size the crowd…', t: null};
  const tr = e.data.trace;
  if (recallOf('event', e.t)) return {t: e.t, text: `Memory: the judge recalls the crowd it MEASURED at “${cal ? cal.name : 'this event'}” last time — `
    + `${num(tr.expected_attendance)} people — instead of guessing again. It books ${tr.held_reserve} servers for t=${(+tr.held_event_time).toFixed(0)} s.`};
  return {t: e.t, text: `The judge reads the calendar — “${cal ? cal.name : 'the event'}” — and estimates ${num(tr.expected_attendance)} people `
    + `from the name and venue alone. It books ${tr.held_reserve} servers for t=${(+tr.held_event_time).toFixed(0)} s.`};
}
const DONE = () => {
  const evo = evFind(e => e.kind === 'evolve');
  return {text: evo ? `Evolve: the post-episode review wrote ${evo.label} — the next episode starts with them.` : 'Episode complete — summary on screen.',
    t: S.phase === 'done' ? (evo ? evo.t + 0.01 : now()) : null};
};

const STORIES = {
  botnet() {
    const stormT = evT(e => isDec(e, true));
    const confirmT = evT(e => e.kind === 'reflex_review') ?? stormT;
    const ev0 = (S.meta.events || [])[0];
    return [
      {text: 'A calm cell. Every ~8 s the LLM judge reads the telemetry trends and three MCP tools: live stats, a load forecast and the event calendar.', t: S.telemetry ? 0 : null},
      estimateStep(),
      {text: 'A botnet starts flooding the cell with attach requests.', t: histT(i => S.hist.mal[i] > 0)},
      {text: 'Near-RT reflex: the load jumped and nothing on the calendar explains it — filter ON within a second. No LLM on the real-time path.', t: evT(e => e.kind === 'reflex' && /ON/.test(e.label))},
      {text: recallOf('attack', confirmT ?? Infinity) ? 'The LLM judge confirms a storm — its memory says a surge of this shape was a botnet last time — and sets the filter strength that worked.'
        : 'The LLM judge reviews the evidence and confirms a storm — it tunes the filter strength.', t: confirmT},
      {text: 'The botnet subsides: the judge releases the filter and capacity stands down.', t: stormT != null ? evT(e => isDec(e, false) && e.t > stormT) : null},
      {text: 'The stadium crowd arrives. Its servers were booked in advance, so it is served — not filtered — while reactive controllers are still scaling up.', t: ev0 != null && now() >= ev0 ? ev0 : null},
      DONE(),
    ];
  },
  event() {
    const est = evFind(x => isDec(x) && x.data.trace.expected_attendance > 0);
    const ev0 = (S.meta.events || [])[0], cal = (S.calendar || [])[0];
    const res = est ? est.data.trace.held_reserve : null;
    return [
      {text: `“${cal ? cal.name : 'A stadium event'}” is on the calendar${ev0 != null ? ` for t=${ev0.toFixed(0)} s` : ''}. The judge must size the crowd from the name and venue alone.`, t: S.telemetry ? 0 : null},
      estimateStep(),
      {text: `Servers come online before the crowd arrives — ${res || 'the reserve'} booked, nothing reacting yet.`,
        t: res && ev0 != null ? histT(i => S.hist.con[i] >= Math.max(2, res - 1) && S.hist.t[i] < ev0) : null},
      {text: 'The crowd arrives and is served: capacity was already there. Reactive controllers only start scaling now.', t: ev0 != null && now() >= ev0 ? ev0 : null},
      DONE(),
    ];
  },
  crowd() {
    const surgeT = histT(i => S.hist.ben[i] > 45);
    // the first assessment that STARTED after the surge began (one already in flight at onset never saw it)
    const verdict = surgeT != null ? evFind(e => isDec(e) && e.t - (+e.data.trace.latency_s || 0) >= surgeT + 0.5) : null;
    const kept = verdict && verdict.data.trace.storm_active;
    const dirT = evT(e => e.kind === 'directive');
    // the operator stepped in before the judge's first verdict: the release is the operator's doing
    const opFirst = dirT != null && verdict != null && dirT <= verdict.t;
    const steps = [
      {text: 'A calm cell — nothing on the event calendar.', t: S.telemetry ? 0 : null},
      {text: 'A sudden crowd: load climbs eight-fold within seconds, and nothing on the calendar explains it.', t: surgeT},
      {text: 'Near-RT reflex: an unexplained jump looks like an attack — filter ON. Legitimate users start being dropped.', t: evT(e => e.kind === 'reflex' && /ON/.test(e.label))},
      {text: verdict ? (kept ? 'The LLM judge has no context either: it keeps the filter on. Legitimate users are still being dropped.'
        : recallOf('legitimate', verdict.t) ? 'Memory: last time a surge of this shape was a legitimate crowd (the operator said so). The judge releases the filter on its own — no operator needed this time.'
        : 'The LLM judge sees no attack signature and releases the filter on its own.') : 'The LLM judge reviews the surge…', t: verdict ? verdict.t : null},
    ];
    if (opFirst) steps.pop();
    if (!verdict || kept || opFirst) {
      const opT = opFirst ? (evT(e => e.kind === 'intent') ?? dirT) : (verdict ? verdict.t + 0.01 : null);
      steps.push({text: 'Operator’s turn: tell the orchestrator this is a legitimate crowd.', t: opT,
        cue: {label: 'Send: “legitimate crowd — put it on the calendar”', intent: CROWD_CUE}});
      // approval is optional: only when a directive is held for review does the story show a waiting step
      if (dirT == null && (S.directives || []).some(d => d.status === 'pending'))
        steps.push({text: 'The orchestrator proposes a policy change — waiting for the operator to approve it.', t: evT(e => e.kind === 'proposal')});
      steps.push({text: 'The orchestrator turns the instruction into a policy change: the crowd is now on the event calendar — the judge has the context it was missing.', t: dirT});
      steps.push({text: 'The judge releases the filter — the crowd is served again.', t: dirT != null ? evT(e => isDec(e, false) && e.t > dirT) : null});
    }
    steps.push(DONE());
    return steps;
  },
  free() {
    const last = [...S.events].reverse().find(e => ['visitor', 'reflex', 'reflex_review', 'directive', 'decision'].includes(e.kind));
    let text = 'Free play — trigger a botnet, a flash crowd or announce a real event from the console.';
    if (last) {
      if (last.kind === 'visitor') text = 'Visitor: ' + last.label + '.';
      else if (last.kind === 'reflex') text = 'Near-RT reflex: ' + last.label.replace(/^reflex /, '') + ' — no LLM involved.';
      else if (last.kind === 'reflex_review') text = 'LLM judge on the reflex: ' + last.label + '.';
      else if (last.kind === 'directive') text = 'Operator directive applied: ' + last.label;
      else { const tr = last.data.trace || {}; text = `LLM judge #${tr.assessment}: ${tr.storm_active ? 'storm — filter at ' + f2(tr.malicious_drop_prob) : 'no storm'}`
        + (tr.expected_attendance > 0 ? ` · crowd estimate ${num(tr.expected_attendance)}` : '') + '.'; }
    }
    return [{text, t: S.telemetry ? now() : null}, DONE()];
  },
};
export function story() {
  const id = S.mode === 'demo' ? STORY_OF[S.scenario] : null;
  if (!id || !S.telemetry) return null;
  const steps = STORIES[id]();
  const tNow = now();
  let cur = -1;
  steps.forEach((s, i) => { if (s.t != null && s.t <= tNow + 0.05 && (cur < 0 || s.t >= steps[cur].t)) cur = i; });
  return {id, steps, cur, next: steps.findIndex((s, i) => i > cur && s.t == null)};
}

// ----------------------------------------------------------------------------------- end-of-episode summary
export function summary() {
  if (S.phase !== 'done' || !S.metrics) return null;
  const m = S.metrics, arms = (S.baselines && S.baselines.arms) || {};
  const names = {rule: 'Rule-based', lyapunov: 'Lyapunov', static: 'Static (c=8)'};
  const bl = Object.entries(arms).filter(([k]) => names[k]);
  const best = bl.reduce((b, [k, a]) => (!b || a.P > b.a.P) ? {k, a} : b, null);
  const bestOf = (col, dir) => bl.reduce((v, [, a]) => a[col] == null ? v : (v == null ? a[col] : (dir > 0 ? Math.max(v, a[col]) : Math.min(v, a[col]))), null);
  const decisions = S.events.filter(e => isDec(e));
  const lat = decisions.map(e => +e.data.trace.latency_s).filter(x => !isNaN(x));
  // crowd estimate vs truth: scenario calendar event or an announced visitor event
  let crowd = null;
  const est = evFind(e => isDec(e) && e.data.trace.expected_attendance > 0);
  if (est) {
    const tr = est.data.trace;
    const cal = (S.calendar || []).find(c => c.attendance && Math.abs(c.t - tr.held_event_time) <= 15);
    const inj = (S.injections || []).find(i => i.kind === 'event' && Math.abs(i.t_start - tr.held_event_time) <= 15);
    const truth = cal ? cal.attendance : inj ? inj.attendance : null;
    const ideal = cal ? cal.ideal_reserve : inj ? inj.ideal_reserve : null;
    const any = (S.calendar || []).find(c => Math.abs(c.t - tr.held_event_time) <= 15);   // e.g. operator-added
    crowd = {name: cal ? cal.name : inj ? inj.label : any ? any.name : 'the event', est: tr.expected_attendance,
             truth, held: tr.held_reserve, ideal};
  }
  return {
    P: S.P, best: best ? {name: names[best.k], P: best.a.P} : null,
    benign: m.benign_served, benignBest: bestOf('benign_served', +1),
    fp: m.benign_fp, filt: m.malicious_filtered, mo: m.mal_outcomes, filtBest: bestOf('malicious_filtered', +1),
    srv: m.servers, staticSrv: arms.static ? arms.static.servers : 8,
    crowd, decisions: decisions.length, meanLat: lat.length ? lat.reduce((a, b) => a + b, 0) / lat.length : null,
    reflex: S.reflex ? S.reflex.engagements : 0,
    evolve: (() => { const evo = evFind(e => e.kind === 'evolve'), mem = S.memory || {};
      const recalls = S.events.filter(e => e.kind === 'tool_call' && e.label === 'get_lessons' && /lesson\(s\)/.test(e.data.summary || '')).length;
      return {saved: evo ? evo.data.lessons || [] : [], label: evo ? evo.label : null, recalls, prev: mem.previous || null,
        on: !!(mem.enabled && mem.on_this_episode !== false), estErr: crowd && crowd.truth ? Math.abs(crowd.est - crowd.truth) / crowd.truth : null}; })(),
    directives: (S.directives || []).filter(d => d.status === 'applied').length,
    rejected: (S.directives || []).filter(d => d.status === 'rejected').length,
  };
}
