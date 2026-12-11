// console.js — operator console: run control, visitor actions, intents + approvals, agent timeline.
import {S, $, esc, f2, connect, send, subscribe, renderScoreboard, SCORE_LEGEND, buildCards, renderCard,
  CHARTS, drawTimeline, attachHover, chartHeadValue, clockText, toast, feedClass, story, STORY_OF} from './core.js';

const CHIPS = [
  'This surge is a legitimate crowd, not an attack — do not filter it.',
  'Clamp down hard on any malicious traffic.',
  'Tonight is a product launch — protect service quality and spare no capacity.',
  'Ease off capacity a little, nothing dramatic.',
  'Keep at least eight servers warm no matter what.',
  'A sold-out concert at the O2 Arena lets out at t=150.',
];
$('scoreLegend').innerHTML = SCORE_LEGEND;
let MODE = 'demo';

// ------------------------------------------------------------------ setup from server config
function fillConfig() {
  const sel = $('preset'); sel.innerHTML = '';
  for (const [grp, name] of [['story', 'Booth stories'], ['more', 'More scenarios']]) {
    const og = document.createElement('optgroup'); og.label = name;
    S.presets.filter(p => (p.group || 'more') === grp).forEach(p => { const o = document.createElement('option'); o.value = p.id; o.textContent = p.label; og.appendChild(o); });
    if (og.children.length) sel.appendChild(og);
  }
  showSubtitle();
  const ms = $('model'); ms.innerHTML = '';
  S.models.forEach(m => { const o = document.createElement('option'); o.value = m.value; o.textContent = m.label; ms.appendChild(o); });
  if (S.defaultModel) ms.value = S.defaultModel;
  const ev = $('vEvent'); ev.innerHTML = '';
  S.portfolio.forEach(e => { const o = document.createElement('option'); o.value = e.idx; o.textContent = `${e.name} — ${e.venue}${e.sold_out ? ' (sold out)' : ''}`; ev.appendChild(o); });
  $('keystat').textContent = S.keyEnv ? 'API key ✓' : 'API key missing — set OPENROUTER_API_KEY in .env';
  $('keystat').className = 'hint keystat ' + (S.keyEnv ? 'ok' : 'warn');
  $('reflexTog').checked = S.reflexOn;
}
CHIPS.forEach(c => { const el = document.createElement('span'); el.className = 'chip'; el.title = c;
  el.textContent = c.length > 44 ? c.slice(0, 42) + '…' : c; el.onclick = () => { $('intent').value = c; $('intent').focus(); }; $('chips').appendChild(el); });

// ------------------------------------------------------------------ controls
let walkTimers = [], pendingWalk = null;
$('startBtn').onclick = () => {
  const p = S.presets.find(p => p.id === $('preset').value); if (!p) return;
  pendingWalk = p.intent ? [p.intent_at || 5, p.intent] : null;   // scripted operator intent, armed on 'started'
  send({type: 'start', scenario: p.scenario, preset: p.id, record: $('recTog').checked,
        model: $('model').value, rt_factor: parseFloat($('speed').value)});
  $('recTog').checked = false;
};
$('replayBtn').onclick = () => { pendingWalk = null; send({type: 'replay', preset: $('preset').value}); };
$('stopBtn').onclick = () => send({type: 'stop'});
function showSubtitle() { const p = S.presets.find(p => p.id === $('preset').value); $('presetSub').textContent = p && p.subtitle ? p.subtitle : ''; }
$('preset').onchange = showSubtitle;
$('script').addEventListener('click', e => { const b = e.target.closest('[data-cue]'); if (b) { sendIntent(b.dataset.cue); b.disabled = true; b.textContent = 'sent ✓'; } });
$('reflexTog').onchange = e => send({type: 'reflex', enabled: e.target.checked});
$('memTog').onchange = e => send({type: 'memory', enabled: e.target.checked});
$('fcTog').onchange = e => send({type: 'forecaster', mode: e.target.checked ? 'learned' : 'linear'});
$('memClear').onclick = () => { if (confirm('Clear all lessons? The judge will start from scratch next episode.')) send({type: 'memory_clear'}); };
const sendIntent = text => { if (!text) return; send({type: 'intent', text, auto_approve: !$('reviewFirst').checked}); };
$('sendBtn').onclick = () => { sendIntent($('intent').value.trim()); $('intent').value = ''; };
$('intent').addEventListener('keydown', e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) $('sendBtn').click(); });
const inject = kind => { const m = {type: 'inject', kind}; if (kind === 'event') m.event = +$('vEvent').value; send(m); };
$('vBotnet').onclick = () => inject('botnet');
$('vCrowd').onclick = () => inject('crowd');
$('vEventBtn').onclick = () => inject('event');
document.body.addEventListener('click', e => {      // approve / reject buttons (approvals box + timeline)
  const a = e.target.closest('[data-ap]'), r = e.target.closest('[data-rj]');
  if (a) { send({type: 'approve', id: +a.dataset.ap}); a.disabled = true; }
  if (r) { send({type: 'reject', id: +r.dataset.rj}); r.disabled = true; }
});

