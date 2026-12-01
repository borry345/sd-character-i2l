// sd-character-i2l work page: steps 1-9. Plain JS, no build step.
'use strict';
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const S = { name: null, proj: null, runs: [], srcImg: null, built: {}, tab: 'gen', focus: null, cur: null,
  jobs: [], seenDone: new Set(), plan: null, results: {}, imgs: new Map(), zoom: {}, sel: new Set(),
  pickView: 'comp', pickSplit: 50, cmpMode: 'side', cmpOp: 50, cmpSplit: 50, colorView: 'comp', colorSplit: 50,
  edView: 'dim', edBg: 'checker', edSolid: false, tool: 'erase', genForm: { n: 10, mode: 'range', start: null, list: '', hg: 3 } };
const PAGE = 1024;  // every layer and the original share one 1024 x 1024 page

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'html') el.innerHTML = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (v === true) el.setAttribute(k, '');
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) el.append(c.nodeType ? c : document.createTextNode(c));
  return el;
}
function msg(t, ok = false) {
  const m = $('#msg'); m.textContent = t; m.className = 'msg' + (ok ? ' ok' : ''); if (!t) m.classList.add('hidden');
  if (ok) setTimeout(() => { if (m.textContent === t) m.classList.add('hidden'); }, 3000);
}
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) { msg(j.error || `HTTP ${r.status}`); const e = new Error(j.error); e.shown = true; throw e; }
  return j;
}
function loadImg(url) {
  if (!S.imgs.has(url)) S.imgs.set(url, new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = bad; i.src = url; }));
  return S.imgs.get(url);
}
const fileParam = url => new URL(url, location.href).searchParams.get('p');
function thumbUrl(url, box, w = 140) {
  const p = fileParam(url); const v = new URL(url, location.href).searchParams.get('v') || 0;
  return `/file?p=${encodeURIComponent(p)}&v=${v}&w=${w}` + (box ? `&box=${box.join(',')}` : '');
}
function squareBox(b, pad = 8) {
  if (!b) return null;
  const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2, s = Math.max(b[2] - b[0], b[3] - b[1]) / 2 + pad;
  return [Math.round(cx - s), Math.round(cy - s), Math.round(cx + s), Math.round(cy + s)];
}
function unionBox(boxes) {
  boxes = boxes.filter(Boolean); if (!boxes.length) return null;
  return [Math.min(...boxes.map(b => b[0])), Math.min(...boxes.map(b => b[1])), Math.max(...boxes.map(b => b[2])), Math.max(...boxes.map(b => b[3]))];
}
const overlap = (a, b) => a && b && a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];

// ------------------------------------------------------------------ small widgets
// a row of buttons instead of a select box; the pressed one is .on
function seg(id, options, value, onchange) {
  const d = h('div', { class: 'seg', id });
  for (const [v, label, title] of options) {
    d.append(h('button', { 'data-v': v, class: v === value ? 'on' : '', title: title || null, onclick: () => {
      $$('button', d).forEach(b => b.classList.toggle('on', b.dataset.v === v)); onchange(v); } }, label));
  }
  return d;
}
// "사용 방법": short numbered steps at the top of each tab; open until the person closes it once
function quick(key, title, steps, extra) {
  const k = 'i2l_quick_' + key;
  const d = h('details', { class: 'quick', id: 'quick_' + key, open: localStorage.getItem(k) !== 'closed' },
    h('summary', {}, '사용 방법 — ' + title),
    h('ol', {}, ...steps.map(s => h('li', { html: s }))), extra ? h('p', { class: 'muted', html: extra }) : '');
  d.addEventListener('toggle', () => localStorage.setItem(k, d.open ? 'open' : 'closed'));
  return d;
}
function bar(pct, label) {
  return h('div', { class: 'pbar', title: label || '' }, h('div', { style: { width: Math.max(0, Math.min(100, pct)) + '%' } }), h('span', {}, label || ''));
}

// zoomable canvas: - / + / 맞춤 buttons, Ctrl+wheel, drag with the middle button or Space to move around
function viewer(id, w, hgt, opts = {}) {
  const cv = h('canvas', { id, width: w, height: hgt, class: opts.cls || 'checker' });
  const scroll = h('div', { class: 'vscroll', id: id + 'Scroll' }, cv);
  const z = () => S.zoom[id] || 1;
  const lab = h('span', { class: 'zoomlab' });
  const apply = (nz, ax, ay) => {
    const old = z(); nz = Math.max(0.25, Math.min(8, nz)); S.zoom[id] = nz;
    const fw = fitW();
    const ox = ax == null ? scroll.clientWidth / 2 : ax, oy = ay == null ? scroll.clientHeight / 2 : ay;
    const px = (scroll.scrollLeft + ox) / old, py = (scroll.scrollTop + oy) / old;
    cv.style.width = Math.round(fw * nz) + 'px';
    scroll.scrollLeft = px * nz - ox; scroll.scrollTop = py * nz - oy;
    lab.textContent = Math.round(nz * 100) + '%';
  };
  const fitW = () => {
    const avail = Math.max(200, (scroll.clientWidth || opts.fit || 600) - 4);
    const maxH = Math.max(200, window.innerHeight * (opts.vh || 0.72));
    return Math.min(avail, maxH * cv.width / cv.height, opts.max || 9999);
  };
  cv.addEventListener('refit', () => apply(z()));
  const tb = h('div', { class: 'ztools' }, opts.label ? h('b', {}, opts.label) : '',
    h('button', { title: '축소', onclick: () => apply(z() / 1.25), class: 'zout' }, '−'), lab,
    h('button', { title: '확대', onclick: () => apply(z() * 1.25), class: 'zin' }, '+'),
    h('button', { title: '창에 맞추기', onclick: () => apply(1) }, '맞춤'),
    h('span', { class: 'muted' }, ' Ctrl+휠: 확대 · 가운데 버튼이나 Space+끌기: 이동'));
  scroll.addEventListener('wheel', e => { if (!e.ctrlKey) return; e.preventDefault(); const r = scroll.getBoundingClientRect(); apply(z() * (e.deltaY < 0 ? 1.15 : 1 / 1.15), e.clientX - r.left, e.clientY - r.top); }, { passive: false });
  let pan = null;
  scroll.addEventListener('mousedown', e => { if (e.button === 1 || S.space) { e.preventDefault(); e.stopPropagation(); pan = [e.clientX, e.clientY, scroll.scrollLeft, scroll.scrollTop]; } }, true);
  window.addEventListener('mousemove', e => { if (pan) { scroll.scrollLeft = pan[2] - (e.clientX - pan[0]); scroll.scrollTop = pan[3] - (e.clientY - pan[1]); } });
  window.addEventListener('mouseup', () => { pan = null; });
  const el = h('div', { class: 'viewer' }, tb, scroll);
  requestAnimationFrame(() => apply(z()));  // size once it is in the page
  return { el, cv, apply };
}
window.addEventListener('keydown', e => { if (e.code === 'Space' && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) { S.space = true; if (e.target === document.body) e.preventDefault(); } });
window.addEventListener('keyup', e => { if (e.code === 'Space') S.space = false; });
window.addEventListener('resize', () => { for (const id of Object.keys(S.zoom)) { const c = document.getElementById(id); if (c) c.dispatchEvent(new Event('refit')); } });

// ------------------------------------------------------------------ project
async function refreshLists() {
  const r = await api('/api/sources');
  $('#srcSel').replaceChildren(...r.sources.map(f => h('option', { value: f }, f)));
  $('#projSel').replaceChildren(h('option', { value: '' }, '(고르기)'), ...r.projects.map(p => h('option', { value: p, selected: p === S.name }, p)));
}
async function openProject(name) {
  S.name = name; S.built = {}; S.results = {}; S.rig = null; S.rcur = null; S.cur = null; S.focus = null; S.jobsInit = false; S.sel = new Set(); S.plan = null;
  if (!name) { $('#main').innerHTML = '<p class="muted">프로젝트를 고르세요.</p>'; return; }
  localStorage.setItem('i2l_project', name);
  S.proj = null;  // do not leave the previous project on screen while this one loads (seed info can take seconds)
  $('#main').replaceChildren(h('p', { class: 'muted', id: 'loading' }, `${name} 불러오는 중… (처음 열면 seed마다 레이어 정보를 계산해서 조금 걸려요)`));
  await reloadProject();
  await refreshBuilt();
  render();
}
async function reloadProject() {
  const r = await api('/api/project?name=' + encodeURIComponent(S.name));
  S.proj = r.project; S.runs = r.runs; S.srcImg = r.src_img; S.sourceUrl = r.source_url; S.dir = r.dir;
}
const doneRuns = () => S.runs.filter(r => r.status === 'done');
const picked = () => S.proj.slots.filter(s => s.run);
// Saves go one after another and always send the page's latest slots. The answer is merged into the same
// slot objects (handlers keep pointing at them), and skipped while a newer save waits (it would undo it).
let saveQ = Promise.resolve(), savePending = 0;
function mergeProj(np) {
  const old = new Map(S.proj.slots.map(s => [s.id, s]));
  np.slots = np.slots.map(s => { const o = old.get(s.id); if (!o) return s; for (const k of Object.keys(o)) if (!(k in s)) delete o[k]; return Object.assign(o, s); });
  S.proj = np;
}
function saveSlots(extra = {}) {
  savePending++;
  const p = saveQ.then(async () => {
    try { const np = await api('/api/slots', { name: S.name, slots: S.proj.slots, ...extra }); if (savePending === 1) mergeProj(np); else Object.assign(S.proj, extra); }
    finally { savePending--; }
  });
  saveQ = p.catch(() => {});
  return p;
}
async function refreshBuilt(ids) {
  if (!S.proj || !doneRuns().length) return;
  const r = await api('/api/built', { name: S.name, ids: ids || null });
  if (!ids) S.built = {};
  for (const L of r.layers) S.built[L.id] = L;
  S.covered = r.covered || {};
  for (const id of Object.keys(S.built)) { const s = S.proj.slots.find(x => x.id === id); if (!s || !s.run) delete S.built[id]; }
}
// drawing order, front first
function ordered() {
  const ps = picked();
  if (S.proj.order_manual) return ps;
  const tagDepth = s => { const r = S.runs.find(r => r.run === s.run); return r && r.tags && r.tags[s.tag] ? r.tags[s.tag].depth : 1; };
  const d = s => (s.depth != null ? s.depth : S.built[s.id] ? S.built[s.id].depth : tagDepth(s));
  return [...ps].sort((a, b) => d(a) - d(b));
}
async function drawComposite(cv, { focus = null, only = null, hideHidden = true, files = null } = {}) {
  const ctx = cv.getContext('2d'); ctx.clearRect(0, 0, cv.width, cv.height);
  const list = ordered().filter(s => !(hideHidden && s.hidden) && (files ? files[s.id] : S.built[s.id]) && (!only || only.includes(s.id))).reverse();
  const imgs = await Promise.all(list.map(s => loadImg(files ? files[s.id] : S.built[s.id].url)));
  list.forEach((s, i) => { ctx.globalAlpha = focus && focus !== s.id ? 0.25 : 1; ctx.drawImage(imgs[i], 0, 0, cv.width, cv.height); });
  ctx.globalAlpha = 1;
}
// original | composite with a movable red line (반반)
async function drawSplit(ctx, W, Hh, comp, pct) {
  const src = await loadImg(S.srcImg); const x = Math.round(W * pct / 100);
  ctx.clearRect(0, 0, W, Hh); ctx.drawImage(comp, 0, 0, W, Hh);
  ctx.clearRect(0, 0, x, Hh); ctx.drawImage(src, 0, 0, PAGE * pct / 100, PAGE, 0, 0, x, Hh);
  ctx.fillStyle = '#e33'; ctx.fillRect(x - 2, 0, 4, Hh);
}
function splitSlider(id, get, set, redraw) {
  return h('label', { class: 'slider', id: id + 'Wrap' }, '빨간 선 위치 (왼쪽 = 원본) ', h('input', { type: 'range', id, min: 0, max: 100, value: get(), oninput: e => { set(+e.target.value); redraw(); } }));
}

