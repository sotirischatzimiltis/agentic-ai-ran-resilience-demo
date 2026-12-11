// arch.js — live architecture panel. O-RAN tiers as bands; nodes show live status; every structured
// agent event (app/events.py) animates a pulse along its arrow and lights the nodes involved.
import {S, f2, now} from './core.js';

const NS = 'http://www.w3.org/2000/svg';
const COL = {smo: '#6a4ce2', nonrt: '#1f6fd1', near: '#0a8a3a', reflex: '#e0700f', mem: '#0d8584', world: '#c2362f', ran: '#4d586b', storm: '#d1242f'};

const TIERS = [
  [10, 110, 'SMO', 'intent · > 1 s'],
  [120, 250, 'Non-RT RIC', 'rApp · ~8 s'],
  [258, 312, 'Policy', 'A1-like'],
  [320, 430, 'Near-RT RIC', 'xApp · 1 s'],
  [440, 612, 'RAN', 'O-CU / O-DU'],
];
const NODES = {
  op:     {x: 130, y: 25,  w: 175, h: 72,  ttl: 'Operator', tag: 'HUMAN', tagc: COL.smo, cls: 'op'},
  orch:   {x: 390, y: 25,  w: 260, h: 72,  ttl: 'SMO orchestrator', tag: 'LLM', tagc: COL.smo, cls: 'smo'},
  judge:  {x: 390, y: 132, w: 260, h: 104, ttl: 'Non-RT judge', tag: 'LLM', tagc: COL.nonrt, cls: 'nonrt'},
  memory: {x: 130, y: 132, w: 175, h: 104, ttl: 'Memory', tag: 'EVOLVE', tagc: COL.mem, cls: 'mem'},
  mcp:    {x: 712, y: 126, w: 270, h: 120, ttl: 'MCP tools', tag: 'READ-ONLY', tagc: COL.nonrt, cls: 'nonrt'},
  policy: {x: 330, y: 264, w: 440, h: 42,  ttl: '', tag: '', cls: 'policy'},
  near:   {x: 390, y: 330, w: 260, h: 90,  ttl: 'Near-RT fast loop', tag: 'NO LLM', tagc: COL.near, cls: 'near'},
  reflex: {x: 712, y: 330, w: 200, h: 90,  ttl: 'Reflex', tag: 'NO LLM', tagc: COL.reflex, cls: 'reflex'},
  ran:    {x: 390, y: 462, w: 330, h: 112, ttl: 'Cell — attach control plane', tag: 'SIM', tagc: COL.ran, cls: 'ran'},
  benign: {x: 130, y: 452, w: 175, h: 40,  ttl: 'Benign UEs', cls: 'src benign'},
  botnet: {x: 130, y: 500, w: 175, h: 40,  ttl: 'Botnet', cls: 'src'},
  crowd:  {x: 130, y: 548, w: 175, h: 40,  ttl: 'Event / crowd', cls: 'src'},
};
const CHIPS = [['get_episode_stats', 150], ['get_forecast', 176], ['get_calendar', 202]];
const EDGES = {
  intent:    {d: 'M305,52 H390', from: 'op', to: 'orch'},
  proposal:  {d: 'M390,80 H305', from: 'orch', to: 'op'},
  orchJudge: {d: 'M470,97 V132', from: 'orch', to: 'judge'},
  orchPol:   {d: 'M390,88 H352 V264', from: 'orch', to: 'policy'},
  tool_get_episode_stats: {d: 'M650,170 C 685,170 690,161 722,161', from: 'judge', to: 'mcp'},
  tool_get_forecast:      {d: 'M650,184 C 685,184 690,187 722,187', from: 'judge', to: 'mcp'},
  tool_get_calendar:      {d: 'M650,198 C 685,198 690,213 722,213', from: 'judge', to: 'mcp'},
  recall:    {d: 'M305,170 H390', from: 'memory', to: 'judge'},
  evolve:    {d: 'M390,204 H305', from: 'judge', to: 'memory'},
  decision:  {d: 'M520,236 V264', from: 'judge', to: 'policy'},
  polNear:   {d: 'M520,306 V330', from: 'policy', to: 'near'},
  actuation: {d: 'M520,420 V462', from: 'near', to: 'ran'},
  reflex:    {d: 'M812,420 V444 H690 V462', from: 'reflex', to: 'ran'},
  review:    {d: 'M610,236 V252 H812 V330', from: 'judge', to: 'reflex'},
  telemetry: {d: 'M720,518 H965 V246', from: 'ran', to: 'mcp', static: true},
  srcBenign: {d: 'M305,472 C 350,472 350,490 390,490', from: 'benign', to: 'ran'},
  srcBotnet: {d: 'M305,520 H390', from: 'botnet', to: 'ran'},
  srcCrowd:  {d: 'M305,568 C 350,568 350,552 390,552', from: 'crowd', to: 'ran'},
  announce:  {d: 'M218,588 V604 H990 V213 H982', from: 'crowd', to: 'mcp'},
};