// tabs + manual sandbox
function setTab(tab) {
  if (tab === MODE) return;
  MODE = tab; document.body.classList.toggle('manual', tab === 'manual');
  $('tabDemo').classList.toggle('active', tab === 'demo'); $('tabManual').classList.toggle('active', tab === 'manual');
  send({type: 'stop'});                 // demo and manual share one simulator
}
$('tabDemo').onclick = () => setTab('demo');
$('tabManual').onclick = () => setTab('manual');
['benign', 'botnet', 'servers', 'drop', 't300'].forEach(k => {
  const el = $('m_' + k);
  el.addEventListener('input', () => {
    const v = k === 'drop' ? parseFloat(el.value) : (k === 'servers' || k === 't300') ? parseInt(el.value) : parseFloat(el.value);
    $('m_' + k + '_v').textContent = k === 'drop' ? v.toFixed(2) : v;
    if (MODE === 'manual' && S.phase === 'running') send({type: 'manual_set', key: k, value: v});
  });
});
$('mStart').onclick = () => send({type: 'manual_start', benign: +$('m_benign').value, botnet: +$('m_botnet').value, t300: +$('m_t300').value, rt_factor: 1.0});
$('mSpawn').onclick = () => { send({type: 'manual_spawn', model: $('model').value}); $('mSpawn').disabled = true; $('mSpawn').textContent = 'spawning…'; };
$('mStop').onclick = () => send({type: 'stop'});

// mini charts
const MINI = {lam: CHARTS.lam, c: CHARTS.c};
const drawMini = () => { for (const [k, c] of Object.entries(MINI)) drawTimeline($('c_' + k), c); };
for (const [k, c] of Object.entries(MINI)) attachHover($('c_' + k), $('tip_' + k), c, drawMini);
window.addEventListener('resize', drawMini);