// ------------------------------------------------------------------ jobs
async function pollJobs() {  // one poll at a time: a slow one must not pile up behind the 1.5 s timer
  if (!S.name || S.polling) return;
  S.polling = true;
  try { await pollOnce(); } finally { S.polling = false; }
}
const END = ['done', 'failed', 'cancelled', 'interrupted'];
function connLost(down) {  // the page cannot reach the server (closed, crashed, PC asleep...)
  S.fails = down ? (S.fails || 0) + 1 : 0;
  if (down && S.fails === 1) S.downSince = new Date().toLocaleTimeString();
  const c = $('#connBar');
  c.classList.toggle('hidden', S.fails < 2);
  if (S.fails >= 2) c.textContent = `서버에 연결할 수 없어요 (${S.downSince}부터). 서버가 꺼졌으면 tools\\webui.ps1 또는 바탕화면 바로가기로 다시 켜 주세요. `
    + (S.jobMode === 'detached' ? '작업 방식이 detached라서 돌던 생성은 서버 없이도 계속 돌아요. 다시 켜면 이어서 보여요.' : '작업 방식이 attached라서 서버가 꺼지면 돌던 작업도 멈춰요. 다시 켜면 "중단됨"으로 보이고 이어서 하기를 누르면 돼요.');
}
const fmtLeft = s => s == null ? '' : s >= 60 ? `약 ${Math.round(s / 60)}분` : `약 ${s}초`;
// a job in words: how far (bar), what it is doing now, what is next
function jobSummary(d) {
  const n = d.steps.length, k = d.steps.filter(s => ['done', 'skipped', 'failed'].includes(s.status)).length;
  let frac = k / Math.max(n, 1), now = '';
  if (d.status === 'running' && d.step >= 0) {
    now = d.steps[d.step].label;
    if (d.stages) { frac = (k + d.stages.percent / 100) / n; const c = d.stages.stages.find(s => s.state === 'running');
      if (c) now += ` · ${c.label}${c.steps ? ` ${c.steps[0]}/${c.steps[1]}` : ''}${c.left_s != null ? ` (이 단계 ${fmtLeft(c.left_s)} 남음)` : ''}`; }
  }
  return { n, k, frac, now };
}
async function pollOnce() {
  let r;
  try { r = await fetch('/api/jobs?name=' + encodeURIComponent(S.name)).then(x => { if (!x.ok) throw new Error(x.status); return x.json(); }); }
  catch { connLost(true); return; }
  connLost(false);
  if (S.boot && r.boot !== S.boot) { S.boot = r.boot; await loadEnv(); await reloadProject(); render(); msg('서버가 다시 켜졌어요. 작업 기록을 다시 읽었어요.', true); }
  S.boot = r.boot;
  if (!S.jobsInit) {  // jobs from before this page was opened: no "끝남" pop-ups, but keep an interrupted one on the bar
    for (const j of r.jobs) if (END.includes(j.status)) { S.seenDone.add(j.id); if (j.status !== 'interrupted') S.seenDone.add(j.id + ':bar'); }
    S.jobsInit = true;
  }
  S.jobs = r.jobs;
  const active = r.jobs.filter(j => j.status === 'running' || j.status === 'queued');
  const show = active[0] || r.jobs.filter(j => !S.seenDone.has(j.id + ':bar')).slice(-1)[0];
  const jb = $('#jobBar');
  S.jobDetail = null;
  if (show) {
    const d = await api('/api/job?id=' + show.id).catch(() => null);
    if (d) {
      S.jobDetail = d;
      const { n, k, frac, now } = jobSummary(d);
      const resumable = ['interrupted', 'failed', 'cancelled'].includes(d.status) && d.meta && d.meta.request;
      const openLog = jb.querySelector('details') && jb.querySelector('details').open;
      jb.replaceChildren(h('div', { class: 'jbrow' }, h('b', {}, d.title), ` — ${stLabel(d.status)} (${k}/${n})`,
        bar(d.status === 'done' ? 100 : frac * 100, `${Math.round((d.status === 'done' ? 1 : frac) * 100)}%`),
        now ? h('span', { id: 'jobNow' }, '지금: ' + now) : '',
        d.error ? h('span', { style: 'color:#b00' }, ' · ' + d.error) : '',
        active.length > 1 ? ` · 대기 ${active.length - 1}개` : '', ' ',
        ['running', 'queued'].includes(d.status) ? h('button', { onclick: () => api('/api/cancel', { id: d.id }) }, '멈추기') :
          h('button', { onclick: () => { S.seenDone.add(d.id + ':bar'); jb.classList.add('hidden'); } }, '닫기'),
        resumable ? h('button', { id: 'resumeBtn', onclick: async () => { S.seenDone.add(d.id + ':bar'); await startJob('/api/resume', { id: d.id }); } },
          d.kind === 'generate' ? '이어서 하기 (끝난 seed는 건너뜀)' : '다시 실행') : ''),
        h('details', { open: openLog }, h('summary', {}, '자세한 로그 (프로그램이 쓴 그대로)'), h('pre', {}, d.tail)));
      jb.classList.remove('hidden');
    }
  } else jb.classList.add('hidden');
  for (const j of r.jobs) {
    if (END.includes(j.status) && !S.seenDone.has(j.id)) { S.seenDone.add(j.id); await onJobDone(j); }
  }
  if (S.tab === 'gen') { renderGenProgress(); if (active.some(j => j.kind === 'generate')) renderGenTable(); }
}
const stLabel = s => ({ notstarted: '시작 안 함 (작업이 멈춤)', queued: '대기', running: '실행 중', done: '완료', failed: '실패', cancelled: '멈춤', skipped: '건너뜀', none: '없음', interrupted: '중단됨' }[s] || s);
async function onJobDone(j) {
  if (j.kind === 'generate') { await reloadProject(); if (!S.proj.slots.length && doneRuns().length) { S.proj = await api('/api/init_slots', { name: S.name }); } await refreshBuilt(); }
  if (['rig_expr', 'rig_build'].includes(j.kind) || (j.kind === 'mix' && j.meta.kind === 'final')) S.rig = null;  // steps 8-9 read their state again
  if (j.status === 'done' && j.result) {
    if (j.kind === 'mix') S.results[j.meta.kind] = j.result;
    if (['split', 'amodal', 'inpaint', 'rig_inpaint'].includes(j.kind)) S.results[j.kind + ':' + j.meta.id] = j.result;
  }
  if (j.status === 'done') msg(`끝남: ${j.title}`, true); else if (j.status === 'failed') msg(`실패: ${j.title} — ${j.error || ''} (아래 로그 참고)`);
  else if (j.status === 'interrupted') msg(`중단됨: ${j.title} — ${j.error || ''}`);
  render();
}
async function startJob(p, body) { const j = await api(p, body); S.seenDone.delete(j.id + ':bar'); pollJobs(); return j; }

