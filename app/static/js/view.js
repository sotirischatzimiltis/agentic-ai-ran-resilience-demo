// view.js — audience monitor (no controls).
import {S, $, connect, subscribe, renderStages, renderScoreboard, SCORE_LEGEND, buildCards, renderCard,
  CHARTS, drawTimeline, attachHover, chartHeadValue, clockText, scenarioLabel, story, summary, esc, pct, f2, f1} from './core.js';
import {buildArch, updateArch} from './arch.js';

buildArch($('arch'));
$('scoreLegend').innerHTML = SCORE_LEGEND;

// charts
const host = $('charts');
for (const [k, c] of Object.entries(CHARTS)) {
  const d = document.createElement('div'); d.className = 'card chart';
  d.innerHTML = `<div class="head"><span class="t">${c.title}</span><span class="v num" id="v_${k}">—</span></div>`
    + `<canvas id="c_${k}"></canvas><div class="legend">${c.legend}</div><div class="tip" id="tip_${k}"></div>`;
  host.appendChild(d);
}
const drawCharts = () => { for (const [k, c] of Object.entries(CHARTS)) drawTimeline($('c_' + k), c); };
for (const [k, c] of Object.entries(CHARTS)) attachHover($('c_' + k), $('tip_' + k), c, drawCharts);
window.addEventListener('resize', drawCharts);

let lastCardsSig = '';
function render() {
  document.body.classList.toggle('idle', S.phase === 'idle' && !S.telemetry);
  document.body.classList.toggle('replaying', !!S.replay);
  $('scenario').textContent = scenarioLabel() || 'no episode';
  $('clock').textContent = clockText();
  $('dot').className = 'dot' + (S.phase === 'running' ? ' live' : S.phase === 'computing' ? ' busy' : '');
  const hz = S.meta.horizon, t = S.telemetry ? S.telemetry.t : 0;
  $('prog').style.width = (hz && !S.meta.sliding ? Math.min(100, 100 * t / hz) : 0) + '%';
  renderCaption();
  renderSummary();
  renderStages($('stages'));
  renderScoreboard($('score'));
  for (const k of Object.keys(CHARTS)) $('v_' + k).textContent = chartHeadValue(k);
  drawCharts();
  updateArch();
  const cards = buildCards().slice(0, 4);
  const sig = JSON.stringify(cards.map(c => [c.type, c.n, c.id, c.status, !!c.trace, c.tools && c.tools.length, c.t]));
  if (sig !== lastCardsSig) {
    lastCardsSig = sig;
    $('latest').innerHTML = '<div class="idle-note">Waiting for the next episode…</div>'
      + (cards.length ? cards.map((c, i) => renderCard(c, {big: i === 0})).join('') : '<div class="hint">Agent decisions appear here as they happen.</div>');
  }
}
// guided-story caption (the most recently triggered step of the running story)
let capSig = '';
function renderCaption() {
  const st = story(), cap = $('caption');
  if (!st || st.cur < 0) { cap.classList.add('hidden'); capSig = ''; return; }
  cap.classList.remove('hidden');
  const text = st.steps[st.cur].text, sig = st.id + '|' + text + '|' + st.steps.map(s => s.t != null).join();
  if (sig === capSig) return; capSig = sig;
  $('capTxt').textContent = text;
  $('capDots').innerHTML = st.id === 'free' ? '' : st.steps.map((s, i) => `<i class="${i === st.cur ? 'cur' : (s.t != null ? 'on' : '')}"></i>`).join('');
}