// ------------------------------------------------------------------ render
let cardsSig = '', apprSig = '', calSig = '', memSig = '', feedN = 0;
function render() {
  const running = S.phase === 'running', idle = S.phase === 'idle' || S.phase === 'done';
  $('clock').textContent = clockText();
  $('dot').className = 'dot' + (running ? ' live' : S.phase === 'computing' ? ' busy' : '');
  $('startBtn').disabled = !idle; $('stopBtn').disabled = idle;
  document.body.classList.toggle('replaying', !!S.replay);
  const rec = (S.recordings || {})[$('preset').value];
  $('replayBtn').disabled = !idle || !rec;
  $('replayBtn').title = rec ? `Play the recorded run (${rec.source === 'site' ? 'recorded here' : 'bundled'}, ${rec.recorded_at || ''}, ${Math.round(rec.duration_s || 0)} s): offline, no LLM calls`
    : 'No recording for this story yet: tick "record" and run it live once';
  $('recTog').disabled = !idle || !S.presets.some(p => p.id === $('preset').value && p.group === 'story');
  $('preset').disabled = $('speed').disabled = !idle;
  if (!idle && S.mode === 'demo') {   // a console that joins a running episode shows the story actually running
    const rp = S.presets.find(p => p.scenario === S.scenario);
    if (rp && $('preset').value !== rp.id) { $('preset').value = rp.id; showSubtitle(); }
  }
  $('sendBtn').disabled = !running || S.replay;
  ['vBotnet', 'vCrowd', 'vEventBtn'].forEach(id => $(id).disabled = !(running && S.mode === 'demo') || S.replay);
  $('reflexTog').checked = S.reflexOn;
  // manual controls
  $('mStart').disabled = running && S.mode === 'manual'; $('mStop').disabled = !(running && S.mode === 'manual');
  if (!(running && S.mode === 'manual')) { $('mSpawn').disabled = true; $('mSpawn').textContent = 'Spawn agents'; }
  else if (!S._agentsOn) { $('mSpawn').disabled = false; } else { $('mSpawn').textContent = 'Agents running'; $('mSpawn').disabled = true; }
  ['servers', 'drop'].forEach(k => { const el = $('m_' + k); el.disabled = !!S._agentsOn; el.closest('.slider').classList.toggle('locked', !!S._agentsOn); });
  if (S._agentsOn && S.telemetry) { $('m_servers').value = S.telemetry.c_online; $('m_servers_v').textContent = S.telemetry.c_online; }

  renderScript();
  renderScoreboard($('score'));
  for (const k of Object.keys(MINI)) $('v_' + k).textContent = chartHeadValue(k);
  drawMini();

  // site state
  const p = S.policy, r = S.reflex;
  const pill = $('stormPill');
  pill.className = 'pill ' + (p ? (p.storm_active ? 'on' : 'ok') : '');
  pill.textContent = p ? (p.storm_active ? '● STORM — filter on' : '✓ clear') : 'standby';
  $('kv').innerHTML = p ? [
    ['Drop probability', f2(p.malicious_drop_prob)],
    ['Lyapunov V / W', `${(+p.lyapunov_V).toFixed(0)} / ${(+p.lyapunov_W).toFixed(0)}${p.operator_override ? ' (operator)' : ''}`],
    ['SLA floor', p.min_servers],
    ['Event reserve', p.reserve_servers > 1 ? `${p.reserve_servers} @ t=${p.event_time.toFixed(0)} s` : '—'],
    ['Judge assessments', S.stats ? S.stats.assessments : '—'],
    ['Near-RT reflex', r ? (r.enabled ? `${r.state}${r.engagements ? ' · fired ' + r.engagements + '×' : ''}` : 'off') : (S.reflexOn ? 'on' : 'off')],
    ['Operator note', p.operator_note ? `<span title="${esc(p.operator_note)}">${esc(p.operator_note.length > 60 ? p.operator_note.slice(0, 58) + '…' : p.operator_note)}</span>` : '—'],
  ].map(([k, v]) => `<span class="k">${k}</span><span class="v">${v}</span>`).join('') : '<span class="hint">No episode running.</span>';

  // approvals (pending directives) — prominent, above the intent box
  const pend = (S.directives || []).filter(d => d.status === 'pending');
  const aSig = JSON.stringify(pend.map(d => d.id));
  if (aSig !== apprSig) {
    apprSig = aSig;
    $('approvals').innerHTML = pend.map(d => renderCard({type: 'directive', t: null, id: d.id, intent: d.intent, summary: d.summary,
      reasoning: d.reasoning, status: 'pending'}, {actions: !S.replay})).join('');
  }

  // timeline
  const cards = buildCards();
  const sig = JSON.stringify(cards.map(c => [c.type, c.n, c.id, c.status, !!c.trace, c.tools && c.tools.length, c.t, c.error]));
  if (sig !== cardsSig) {
    cardsSig = sig;
    $('timeline').innerHTML = cards.length ? cards.slice(0, 80).map(c => renderCard(c, {actions: !S.replay})).join('')
      : '<div class="hint">Judge assessments (with the tools they called), reflex actions, orchestrator directives and visitor actions appear here.</div>';
    $('tlCount').textContent = cards.length ? cards.length + ' entries' : '';
  }

  // calendar + disturbances
  const tNow = S.telemetry ? S.telemetry.t : 0;
  const calRows = (S.calendar || []).map(e => `<div class="inj"><span class="k" style="color:var(--t-smo)">📅 ${esc(e.name)}</span><span class="tw">t=${e.t} s</span>`
    + `<span class="stt">${e.committed ? 'reserve committed' : (e.t > tNow ? 'upcoming' : 'passed')}</span></div>`);
  const injRows = (S.injections || []).slice().reverse().map(it => {
    const st = tNow < it.t_start ? 'upcoming' : (tNow < it.t_end ? 'active' : 'over');
    const nm = it.kind === 'botnet' ? 'Botnet attack' : it.kind === 'crowd' ? 'Flash crowd (unannounced)' : esc(it.label);
    const est = it.kind === 'event' ? `<div class="est">${it.judge_estimate != null
      ? `judge est. <b>${(+it.judge_estimate).toLocaleString()}</b> · true ${(+it.attendance).toLocaleString()} · held ${it.held_reserve} srv (ideal ${it.ideal_reserve})`
      : esc(it.venue) + ' — waiting for the judge…'}</div>` : '';
    return `<div class="inj"><span class="k" style="color:var(--t-world)">⚡ ${nm}</span><span class="tw">t=${it.t_start}–${it.t_end} s</span><span class="stt ${st}">${st}</span>${est}</div>`;
  });
  const cSig = calRows.join('') + injRows.join('');
  if (cSig !== calSig) { calSig = cSig; $('cal').innerHTML = cSig || '<div class="hint">Scheduled events and visitor disturbances appear here.</div>'; }

  // memory (Evolve): lessons saved by earlier episodes; the ones recalled this run are highlighted
  if (S.forecaster) { $('fcTog').checked = S.forecaster.mode === 'learned'; $('fcTog').disabled = !S.forecaster.available; }
  const mem = S.memory;
  if (mem) {
    $('memTog').checked = !!mem.enabled;
    const hit = new Set(mem.recalled || []), nw = new Set(((mem.evolved || {}).new) || []);
    const mSig = JSON.stringify([mem.enabled, mem.on_this_episode, mem.n, [...hit], [...nw], (mem.lessons || []).map(l => [l.id, l.seen, l.recalled, l.text])]);
    if (mSig !== memSig) {
      memSig = mSig;
      const head = `<div class="faint" style="font-size:11.5px;margin-bottom:4px">${mem.n} lesson(s) from ${mem.episodes} episode(s)`
        + (mem.on_this_episode === false && mem.enabled ? ' · on from the next episode' : (!mem.enabled ? ' · <b>off</b> — paper setting' : '')) + '</div>';
      $('mem').innerHTML = (mem.lessons || []).length ? head + mem.lessons.map(l => {
        const tag = l.kind === 'event' ? 'event' : l.verdict;
        return `<div class="lesson${hit.has(l.id) ? ' hit' : ''}"><div class="lt"><i class="${tag}">${tag === 'legitimate' ? 'legit' : tag}</i>${esc(l.title)}</div>`
          + `<div class="lm">#${l.id} · seen ${l.seen}× · recalled ${l.recalled}×${hit.has(l.id) ? ' · <b style="color:var(--t-mem)">used this run</b>' : ''}${nw.has(l.id) ? ' · <b style="color:var(--t-mem)">new</b>' : ''}</div>`
          + `<div class="lx">${esc(l.text)}</div></div>`;
      }).join('') : head + '<div class="hint">Lessons appear here after the first completed episode (a stopped episode is not reviewed).</div>';
    }
  }

  // raw log (append only)
  if (S.feed.length < feedN) { $('feed').innerHTML = ''; feedN = 0; }
  if (S.feed.length > feedN) {
    const f = $('feed'), atBottom = f.scrollHeight - f.scrollTop - f.clientHeight < 40;
    for (const l of S.feed.slice(feedN)) { const d = document.createElement('div'); d.className = feedClass(l); d.textContent = l; f.appendChild(d); }
    while (f.children.length > 400) f.removeChild(f.firstChild);
    feedN = S.feed.length; if (atBottom) f.scrollTop = f.scrollHeight;
  }
}