// ------------------------------------------------------------------ render
// keeps the scroll positions (window and every .keepscroll box), so a change does not jump the page
function render() {
  $$('#tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === S.tab));
  if (!S.proj) return;
  const keep = { win: [window.scrollX, window.scrollY] };
  for (const el of $$('.keepscroll, .vscroll')) if (el.id) keep[el.id] = [el.scrollLeft, el.scrollTop];
  const m = $('#main'); m.replaceChildren();
  ({ gen: renderGen, pick: renderPick, compare: renderCompare, color: renderColor, touch: renderTouch, final: renderFinal, rig: renderRig, v2: renderV2 })[S.tab](m);
  window.scrollTo(...keep.win);
  requestAnimationFrame(() => { for (const [id, v] of Object.entries(keep)) { const el = id !== 'win' && document.getElementById(id); if (el) { el.scrollLeft = v[0]; el.scrollTop = v[1]; } } });
}
const FLOW = '단계는 꼭 순서대로 하지 않아도 돼요. 언제든 앞 단계로 돌아가 seed·색·순서를 바꿔도 손질(지우기·나누기·그리기)은 그대로 남아요.';

// ---- 1. generate
function renderGen(m) {
  const F = S.genForm; if (F.start == null) F.start = nextFreeSeed();
  const keepF = k => e => { F[k] = e.target.type === 'number' ? +e.target.value : e.target.value; };
  m.append(quick('gen', '1. 생성', [
    '<b>개수 n</b>(3~25)과 seed를 고르는 방법(연속·무작위·직접 입력)을 정하고 <b>seed 목록 만들기</b>를 눌러요.',
    '목록 옆에 seed마다 <b>새로 만듦 / 이미 있음(건너뜀) / 중단됨(처음부터 다시)</b>이 보여요. 확인하고 <b>생성 시작</b>.',
    '생성은 한 장씩 차례로 돌아요(6GB GPU에서 한 장 20분쯤). 아래 <b>진행 상황</b>에서 지금 어느 단계인지, 남은 시간이 보여요.',
    '끊겼으면(절전·업데이트·창 닫기) <b>이어서 만들기</b>를 누르면 끝난 seed는 건너뛰고 남은 seed만 만들어요.',
    '완료된 seed가 2개 이상 생기면 <b>2·3. 레이어 고르기</b>로 가도 돼요. 생성이 도는 동안에도 고를 수 있어요.'], FLOW));
  m.append(resumeBox());
  const box = h('div', { class: 'box' }, h('h3', {}, '여러 seed로 생성 (See-through, 한 장씩 차례로)'),
    h('div', { class: 'toolrow' }, '원본: ', h('code', {}, S.proj.source),
      h('img', { src: thumbUrl(S.sourceUrl, null, 96), class: 'checker', style: 'height:96px' })),
    h('div', { class: 'toolrow' }, '개수 n ', h('input', { type: 'number', id: 'gN', min: 3, max: 25, value: F.n, oninput: keepF('n') }), ' (3~25)'),
    h('div', { class: 'toolrow' },
      h('label', {}, h('input', { type: 'radio', name: 'gMode', value: 'range', checked: F.mode === 'range', onchange: keepF('mode') }), ' 연속: 시작값 '),
      h('input', { type: 'number', id: 'gStart', min: 0, value: F.start, oninput: keepF('start') }), ' ~ 시작값+n-1',
      h('label', {}, h('input', { type: 'radio', name: 'gMode', value: 'random', checked: F.mode === 'random', onchange: keepF('mode') }), ' 무작위'),
      h('label', {}, h('input', { type: 'radio', name: 'gMode', value: 'list', checked: F.mode === 'list', onchange: keepF('mode') }), ' 직접 입력 '),
      h('input', { id: 'gList', placeholder: '예: 0 3 7 12', size: 30, value: F.list, oninput: keepF('list') })),
    h('div', { class: 'toolrow' }, '머리 상자 넓히기 -HeadGrow ', h('select', { id: 'gHG', onchange: keepF('hg') }, ...[0, 1, 2, 3].map(v => h('option', { value: v, selected: v === +F.hg }, v))),
      h('span', { class: 'muted' }, ' 3 = 문서 권장. 넓힐 때마다 머리 단계를 다시 돌려 시간이 늘어요.')),
    h('div', { class: 'toolrow' }, h('button', { id: 'gPlan', onclick: planSeeds }, 'seed 목록 만들기'),
      h('button', { id: 'gGo', class: 'primary', onclick: generate, disabled: !S.plan }, '생성 시작')),
    h('div', { id: 'gPlanOut' }));
  m.append(box, h('div', { class: 'box', id: 'genProgress' }), h('div', { class: 'box' }, h('h3', {}, 'seed 상태'), h('div', { id: 'genTable', class: 'keepscroll' })));
  showPlan();
  renderGenProgress();
  renderGenTable();
}
function nextFreeSeed() { const s = S.runs.map(r => r.seed); return s.length ? Math.max(...s) + 1 : 0; }
const runOf = seed => S.runs.find(r => r.seed === seed);
function seedState(seed) { const r = runOf(seed); return r ? r.status : 'none'; }
function showPlan() {
  const o = $('#gPlanOut'); if (!o) return;
  if (!S.plan) { o.replaceChildren(); return; }
  const lab = { done: ['있음 → 건너뜀', 'skip'], interrupted: ['중단됨 → 처음부터 다시', 'redo'], failed: ['실패 → 다시', 'redo'], none: ['새로 만듦', 'new'] };
  const chips = S.plan.map(s => { const [t, c] = lab[seedState(s)] || lab.none; return h('span', { class: 'chip ' + c, title: t }, `${s} `, h('small', {}, t)); });
  const todo = S.plan.filter(s => seedState(s) !== 'done').length;
  o.replaceChildren(h('p', { id: 'gPlanText' }, '→ ' + S.plan.join(', ')), h('div', { class: 'chips' }, ...chips),
    h('p', { class: 'muted' }, `새로 만들 seed ${todo}개, 건너뛸 seed ${S.plan.length - todo}개 · 예상 시간 약 ${todo * 20}분 (6GB GPU 기준)`));
}
// the last plan of this project (kept on disk): offer to finish it after any stop
function resumeBox() {
  const active = S.jobs.some(j => j.kind === 'generate' && ['running', 'queued'].includes(j.status));
  if (active) return '';
  const lg = S.proj.last_gen;
  let seeds = lg ? lg.seeds : [], hg = lg ? lg.head_grow : 3, why = lg ? `지난 생성 계획 (${lg.time}): seed ${seeds.join(', ')}` : '';
  if (!lg) { seeds = S.runs.filter(r => ['interrupted', 'failed'].includes(r.status)).map(r => r.seed); why = '끝나지 못한 seed가 있어요'; }
  const left = seeds.filter(s => seedState(s) !== 'done');
  if (!left.length) return '';
  return h('div', { class: 'box resume', id: 'resumeBox' }, h('b', {}, why), h('br'),
    `완료 ${seeds.length - left.length}/${seeds.length} · 남은 seed: `, h('b', {}, left.join(', ')), ' ',
    h('button', { id: 'gResume', class: 'primary', onclick: async () => { await startJob('/api/generate', { name: S.name, seeds: lg ? seeds : left, head_grow: hg }); render(); } },
      '이어서 만들기 (끝난 seed는 건너뜀)'),
    h('span', { class: 'muted' }, ' 끝나지 못한 seed는 처음부터 다시 만들어요 (See-through는 중간부터 이어 갈 수 없어요).'));
}
async function planSeeds() {
  const F = S.genForm; F.mode = $('input[name=gMode]:checked').value;
  const r = await api('/api/plan', { mode: F.mode, n: +$('#gN').value, start: +$('#gStart').value, text: $('#gList').value });
  S.plan = r.seeds; showPlan(); $('#gGo').disabled = false; msg('');
}
async function generate() {
  if (!S.plan) return;
  await startJob('/api/generate', { name: S.name, seeds: S.plan, head_grow: +$('#gHG').value });
  S.plan = null; await reloadProject(); render();
}
// what the generation is doing, in words, with bars (from the job and the seed's run.log)
function renderGenProgress() {
  const box = $('#genProgress'); if (!box) return;
  const d = S.jobDetail && S.jobDetail.kind === 'generate' ? S.jobDetail : null;
  if (!d || !['running', 'queued'].includes(d.status)) {
    box.replaceChildren(h('h3', {}, '진행 상황'), h('p', { class: 'muted' }, '지금 도는 생성이 없어요.')); return;
  }
  const { n, k, frac } = jobSummary(d);
  const cur = d.step >= 0 ? d.steps[d.step] : null;
  const st = d.stages;
  const list = st ? h('ol', { class: 'stages' }, ...st.stages.map(s => h('li', { class: s.state },
    h('span', { class: 'mark' }, s.state === 'done' ? '✓' : s.state === 'running' ? '▶' : '○'), ' ', s.label,
    s.steps ? h('span', {}, ` ${s.steps[0]}/${s.steps[1]}단계`, bar(100 * s.steps[0] / s.steps[1], '')) : '',
    s.left_s != null && s.state === 'running' ? h('span', { class: 'muted' }, ` 남은 시간 ${fmtLeft(s.left_s)}`) : ''))) : '';
  box.replaceChildren(h('h3', {}, '진행 상황'),
    h('div', { class: 'toolrow' }, h('b', {}, `전체: seed ${k}/${n}개 끝남`), bar(frac * 100, `${Math.round(frac * 100)}%`)),
    cur ? h('div', {}, h('b', {}, `지금: ${cur.label} (${d.step + 1}번째)`), st ? ` — 이 seed ${Math.round(st.percent)}%` : '') : h('p', {}, '대기 중… (앞 작업이 끝나면 시작해요)'),
    list, st && st.error ? h('p', { class: 'warnline' }, st.error) : '',
    st && st.line ? h('p', { class: 'logline', title: '프로그램이 마지막으로 쓴 줄' }, '로그: ' + st.line) : '',
    h('p', { class: 'muted' }, '단계: 모델 불러오기 → 몸 레이어(30단계) → 머리 레이어(30단계) → 깊이 계산 → PSD. 남은 시간은 그 단계의 예상이에요.'));
}
function renderGenTable() {
  const t = $('#genTable'); if (!t) return;
  const gj = S.jobs.filter(j => j.kind === 'generate' && ['running', 'queued'].includes(j.status));
  const pending = new Map();
  // seeds of the last stopped generation that never started: show them, so the plan is not lost
  const last = S.jobs.filter(j => j.kind === 'generate').slice(-1)[0];
  if (last && ['interrupted', 'cancelled', 'failed'].includes(last.status)) last.meta.seeds.forEach((s, i) => { if (last.steps[i].status === 'queued') pending.set(s, 'notstarted'); });
  for (const j of gj) j.meta.seeds.forEach((s, i) => pending.set(s, j.steps[i].status));
  const seeds = [...new Set([...S.runs.map(r => r.seed), ...pending.keys()])].sort((a, b) => a - b);
  if (!seeds.length) { t.replaceChildren(h('p', { class: 'muted' }, '아직 생성한 seed가 없어요.')); return; }
  const d = S.jobDetail; const runningSeed = d && d.kind === 'generate' && d.step >= 0 && d.status === 'running' ? d.meta.seeds[d.step] : null;
  t.replaceChildren(h('table', {}, h('tr', {}, ...['seed', '상태', '진행', '시간(초)', 'GPU 최대(MB)', '태그 수'].map(x => h('th', {}, x))),
    ...seeds.map(s => { const r = S.runs.find(r => r.seed === s) || {}; const p = pending.get(s);
      const st = p && p !== 'done' && p !== 'skipped' ? p : r.status || (p ? 'done' : 'none');
      const why = st === 'interrupted' ? ` (${r.progress ? r.progress + '단계에서 ' : ''}${r.last_write || ''} 멈춤)` : '';
      const prog = s === runningSeed && d.stages ? bar(d.stages.percent, `${Math.round(d.stages.percent)}%`) : st === 'done' ? bar(100, '') : '';
      return h('tr', { class: st === 'interrupted' ? 'interrupted' : '' }, h('td', {}, s), h('td', {}, stLabel(st) + why), h('td', {}, prog), h('td', {}, r.SECONDS || ''), h('td', {}, r.PEAK_GPU_MB || ''),
        h('td', {}, r.tags ? Object.values(r.tags).filter(x => x.px).length : '')); })));
}

// ---- layer order panel (steps 2·3 and 6): drag to reorder, tick several to remove, PSD on/off
function orderPanel(after) {
  const list = ordered();
  const wrap = h('div', { class: 'orderpanel' });
  const head = h('div', { class: 'toolrow' },
    h('b', {}, '레이어 순서 '), h('span', { class: 'muted' }, S.proj.order_manual ? '(직접 정함)' : '(깊이 자동)'),
    S.proj.order_manual ? h('button', { onclick: async () => { await saveSlots({ order_manual: false }); await refreshBuilt([]); after(); } }, '깊이 순서로 되돌리기') : '',
    h('button', { id: 'removeSel', disabled: !S.sel.size, onclick: async () => {
      const names = picked().filter(s => S.sel.has(s.id)).map(s => s.name);
      if (!names.length || !confirm(`레이어 ${names.length}개를 뺄까요? (${names.join(', ')})\n고른 seed가 풀려요. 2·3단계에서 다시 고를 수 있어요.`)) return;
      for (const s of S.proj.slots) if (S.sel.has(s.id)) { s.run = null; delete S.built[s.id]; }
      S.sel.clear(); await saveSlots(); await refreshBuilt([]); after(); } }, `선택한 ${S.sel.size}개 빼기`));
  const tb = h('table', { class: 'layerlist', id: 'layerList' }, h('tr', {},
    h('th', { title: '여러 개 골라 한꺼번에 빼기' }, h('input', { type: 'checkbox', id: 'selAll', checked: !!S.sel.size && S.sel.size === list.length, onchange: e => { S.sel = new Set(e.target.checked ? list.map(s => s.id) : []); after(); } })),
    h('th', {}, ''), h('th', {}, '앞 ↑  레이어  ↓ 뒤'), h('th', { title: 'PSD에는 넣되 처음엔 꺼 둬요 (예: 나중에 바꿔 낄 표정, 가려진 목). 합성·검사에서도 빠져요.' }, 'PSD에서 끄기')));
  list.forEach((s, i) => {
    const tr = h('tr', { class: (s.id === S.cur && S.tab === 'touch' ? 'cur ' : '') + (s.hidden ? 'off' : ''), 'data-id': s.id, draggable: 'true' },
      h('td', {}, h('input', { type: 'checkbox', class: 'selbox', checked: S.sel.has(s.id), onchange: e => { e.target.checked ? S.sel.add(s.id) : S.sel.delete(s.id); const b = $('#removeSel'); b.disabled = !S.sel.size; b.textContent = `선택한 ${S.sel.size}개 빼기`; } })),
      h('td', { class: 'grip', title: '끌어서 순서 바꾸기' }, '☰'),
      h('td', {}, h('a', { href: '#', class: 'nm', title: s.name, onclick: e => { e.preventDefault(); if (S.tab === 'touch') { S.cur = s.id; render(); } else { S.focus = S.focus === s.id ? null : s.id; after(); } } }, `${String(i).padStart(2, '0')} ${s.name}`),
        s.needs_split ? h('span', { class: 'badge' }, '분리 필요') : '', s.erase ? h('span', { class: 'badge' }, '지움') : '', s.png ? h('span', { class: 'badge info' }, '손질됨') : '',
        coverBadge(s), h('span', { class: 'muted small' }, ` ${s.run}${s.split ? ' ' + s.split : ''}`)),
      h('td', {}, h('input', { type: 'checkbox', class: 'hidebox', checked: !!s.hidden, onchange: async e => { s.hidden = e.target.checked; await saveSlots(); await refreshBuilt([]); after(); } })));
    tr.addEventListener('dragstart', e => { S.drag = s.id; tr.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', s.id); });
    tr.addEventListener('dragend', () => tr.classList.remove('dragging'));
    tr.addEventListener('dragover', e => { e.preventDefault(); const r = tr.getBoundingClientRect(); const below = e.clientY > r.top + r.height / 2; tr.classList.toggle('dropbelow', below); tr.classList.toggle('dropabove', !below); });
    tr.addEventListener('dragleave', () => tr.classList.remove('dropabove', 'dropbelow'));
    tr.addEventListener('drop', async e => { e.preventDefault(); const below = tr.classList.contains('dropbelow'); tr.classList.remove('dropabove', 'dropbelow');
      const from = S.drag || e.dataTransfer.getData('text/plain'); S.drag = null; if (from && from !== s.id) await moveTo(from, s.id, below, after); });
    tb.append(tr);
  });
  wrap.append(head, h('p', { class: 'muted small' }, '☰를 끌어 위아래로 옮겨요 (위 = 앞). 이름을 누르면 ' + (S.tab === 'touch' ? '그 레이어를 손질해요.' : '그 레이어만 진하게 보여요.')), h('div', { class: 'keepscroll ordscroll', id: 'ordScroll' }, tb));
  return wrap;
}
async function moveTo(fromId, toId, below, after) {
  const list = ordered(); const a = list.find(s => s.id === fromId);
  const rest = list.filter(s => s.id !== fromId); let j = rest.findIndex(s => s.id === toId); if (below) j += 1;
  rest.splice(j, 0, a);
  S.proj.slots = [...rest, ...S.proj.slots.filter(x => !x.run)];
  await saveSlots({ order_manual: true }); await refreshBuilt([]); after();
}

// ---- 2·3. pick (dress-up)
function renderPick(m) {
  m.append(quick('pick', '2·3. 레이어 고르기 (옷 갈아입히기)', [
    '표의 한 줄이 레이어 하나예요. 줄마다 마음에 드는 seed의 칸을 누르면 오른쪽 <b>합성</b>에 바로 쌓여요. <b>안 씀</b>을 누르면 빠져요.',
    'seed가 많으면 표를 <b>옆으로 스크롤</b>하세요. 레이어 이름 칸은 고정돼 있어요.',
    '오른쪽 위 버튼으로 <b>합성 / 원본 / 반반</b>을 바꿔요. 반반은 슬라이더로 빨간 선을 옮겨 원본과 맞대 봐요. <b>+ − 맞춤</b> 또는 Ctrl+휠로 확대해요.',
    '오른쪽 아래 <b>레이어 순서</b>에서 ☰를 끌어 앞뒤를 바꿔요. 이름을 누르면 그 레이어만 진하게 보여요.',
    '<b>분리 필요</b>: 나중에 6단계에서 나눌 레이어라고 표시만 해 둬요. <b>+칸</b>: 같은 태그로 칸을 하나 더 만들어 다른 seed에서 또 가져와요.'], FLOW));
  const runs = doneRuns();
  if (!runs.length) { m.append(h('p', {}, '완료된 seed가 없어요. 1단계에서 생성하세요.')); return; }
  if (!S.proj.slots.length) { m.append(h('button', { onclick: async () => { S.proj = await api('/api/init_slots', { name: S.name }); render(); } }, '레이어 칸 만들기')); return; }
  const table = h('table', { id: 'pickGrid' }, h('tr', {}, h('th', { class: 'stick' }, '레이어'), h('th', { class: 'stick2' }, '안 씀'), ...runs.map(r => h('th', {}, r.run))));
  for (const s of S.proj.slots) {
    const ub = squareBox(unionBox(runs.map(r => r.tags[s.tag] && r.tags[s.tag].bbox)));
    const tr = h('tr', { class: S.focus === s.id ? 'focus' : '', 'data-id': s.id },
      h('td', { class: 'stick', style: 'text-align:left;white-space:nowrap' },
        h('a', { href: '#', class: 'nm', title: s.name, onclick: e => { e.preventDefault(); S.focus = S.focus === s.id ? null : s.id; $$('#pickGrid tr[data-id]').forEach(x => x.classList.toggle('focus', x.dataset.id === S.focus)); drawPick(); } }, s.name),
        s.name !== s.tag ? h('span', { class: 'muted' }, ` (${s.tag})`) : '', s.png ? h('span', { class: 'badge info' }, '손질됨') : '', h('br'),
        h('label', { class: 'px', title: '6단계에서 나눌 레이어라고 표시만 해 둬요' }, h('input', { type: 'checkbox', checked: !!s.needs_split, onchange: async e => { s.needs_split = e.target.checked; await saveSlots(); } }), '분리 필요'), ' ',
        h('button', { class: 'px', title: '같은 태그로 레이어 칸을 하나 더 (다른 seed에서 또 가져오기, 좌우로 나누기 등)', onclick: async () => { S.proj.slots.splice(S.proj.slots.indexOf(s) + 1, 0, { tag: s.tag, name: s.tag, keep_rgb: true }); await saveSlots(); render(); } }, '+칸')),
      h('td', { class: 'stick2' }, h('div', { class: 'cell none' + (s.run ? '' : ' sel'), onclick: () => pickCell(s, null) }, h('div', { style: 'width:72px;height:72px;line-height:72px', class: 'muted' }, '—'))));
    for (const r of runs) {
      const t = r.tags[s.tag];
      if (!t || !t.px) { tr.append(h('td', {}, h('span', { class: 'px zero' }, '0px'))); continue; }
      tr.append(h('td', {}, h('div', { class: 'cell checker' + (s.run === r.run ? ' sel' : ''), 'data-run': r.run, title: `${r.run} ${s.tag}`, onclick: () => pickCell(s, r.run) },
        h('img', { src: thumbUrl('/file?p=' + t.file, ub, 72), loading: 'lazy' })), h('div', { class: 'px' }, t.px.toLocaleString() + 'px')));
    }
    table.append(tr);
  }
  const v = viewer('pickCanvas', PAGE, PAGE, { label: '미리보기', vh: 0.6 });
  const right = h('div', { class: 'side' },
    h('div', { class: 'toolrow' }, seg('pickView', [['comp', '고른 레이어 합성'], ['src', '원본'], ['both', '반반']], S.pickView, x => { S.pickView = x; $('#pickSplitWrap').classList.toggle('hidden', x !== 'both'); drawPick(); }),
      h('span', { id: 'pickCount', class: 'muted' })),
    splitSlider('pickSplit', () => S.pickSplit, x => { S.pickSplit = x; }, () => drawPick()), v.el, h('div', { id: 'pickOrder' }));
  m.append(h('div', { class: 'split2' },
    h('div', { class: 'gridwrap keepscroll', id: 'pickWrap' }, table), right));
  $('#pickSplitWrap').classList.toggle('hidden', S.pickView !== 'both');
  requestAnimationFrame(() => { const w = $('#pickGrid th.stick'); if (w) $$('#pickGrid .stick2').forEach(e => { e.style.left = w.offsetWidth + 'px'; }); });
  renderPickOrder();
  drawPick();
}
function renderPickOrder() { const o = $('#pickOrder'); if (o) o.replaceChildren(orderPanel(() => { renderPickOrder(); drawPick(); })); }
// pick in place: no full redraw of the page (the table keeps its scroll, nothing flickers)
async function pickCell(s, run) {
  s.run = run || null;
  const tr = $(`#pickGrid tr[data-id="${s.id}"]`);
  if (tr) $$('.cell', tr).forEach(c => c.classList.toggle('sel', run ? c.dataset.run === run : c.classList.contains('none')));
  await saveSlots();
  if (run) await refreshBuilt([s.id]); else { delete S.built[s.id]; await refreshBuilt([]); }
  renderPickOrder(); drawPick();
}
async function drawPick() {
  const cv = $('#pickCanvas'); if (!cv) return;
  const ctx = cv.getContext('2d');
  $('#pickCount').textContent = ` 고른 레이어 ${picked().length}개`;
  if (S.pickView === 'src') { ctx.clearRect(0, 0, PAGE, PAGE); ctx.drawImage(await loadImg(S.srcImg), 0, 0, PAGE, PAGE); return; }
  const comp = document.createElement('canvas'); comp.width = comp.height = PAGE;
  await drawComposite(comp, { focus: S.focus });
  if (S.pickView === 'both') await drawSplit(ctx, PAGE, PAGE, comp, S.pickSplit);
  else { ctx.clearRect(0, 0, PAGE, PAGE); ctx.drawImage(comp, 0, 0); }
}

// ---- 4. compare with the original
function renderCompare(m) {
  m.append(quick('compare', '4. 원본 비교', [
    '위 버튼으로 보는 방법을 골라요: <b>나란히</b>(왼쪽 원본), <b>겹치기</b>(투명도 슬라이더), <b>반반</b>(빨간 선을 슬라이더로), <b>차이 표시</b>.',
    '차이 표시: <span style="color:#e00">빨강</span> = 원본에 있는데 빠짐, <span style="color:#06e">파랑</span> = 원본 밖으로 넘침, <span style="color:#b90">노랑</span> = 색 차이.',
    '빨강이 많으면 2·3단계에서 다른 seed를 고르거나 6단계에서 순서를 바꿔요. <b>정밀 검사</b>는 확정과 같은 방식(색 방식 포함)으로 합쳐서 확인해요.'], FLOW));
  if (!picked().length) { m.append(h('p', {}, '2·3단계에서 레이어를 먼저 고르세요.')); return; }
  const v = viewer('cmpCanvas', 2 * PAGE, PAGE, { label: '비교', vh: 0.7 });
  m.append(coverWarning(), h('div', { class: 'box' },
    h('div', { class: 'toolrow' }, seg('cmpMode', [['side', '나란히'], ['overlay', '겹치기'], ['split', '반반'], ['diff', '차이 표시']], S.cmpMode, x => { S.cmpMode = x; cmpTools(); drawCompare(); }),
      h('label', { id: 'cmpOpWrap', class: 'slider' }, '겹치기 투명도 ', h('input', { type: 'range', id: 'cmpOp', min: 0, max: 100, value: S.cmpOp, oninput: e => { S.cmpOp = +e.target.value; drawCompare(); } })),
      splitSlider('cmpSplit', () => S.cmpSplit, x => { S.cmpSplit = x; }, () => drawCompare()),
      h('span', { id: 'cmpStat', class: 'muted' })), v.el,
    h('p', { class: 'muted' }, '페이지 미리보기는 생성 색(B) 그대로 비교한 거예요. 레이어별 색 방식까지 넣은 결과는 아래 정밀 검사로 봐요.')),
    h('div', { class: 'box' }, h('h3', {}, '정밀 검사 (mix_layers.py, 레이어별 색 방식 반영)'),
      h('button', { onclick: () => startJob('/api/mix', { name: S.name, kind: 'preview' }) }, '정밀 검사 실행'), ' ', resultView('preview', ['check'])));
  cmpTools(); drawCompare();
}
function cmpTools() { $('#cmpOpWrap').classList.toggle('hidden', S.cmpMode !== 'overlay'); $('#cmpSplitWrap').classList.toggle('hidden', S.cmpMode !== 'split'); }
async function drawCompare() {
  const cv = $('#cmpCanvas'); if (!cv) return;
  const mode = S.cmpMode, ctx = cv.getContext('2d');
  const comp = document.createElement('canvas'); comp.width = comp.height = PAGE; await drawComposite(comp);
  const src = await loadImg(S.srcImg);
  const size = (w, hh) => { if (cv.width !== w || cv.height !== hh) { cv.width = w; cv.height = hh; cv.dispatchEvent(new Event('refit')); } };
  if (mode === 'side') { size(2 * PAGE, PAGE); ctx.clearRect(0, 0, cv.width, cv.height); ctx.drawImage(src, 0, 0, PAGE, PAGE); ctx.drawImage(comp, PAGE, 0); $('#cmpStat').textContent = ' 왼쪽 원본 · 오른쪽 합성'; return; }
  size(PAGE, PAGE); ctx.clearRect(0, 0, PAGE, PAGE);
  if (mode === 'overlay') { ctx.drawImage(src, 0, 0, PAGE, PAGE); ctx.globalAlpha = S.cmpOp / 100; ctx.drawImage(comp, 0, 0); ctx.globalAlpha = 1; $('#cmpStat').textContent = ` 합성 ${S.cmpOp}%`; return; }
  if (mode === 'split') { await drawSplit(ctx, PAGE, PAGE, comp, S.cmpSplit); $('#cmpStat').textContent = ' 빨간 선 왼쪽 원본 · 오른쪽 합성'; return; }
  const sc = document.createElement('canvas'); sc.width = sc.height = PAGE; const sx = sc.getContext('2d'); sx.drawImage(src, 0, 0, PAGE, PAGE);
  const a = sx.getImageData(0, 0, PAGE, PAGE).data, b = comp.getContext('2d').getImageData(0, 0, PAGE, PAGE).data;
  const out = sx.createImageData(PAGE, PAGE), o = out.data; let miss = 0, extra = 0, diff = 0;
  for (let i = 0; i < a.length; i += 4) {
    const sa = a[i + 3] > 15, ca = b[i + 3] > 15; const g = (a[i] + a[i + 1] + a[i + 2]) / 3 * 0.25 + 190;
    let c = sa || ca ? [g, g, g] : [255, 255, 255];
    if (sa && !ca) { c = [230, 0, 0]; miss++; } else if (ca && !sa) { c = [0, 90, 230]; extra++; }
    else if (sa && Math.max(Math.abs(a[i] - b[i]), Math.abs(a[i + 1] - b[i + 1]), Math.abs(a[i + 2] - b[i + 2])) > 40) { c = [240, 200, 0]; diff++; }
    o[i] = c[0]; o[i + 1] = c[1]; o[i + 2] = c[2]; o[i + 3] = 255;
  }
  ctx.putImageData(out, 0, 0);
  $('#cmpStat').textContent = ` 빠짐 ${miss.toLocaleString()}px · 넘침 ${extra.toLocaleString()}px · 색 차이 ${diff.toLocaleString()}px`;
  cv.dataset.miss = miss; cv.dataset.extra = extra;
}
function resultView(kind, keys) {
  const r = S.results[kind]; const d = h('div', { id: 'res_' + kind });
  if (!r) { d.append(h('span', { class: 'muted' }, '아직 결과가 없어요.')); loadResult(kind); return d; }
  fillResult(d, r, keys); return d;
}
async function loadResult(kind) {
  if (S.loading === kind) return; S.loading = kind;
  const r = await api(`/api/mix_result?name=${encodeURIComponent(S.name)}&kind=${kind}`).catch(() => null);
  S.loading = null;
  if (r && (kind !== 'ab' || COLORS.every(c => r[c]))) { S.results[kind] = r; render(); }
}
function fillResult(d, r, keys) {
  d.replaceChildren(h('p', {}, `PSNR ${r.psnr} dB · 빠짐 ${r.missing_px}px · 넘침 ${r.extra_px}px · 폴더 `, h('code', {}, r.dir)),
    ...keys.filter(k => r[k]).map(k => h('div', {}, h('img', { class: 'full', src: r[k] }))));
}

// ---- 5. colour
const COLORS = ['A', 'Am', 'B', 'Bm'];
const COLOR_LABEL = { A: 'A 원본 색', Am: 'A + 색 맞춤', B: 'B 생성 색', Bm: 'B + 색 맞춤' };
const colorOf = s => (s.keep_rgb === false ? 'A' : 'B') + (s.color_match ? 'm' : '');
const A_FIRST = ['mouth'];
function renderColor(m) {
  m.append(quick('color', '5. 색 방식', [
    '<b>색 미리보기 만들기</b>를 눌러요 (4가지 방식으로 합쳐 봐요, 1~2분).',
    '줄마다 4칸 중 마음에 드는 칸을 누르면 그 방식이 골라지고, 오른쪽 <b>합성</b>에 바로 반영돼요.',
    '<b>A 원본 색</b>: 보이는 곳에 원본 색을 그대로 써요. 합성이 원본과 가장 비슷하지만 옆 레이어의 선이 묻을 수 있어요. <b>입은 A를 권해요.</b>',
    '<b>B 생성 색</b>: 생성된 색 그대로라 레이어가 깨끗해요. 반투명 가장자리의 회색 테두리는 <b>B 가장자리 고치기</b>(기본 켬)로 없애요.',
    '<b>+ 색 맞춤</b>: 레이어 전체(가려진 곳 포함)를 원본과 비교해 색상·채도·밝기(HSV)를 맞춰요. 가려진 곳 색이 빠져 보일 때 써요.'], FLOW));
  if (!picked().length) { m.append(h('p', {}, '2·3단계에서 레이어를 먼저 고르세요.')); return; }
  const r = S.results.ab;
  m.append(h('div', { class: 'box' },
    h('div', { class: 'toolrow' }, h('button', { id: 'abGo', class: 'primary', onclick: () => startJob('/api/mix', { name: S.name, kind: 'ab' }) }, r ? '색 미리보기 다시 만들기' : '색 미리보기 만들기 (4가지)'),
      '모두 ', ...COLORS.map(c => h('button', { onclick: () => setAllColor(c) }, COLOR_LABEL[c])),
      h('button', { onclick: () => setAllColor('rec') }, '권장 (입 A, 나머지 B)')),
    h('div', { class: 'toolrow' },
      h('label', {}, h('input', { type: 'checkbox', id: 'edgeFix', checked: S.proj.edge_fix !== false, onchange: async e => { await saveSlots({ edge_fix: e.target.checked }); await refreshBuilt(); msg('바꿨어요. 색 미리보기를 다시 만들면 반영돼요.', true); } }), ' B 가장자리 고치기 (반투명 테두리를 원본 색으로, 회색 테두리 없앰)'),
      ' 색 복사 기준 rgb_thr ', h('input', { type: 'number', value: S.proj.rgb_thr, min: 0, max: 999, onchange: async e => { await saveSlots({ rgb_thr: +e.target.value }); } }),
      h('span', { class: 'muted' }, ' (A일 때 원본과 색 차이가 이보다 크면 복사 안 함, 999 = 항상)'))));
  if (!r) { m.append(h('p', { class: 'muted' }, '색 미리보기를 만들면 레이어마다 4가지가 나란히 보여요.')); loadResult('ab'); return; }
  const byName = (c, n) => r[c] && r[c].layers.find(x => x.name === n);
  const t = h('table', { id: 'abTable' }, h('tr', {}, h('th', {}, '레이어'), ...COLORS.map(c => h('th', {}, COLOR_LABEL[c]))));
  for (const s of ordered()) {
    const b = S.built[s.id]; const box = b && squareBox(b.bbox, 6);
    const tr = h('tr', { 'data-id': s.id, class: S.focus === s.id ? 'focus' : '' }, h('td', { style: 'text-align:left' },
      h('a', { href: '#', class: 'nm', title: s.name, onclick: e => { e.preventDefault(); S.focus = S.focus === s.id ? null : s.id; $$('#abTable tr[data-id]').forEach(x => x.classList.toggle('focus', x.dataset.id === S.focus)); drawColor(); } }, s.name),
      A_FIRST.includes(s.tag) ? h('div', { class: 'rec' }, 'A 권장: 입은 작아서 생성 색이 어긋나기 쉬워요') : ''));
    for (const c of COLORS) {
      const f = byName(c, s.name);
      tr.append(h('td', {}, f ? h('div', { class: 'cell ab checker' + (colorOf(s) === c ? ' sel' : ''), 'data-c': c, onclick: () => pickColor(s, c) },
        h('img', { src: thumbUrl(f.file, box, 150), style: 'width:150px;height:150px;object-fit:contain' })) : h('span', { class: 'muted' }, '(다시 만들기 필요)')));
    }
    t.append(tr);
  }
  const v = viewer('colorCanvas', PAGE, PAGE, { label: '고른 색 방식으로 합성', vh: 0.62 });
  m.append(h('div', { class: 'split2' }, h('div', { class: 'gridwrap keepscroll', id: 'abWrap' },
    h('p', {}, COLORS.map(c => `${COLOR_LABEL[c]} PSNR ${r[c].psnr}dB`).join(' · ')), t),
    h('div', { class: 'side' }, h('div', { class: 'toolrow' }, seg('colorView', [['comp', '합성'], ['src', '원본'], ['both', '반반']], S.colorView, x => { S.colorView = x; $('#colorSplitWrap').classList.toggle('hidden', x !== 'both'); drawColor(); })),
      splitSlider('colorSplit', () => S.colorSplit, x => { S.colorSplit = x; }, () => drawColor()), v.el)));
  $('#colorSplitWrap').classList.toggle('hidden', S.colorView !== 'both');
  drawColor();
}
async function pickColor(s, c) {
  s.keep_rgb = c[0] === 'B'; s.color_match = c.endsWith('m');
  const tr = $(`#abTable tr[data-id="${s.id}"]`); if (tr) $$('.cell.ab', tr).forEach(x => x.classList.toggle('sel', x.dataset.c === c));
  await saveSlots(); drawColor();
}
async function drawColor() {
  const cv = $('#colorCanvas'); if (!cv || !S.results.ab) return; const ctx = cv.getContext('2d'); const r = S.results.ab;
  if (S.colorView === 'src') { ctx.clearRect(0, 0, PAGE, PAGE); ctx.drawImage(await loadImg(S.srcImg), 0, 0); return; }
  const files = {};
  for (const s of picked()) { const f = r[colorOf(s)] && r[colorOf(s)].layers.find(x => x.name === s.name); files[s.id] = f ? f.file : S.built[s.id] && S.built[s.id].url; }
  const comp = document.createElement('canvas'); comp.width = comp.height = PAGE; await drawComposite(comp, { files, focus: S.focus });
  if (S.colorView === 'both') await drawSplit(ctx, PAGE, PAGE, comp, S.colorSplit); else { ctx.clearRect(0, 0, PAGE, PAGE); ctx.drawImage(comp, 0, 0); }
}
async function setAllColor(c) {
  S.proj.slots.forEach(s => { const x = c === 'rec' ? (A_FIRST.includes(s.tag) ? 'A' : 'B') : c; s.keep_rgb = x[0] === 'B'; s.color_match = x.endsWith('m'); });
  await saveSlots(); render();
}

// ---- 6. touch-up
const COVER_WARN = 95;  // percent. Eye whites (~80%) and a back of the head behind twin tails (~90%) are covered by design
function coverBadge(s) {
  const c = (S.covered || {})[s.id];
  return c >= COVER_WARN && !s.hidden ? h('span', { class: 'badge warn', title: '앞 레이어에 거의 다 가려져서 합성에 안 보여요. 끌어서 앞으로 옮기거나 빼세요.' }, `가려짐 ${Math.round(c)}%`) : '';
}
function coverWarning() {
  const bad = ordered().filter(s => !s.hidden && (S.covered || {})[s.id] >= COVER_WARN);
  return bad.length ? h('p', { class: 'warnline', id: 'coverWarn' }, `주의: 앞 레이어에 거의 다 가려져 합성에 안 보이는 레이어 — ${bad.map(s => `${s.name} ${Math.round(S.covered[s.id])}%`).join(', ')}. 레이어 순서에서 끌어 앞으로 옮기거나 빼세요.`) : '';
}
let ED = { brush: 24, brushMode: 'erase', points: [], mask: null, dirty: false, undo: [] };
function form(s, k, d) { S.form = S.form || {}; const f = S.form[s.id] = S.form[s.id] || {}; return f[k] !== undefined ? f[k] : d; }
function keep(s, k) { return e => { S.form[s.id][k] = e.target.type === 'checkbox' ? e.target.checked : e.target.value; }; }
function renderTouch(m) {
  m.append(quick('touch', '6. 손질', [
    '왼쪽 <b>레이어 순서</b>에서 레이어 이름을 눌러 고르고, ☰를 끌어 앞뒤를 바꿔요. 여러 개를 체크해 한꺼번에 뺄 수 있어요.',
    '<b>PSD에서 끄기</b>: PSD에는 넣되 처음엔 꺼 둬요(예: 바꿔 낄 표정, 가려진 목). 합성·검사에서도 빠져요.',
    '오른쪽 위에서 보기를 골라요: <b>이 레이어만 / 다른 레이어 흐리게 / 전체 합성</b>, 배경(체크무늬·흰색·검정·초록·원본), <b>반투명 진하게</b>(희미한 픽셀 찾기).',
    '도구 탭: <b>지우기</b>(붓으로 칠해 지움) · <b>나누기</b>(선·좌우·글로) · <b>가려진 부분 그리기</b>(앞 레이어에 가려진 곳을 새로 그림, 범위를 붓으로 좁힐 수 있음) · <b>칠한 곳 다시 그리기</b>(붓으로 칠한 곳을 AI로 다시 그리거나, <b>원본에서 가져오기</b>로 원본 픽셀을 그대로 복사 — 작은 타투·숫자처럼 모델이 못 그리는 것).',
    '잘못됐으면 편집 창 위 <b>↺ 이 레이어 손질 초기화</b>(지운 곳·적용한 그림·나누기 지우기) 또는 <b>↺ 나누기 전으로</b>(조각을 다시 한 장으로).',
    '확대는 <b>+ −</b> 또는 Ctrl+휠, 이동은 Space를 누른 채 끌기.'], FLOW));
  if (!picked().length) { m.append(h('p', {}, '2·3단계에서 레이어를 먼저 고르세요.')); return; }
  const list = ordered();
  if (!S.cur || !list.find(s => s.id === S.cur)) S.cur = list[0].id;
  const cur = list.find(s => s.id === S.cur);
  m.append(coverWarning(), h('div', { class: 'touchgrid' }, h('div', { class: 'touchleft' }, orderPanel(() => render())), editor(cur, list)));
  if (S.tool === 'amodal') updateCover(cur); else drawEditor();
}
function editor(s, list) {
  form(s, '_', null);
  const b = S.built[s.id] || {};
  ED = { ...ED, points: [], dirty: false, mask: null, undo: [], pieces: null, cover: null };
  const v = viewer('edCanvas', PAGE, PAGE, { vh: 0.7 });
  const cv = v.cv;
  cv.addEventListener('mousedown', edDown); cv.addEventListener('mousemove', edMove); cv.addEventListener('mouseleave', () => { ED.hover = null; drawEditor(); });
  window.onmouseup = () => { const was = ED.down; ED.down = false; ED.last = null; if (was && S.tool === 'amodal') updateCover(s); if (was && S.tool === 'inpaint') paintedPx(); };
  const tools = [['erase', '지우기'], ['split', '나누기'], ['amodal', '가려진 부분 그리기'], ['inpaint', '칠한 곳 다시 그리기']];
  return h('div', { id: 'editor' },
    h('div', { class: 'box' }, h('h3', { class: 'nmh' }, `${s.name}`), h('div', { class: 'toolrow' },
      '이름 ', h('input', { value: s.name, id: 'edName', onchange: async e => { s.name = e.target.value; await saveSlots(); render(); } }),
      h('span', { class: 'muted', id: 'edInfo' }, `${s.run} · ${s.tag} · ${(b.px || 0).toLocaleString()}px · 깊이 ${b.depth ?? '?'}`),
      h('button', { id: 'edReset', title: '지운 곳·적용한 그림·나누기를 지우고 원래 seed 레이어로', disabled: !touched(s).length, onclick: () => resetTouch(s) }, '↺ 이 레이어 손질 초기화'),
      s.group && s.from_slot ? h('button', { id: 'edUnsplit', title: '같이 나뉜 조각을 모두 합쳐 나누기 전 한 장으로', onclick: () => unsplitSlot(s) }, `↺ 나누기 전으로 (${S.proj.slots.filter(x => x.group === s.group).length}조각 → ${s.from_slot.name})`) : ''),
      h('div', { class: 'toolrow' }, '보기 ', seg('edView', [['solo', '이 레이어만'], ['dim', '다른 레이어 흐리게'], ['all', '전체 합성']], S.edView, x => { S.edView = x; S.edCache = null; drawEditor(); }),
        '배경 ', seg('edBg', [['checker', '체크무늬'], ['white', '흰색'], ['black', '검정'], ['green', '초록'], ['src', '원본']], S.edBg, x => { S.edBg = x; drawEditor(); }),
        h('label', { title: '반투명 픽셀도 진하게 보여 줘요 (희끄무레한 찌꺼기 찾기)' }, h('input', { type: 'checkbox', id: 'edSolid', checked: S.edSolid, onchange: e => { S.edSolid = e.target.checked; drawEditor(); } }), ' 반투명 진하게')),
      h('div', { class: 'tooltabs' }, seg('edTool', tools, S.tool, x => { S.tool = x; ED.points = []; ED.pieces = null; $$('.toolpane').forEach(p => p.classList.toggle('hidden', p.dataset.tool !== x)); updateCover(s); drawEditor(); })),
      h('div', { class: 'edbody' }, v.el, h('div', { class: 'toolpanes' },
        erasePane(s), splitPane(s, b), amodalPane(s, list), inpaintPane(s)))));
}
function erasePane(s) {
  return h('div', { class: 'toolpane' + (S.tool === 'erase' ? '' : ' hidden'), 'data-tool': 'erase' },
    h('ol', { class: 'steps' }, h('li', {}, '붓으로 지울 곳을 칠해요 (빨갛게 보여요).'), h('li', {}, '잘못 칠했으면 되살리기 붓이나 되돌리기.'), h('li', {}, h('b', {}, '지운 곳 저장'), '을 눌러야 반영돼요.')),
    ...brushControls('erase', 'ed', ['지우기 붓', '되살리기 붓'], '모두 되살리기'),
    h('div', { class: 'toolrow' }, h('button', { id: 'edSaveMask', class: 'primary', onclick: () => saveMask(s) }, '지운 곳 저장')));
}
function splitPane(s, b) {
  const cut = S.results['cut:' + s.id], sp = S.results['split:' + s.id];
  return h('div', { class: 'toolpane' + (S.tool === 'split' ? '' : ' hidden'), 'data-tool': 'split' },
    h('div', { class: 'sub' }, h('h4', {}, '① 선으로 자르기'),
      h('ol', { class: 'steps' }, h('li', {}, '그림을 클릭해 자를 곳을 따라 점을 찍어요. 점이 선으로 이어져요(파란 선).'),
        h('li', {}, '선의 처음과 끝은 레이어 바깥까지 나가게 해요. 그래야 레이어가 끊겨요.'),
        h('li', {}, h('b', {}, '조각 미리보기'), ': 선으로 나뉜 조각이 색깔별로 보여요. 마음에 들면 ', h('b', {}, '조각 적용'), '.')),
      h('div', { class: 'toolrow' }, h('span', { id: 'edPts', class: 'muted' }, '찍은 점 0개'),
        h('button', { id: 'edUndoPt', onclick: () => { ED.points.pop(); ED.pieces = null; drawEditor(); } }, '마지막 점 취소'),
        h('button', { id: 'edClearPts', onclick: () => { ED.points = []; ED.pieces = null; drawEditor(); } }, '선 지우고 다시'),
        h('button', { id: 'edCut', class: 'primary', onclick: () => doCut(s) }, '조각 미리보기')),
      cut ? piecesView(s, cut, 'cut') : ''),
    h('div', { class: 'sub' }, h('h4', {}, '② 떨어진 조각 나누기 (좌우·위아래)'),
      h('p', { class: 'muted' }, '서로 붙어 있지 않은 덩어리(다리 두 짝 등)를 위치로 골라요.'),
      h('div', { class: 'toolrow' }, seg('edSplit', [['', '나누지 않음'], ['left', '왼쪽만'], ['right', '오른쪽만'], ['top', '위만'], ['bottom', '아래만']], s.split || '', async x => { if (x) s.split = x; else delete s.split; await saveSlots(); await refreshBuilt([s.id]); render(); })),
      h('div', { class: 'toolrow' }, h('label', {}, h('input', { type: 'checkbox', checked: !!s.split_cut, onchange: async e => { s.split_cut = e.target.checked; await saveSlots(); await refreshBuilt([s.id]); render(); } }), ' 붙어 있으면 가운데서 자르기 (좌우만)')),
      h('button', { id: 'edLR', onclick: () => splitLR(s) }, '왼쪽/오른쪽 두 레이어로 한 번에')),
    h('div', { class: 'sub' }, h('h4', {}, '③ 글로 나누기 (text_layers, GPU)'),
      h('p', { class: 'muted' }, '한 줄에 하나씩 "이름=설명"(영어), 앞에 있는 부위부터. 같은 설명이 여럿이면 @left/@right, 나머지 전부는 *. 처음 실행하면 모델(약 3.7GB)을 받아요.'),
      h('textarea', { id: 'edParts', rows: 3, oninput: keep(s, 'parts') }, form(s, 'parts', `${s.name}_a=twin tail@left\n${s.name}_b=twin tail@right\n${s.name}_rest=*`)),
      h('button', { id: 'edSplitRun', onclick: () => runSplit(s) }, '글로 나누기 실행'), sp ? piecesView(s, sp, 'split') : ''));
}
function amodalPane(s, list) {
  const am = S.results['amodal:' + s.id];
  const i = list.indexOf(s), mine = S.built[s.id] && S.built[s.id].bbox;
  const others = list.filter(x => x.id !== s.id);
  const suggest = new Set(list.slice(0, i).filter(x => S.built[x.id] && overlap(S.built[x.id].bbox, mine)).map(x => x.id));
  const chosen = form(s, 'fronts', [...suggest]);
  S.form[s.id].fronts = chosen;
  return h('div', { class: 'toolpane' + (S.tool === 'amodal' ? '' : ' hidden'), 'data-tool': 'amodal' },
    h('ol', { class: 'steps' }, h('li', {}, '이 레이어를 가리는 앞 레이어를 골라요. 미리 체크된 건 이 레이어보다 앞에 있고 겹치는 레이어예요. 그림에 ', h('b', { style: 'color:#1a8f3a' }, '초록'), '으로 보이는 곳이 새로 그려질 곳이에요.'),
      h('li', {}, '프롬프트(영어)에 그 부위를 적어요. 예: anime illustration, red hair'),
      h('li', {}, h('b', {}, '그리기 실행'), ' → 후보가 여러 장 나와요(한 장에 1~2분, 처음엔 모델 약 6.5GB를 받아요).'), h('li', {}, '후보를 눌러 고르고 ', h('b', {}, '이 후보 적용'), '. 마음에 안 들면 버리기.')),
    h('div', { id: 'edFronts' }, ...others.map(o => h('label', { class: 'front' + (suggest.has(o.id) ? ' sug' : '') }, h('input', { type: 'checkbox', value: o.id, checked: chosen.includes(o.id), onchange: () => { S.form[s.id].fronts = $$('#edFronts input:checked').map(x => x.value); updateCover(s); } }), ' ' + o.name))),
    h('div', { class: 'sub' }, h('b', {}, '그릴 범위 '), seg('amRange', [['auto', '자동 (가려진 곳 전부)'], ['brush', '붓으로 범위 정하기']], S.amShape ? 'brush' : 'auto',
      x => { S.amShape = x === 'brush'; $('#amBrush').classList.toggle('hidden', !S.amShape); updateCover(s); }),
      h('div', { id: 'amBrush', class: S.amShape ? '' : 'hidden' },
        h('p', { class: 'muted' }, '그림에 붓으로 칠한 곳(노랑) 안에서만 그려요. 초록 = 실제로 그려질 수 있는 곳(가려진 곳 중 칠한 곳). 예: 뒤통수만 채우고 목 쪽으로는 안 그리게.'),
        ...brushControls('amodal', 'am', ['칠하기 붓', '지우기 붓'], '범위 모두 지우기'))),
    h('div', { class: 'toolrow' }, '프롬프트 ', h('input', { id: 'edPrompt', size: 40, value: form(s, 'prompt', 'anime illustration, ' + s.tag), oninput: keep(s, 'prompt') })),
    h('div', { class: 'toolrow' }, '빼고 싶은 것 ', h('input', { id: 'edNeg', size: 40, placeholder: '(비우면 도구 기본값)', value: form(s, 'neg', ''), oninput: keep(s, 'neg') })),
    h('div', { class: 'toolrow' }, '방식 ', h('select', { id: 'edMode2', onchange: keep(s, 'mode') }, h('option', { value: 'key', selected: form(s, 'mode', 'key') === 'key' }, 'key (모양까지 그림)'), h('option', { value: 'hull', selected: form(s, 'mode', 'key') === 'hull' }, 'hull (볼록 껍질, 색 안전)'))),
    seedPicker(s, 'ed'),
    h('div', { class: 'toolrow' }, h('button', { id: 'edAmodal', class: 'primary', onclick: () => runAmodal(s) }, '그리기 실행'), h('span', { id: 'edCoverPx', class: 'muted' })),
    am ? amodalView(s, am, 'amodal') : '');
}
// redraw any painted area of the layer (tools/mask_inpaint.py), not only parts hidden by front layers
function inpaintPane(s) {
  const r = S.results['inpaint:' + s.id], fr = S.results['fromsrc:' + s.id];
  const mode = S.ipMode || 'ai';
  ED.preview = fr ? fr.candidates[0].file : null;
  const showMode = x => { S.ipMode = x; $$('.ipai').forEach(e => e.classList.toggle('hidden', x !== 'ai')); $$('.ipsrc').forEach(e => e.classList.toggle('hidden', x !== 'src')); };
  return h('div', { class: 'toolpane' + (S.tool === 'inpaint' ? '' : ' hidden'), 'data-tool': 'inpaint' },
    h('div', { class: 'toolrow' }, h('b', {}, '방식 '), seg('ipMode', [['ai', 'AI로 다시 그리기'], ['src', '원본에서 가져오기']], mode, showMode)),
    h('ol', { class: 'steps ipai' + (mode === 'ai' ? '' : ' hidden') }, h('li', {}, '다시 그릴 곳을 붓으로 칠해요(파랑). 망가진 손, 찌꺼기, 어색한 경계 등 아무 곳이나 돼요.'),
      h('li', {}, '칠한 곳은 새로 그려져서 불투명해져요. 모델은 이 레이어만 보고(뒤는 흰색) 그려요. "레이어 밖은 그리지 않기"(기본)를 끄면 레이어 바깥 칠한 곳에도 새로 생겨요.'),
      h('li', {}, '프롬프트(영어)에 그릴 것을 적고 ', h('b', {}, '다시 그리기 실행'), ' → 후보가 여러 장 나와요 (한 장에 1~2분, SDXL 인페인팅).'),
      h('li', {}, '후보를 눌러 고르고 ', h('b', {}, '이 후보 적용'), '.')),
    h('ol', { class: 'steps ipsrc' + (mode === 'src' ? '' : ' hidden') }, h('li', {}, '원본 그림에서 그대로 가져올 곳(작은 타투·숫자·로고 등 모델이 못 그리는 것)을 붓으로 칠해요(파랑). 넉넉하게 칠해도 돼요.'),
      h('li', {}, '칠한 곳 중 이 레이어가 있는 픽셀만 원본 색으로 바뀌어요. 레이어 모양(윤곽)은 그대로예요. 모델을 쓰지 않아 바로 돼요.'),
      h('li', {}, h('b', {}, '미리보기'), ' → 그림에 결과가 보여요 → ', h('b', {}, '적용'), ' 또는 버리기. 원본에서 그 자리를 다른 레이어가 덮고 있었다면(예: 머리카락) 그 색도 같이 들어와요.')),
    ...brushControls('inpaint', 'ip', ['칠하기 붓', '지우기 붓'], '칠한 곳 모두 지우기'),
    h('div', { class: 'ipai' + (mode === 'ai' ? '' : ' hidden') },
      h('div', { class: 'toolrow' }, '프롬프트 ', h('input', { id: 'ipPrompt', size: 40, value: form(s, 'ipPrompt', 'anime illustration, ' + s.tag), oninput: keep(s, 'ipPrompt') })),
      h('div', { class: 'toolrow' }, '빼고 싶은 것 ', h('input', { id: 'ipNeg', size: 40, placeholder: '(비우면 도구 기본값)', value: form(s, 'ipNeg', ''), oninput: keep(s, 'ipNeg') })),
      h('div', { class: 'toolrow' }, h('label', { title: '끄면 레이어 바깥을 칠한 곳에도 새로 그려요 (예: 잘린 머리끝 늘이기). 켜 두면 바깥은 그대로예요.' }, h('input', { type: 'checkbox', id: 'ipInside', checked: form(s, 'ipInside', true), onchange: keep(s, 'ipInside') }), ' 레이어 밖은 그리지 않기')),
      seedPicker(s, 'ip'),
      h('div', { class: 'toolrow' }, h('button', { id: 'ipRun', class: 'primary', onclick: () => runInpaint(s) }, '다시 그리기 실행'), h('span', { id: 'ipPx', class: 'muted' })),
      r ? amodalView(s, r, 'inpaint') : ''),
    h('div', { class: 'ipsrc' + (mode === 'src' ? '' : ' hidden') },
      h('div', { class: 'toolrow' }, h('button', { id: 'srcRun', class: 'primary', onclick: () => runFromSrc(s) }, '원본에서 가져오기 미리보기'), h('span', { id: 'srcPx', class: 'muted' })),
      fr ? h('div', { id: 'fromsrcResult' }, h('p', {}, `원본 픽셀 ${fr.px.toLocaleString()}개를 가져왔어요. 그림에 미리보기로 보여요.`),
        h('button', { id: 'srcApply', class: 'apply primary', onclick: async () => {
          S.proj = await api('/api/apply_png', { name: S.name, id: s.id, file: fr.candidates[0].path, despill: null });
          delete S.results['fromsrc:' + s.id]; brushes(s.id).paint = newMask(); ED.preview = null;
          await refreshBuilt([s.id]); msg('원본에서 가져온 픽셀을 적용했어요', true); render(); } }, '적용'),
        h('button', { id: 'srcDrop', onclick: () => { delete S.results['fromsrc:' + s.id]; ED.preview = null; render(); } }, '버리기')) : ''));
}
async function runFromSrc(s) {
  const c = brushes(s.id).paint;
  if (!countPx(c)) { msg('가져올 곳을 붓으로 칠해 주세요'); return; }
  const r = await api('/api/from_src', { name: S.name, id: s.id, mask: maskUrl(c) });
  S.results['fromsrc:' + s.id] = { candidates: [{ path: r.path, file: r.file }], px: r.px };
  render();
}
// ---- brushes: erase mask (지우기), drawing range (가려진 부분 그리기), redraw area (칠한 곳 다시 그리기)
function newMask() { const c = document.createElement('canvas'); c.width = c.height = PAGE; return c; }
function brushes(id) { S.brush = S.brush || {}; return S.brush[id] = S.brush[id] || { shape: newMask(), paint: newMask() }; }
function brushTarget() {
  if (S.tool === 'erase') return ED.mask;
  if (S.tool === 'amodal' && S.amShape) return brushes(S.cur).shape;
  if (S.tool === 'inpaint') return brushes(S.cur).paint;
  return null;
}
const BRUSH_COLOR = { erase: '#f00', amodal: '#fc0', inpaint: '#06f' };
ED.bm = { erase: 'erase', amodal: 'erase', inpaint: 'erase' };  // per tool: 'erase' = paint, 'restore' = rub out
function countPx(c) { const d = c.getContext('2d').getImageData(0, 0, PAGE, PAGE).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; }
function maskUrl(c) {  // white where painted, black elsewhere
  const out = newMask(); const x = out.getContext('2d'); x.fillStyle = '#000'; x.fillRect(0, 0, PAGE, PAGE);
  const m = c.getContext('2d').getImageData(0, 0, PAGE, PAGE); const o = x.getImageData(0, 0, PAGE, PAGE);
  for (let i = 0; i < m.data.length; i += 4) if (m.data[i + 3] > 0) { o.data[i] = o.data[i + 1] = o.data[i + 2] = 255; }
  x.putImageData(o, 0, 0); return out.toDataURL('image/png');
}
function brushControls(tool, p, labels, clearLabel) {
  return [h('div', { class: 'toolrow' }, seg(p + 'BrushMode', [['erase', labels[0]], ['restore', labels[1]]], ED.bm[tool], x => { ED.bm[tool] = x; })),
    h('div', { class: 'toolrow' }, '붓 크기 ', h('input', { type: 'range', id: p + 'Brush', min: 2, max: 160, value: ED.brush, oninput: e => { ED.brush = +e.target.value; } })),
    h('div', { class: 'toolrow' }, h('button', { id: p + 'Undo', onclick: undoBrush }, '되돌리기'),
      h('button', { id: p + 'Clear', onclick: () => { const c = brushTarget(); if (!c) return; pushUndo(); c.getContext('2d').clearRect(0, 0, PAGE, PAGE); ED.dirty = true; afterBrush(); } }, clearLabel))];
}
function afterBrush() { if (S.tool === 'amodal') updateCover(S.proj.slots.find(x => x.id === S.cur)); else { if (S.tool === 'inpaint') paintedPx(); drawEditor(); } }
function undoBrush() {
  const c = brushTarget(); if (!c) return;
  for (let k = ED.undo.length - 1; k >= 0; k--) if (ED.undo[k][0] === c) {
    const [, copy] = ED.undo.splice(k, 1)[0]; const x = c.getContext('2d'); x.clearRect(0, 0, PAGE, PAGE); x.drawImage(copy, 0, 0); ED.dirty = true; afterBrush(); return;
  }
}
function paintedPx() { const t = $('#ipPx'); if (t) t.textContent = ` 칠한 곳 ${countPx(brushes(S.cur).paint).toLocaleString()}px`; }
// the part of this layer that the chosen front layers cover (green on the canvas)
async function updateCover(s) {
  ED.cover = null;
  if (S.tool !== 'amodal' || !s) { drawEditor(); return; }
  const fronts = (S.form[s.id] && S.form[s.id].fronts) || [];
  const N = 512, c = document.createElement('canvas'); c.width = c.height = N; const x = c.getContext('2d');
  const own = document.createElement('canvas'); own.width = own.height = N; own.getContext('2d').drawImage(await loadImg(S.built[s.id].url), 0, 0, N, N);
  for (const id of fronts) if (S.built[id]) x.drawImage(await loadImg(S.built[id].url), 0, 0, N, N);
  const rng = newMask(); rng.width = rng.height = N; if (S.amShape) rng.getContext('2d').drawImage(brushes(s.id).shape, 0, 0, N, N);
  const a = x.getImageData(0, 0, N, N), o = own.getContext('2d').getImageData(0, 0, N, N), g = rng.getContext('2d').getImageData(0, 0, N, N); let n = 0, painted = 0;
  for (let i = 0; i < a.data.length; i += 4) {
    painted += g.data[i + 3] > 0;
    const on = a.data[i + 3] > 15 && o.data[i + 3] > 15 && (!S.amShape || g.data[i + 3] > 0);
    a.data[i] = 30; a.data[i + 1] = 200; a.data[i + 2] = 80; a.data[i + 3] = on ? 150 : 0; n += on;
  }
  x.putImageData(a, 0, 0); ED.cover = c;
  const t = $('#edCoverPx');
  if (t) t.textContent = !fronts.length ? ' 앞 레이어를 골라 주세요' : S.amShape && !painted ? ' 그림에 범위를 칠해 주세요 (노랑)' : ` 새로 그려질 수 있는 곳 약 ${(n * 4).toLocaleString()}px`;
  drawEditor();
}
function solid(img) {  // every pixel with any alpha at full alpha: faint leftovers become visible
  const c = document.createElement('canvas'); c.width = c.height = PAGE; const x = c.getContext('2d'); x.drawImage(img, 0, 0, PAGE, PAGE);
  const d = x.getImageData(0, 0, PAGE, PAGE); for (let i = 3; i < d.data.length; i += 4) if (d.data[i] > 0) d.data[i] = 255; x.putImageData(d, 0, 0); return c;
}
const PIECE_COLORS = ['#e6194b', '#3cb44b', '#4363d8', '#f58231', '#911eb4', '#42d4f4', '#f032e6', '#bfef45'];
async function drawEditor() {
  const cv = $('#edCanvas'); if (!cv) return; const s = S.proj.slots.find(x => x.id === S.cur); const b = s && S.built[s.id]; if (!b) return;
  const ctx = cv.getContext('2d'); ctx.clearRect(0, 0, PAGE, PAGE);
  const bg = { white: '#fff', black: '#000', green: '#0b0' }[S.edBg];
  if (bg) { ctx.fillStyle = bg; ctx.fillRect(0, 0, PAGE, PAGE); }
  if (S.edBg === 'src') { ctx.globalAlpha = 0.5; ctx.drawImage(await loadImg(S.srcImg), 0, 0, PAGE, PAGE); ctx.globalAlpha = 1; }
  const order = ordered().filter(x => !x.hidden || x.id === s.id);
  const key = [S.edView, s.id, ...order.map(x => S.built[x.id] && S.built[x.id].url)].join('|');
  if (S.edView !== 'solo' && (!S.edCache || S.edCache.key !== key)) {  // the other layers, drawn once per change
    const back = document.createElement('canvas'), front = document.createElement('canvas'); back.width = back.height = front.width = front.height = PAGE;
    const i = order.findIndex(x => x.id === s.id);
    const draw = async (c, arr) => { for (const x of [...arr].reverse()) if (S.built[x.id]) c.getContext('2d').drawImage(await loadImg(S.built[x.id].url), 0, 0, PAGE, PAGE); };
    await draw(back, order.slice(i + 1)); await draw(front, order.slice(0, i));
    S.edCache = { key, back, front };
  }
  const own = await loadImg(S.tool === 'inpaint' && ED.preview ? ED.preview : b.url);
  if (S.edView === 'dim') { ctx.globalAlpha = 0.25; ctx.drawImage(S.edCache.back, 0, 0); ctx.drawImage(S.edCache.front, 0, 0); ctx.globalAlpha = 1; ctx.drawImage(S.edSolid ? solid(own) : own, 0, 0, PAGE, PAGE); }
  else if (S.edView === 'all') { ctx.drawImage(S.edCache.back, 0, 0); ctx.drawImage(S.edSolid ? solid(own) : own, 0, 0, PAGE, PAGE); ctx.drawImage(S.edCache.front, 0, 0); }
  else ctx.drawImage(S.edSolid ? solid(own) : own, 0, 0, PAGE, PAGE);
  if (!ED.mask) { ED.mask = document.createElement('canvas'); ED.mask.width = ED.mask.height = PAGE; if (s.erase) { const mi = await loadImg(`/file?p=${encodeURIComponent(S.dir + '/' + s.erase)}&v=${Date.now()}`).catch(() => null); if (mi) { ED.mask.getContext('2d').drawImage(mi, 0, 0); toRed(ED.mask); } } }
  if (S.tool === 'erase') { ctx.globalAlpha = 0.6; ctx.drawImage(ED.mask, 0, 0); ctx.globalAlpha = 1; }
  if (S.tool === 'amodal' && S.amShape) { ctx.globalAlpha = 0.35; ctx.drawImage(tint(brushes(s.id).shape, '#fc0'), 0, 0); ctx.globalAlpha = 1; }
  if (S.tool === 'amodal' && ED.cover) ctx.drawImage(ED.cover, 0, 0, PAGE, PAGE);
  if (S.tool === 'inpaint' && !ED.preview) { ctx.globalAlpha = 0.5; ctx.drawImage(tint(brushes(s.id).paint, '#06f'), 0, 0); ctx.globalAlpha = 1; }
  if (S.tool === 'split' && ED.pieces) {  // cut preview: each piece in its own colour, numbered
    for (const p of ED.pieces) { ctx.drawImage(p.tint, 0, 0); }
    ctx.font = 'bold 28px Malgun Gothic'; ctx.textAlign = 'center';
    ED.pieces.forEach(p => { ctx.fillStyle = '#fff'; ctx.fillRect(p.cx - 18, p.cy - 20, 36, 30); ctx.fillStyle = p.color; ctx.fillText(p.n, p.cx, p.cy + 4); });
  }
  if (S.tool === 'split' && ED.points.length) {
    ctx.strokeStyle = '#06f'; ctx.lineWidth = 4; ctx.beginPath(); ED.points.forEach(([x, y], i) => (i ? ctx.lineTo : ctx.moveTo).call(ctx, x, y)); ctx.stroke();
    ctx.font = '16px Malgun Gothic'; ctx.textAlign = 'left';
    ED.points.forEach(([x, y], i) => { ctx.fillStyle = '#06f'; ctx.beginPath(); ctx.arc(x, y, 7, 0, 7); ctx.fill(); ctx.fillStyle = '#fff'; ctx.fillText(i + 1, x - 4, y + 5); });
  }
  if (brushTarget() && ED.hover) { ctx.strokeStyle = ED.bm[S.tool] === 'erase' ? BRUSH_COLOR[S.tool] : '#0a0'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(ED.hover[0], ED.hover[1], ED.brush / 2, 0, 7); ctx.stroke(); }
  const pt = $('#edPts'); if (pt) pt.textContent = `찍은 점 ${ED.points.length}개` + (ED.points.length === 1 ? ' (1개 더 필요)' : '');
}
function toRed(c) { const x = c.getContext('2d'); const d = x.getImageData(0, 0, c.width, c.height); for (let i = 0; i < d.data.length; i += 4) { const on = d.data[i] > 127; d.data[i] = 255; d.data[i + 1] = 0; d.data[i + 2] = 0; d.data[i + 3] = on ? 255 : 0; } x.putImageData(d, 0, 0); }
function edPos(e) { const r = e.target.getBoundingClientRect(); return [(e.clientX - r.left) / r.width * PAGE, (e.clientY - r.top) / r.height * PAGE]; }
function pushUndo() { const t = brushTarget(); if (!t) return; const c = newMask(); c.getContext('2d').drawImage(t, 0, 0); ED.undo.push([t, c]); if (ED.undo.length > 40) ED.undo.shift(); }
function tint(c, color) { const o = newMask(); const x = o.getContext('2d'); x.drawImage(c, 0, 0); x.globalCompositeOperation = 'source-in'; x.fillStyle = color; x.fillRect(0, 0, PAGE, PAGE); return o; }
function paint(e) {  // a round-capped segment from the last point, so fast strokes stay continuous
  const p = edPos(e), q = ED.last || p, c = brushTarget().getContext('2d');
  c.globalCompositeOperation = ED.bm[S.tool] === 'restore' ? 'destination-out' : 'source-over';
  c.strokeStyle = BRUSH_COLOR[S.tool]; c.lineWidth = ED.brush; c.lineCap = 'round'; c.beginPath(); c.moveTo(q[0], q[1]); c.lineTo(p[0], p[1]); c.stroke();
  c.globalCompositeOperation = 'source-over';
  ED.last = p; ED.dirty = true;
}
function edDown(e) {
  if (e.button !== 0 || S.space) return;
  if (brushTarget()) { pushUndo(); ED.down = true; ED.last = null; paint(e); drawEditor(); }
  else if (S.tool === 'split') { ED.points.push(edPos(e).map(Math.round)); ED.pieces = null; drawEditor(); }
}
function edMove(e) { ED.hover = edPos(e); const t = brushTarget(); if (t && ED.down) paint(e); if (t) drawEditor(); }
async function saveMask(s) {
  S.proj = await api('/api/mask', { name: S.name, id: s.id, png: maskUrl(ED.mask) });
  await refreshBuilt([s.id]); ED.mask = null; msg('지운 곳을 저장했어요', true); render();
}
async function doCut(s) {
  if (ED.points.length < 2) { msg('그림을 클릭해 점을 2개 이상 찍어 주세요'); return; }
  const r = await api('/api/cut', { name: S.name, id: s.id, points: ED.points, width: 3 });
  S.results['cut:' + s.id] = { files: r.files, paths: r.paths, names: r.files.map((_, i) => `${s.name}_${i + 1}`), points: ED.points };
  const pts = ED.points; render(); ED.points = pts; await showPieces(S.results['cut:' + s.id]);
}
async function showPieces(r) {  // tint each piece for the canvas, find where to put its number
  ED.pieces = [];
  for (let i = 0; i < r.files.length; i++) {
    const img = await loadImg(r.files[i]); const c = document.createElement('canvas'); c.width = c.height = PAGE; const x = c.getContext('2d');
    x.drawImage(img, 0, 0, PAGE, PAGE); x.globalCompositeOperation = 'source-in'; x.fillStyle = PIECE_COLORS[i % PIECE_COLORS.length]; x.globalAlpha = 0.55; x.fillRect(0, 0, PAGE, PAGE);
    const sm = document.createElement('canvas'); sm.width = sm.height = 128; const sx = sm.getContext('2d'); sx.drawImage(img, 0, 0, 128, 128);
    const d = sx.getImageData(0, 0, 128, 128).data; let n = 0, cx = 0, cy = 0;
    for (let k = 3; k < d.length; k += 4) if (d[k] > 15) { const p = (k - 3) / 4; cx += p % 128; cy += Math.floor(p / 128); n++; }
    ED.pieces.push({ tint: c, n: i + 1, color: PIECE_COLORS[i % PIECE_COLORS.length], cx: n ? cx / n * 8 : 40, cy: n ? cy / n * 8 : 40 });
  }
  drawEditor();
}
function piecesView(s, r, kind) {
  if (kind === 'cut' && !ED.pieces) setTimeout(() => { if (S.cur === s.id && S.tool === 'split') { if (r.points) ED.points = r.points; showPieces(r); } }, 0);
  return h('div', { class: 'thumbs', id: 'pieces_' + kind }, h('p', {}, kind === 'cut' ? `선으로 나뉜 조각 ${r.files.length}개 — 그림에 같은 색·번호로 보여요. 이름을 고치고 적용하면 이 레이어가 조각들로 바뀌어요.` : `조각 ${r.files.length}개 — 이름을 고치고 적용하면 이 레이어가 조각들로 바뀌어요.`),
    r.debug ? h('img', { src: r.debug, title: '부위 분배' }) : '',
    ...r.files.map((f, i) => h('div', { class: 'pick' }, h('img', { class: 'checker', src: thumbUrl(f, squareBox(S.built[s.id] && S.built[s.id].bbox), 140) }), h('br'),
      kind === 'cut' ? h('span', { class: 'chipc', style: { background: PIECE_COLORS[i % PIECE_COLORS.length] } }, i + 1) : '',
      h('input', { value: r.names[i], size: 14, 'data-i': i, onchange: e => { r.names[i] = e.target.value; } }))),
    h('div', {}, h('button', { class: 'apply primary', onclick: async () => {
      S.proj = await api('/api/apply_pieces', { name: S.name, id: s.id, files: r.paths, names: r.names });
      delete S.results[kind + ':' + s.id]; ED.pieces = null; await refreshBuilt(); S.cur = null; msg('조각으로 바꿨어요', true); render(); } }, '조각 적용'),
      h('button', { onclick: () => { delete S.results[kind + ':' + s.id]; ED.pieces = null; render(); } }, '버리기')));
}
// seeds of the drawing candidates, like step 1: consecutive from a start / random / typed list
function candSeedList(s, p) {
  const f = S.form[s.id], mode = f[p + 'SeedMode'] || 'range', n = Math.max(1, Math.min(8, +(f[p + 'Cand'] ?? 3) || 1));
  if (mode === 'list') return String(f[p + 'SeedList'] || '').split(/[\s,]+/).filter(Boolean).map(Number);
  if (mode === 'random') { if (!f[p + 'Rand'] || f[p + 'Rand'].length !== n) f[p + 'Rand'] = randSeeds(n); return f[p + 'Rand']; }
  const st = Math.max(0, +(f[p + 'SeedStart'] ?? 0) || 0); return Array.from({ length: n }, (_, k) => st + k);
}
function randSeeds(n) { const set = new Set(); while (set.size < n) set.add(Math.floor(Math.random() * 1e6)); return [...set]; }
function candSeeds(s, p) {
  const v = candSeedList(s, p);
  if (!v.length || v.length > 8 || v.some(x => !Number.isInteger(x) || x < 0)) { msg('seed는 0 이상의 정수 1~8개로 적어 주세요 (예: 7 21 300)'); return null; }
  if (new Set(v).size !== v.length) { msg('같은 seed가 두 번 들어 있어요'); return null; }
  return v;
}
function seedPicker(s, p) {
  form(s, '_', null); const f = S.form[s.id];
  const mode = f[p + 'SeedMode'] || 'range';
  const show = () => { const m = f[p + 'SeedMode'] || 'range'; $('#' + p + 'SeedRange').classList.toggle('hidden', m === 'list'); $('#' + p + 'SeedStartWrap').classList.toggle('hidden', m !== 'range');
    $('#' + p + 'SeedListWrap').classList.toggle('hidden', m !== 'list'); $('#' + p + 'Reroll').classList.toggle('hidden', m !== 'random'); $('#' + p + 'SeedOut').textContent = ' → seed ' + candSeedList(s, p).join(', '); };
  const el = h('div', { class: 'sub seedpick', id: p + 'Seeds' }, h('div', { class: 'toolrow' }, h('b', {}, '후보 seed '),
      seg(p + 'SeedMode', [['range', '연속'], ['random', '무작위'], ['list', '직접 입력']], mode, x => { f[p + 'SeedMode'] = x; show(); })),
    h('div', { class: 'toolrow' },
      h('span', { id: p + 'SeedRange' }, '후보 수 ', h('input', { type: 'number', id: p + 'Cand', min: 1, max: 8, value: f[p + 'Cand'] ?? 3, oninput: e => { f[p + 'Cand'] = e.target.value; show(); } })),
      h('span', { id: p + 'SeedStartWrap' }, ' 시작 seed ', h('input', { type: 'number', id: p + 'SeedStart', min: 0, value: f[p + 'SeedStart'] ?? 0, oninput: e => { f[p + 'SeedStart'] = e.target.value; show(); } })),
      h('span', { id: p + 'SeedListWrap' }, 'seed ', h('input', { id: p + 'SeedList', size: 22, placeholder: '예: 7 21 300 (최대 8개)', value: f[p + 'SeedList'] || '', oninput: e => { f[p + 'SeedList'] = e.target.value; show(); } })),
      h('button', { id: p + 'Reroll', onclick: () => { f[p + 'Rand'] = null; show(); } }, '다시 뽑기'),
      h('span', { id: p + 'SeedOut', class: 'muted' })),
    h('p', { class: 'muted small' }, '같은 seed·프롬프트·범위면 같은 그림이 나와요. 마음에 든 후보의 seed를 적어 두었다가 "직접 입력"으로 다시 쓸 수 있어요.'));
  requestAnimationFrame(show);
  return el;
}
// 초기화: this layer's touch-ups, or a split back to the one layer it came from
const TOUCH_LABEL = { erase: '지운 곳', png: '적용한 그림(가려진 부분·다시 그리기·조각)', despill: '마젠타 정리', split: '좌우·위아래 나누기', split_cut: '가운데 자르기' };
// touch-ups beyond the layer's base (a piece's base is its shape from the split)
const touched = s => Object.keys(TOUCH_LABEL).filter(k => s[k] !== undefined && s[k] !== false && (!s.base || s.base[k] !== s[k]));
async function resetTouch(s) {
  const what = touched(s);
  if (!what.length) { msg('이 레이어에는 초기화할 손질이 없어요'); return; }
  const to = s.base ? '나눈 직후의 조각 모양으로' : `${s.run}의 원래 레이어로`;
  if (!confirm(`${s.name}: ${what.map(k => TOUCH_LABEL[k]).join(', ')}을(를) 지우고 ${to} 되돌릴까요?\n(이름·seed·색 방식·순서는 그대로예요)`)) return;
  S.proj = await api('/api/reset', { name: S.name, id: s.id, what: 'touch' });
  ED.mask = null; delete S.brush?.[s.id]; await refreshBuilt([s.id]); msg(`${s.name} 손질을 초기화했어요`, true); render();
}
async function unsplitSlot(s) {
  const pieces = S.proj.slots.filter(x => x.group === s.group);
  if (!confirm(`조각 ${pieces.length}개(${pieces.map(x => x.name).join(', ')})를 나누기 전의 "${s.from_slot.name}" 한 장으로 되돌릴까요?\n조각에 한 손질은 사라져요.`)) return;
  S.proj = await api('/api/reset', { name: S.name, id: s.id, what: 'unsplit' });
  S.cur = s.from_slot.id; await refreshBuilt(); msg(`"${s.from_slot.name}"(으)로 되돌렸어요`, true); render();
}
async function splitLR(s) {
  const i = S.proj.slots.indexOf(s);
  const gid = Math.random().toString(16).slice(2, 10).padEnd(8, '0'), from = { ...s };
  const a = { ...s, name: s.name + '-l', split: 'left', split_cut: true, group: gid, from_slot: from, base: { split: 'left', split_cut: true } }, b = { ...s, id: undefined, name: s.name + '-r', split: 'right', split_cut: true, group: gid, from_slot: from, base: { split: 'right', split_cut: true } };
  S.proj.slots.splice(i, 1, a, b); await saveSlots(); await refreshBuilt(); render();
}
async function runSplit(s) {
  const parts = $('#edParts').value.split('\n').map(l => l.trim()).filter(Boolean).map(l => { const k = l.indexOf('='); return k < 0 ? [l, ''] : [l.slice(0, k).trim(), l.slice(k + 1).trim()]; });
  await startJob('/api/split', { name: S.name, id: s.id, parts });
}
async function runAmodal(s) {
  const front = $$('#edFronts input:checked').map(x => x.value);
  const seeds = candSeeds(s, 'ed'); if (!seeds) return;
  let shape = null;
  if (S.amShape) { const c = brushes(s.id).shape; if (!countPx(c)) { msg('붓으로 그릴 범위를 칠해 주세요 (또는 범위를 "자동"으로)'); return; } shape = maskUrl(c); }
  await startJob('/api/amodal', { name: S.name, id: s.id, front, prompt: $('#edPrompt').value, negative: $('#edNeg').value || null, mode: $('#edMode2').value, candidates: seeds.length, seeds, shape });
}
async function runInpaint(s) {
  const c = brushes(s.id).paint;
  if (!countPx(c)) { msg('다시 그릴 곳을 붓으로 칠해 주세요'); return; }
  const seeds = candSeeds(s, 'ip'); if (!seeds) return;
  await startJob('/api/inpaint', { name: S.name, id: s.id, mask: maskUrl(c), prompt: $('#ipPrompt').value, negative: $('#ipNeg').value || null, candidates: seeds.length, seeds, inside: $('#ipInside').checked });
}
function amodalView(s, r, kind) {
  let sel = 0;
  const box = squareBox(S.built[s.id] && S.built[s.id].bbox);
  const wrap = h('div', { class: 'thumbs', id: kind + 'Cands' }, h('p', {}, '후보를 눌러 고른 뒤 적용하세요.'),
    ...r.candidates.map((c, i) => h('div', { class: 'pick' + (i === 0 ? ' sel' : ''), onclick: () => { sel = i; $$('.pick', wrap).forEach((p, k) => p.classList.toggle('sel', k === i)); } },
      h('img', { class: 'checker', src: thumbUrl(c.file, box, 200), style: 'width:200px;height:200px' }), h('br'), `후보 ${i + 1} (seed ${c.seed})`,
      c.check ? h('div', {}, h('a', { href: c.check, target: '_blank' }, '확인 그림')) : '')));
  wrap.append(h('div', {}, h('button', { class: 'apply primary', onclick: async () => {
    S.proj = await api('/api/apply_png', { name: S.name, id: s.id, file: r.candidates[sel].path, despill: r.mode === 'key' ? 'magenta' : null });
    delete S.results[kind + ':' + s.id]; if (kind === 'inpaint') brushes(s.id).paint = newMask();
    await refreshBuilt([s.id]); msg(kind === 'inpaint' ? '다시 그린 후보를 적용했어요' : '가려진 부분을 적용했어요', true); render(); } }, '이 후보 적용'),
    h('button', { onclick: () => { delete S.results[kind + ':' + s.id]; render(); } }, '버리기')));
  return wrap;
}

// ---- 7. final
function renderFinal(m) {
  m.append(quick('final', '7. 확정', [
    '<b>확정</b>을 누르면 고른 레이어·색 방식·순서·손질을 모아 PSD 하나로 만들어요.',
    '끝나면 <b>PSD 내려받기</b>. 합성·검사 그림(check: 원본과 차이, hidden: 가려진 부분)도 확인하세요.',
    '마음에 안 들면 앞 단계로 돌아가 고치고 다시 확정해요 (같은 폴더에 덮어써요).'], FLOW));
  if (!picked().length) { m.append(h('p', {}, '2·3단계에서 레이어를 먼저 고르세요.')); return; }
  const r = S.results.final;
  m.append(h('div', { class: 'box' }, h('h3', {}, '고른 레이어·색 방식·순서·손질을 한 PSD로'),
    h('p', {}, `저장 위치: ${S.dir}/final_v1/ (mix.psd, layers/, composite.png, check.png, sheet.png, hidden.png, spec.json)`),
    h('button', { id: 'finalGo', class: 'primary', onclick: () => startJob('/api/mix', { name: S.name, kind: 'final' }) }, '확정 (final_v1 만들기)')),
    h('div', { class: 'box', id: 'finalBox' }, r ? h('div', {}, h('p', {}, h('a', { href: r.psd, download: `${S.name}_v1.psd` }, 'PSD 내려받기'), ' · ', h('a', { href: r.spec, target: '_blank' }, 'spec.json')),
      resultView('final', ['composite', 'check', 'hidden', 'sheet'])) : resultView('final', ['composite', 'check', 'hidden', 'sheet'])));
}

// ------------------------------------------------------------------ start
window.addEventListener('unhandledrejection', e => { if (e.reason && e.reason.shown) e.preventDefault(); });  // already shown in #msg
async function loadEnv() {
  const env = await api('/api/env'); S.jobMode = env.job_mode; S.boot = env.boot;
  $('#envInfo').textContent = `GPU: ${env.gpu || '없음'}${env.see_through ? '' : ' · see-through 없음 (설치 필요)'} · 작업 방식: `
    + (env.job_mode === 'detached' ? 'detached (서버를 닫아도 작업은 계속)' : 'attached (서버를 닫으면 작업도 멈춤)');
}
async function init() {
  $$('#tabs button').forEach(b => b.addEventListener('click', () => { S.tab = b.dataset.tab; location.hash = S.tab; window.scrollTo(0, 0); render(); }));
  if (location.hash.slice(1)) S.tab = location.hash.slice(1);
  $('#projSel').addEventListener('change', e => openProject(e.target.value));
  $('#newProj').addEventListener('click', async () => { const src = $('#srcSel').value; if (!src) { msg('sources/에 그림이 없어요. 그림 올리기로 넣어 주세요.'); return; } const p = await api('/api/project', { source: src }); await refreshLists(); $('#projSel').value = p.name; openProject(p.name); });
  $('#upload').addEventListener('change', async e => {
    const f = e.target.files[0]; if (!f) return;
    const r = await fetch('/api/upload?filename=' + encodeURIComponent(f.name), { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: f }); const j = await r.json();
    if (!r.ok) { msg(j.error); return; } await refreshLists(); $('#srcSel').value = j.file; msg(`sources/${j.file} 저장`, true);
  });
  await loadEnv();
  await refreshLists();
  const last = localStorage.getItem('i2l_project');
  if (last && [...$('#projSel').options].some(o => o.value === last)) { $('#projSel').value = last; await openProject(last); } else render();
  setInterval(pollJobs, 1500); pollJobs();
}
init();