// end-of-episode summary overlay (until the next episode starts, or a click)
let sumShownFor = null;
$('summary').onclick = () => { $('summary').classList.remove('show'); sumShownFor = 'dismissed'; };
function renderSummary() {
  const s = summary(), box = $('summary');
  if (!s) { box.classList.remove('show'); if (S.phase !== 'done') sumShownFor = null; return; }
  if (sumShownFor === 'dismissed') return;
  const key = JSON.stringify([s.P, s.benign, s.decisions, s.evolve.label]);
  if (sumShownFor === key) return; sumShownFor = key;
  const beat = s.best && s.P != null && s.P > s.best.P;
  const tile = (k, v, sub) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${sub}</div></div>`;
  const mo = s.mo, tot = mo ? mo.filtered + mo.failed + mo.attached : 0;
  $('sumBox').innerHTML = `<h2>Episode complete · ${esc(scenarioLabel())}</h2>`
    + `<div class="hero">Resilience ${f2(s.P)} <small>${s.best ? (beat ? '▲ vs ' : 'vs ') + 'best baseline ' + esc(s.best.name) + ' ' + f2(s.best.P) : ''}</small></div>`
    + '<div class="tiles">'
    + tile('Legitimate users served', pct(s.benign), s.benignBest != null ? 'best baseline ' + pct(s.benignBest) : '')
    + tile('Wrongly filtered', pct(s.fp), 'legitimate users dropped by the filter')
    + (tot ? tile('Botnet filtered', pct(s.filt), s.filtBest != null ? 'best baseline ' + pct(s.filtBest) : '') : tile('Botnet', '—', 'no attack in this run'))
    + tile('Average servers', f1(s.srv), 'always-on baseline uses ' + f1(s.staticSrv))
    + '</div><div class="tiles" style="grid-template-columns:2fr 1fr 1fr">'
    + (s.crowd && !s.crowd.truth ? tile('Crowd estimate', (+s.crowd.est).toLocaleString(),
        `${esc(s.crowd.name)} — added by the operator, no ground truth · reserve ${s.crowd.held} servers`)
      : s.crowd ? tile('Crowd estimate vs truth', `${(+s.crowd.est).toLocaleString()} <small style="font-size:15px;color:var(--ink-2)">/ ${(+s.crowd.truth).toLocaleString()}</small>`,
        `${esc(s.crowd.name)} — reserve ${s.crowd.held} servers (ideal ${s.crowd.ideal})`) : tile('Crowd estimate', '—', 'no scheduled event in this run'))
    + tile('LLM judge decisions', s.decisions, s.meanLat != null ? `mean ${f1(s.meanLat)} s each, never on the 1 s control loop` : '')
    + tile('Reflex · operator', `${s.reflex} · ${s.directives}`, `reflex activations · operator directives applied${s.rejected ? ` (${s.rejected} rejected)` : ''}`)
    + '</div>' + evolveRow(s.evolve)
    + '<div class="foot">Same traffic and seed for every controller. Click to close.</div>';
  box.classList.add('show');
}

// Evolve: what this episode carries over, and how it compares with the last run of the same story
function evolveRow(ev) {
  if (!ev.on) return '<div class="evo" style="grid-template-columns:1fr"><div><div class="k">Evolve</div><div class="cmp">Memory is off: the judge starts every episode from scratch (the paper\'s setting).</div></div></div>';
  const p = ev.prev, arrow = (a, b, fmt) => `<b>${fmt(a)}</b> → <b>${fmt(b)}</b>`;
  const S_ = summary();
  const cmp = p ? [
    p.P != null && S_.P != null ? `resilience ${arrow(p.P, S_.P, f2)}` : '',
    p.fp != null ? `wrongly filtered ${arrow(p.fp, S_.fp, v => (v * 100).toFixed(1) + '%')}` : '',
    p.est_err != null && ev.estErr != null ? `crowd-estimate error ${arrow(p.est_err, ev.estErr, pct)}` : '',
  ].filter(Boolean).join(' · ') : '';
  const left = `<div><div class="k">Evolve · last run of this story → this run</div><div class="cmp">${p ? cmp : 'First run of this story with memory.'}`
    + `<br><span style="font-size:13px;color:var(--ink-2)">${ev.recalls ? `The judge recalled earlier lessons ${ev.recalls}× this run.` : 'No earlier lesson matched this run.'}</span></div></div>`;
  const saved = ev.saved.slice(0, 3).map(l => `<li>${l.new ? '' : '(updated) '}${esc(l.text.length > 190 ? l.text.slice(0, 188) + '…' : l.text)}</li>`).join('');
  const right = `<div><div class="k">Saved for next time${ev.label ? ' · ' + esc(ev.label) : ''}</div>${saved ? `<ul>${saved}</ul>` : '<div class="cmp" style="font-size:13px">reviewing…</div>'}</div>`;
  return `<div class="evo">${left}${right}</div>`;
}

let raf = 0;
subscribe(() => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); }); });
connect();
render();