// presenter script: the running story's steps, ticking off as they actually happen
let scriptSig = '';
function renderScript() {
  const st = story();
  const running = S.phase === 'running' || S.phase === 'done';
  if (!st) {
    const p = S.presets.find(p => p.id === $('preset').value);
    const sig = 'idle|' + (p ? p.id : '') + '|' + running;
    if (sig === scriptSig) return; scriptSig = sig;
    $('scriptName').textContent = '';
    $('script').innerHTML = running ? '<li>This scenario has no script — narrate from the timeline.</li>'
      : (p && STORY_OF[p.scenario] ? '<li>Start the story: the steps tick off here as they happen, and the audience view shows each one as a caption.</li>' : '<li>No script for this scenario.</li>');
    return;
  }
  const sig = st.id + '|' + st.cur + '|' + st.steps.map(s => (s.t != null) + s.text).join('|');
  if (sig === scriptSig) return; scriptSig = sig;
  const p = S.presets.find(p => p.scenario === S.scenario);
  $('scriptName').textContent = p ? p.label.replace('★ ', '') : '';
  $('script').innerHTML = st.steps.map((s, i) => {
    const cls = i === st.cur ? 'cur' : (s.t != null ? 'done' : '');
    const cue = s.cue && i === st.cur && S.phase === 'running' && !S.replay ? `<br><button class="btn primary" data-cue="${esc(s.cue.intent)}">${esc(s.cue.label)}</button>` : '';
    return `<li class="${cls}">${esc(s.text)}${cue}</li>`;
  }).join('');
}

let raf = 0;
subscribe((type, m) => {
  if (type === 'scenarios') fillConfig();
  if (type === 'error') toast(m.message);
  if (type === 'started' && pendingWalk) {
    const [at, text] = pendingWalk; pendingWalk = null;
    walkTimers.forEach(clearTimeout); walkTimers = [setTimeout(() => { if (S.phase === 'running') sendIntent(text); }, at * 1000)];
  }
  if (type === 'stopped' || type === 'computing_baselines' || type === 'manual_started') { S._agentsOn = false; }
  if (type === 'agents_spawned') S._agentsOn = true;
  if (type === 'snapshot' && m.mode === 'manual' && 'agents_on' in m) S._agentsOn = m.agents_on;
  if (type === 'manual_started' && MODE !== 'manual') { MODE = 'manual'; document.body.classList.add('manual');
    $('tabDemo').classList.remove('active'); $('tabManual').classList.add('active'); }
  if (type === 'computing_baselines' && MODE !== 'demo') { MODE = 'demo'; document.body.classList.remove('manual');
    $('tabDemo').classList.add('active'); $('tabManual').classList.remove('active'); }
  if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); });
});
connect();
render();