let svg, built = false, lastSeq = 0;
const el = {};

function mk(tag, attrs = {}, parent) {
  const n = document.createElementNS(NS, tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(n);
  return n;
}

export function buildArch(host) {
  svg = mk('svg', {viewBox: '0 0 1000 620', preserveAspectRatio: 'xMidYMid meet', role: 'img',
    'aria-label': 'Live architecture: operator, SMO orchestrator, Non-RT judge with MCP tools, shared policy, Near-RT fast loop and reflex, and the RAN cell'});
  const defs = mk('defs', {}, svg);
  for (const [k, c] of Object.entries({def: '#c9d2df', ...COL})) {
    const m = mk('marker', {id: 'ar-' + k, viewBox: '0 0 10 10', refX: '9', refY: '5', markerWidth: '7', markerHeight: '7', orient: 'auto-start-reverse'}, defs);
    mk('path', {d: 'M0,0 L10,5 L0,10 z', fill: c}, m);
  }
  for (const [y0, y1, name, sub] of TIERS) {
    mk('rect', {x: 0, y: y0, width: 1000, height: y1 - y0, rx: 10, class: 'tierband'}, svg);
    const t = mk('text', {x: 12, y: y0 + 22, class: 'tierlbl'}, svg); t.textContent = name;
    const s = mk('text', {x: 12, y: y0 + 37, class: 'tiersub'}, svg); s.textContent = sub;
  }
  const gEdges = mk('g', {}, svg);
  for (const [k, e] of Object.entries(EDGES)) {
    el['e_' + k] = mk('path', {d: e.d, class: 'edge' + (e.static ? ' static' : ''), 'marker-end': 'url(#ar-def)'}, gEdges);
  }
  const tl = mk('text', {x: 900, y: 512, class: 'tiersub', 'text-anchor': 'middle'}, svg); tl.textContent = 'telemetry';
  for (const [k, n] of Object.entries(NODES)) {
    const g = mk('g', {class: 'node ' + n.cls}, svg); el['n_' + k] = g;
    mk('rect', {x: n.x, y: n.y, width: n.w, height: n.h, class: 'box', rx: 10}, g);
    if (k === 'policy') {
      const t = mk('text', {x: n.x + 14, y: n.y + 26, class: 'st'}, g); el.policyTxt = t;
      continue;
    }
    const small = n.cls.startsWith('src');
    const ttl = mk('text', {x: n.x + 12, y: n.y + (small ? 25 : 22), class: 'ttl'}, g); ttl.textContent = n.ttl;
    if (small) ttl.setAttribute('style', 'font-size:13px');
    if (n.tag) { const t = mk('text', {x: n.x + n.w - 10, y: n.y + 19, class: 'tag', 'text-anchor': 'end', fill: n.tagc}, g); t.textContent = n.tag; }
    if (small) { el['s_' + k] = mk('text', {x: n.x + n.w - 10, y: n.y + 25, class: 'st', 'text-anchor': 'end'}, g); continue; }
    if (k === 'mcp') {
      for (const [name, y] of CHIPS) {
        const c = mk('g', {class: 'chip'}, g); el['c_' + name] = c;
        mk('rect', {x: n.x + 10, y, width: n.w - 20, height: 22}, c);
        const t = mk('text', {x: n.x + 20, y: y + 15}, c); t.textContent = name; el['ct_' + name] = t;
      }
      el.mcpSum = mk('text', {x: n.x + 12, y: n.y + 112, class: 'st', style: 'font-size:10.5px'}, g);
      continue;
    }
    el['l_' + k] = [0, 1, 2].map(i => mk('text', {x: n.x + 12, y: n.y + 42 + i * 18, class: 'st'}, g));
  }
  el.pulses = mk('g', {}, svg);
  el.labels = mk('g', {}, svg);
  host.innerHTML = ''; host.appendChild(svg);
  built = true;
}

// ------------------------------------------------------------------ animation
function flash(node, ms = 1400) {
  const g = el['n_' + node] || el['c_' + node]; if (!g) return;
  g.classList.add('hot'); clearTimeout(g._h); g._h = setTimeout(() => g.classList.remove('hot'), ms);
}
function pulse(edge, color, label, delay = 0) {
  const p = el['e_' + edge]; if (!p) return;
  setTimeout(() => {
    p.classList.add('hot'); p.style.stroke = color; p.setAttribute('marker-end', `url(#ar-${Object.keys(COL).find(k => COL[k] === color) || 'def'})`);
    clearTimeout(p._h); p._h = setTimeout(() => { p.classList.remove('hot'); p.style.stroke = ''; p.setAttribute('marker-end', 'url(#ar-def)'); }, 1800);
    const len = p.getTotalLength(), dot = mk('circle', {r: 5.5, fill: color, stroke: '#fff', 'stroke-width': 2}, el.pulses);
    const t0 = performance.now(), dur = Math.min(1400, 350 + len * 2.2);
    const step = now => { const k = Math.min(1, (now - t0) / dur), pt = p.getPointAtLength(k * len);
      dot.setAttribute('cx', pt.x); dot.setAttribute('cy', pt.y); if (k < 1) requestAnimationFrame(step); else dot.remove(); };
    requestAnimationFrame(step);
    if (label) showLabel(edge, p, color, label);
    const e = EDGES[edge]; if (e) { flash(e.from); setTimeout(() => flash(e.to), dur * 0.8); }
  }, delay);
}
function showLabel(key, p, color, text) {
  const old = el['lab_' + key]; if (old) old.remove();
  const len = p.getTotalLength(), pt = p.getPointAtLength(len * 0.5);
  const t = mk('text', {x: pt.x + 8, y: pt.y - 6, class: 'msg', fill: color}, el.labels);
  t.textContent = text.length > 46 ? text.slice(0, 44) + '…' : text;
  // keep labels inside the canvas
  const bb = t.getBBox(); if (bb.x + bb.width > 995) t.setAttribute('x', 995 - bb.width);
  el['lab_' + key] = t;
  setTimeout(() => { if (el['lab_' + key] === t) { t.remove(); el['lab_' + key] = null; } }, 4200);
}

function animate(e) {
  const d = e.data || {};
  switch (e.kind) {
    case 'intent': pulse('intent', COL.smo, '“' + e.label + '”'); break;
    case 'proposal': pulse('proposal', COL.smo, 'proposal: ' + e.label); break;
    case 'rejected': pulse('intent', COL.storm, 'rejected'); break;
    case 'directive': pulse(e.dst === 'nonrt' ? 'orchJudge' : 'orchPol', COL.smo, 'directive: ' + e.label); break;
    case 'assess_start': flash('judge', 800); break;
    case 'tool_call':
      if (e.label === 'get_lessons') { pulse('recall', COL.mem, d.summary && !/^no |empty/.test(d.summary) ? 'recalled: ' + d.summary.replace(/^\d+ lesson\(s\) \([^)]*\) — /, '') : 'no matching lesson'); break; }
      pulse('tool_' + e.label, COL.nonrt, null); flash('c_' + e.label, 1600); break;
    case 'evolve': pulse('evolve', COL.mem, 'evolve: ' + e.label); break;
    case 'decision': {
      const tr = d.trace || {}, c = tr.storm_active ? COL.storm : COL.nonrt;
      const lab = tr.storm_active ? `storm · drop ${f2(tr.malicious_drop_prob)}` : 'clear';
      pulse('decision', c, lab); pulse('polNear', c, null, 600); break;
    }
    case 'actuation': pulse('actuation', COL.near, e.label); break;
    case 'reflex': pulse('reflex', COL.reflex, e.label); break;
    case 'reflex_review': pulse('review', d.confirmed ? COL.storm : COL.near, e.label); break;
    case 'visitor': {
      const k = d.injection && d.injection.kind;
      if (k === 'event') pulse('announce', COL.world, 'calendar: ' + d.injection.label);
      else pulse(k === 'botnet' ? 'srcBotnet' : 'srcCrowd', COL.world, k === 'botnet' ? 'botnet attack!' : 'flash crowd!');
      break;
    }
  }
}

// ------------------------------------------------------------------ per-frame status
function lines(k, arr) { const L = el['l_' + k]; if (L) L.forEach((t, i) => { t.textContent = arr[i] || ''; }); }
export function updateArch() {
  if (!built) return;
  // new events -> animations (only recent ones; a late-joining window doesn't replay history)
  const fresh = Date.now() / 1000 - 6;
  for (const e of S.events) { if (e.seq <= lastSeq) continue; lastSeq = e.seq; if (e.ts >= fresh) animate(e); }

  const tel = S.telemetry, p = S.policy, t = now();
  const pend = (S.directives || []).filter(d => d.status === 'pending').length;
  const lastDir = (S.directives || []).slice().reverse().find(d => d.status === 'applied');
  lines('op', [pend ? `${pend} directive(s) to approve` : (S.pendingIntents ? 'intent sent…' : 'standing by'),
    lastDir ? 'last: ' + lastDir.summary.slice(0, 26) : '']);
  lines('orch', ['turns intents into policy', S.pendingIntents ? 'grounding intent…' : `${(S.directives || []).filter(d => d.status === 'applied').length} directive(s) applied`]);

  // judge: thinking between assess_start and its decision
  let lastStart = null, lastDec = null;
  for (const e of S.events) { if (e.kind === 'assess_start') lastStart = e; if (e.kind === 'decision' || e.kind === 'assess_error') lastDec = e; }
  const thinking = lastStart && (!lastDec || lastDec.seq < lastStart.seq) && S.phase === 'running';
  el.n_judge.classList.toggle('thinking', !!thinking);
  const tr = lastDec && lastDec.data && lastDec.data.trace;
  const est = [...S.events].reverse().find(e => e.kind === 'decision' && e.data.trace && e.data.trace.expected_attendance > 0);
  lines('judge', ['storm vs. legitimate · ~8 s',
    thinking ? `#${lastStart.data.n} reasoning…` : (tr ? `#${tr.assessment} ${tr.storm_active ? 'STORM · drop ' + f2(tr.malicious_drop_prob) : 'clear'}` : '—'),
    est ? `crowd est. ${(+est.data.trace.expected_attendance).toLocaleString()} → ${est.data.trace.held_reserve} srv` : '']);
  const fm = S.forecaster;
  if (el.ct_get_forecast) el.ct_get_forecast.textContent = 'get_forecast' + (fm && fm.available ? (fm.mode === 'learned' ? '  · learned model' : '  · linear fit') : '');
  const lastTool = [...S.events].reverse().find(e => e.kind === 'tool_call' && e.label !== 'get_lessons');
  el.mcpSum.textContent = lastTool ? (lastTool.label.replace('get_', '') + ': ' + (lastTool.data.summary || '')).slice(0, 38) + '…' : 'stats · forecast · calendar';

  const m = S.memory;
  const recalls = S.events.filter(e => e.kind === 'tool_call' && e.label === 'get_lessons' && e.data.summary && !/^no |empty/.test(e.data.summary)).length;
  const evo = [...S.events].reverse().find(e => e.kind === 'evolve');
  lines('memory', [m ? (m.on_this_episode === false || !m.enabled ? 'switched off' : `${m.n} lesson(s) saved`) : '—',
    m && m.episodes ? `from ${m.episodes} episode(s)` : 'cross-episode',
    evo ? evo.label.replace(' lessons', '').replace(' lesson', '') : (recalls ? `recalled ${recalls}× this run` : 'reviews each episode')]);
  el.n_memory.style.opacity = m && (m.on_this_episode === false || !m.enabled) ? 0.45 : 1;

  el.policyTxt.textContent = p
    ? `storm ${p.storm_active ? 'ON' : 'off'} · drop ${f2(p.malicious_drop_prob)} · V/W ${(+p.lyapunov_V).toFixed(0)}/${(+p.lyapunov_W).toFixed(0)} · floor ${p.min_servers} · reserve ${p.reserve_servers > 1 ? p.reserve_servers + ' @ ' + p.event_time.toFixed(0) + ' s' : '—'}`
    : 'shared policy — waiting for an episode';
  el.n_policy.classList.toggle('hot', !!(p && p.storm_active));

  lines('near', [tel ? `servers ${tel.c_target} commanded · ${tel.c_online} online` : '—',
    p ? `filter ${p.storm_active ? 'ON · drop ' + f2(p.malicious_drop_prob) : 'off'}` : '', 'Lyapunov capacity · every tick']);
  const r = S.reflex;
  lines('reflex', [r ? (r.enabled ? ({armed: 'armed', engaged: 'ENGAGED', judge: 'judge in control'}[r.state] || r.state) : 'disabled') : (S.reflexOn ? 'armed' : 'disabled'),
    r && r.engagements ? `fired ${r.engagements}×` : '', r && r.last && r.last.outcome !== 'pending' ? 'last: ' + r.last.outcome : '']);
  el.n_reflex.style.opacity = (r ? r.enabled : S.reflexOn) ? 1 : 0.45;
  el.n_reflex.classList.toggle('hot', !!(r && r.state === 'engaged'));

  lines('ran', [tel ? `λ ${tel.lam.toFixed(0)} UEs/s${tel.malicious_rate > 0 ? ` (${tel.malicious_rate.toFixed(0)} botnet)` : ''}` : 'no episode',
    tel ? `queue ${tel.queue_len} · servers online ${tel.c_online}` : '', tel ? `utility ${tel.utility.toFixed(2)}` : '']);
  const ben = tel ? tel.benign_rate : 0, mal = tel ? tel.malicious_rate : 0;
  el.s_benign.textContent = tel ? Math.min(ben, 20).toFixed(0) + '/s' : '';
  el.s_botnet.textContent = mal > 0 ? mal.toFixed(0) + '/s' : '—';
  el.s_crowd.textContent = ben > 45 ? (ben - 20).toFixed(0) + '/s' : '—';
  el.n_benign.classList.toggle('on', !!tel);
  el.n_botnet.classList.toggle('on', mal > 0);
  el.n_crowd.classList.toggle('on', ben > 45);
}
