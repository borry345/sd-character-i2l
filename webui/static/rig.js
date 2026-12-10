// sd-character-i2l work page: steps 8 (split for rigging) and 9 (confirm v2). Uses the helpers of app.js
// (h, $, $$, S, api, viewer, seg, quick, loadImg, thumbUrl, squareBox, startJob, msg) at call time only.
'use strict';

// ------------------------------------------------------------------ data
async function loadRig() {
  if (S.rigLoading) return; S.rigLoading = true;
  try { S.rig = await api('/api/rig?name=' + encodeURIComponent(S.name)); } finally { S.rigLoading = false; }
}
async function rigPost(act, body) {
  const r = await api('/api/rig/' + act, { name: S.name, ...body });
  if (r && r.state !== undefined) S.rig = r;
  return r;
}
const rigParts = () => (S.rig && S.rig.state ? S.rig.state.parts : []);
const rigPart = id => rigParts().find(p => p.id === id);
const RIG_EYES = ['eyelash', 'irides', 'eyewhite', 'eyebrow'];
const RIG_TOOLS = [['joint', '관절 자르기 (무릎·팔꿈치·손목)'], ['chain', '체인 자르기 (머리카락·꼬리·리본 등 긴 부위)'], ['lr', '좌우 나누기 (눈)'],
  ['touch', '조각 손질 (지우기·되살리기·다시 그리기)'], ['expr', '표정 바꿔 끼우기']];
const EXPR_GROUPS = [['eyes', '눈'], ['eyebrows', '눈썹'], ['mouth', '입']];
let RG = { pts: [], lines: [], x: null, prev: null, expr: null, mask: null, undo: [], brush: 24, bm: 'paint' };

// ------------------------------------------------------------------ 8. split for rigging
function renderRig(m) {
  m.append(quick('rig', '8. 리깅용 나누기', [
    '7단계에서 확정한 레이어(v1)를 가져와요. 처음이면 <b>v1에서 시작하기</b>를 눌러요.',
    '왼쪽 <b>조각 목록</b>에서 조각을 고르고, 위 도구 탭으로 나눠요. 자를 곳은 <b>사람이 정해요</b> ✋.',
    '<b>관절 자르기</b>: 무릎·팔꿈치를 가로지르는 선을 그려요. <b>직선</b>은 두 점, <b>곡선</b>은 점 여러 개. → <b>미리보기</b>(곧게·굽힘 확인 그림) → <b>적용</b>. 아래 조각(종아리·하박)이 앞이고 관절 외곽선이 따로 생겨요. 캡 크기는 px로 정할 수 있어요. 손목은 <b>관절 캡 없이</b>로 잘라 손을 갈아 끼우게 해요.',
    '<b>체인 자르기</b>: 머리카락·꼬리·리본·소매·치마 자락처럼 긴 부위에 자를 선을 여러 개(V자·곡선 가능) 그어요. 선마다 점을 찍고 <b>이 선 끝내기</b>. 선마다 겹침·흐림 폭(px)을 정할 수 있어요. 위 조각이 앞이에요. 안 자른 한 장도 바꿔 끼울 파츠로 남아요.',
    '<b>조각 손질</b>: 나눈 조각을 붓으로 <b>지우기</b>, v1 레이어에서 <b>되살리기</b>(겹침을 더 넓히거나 잘못 지운 곳), <b>AI로 다시 그리기</b>. <b>손질 되돌리기</b>로 손질 전으로 돌아가요.',
    '<b>좌우 나누기</b>: 눈 레이어를 세로선 하나로 왼쪽/오른쪽으로 나눠요(한쪽 눈만 감기). <b>자동으로 찾기</b>가 두 눈 사이를 찾아요.',
    '<b>표정 바꿔 끼우기</b>: 원본을 이미지 편집 AI에 넣어 "포즈·구도·크기 그대로, 표정만" 바꾼 그림을 올리면, 같은 seed로 See-through를 돌려 눈·눈썹·입 파츠를 만들어요(한 장 약 20분).',
    '잘못 나눴으면 <b>↺ 나누기 전으로</b>. 다 나눴으면 <b>9. v2 확정</b>으로 가요.'],
    '뼈는 나눈 조각이 잘 굽는지 보려고 자동으로 만드는 <b>시험용</b>이에요. 실제 리깅(뼈·메시·움직임)은 이 프로젝트 범위가 아니라 리깅 도구에서 해요.'));
  if (!S.rig) { m.append(h('p', { class: 'muted', id: 'rigLoading' }, '불러오는 중…')); loadRig().then(() => { if (S.tab === 'rig') render(); }); return; }
  if (!S.rig.has_v1) { m.append(h('p', { class: 'warnline' }, '7단계 확정(final_v1)이 아직 없어요. 7단계에서 먼저 확정해 주세요.')); return; }
  if (!S.rig.state) {
    m.append(h('div', { class: 'box' }, h('h3', {}, '리깅용 나누기 시작'),
      h('p', {}, `${S.dir}/final_v1/의 레이어를 그대로 가져와 나누기 시작해요. 결과는 ${S.dir}/rig/에 저장돼요.`),
      h('button', { id: 'rigStart', class: 'primary', onclick: async () => { await rigPost('init', {}); render(); } }, 'v1에서 시작하기')));
    return;
  }
  const parts = rigParts();
  if (!S.rcur || !rigPart(S.rcur)) S.rcur = parts[0].id;
  if (S.rig.v1_changed) m.append(h('p', { class: 'warnline', id: 'rigV1Changed' }, '7단계 확정(final_v1)이 그 뒤에 바뀌었어요. 새 v1로 하려면 왼쪽 위 ',
    h('b', {}, '처음부터 다시'), '를 누르세요 (지금 나눈 조각은 사라지고, 표정은 남아요).'));
  m.append(h('div', { class: 'touchgrid' }, h('div', { class: 'touchleft' }, rigList()), rigEditor(rigPart(S.rcur))));
  rigDraw();
}
function rigList() {
  const st = S.rig.state, parts = st.parts;
  const tb = h('table', { class: 'layerlist', id: 'rigList' }, h('tr', {}, h('th', {}, ''), h('th', {}, '앞 ↑  조각  ↓ 뒤'), h('th', { title: '테스트 뼈 (자동)' }, '뼈'),
    h('th', { title: 'PSD에는 넣되 처음엔 꺼 둬요' }, 'PSD에서 끄기')));
  parts.forEach((p, i) => {
    const tr = h('tr', { class: (p.id === S.rcur ? 'cur ' : '') + (p.hidden ? 'off' : ''), 'data-id': p.id, draggable: 'true' },
      h('td', { class: 'grip', title: '끌어서 순서 바꾸기' }, '☰'),
      h('td', {}, h('a', { href: '#', class: 'nm', title: p.name, onclick: e => { e.preventDefault(); if (S.rcur !== p.id) { S.rcur = p.id; rigReset(); } render(); } }, `${String(i).padStart(2, '0')} ${p.name}`),
        p.joint_line ? h('span', { class: 'badge info', title: '관절 외곽선: 굽히면 바깥으로 나온 부분만 보여요' }, '관절선') : p.group ? h('span', { class: 'badge' }, '조각') : ''),
      h('td', { class: 'small muted', title: p.bone0 ? `처음 뼈: ${p.bone0}` : '' }, p.bone + (p.bone0 ? ' ✎' : '')),
      h('td', {}, h('input', { type: 'checkbox', checked: !!p.hidden, onchange: async e => { await rigPost('part', { id: p.id, hidden: e.target.checked }); render(); } })));
    tr.addEventListener('dragstart', e => { S.rdrag = p.id; tr.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', p.id); });
    tr.addEventListener('dragend', () => tr.classList.remove('dragging'));
    tr.addEventListener('dragover', e => { e.preventDefault(); const r = tr.getBoundingClientRect(); const below = e.clientY > r.top + r.height / 2; tr.classList.toggle('dropbelow', below); tr.classList.toggle('dropabove', !below); });
    tr.addEventListener('dragleave', () => tr.classList.remove('dropabove', 'dropbelow'));
    tr.addEventListener('drop', async e => { e.preventDefault(); const below = tr.classList.contains('dropbelow'); tr.classList.remove('dropabove', 'dropbelow');
      const from = S.rdrag || e.dataTransfer.getData('text/plain'); S.rdrag = null; if (!from || from === p.id) return;
      const ids = parts.map(x => x.id).filter(x => x !== from); let j = ids.indexOf(p.id); if (below) j++; ids.splice(j, 0, from);
      await rigPost('order', { ids }); render(); });
    tb.append(tr);
  });
  return h('div', { class: 'orderpanel' }, h('div', { class: 'toolrow' }, h('b', {}, `조각 ${parts.length}개`),
      h('button', { id: 'rigRestart', title: 'final_v1에서 새로 가져와요. 나눈 조각은 사라져요 (표정은 남아요).', onclick: async () => {
        if (!confirm('나눈 조각을 모두 지우고 final_v1에서 새로 가져올까요? (표정 파츠는 남아요)')) return;
        await rigPost('init', {}); S.rcur = null; rigReset(); render(); } }, '처음부터 다시')),
    h('p', { class: 'muted small' }, '☰를 끌어 위아래로 옮겨요 (위 = 앞). 이름을 누르면 그 조각을 나눠요.'),
    h('div', { class: 'keepscroll ordscroll', id: 'rigScroll' }, tb));
}
function rigReset() { RG = { pts: [], lines: [], x: null, prev: null, expr: RG.expr, mask: null, undo: [], brush: RG.brush, bm: RG.bm, cand: null }; }
function rigEditor(p) {
  const v = viewer('rgCanvas', PAGE, PAGE, { vh: 0.7 });
  v.cv.addEventListener('mousedown', rigDown); v.cv.addEventListener('mousemove', rigMove);
  v.cv.addEventListener('mouseleave', () => { RG.hover = null; RG.down = false; if (S.rtool === 'touch') rigDraw(); });
  S.rtool = S.rtool || 'joint'; S.rview = S.rview || 'dim';
  const b = S.rig.boxes[p.id];
  return h('div', { id: 'rigEditor' },
    h('div', { class: 'box' }, h('h3', { class: 'nmh' }, p.name), h('div', { class: 'toolrow' },
      '이름 ', h('input', { value: p.name, id: 'rgName', onchange: async e => { await rigPost('part', { id: p.id, rename: e.target.value }); render(); } }),
      h('span', { class: 'muted', id: 'rgInfo' }, `${p.tag}${p.side ? ' · ' + (p.side === 'l' ? '그림 왼쪽' : '그림 오른쪽') : ''} · 뼈 ${p.bone}${b ? ` · ${b[2] - b[0]}×${b[3] - b[1]}px` : ' · 빈 조각'}`),
      h('span', {}, ' 같이 움직일 뼈 ', boneSelect(p, 'rgBone')),
      p.group ? h('button', { id: 'rgUndo', title: '같이 나뉜 조각을 합쳐 나누기 전 한 장으로', onclick: () => rigUndo(p) }, `↺ 나누기 전으로 (${rigParts().filter(x => x.group === p.group).length}조각 → 한 장)`) : ''),
      h('div', { class: 'toolrow' }, '보기 ', seg('rgView', [['solo', '이 조각만'], ['dim', '다른 조각 흐리게'], ['all', '전체 합성']], S.rview, x => { S.rview = x; rigDraw(); })),
      h('div', { class: 'tooltabs' }, seg('rgTool', RIG_TOOLS, S.rtool, x => { S.rtool = x; rigReset(); render(); })),
      h('div', { class: 'edbody' }, v.el, h('div', { class: 'toolpanes' },
        S.rtool === 'joint' ? jointPane(p) : S.rtool === 'chain' ? chainPane(p) : S.rtool === 'lr' ? lrPane(p) : S.rtool === 'touch' ? touchPane(p) : exprPane())),
      RG.prev && RG.prev.id === p.id && RG.prev.check_url ? h('div', { class: 'sub', id: 'rgCheckBox' },
        h('b', {}, '확인 그림 '), h('span', { class: 'muted' }, RG.prev.kind === 'joint' ? '(원본+자르는 선 · 조각 · 관절 외곽선 · 곧게 · 굽힘 −60°~+60°) 이음매에 틈이나 턱이 없는지 봐요.' : '(원본+선 · 조각 · 곧게 · 관절마다 ±10°·±20°) 이음매에 틈이 없는지 봐요.'),
        h('a', { href: RG.prev.check_url, target: '_blank', title: '새 창에서 크게 보기' }, h('img', { class: 'full', id: 'rgCheck', src: RG.prev.check_url }))) : ''));
}
// default piece names from the part (tag, side, bone)
function jointNames(p) {
  const s = p.side ? '_' + p.side : '', bone = S.rig.state.bones[p.bone] || {};
  if (p.tag === 'legwear') return ['thigh' + s, 'shin' + s];
  if (p.tag === 'handwear' && bone.kind === 'joint') return ['forearm' + s, 'hand' + s];
  if (p.tag === 'handwear') return ['upperarm' + s, 'forearm' + s];
  return [p.name + '_upper', p.name + '_lower'];
}
function rigForm(p) { S.rform = S.rform || {}; return S.rform[p.id] = S.rform[p.id] || {}; }
function jointPane(p) {
  const f = rigForm(p), def = jointNames(p), bone = S.rig.state.bones[p.bone] || {};
  if (f.up == null) { f.up = def[0]; f.lo = def[1]; f.nocap = p.tag === 'handwear' && bone.kind === 'joint'; f.front = 'second'; f.cap = ''; }
  S.rjshape = S.rjshape || 'line';
  const curve = S.rjshape === 'curve';
  return h('div', { class: 'toolpane', 'data-tool': 'joint' },
    h('div', { class: 'toolrow' }, '선 모양 ', seg('rgJShape', [['line', '직선 (두 점)'], ['curve', '곡선 (점 여러 개)']], S.rjshape, x => { S.rjshape = x; RG.pts = RG.pts.slice(0, x === 'line' ? 2 : 99); RG.prev = null; render(); })),
    h('ol', { class: 'steps' }, curve ? h('li', {}, '그림에서 관절(무릎·팔꿈치)을 가로지르며 자를 곳을 따라 ', h('b', {}, '점을 여러 개'), ' 찍어요 (빨간 선). 처음과 끝 점은 부위 바깥에 찍어요.')
      : h('li', {}, '그림에서 관절(무릎·팔꿈치·손목)을 가로지르는 선의 ', h('b', {}, '두 점'), '을 클릭해요 (빨간 선). 부위에 수직으로, 바깥까지 넘어가도 돼요.'),
      h('li', {}, '위·아래 조각 이름을 확인하고 ', h('b', {}, '미리보기'), ' → 곧게·굽힘 확인 그림을 봐요.'), h('li', {}, '마음에 들면 ', h('b', {}, '적용'), '. 아니면 선을 다시 그어요.')),
    h('div', { class: 'toolrow' }, h('span', { id: 'rgPts', class: 'muted' }, ''),
      curve ? h('button', { id: 'rgUndoPt', onclick: () => { RG.pts.pop(); RG.prev = null; rigDraw(); } }, '마지막 점 취소') : '',
      h('button', { id: 'rgClear', onclick: () => { RG.pts = []; RG.prev = null; render(); } }, '선 지우고 다시')),
    h('div', { class: 'toolrow' }, '위 조각 ', h('input', { id: 'rgUp', size: 12, value: f.up, oninput: e => { f.up = e.target.value; } }),
      ' 아래 조각 ', h('input', { id: 'rgLo', size: 12, value: f.lo, oninput: e => { f.lo = e.target.value; } })),
    h('div', { class: 'toolrow' }, '앞에 그릴 조각 ', seg('rgFront', [['second', '아래 조각 (종아리·하박)'], ['first', '위 조각']], f.front, x => { f.front = x; })),
    h('div', { class: 'toolrow' }, h('label', { title: '손목처럼 돌리지 않고 갈아 끼우는 곳: 둥근 캡·관절 외곽선 없이 선에서 그냥 잘라요' },
      h('input', { type: 'checkbox', id: 'rgNoCap', checked: !!f.nocap, onchange: e => { f.nocap = e.target.checked; $('#rgCap').disabled = f.nocap; } }), ' 관절 캡 없이 자르기 (손목: 손을 갈아 끼울 때)')),
    h('div', { class: 'toolrow' }, h('label', { title: '앞 조각에 붙는 둥근 캡(겹치는 부분)의 반지름. 크면 굽혀도 틈이 덜 생기지만 겹친 자국이 커져요.' }, '관절 캡 크기 ',
      h('input', { type: 'number', id: 'rgCap', min: 1, max: 400, style: 'width:5em', placeholder: '자동', value: f.cap, disabled: !!f.nocap, oninput: e => { f.cap = e.target.value; } }), ' px'),
      h('span', { class: 'muted small' }, ' 비우면 자동 (선이 지나는 폭의 절반)', RG.prev && RG.prev.id === p.id && RG.prev.info.cap_px != null ? ` · 지금 미리보기: 폭 ${RG.prev.info.width_px}px, 캡 ${RG.prev.info.cap_px}px` : '')),
    h('div', { class: 'toolrow' }, h('button', { id: 'rgJointGo', class: 'primary', onclick: () => jointPreview(p) }, '미리보기')),
    previewView(p));
}
function chainNames(n, p) {  // any long part: <part name>_root, _mid, _tip (or _1.._n)
  const base = p.name.replace(/\s+/g, '_');
  const k = { 2: ['root', 'tip'], 3: ['root', 'mid', 'tip'] }[n] || Array.from({ length: n }, (_, i) => String(i + 1));
  return k.map(x => `${base}_${x}`).join(', ');
}
// per line: overlap (the back piece keeps the front piece's pixels this far past the line) and feather (the front
// piece fades out over this many px). Defaults like tools/split_chain.py.
const CHAIN_OV = 14, CHAIN_FE = 8;
function chainWidths(f, n) {
  f.cov = f.cov || []; f.cfe = f.cfe || [];
  const num = (arr, i, d, id) => h('input', { type: 'number', min: 0, max: 200, style: 'width:4.5em', class: id, value: arr[i] ?? d, oninput: e => { arr[i] = e.target.value; } });
  return h('div', { class: 'sub', id: 'rgWidths' }, h('b', {}, '선마다 겹침·흐림 (px) '),
    h('span', { class: 'muted small' }, `겹침: 뒤 조각이 앞 조각 쪽으로 더 가져가는 폭(기본 ${CHAIN_OV}, 크면 흔들어도 틈이 덜 생겨요) · 흐림: 앞 조각 끝이 흐려지는 폭(기본 ${CHAIN_FE}, 0 = 딱 자름). 끝낸 선마다 한 줄, 그리는 중인 선은 기본값`),
    h('table', { class: 'small' }, ...Array.from({ length: n - 1 }, (_, i) => h('tr', {}, h('td', {}, `선 ${i + 1}`),
      h('td', {}, '겹침 ', num(f.cov, i, CHAIN_OV, 'rgOv')), h('td', {}, '흐림 ', num(f.cfe, i, CHAIN_FE, 'rgFe'))))));
}
function chainPane(p) {
  const f = rigForm(p); const n = RG.lines.length + 1;
  if (!f.cnamesEdited) f.cnames = chainNames(n, p);
  f.cfront = f.cfront || 'top';
  return h('div', { class: 'toolpane', 'data-tool': 'chain' },
    h('ol', { class: 'steps' }, h('li', {}, '자를 곳을 따라 점을 찍어 선을 그어요 (V자·곡선 가능, 끝은 조각 바깥까지). 선 하나를 다 그었으면 ', h('b', {}, '이 선 끝내기'), '.'),
      h('li', {}, '선 N개 → 조각 N+1개. 이름은 위에서 아래 순서로 쉼표로 적어요.'), h('li', {}, h('b', {}, '미리보기'), ' → 곧게·흔들기 확인 그림 → ', h('b', {}, '적용'), '.')),
    h('div', { class: 'toolrow' }, h('span', { id: 'rgPts', class: 'muted' }, ''),
      h('button', { id: 'rgEndLine', onclick: () => { if (RG.pts.length < 2) { msg('선은 점이 2개 이상이어야 해요'); return; } RG.lines.push(RG.pts); RG.pts = []; RG.prev = null; render(); } }, '이 선 끝내기'),
      h('button', { onclick: () => { if (RG.pts.length) RG.pts.pop(); else if (RG.lines.length) RG.pts = RG.lines.pop(); RG.prev = null; render(); } }, '마지막 점 취소'),
      h('button', { id: 'rgClear', onclick: () => { RG.pts = []; RG.lines = []; RG.prev = null; render(); } }, '선 모두 지우기')),
    h('div', { class: 'toolrow' }, '조각 이름 ', h('input', { id: 'rgCNames', size: 34, value: f.cnames, oninput: e => { f.cnames = e.target.value; f.cnamesEdited = true; } })),
    h('div', { class: 'toolrow' }, '앞에 그릴 조각 ', seg('rgCFront', [['top', '위 조각 (뿌리 > 중간 > 끝)'], ['bottom', '아래 조각']], f.cfront, x => { f.cfront = x; })),
    chainWidths(f, n),
    h('div', { class: 'toolrow' }, h('button', { id: 'rgChainGo', class: 'primary', onclick: () => chainPreview(p) }, '미리보기')),
    previewView(p));
}
function previewView(p) {
  const r = RG.prev; if (!r || r.id !== p.id) return '';
  const box = squareBox(S.rig.boxes[p.id], 10);
  return h('div', { class: 'thumbs', id: 'rgPreview' },
    h('p', {}, `조각 ${r.names.length}개 (앞 → 뒤). 이름을 고치고 적용하면 이 조각이 바뀌어요.`),
    ...r.urls.map((u, i) => h('div', { class: 'pick' }, h('img', { class: 'checker', src: thumbUrl(u, box, 140) }), h('br'),
      r.names[i].endsWith('_joint_line') ? h('span', { class: 'small' }, r.names[i]) : h('input', { value: r.rename[i], size: 13, onchange: e => { r.rename[i] = e.target.value; } }))),
    h('div', {}, h('button', { id: 'rgApply', class: 'apply primary', onclick: () => rigApply(p) }, '적용'),
      h('button', { onclick: () => { RG.prev = null; render(); } }, '버리기')));
}
async function jointPreview(p) {
  if (RG.pts.length < 2) { msg(S.rjshape === 'curve' ? '자를 곳을 따라 점을 2개 이상 찍어 주세요' : '그림에서 관절을 가로지르는 선의 두 점을 클릭해 주세요'); return; }
  const f = rigForm(p);
  const cap = String(f.cap ?? '').trim();
  if (cap && !(+cap >= 1 && +cap <= 400)) { msg('관절 캡 크기는 1~400px이에요 (비우면 자동)'); return; }
  const shape = S.rjshape === 'curve' && RG.pts.length > 2 ? { line: RG.pts } : { cut: [...RG.pts[0], ...RG.pts[1]] };
  const r = await api('/api/rig/joint', { name: S.name, id: p.id, ...shape, names: [f.up.trim(), f.lo.trim()], cap: !f.nocap, cap_px: cap ? +cap : null, front: f.front });
  RG.prev = { ...r, id: p.id, rename: r.names.map(n => n) }; render();
}
async function chainPreview(p) {
  const lines = [...RG.lines, ...(RG.pts.length >= 2 ? [RG.pts] : [])];
  if (!lines.length) { msg('자를 선을 하나 이상 그어 주세요'); return; }
  const f = rigForm(p); if (!f.cnamesEdited) f.cnames = chainNames(lines.length + 1, p);  // the line being drawn counts too
  const names = f.cnames.split(',').map(x => x.trim()).filter(Boolean);
  const ov = lines.map((_, i) => +((f.cov || [])[i] ?? CHAIN_OV)), fe = lines.map((_, i) => +((f.cfe || [])[i] ?? CHAIN_FE));
  if ([...ov, ...fe].some(x => !Number.isFinite(x) || x < 0 || x > 200)) { msg('겹침·흐림은 0~200px로 적어 주세요'); return; }
  const r = await api('/api/rig/chain', { name: S.name, id: p.id, lines, names, front: f.cfront, overlap: ov, feather: fe });
  RG.lines = lines; RG.pts = []; RG.prev = { ...r, id: p.id, rename: r.names.map(n => n) }; render();
}
async function rigApply(p) {
  const r = RG.prev;
  // the server knows the pieces by the names sent with the preview (top to bottom); send the edited ones in that order
  const map = {}; r.names.forEach((n, i) => { if (!n.endsWith('_joint_line')) map[n] = (r.rename[i] || n).trim(); });
  const names = r.sent.map(n => map[n] || n);
  await rigPost('apply', { id: p.id, names });
  const next = rigParts().find(x => x.name === names[names.length - 1]);
  rigReset(); S.rcur = next ? next.id : null; msg('나눈 조각을 적용했어요', true); render();
}
async function rigUndo(p) {
  const n = rigParts().filter(x => x.group === p.group).length;
  if (!confirm(`같이 나뉜 조각 ${n}개를 나누기 전 한 장으로 되돌릴까요?`)) return;
  await rigPost('undo', { id: p.id }); S.rcur = null; rigReset(); msg('나누기 전으로 되돌렸어요', true); render();
}
function lrPane(p) {
  S.rlr = S.rlr || new Set(rigParts().filter(x => RIG_EYES.includes(x.tag) && !x.side).map(x => x.id));
  for (const id of [...S.rlr]) if (!rigPart(id)) S.rlr.delete(id);
  return h('div', { class: 'toolpane', 'data-tool': 'lr' },
    h('ol', { class: 'steps' }, h('li', {}, '나눌 조각을 체크해요 (눈 4종이 미리 체크돼 있어요).'),
      h('li', {}, h('b', {}, '자동으로 찾기'), '를 누르거나, 그림에서 나눌 세로 위치를 클릭해요 (빨간 세로선).'),
      h('li', {}, h('b', {}, '나누기'), ' → 조각마다 _l(그림 왼쪽), _r(그림 오른쪽) 두 장이 돼요. 왼쪽은 파랑, 오른쪽은 주황으로 보여요.')),
    h('div', { id: 'rgLrList', class: 'chips' }, ...rigParts().filter(x => !x.joint_line).map(x => h('label', { class: 'chip' },
      h('input', { type: 'checkbox', value: x.id, checked: S.rlr.has(x.id), onchange: e => { e.target.checked ? S.rlr.add(x.id) : S.rlr.delete(x.id); rigDraw(); } }), ' ' + x.name))),
    h('div', { class: 'toolrow' }, h('button', { id: 'rgLrAuto', onclick: async () => { const r = await api('/api/rig/lr_suggest', { name: S.name, ids: [...S.rlr] }); RG.x = r.x; render(); } }, '자동으로 찾기'),
      h('span', { id: 'rgLrX', class: 'muted' }, RG.x == null ? '나눌 위치를 정해 주세요' : `x = ${RG.x}`),
      h('button', { id: 'rgLrGo', class: 'primary', onclick: async () => {
        if (RG.x == null || !S.rlr.size) { msg('나눌 조각과 위치를 정해 주세요'); return; }
        await rigPost('lr', { ids: [...S.rlr], x: RG.x }); S.rlr = null; RG.x = null; msg('좌우로 나눴어요', true); render(); } }, '나누기')));
}
// ---- expressions
function exprPane() {
  const ex = S.rig.expr || {}, names = Object.keys(ex), seeds = S.rig.seeds;
  const running = new Set(S.jobs.filter(j => j.kind === 'rig_expr' && ['running', 'queued'].includes(j.status)).map(j => j.meta.expr));
  let file = null;
  return h('div', { class: 'toolpane', 'data-tool': 'expr' },
    h('ol', { class: 'steps' }, h('li', {}, '이 페이지 밖에서 이미지 편집 AI에 원본을 넣고 ', h('b', {}, '"포즈·구도·크기 그대로, 표정만 바꿔 줘"'), '로 표정 그림을 받아요 (배경 투명, 원본과 같은 크기).'),
      h('li', {}, '이름(영문, 예: smile)을 적고 그림을 골라 ', h('b', {}, '올리기'), '. 윤곽 겹침(IoU)이 0.9보다 낮으면 캐릭터를 다시 그린 거라 다시 받는 게 좋아요.'),
      h('li', {}, h('b', {}, '파츠 만들기'), ': 원본 눈·입과 같은 seed로 See-through를 돌리고(약 20분) 눈·눈썹·입 파츠를 뽑아요.'),
      h('li', {}, h('b', {}, '보기'), '로 얼굴에 바꿔 끼워 보고, 비슷해서 안 쓸 부위는 ', h('b', {}, '안 씀'), ' ✋(그 부위는 기본 레이어를 써요).')),
    h('div', { class: 'toolrow' }, '이름 ', h('input', { id: 'exName', size: 10, placeholder: 'smile' }),
      h('input', { type: 'file', id: 'exFile', accept: '.png,.webp,.jpg,.jpeg', onchange: e => { file = e.target.files[0]; } }),
      h('button', { id: 'exAdd', class: 'primary', onclick: async () => {
        const nm = $('#exName').value.trim(); if (!nm || !file) { msg('표정 이름과 그림을 골라 주세요'); return; }
        const png = await new Promise(ok => { const fr = new FileReader(); fr.onload = () => ok(fr.result); fr.readAsDataURL(file); });
        await rigPost('expr_add', { expr: nm, png }); msg(`표정 ${nm}을(를) 올렸어요`, true); render(); } }, '올리기')),
    names.length ? h('table', { id: 'exTable' }, h('tr', {}, ...['표정', '올린 그림', 'IoU', '파츠', '안 씀', ''].map(x => h('th', {}, x))),
      ...names.map(e => { const x = ex[e], np = Object.keys(x.parts).length;
        return h('tr', { 'data-e': e, class: RG.expr === e ? 'focus' : '' }, h('td', {}, h('b', {}, e)),
          h('td', {}, h('img', { class: 'checker', src: thumbUrl(x.input, null, 72), style: 'width:72px;height:72px;object-fit:contain' })),
          h('td', { class: x.iou < 0.9 ? 'warnc' : '' }, x.iou ?? '-', x.iou < 0.9 ? h('div', { class: 'small' }, '낮음') : ''),
          h('td', {}, running.has(e) ? '만드는 중…' : np ? `${np}개` : h('span', { class: 'muted' }, '아직 없음'), h('br'),
            h('select', { class: 'exSeed', title: '원본 눈·입과 같은 seed가 좋아요' }, ...seeds.map(sd => h('option', { value: sd, selected: sd === (x.seed ?? S.rig.face_seed) }, 'seed' + sd))),
            h('button', { class: 'exGen', disabled: running.has(e), onclick: async ev => { const sd = ev.target.parentNode.querySelector('.exSeed').value; await startJob('/api/rig/expr_gen', { name: S.name, expr: e, seed: +sd }); msg(`${e}: 파츠 만들기를 시작했어요 (약 20분)`, true); render(); } }, np ? '다시 만들기' : '파츠 만들기')),
          h('td', { style: 'text-align:left' }, ...EXPR_GROUPS.map(([g, lb]) => h('label', { style: 'display:block' }, h('input', { type: 'checkbox', checked: x.exclude[g] === 'base', onchange: async ev => { await rigPost('expr_exclude', { expr: e, group: g, base: ev.target.checked }); rigDraw(); } }), ' ' + lb))),
          h('td', {}, h('button', { class: 'exView', disabled: !np, onclick: () => { RG.expr = RG.expr === e ? null : e; render(); } }, RG.expr === e ? '기본으로' : '보기'), h('br'),
            h('button', { onclick: async () => { if (!confirm(`표정 ${e}을(를) 지울까요?`)) return; if (RG.expr === e) RG.expr = null; await rigPost('expr_del', { expr: e }); render(); } }, '지우기'))); }))
      : h('p', { class: 'muted' }, '아직 올린 표정이 없어요.'));
}
// ---- canvas
function rigOrderFiles(exprName) {
  // [url] back to front; an expression replaces the face parts at the place of the first one
  const parts = rigParts().filter(p => !p.hidden), face = new Set(S.rig.face_parts || []);
  const set = exprName && S.rig.expr && S.rig.expr[exprName] ? S.rig.expr[exprName].set : null;
  const rank = k => { const t = k.replace(/^base:/, ''); const i = ['eyelash', 'irides', 'eyewhite', 'eyebrow', 'mouth'].findIndex(x => t.startsWith(x)); return i < 0 ? 9 : i; };
  const out = []; let placed = false;
  for (const p of parts) {
    if (set && face.has(p.id)) { if (!placed) { placed = true; Object.keys(set).sort((a, b) => rank(a) - rank(b)).forEach(k => out.push({ url: set[k], bone: p.bone, key: k })); } continue; }
    out.push({ url: S.rig.urls[p.id], bone: p.bone, id: p.id });
  }
  return out.reverse();
}
async function rigDraw() {
  const cv = $('#rgCanvas'); if (!cv || !S.rig || !S.rig.state) return; const p = rigPart(S.rcur); if (!p) return;
  const ctx = cv.getContext('2d'); ctx.clearRect(0, 0, PAGE, PAGE);
  const list = rigOrderFiles(S.rtool === 'expr' ? RG.expr : null);
  const imgs = await Promise.all(list.map(x => loadImg(x.url)));
  if (S.rtool === 'expr' || S.rview === 'all') list.forEach((x, i) => ctx.drawImage(imgs[i], 0, 0, PAGE, PAGE));
  else {
    if (S.rview === 'dim') { ctx.globalAlpha = 0.25; list.forEach((x, i) => { if (x.id !== p.id) ctx.drawImage(imgs[i], 0, 0, PAGE, PAGE); }); ctx.globalAlpha = 1; }
    if (S.rtool === 'lr') for (const id of S.rlr || []) { const q = rigPart(id); if (q && !q.hidden) ctx.drawImage(await loadImg(S.rig.urls[id]), 0, 0, PAGE, PAGE); }
    else ctx.drawImage(await loadImg(S.rig.urls[p.id]), 0, 0, PAGE, PAGE);
  }
  const line = (pts, color, w = 4) => { if (!pts.length) return; ctx.strokeStyle = color; ctx.lineWidth = w; ctx.beginPath(); pts.forEach(([x, y], i) => (i ? ctx.lineTo : ctx.moveTo).call(ctx, x, y)); ctx.stroke();
    pts.forEach(([x, y]) => { ctx.fillStyle = color; ctx.beginPath(); ctx.arc(x, y, 6, 0, 7); ctx.fill(); }); };
  if (S.rtool === 'touch') {
    const ip = S.results['rig_inpaint:' + p.id];
    if (RG.cand != null && ip && ip.candidates[RG.cand]) { ctx.clearRect(0, 0, PAGE, PAGE); ctx.drawImage(await loadImg(ip.candidates[RG.cand].file), 0, 0, PAGE, PAGE); }
    else if (RG.mask) { ctx.globalAlpha = 0.55; ctx.drawImage(tint(RG.mask, TOUCH_COLOR[S.rtouch || 'erase']), 0, 0); ctx.globalAlpha = 1; }
    if (RG.hover) { ctx.strokeStyle = RG.bm === 'rub' ? '#0a0' : TOUCH_COLOR[S.rtouch || 'erase']; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(RG.hover[0], RG.hover[1], RG.brush / 2, 0, 7); ctx.stroke(); }
  }
  if (S.rtool === 'joint') line(RG.pts, '#e00');
  if (S.rtool === 'chain') { RG.lines.forEach(l => line(l, '#e00')); line(RG.pts, '#f80'); }
  if (S.rtool === 'lr') {
    const x = RG.x != null ? RG.x : RG.hover ? Math.round(RG.hover[0]) : null;
    if (x != null) {
      ctx.globalCompositeOperation = 'source-atop'; ctx.fillStyle = 'rgba(30,90,255,0.35)'; ctx.fillRect(0, 0, x, PAGE); ctx.fillStyle = 'rgba(255,140,0,0.35)'; ctx.fillRect(x, 0, PAGE - x, PAGE);
      ctx.globalCompositeOperation = 'source-over'; ctx.fillStyle = RG.x != null ? '#e00' : 'rgba(220,0,0,0.4)'; ctx.fillRect(x - 1, 0, 3, PAGE);
    }
  }
  const t = $('#rgPts');
  if (t) t.textContent = S.rtool === 'joint' ? (S.rjshape === 'curve' ? `찍은 점 ${RG.pts.length}개` : `찍은 점 ${RG.pts.length}/2`) : `끝낸 선 ${RG.lines.length}개 · 지금 선의 점 ${RG.pts.length}개`;
  const px = $('#rgTouchPx'); if (px && RG.mask) px.textContent = `칠한 곳 ${countPx(RG.mask).toLocaleString()}px`;
}
function rigDown(e) {
  if (e.button !== 0 || S.space) return;
  const q = edPos(e).map(Math.round);
  if (S.rtool === 'touch') { if (!RG.mask) RG.mask = newMask(); rigPushUndo(); RG.down = true; RG.last = null; rigPaint(e); RG.cand = null; }
  else if (S.rtool === 'joint' && S.rjshape === 'curve') { RG.pts.push(q); RG.prev = null; }
  else if (S.rtool === 'joint') { RG.pts = RG.pts.length >= 2 ? [q] : [...RG.pts, q]; RG.prev = null; }
  else if (S.rtool === 'chain') { RG.pts.push(q); RG.prev = null; }
  else if (S.rtool === 'lr') { RG.x = q[0]; const t = $('#rgLrX'); if (t) t.textContent = `x = ${RG.x}`; }
  rigDraw();
}

function rigMove(e) {
  RG.hover = edPos(e);
  if (S.rtool === 'touch') { if (RG.down) rigPaint(e); rigDraw(); } else if (S.rtool === 'lr') rigDraw();
}
window.addEventListener('mouseup', () => { RG.down = false; });
// ---- touch up a piece: erase / restore from v1 / redraw with AI (step 6 tools, on a step-8 piece)
const TOUCH_COLOR = { erase: '#f00', restore: '#0a0', ai: '#06f' };
function rigPushUndo() { const c = newMask(); c.getContext('2d').drawImage(RG.mask, 0, 0); RG.undo.push(c); if (RG.undo.length > 40) RG.undo.shift(); }
function rigPaint(e) {
  const p = edPos(e), q = RG.last || p, c = RG.mask.getContext('2d');
  c.globalCompositeOperation = RG.bm === 'rub' ? 'destination-out' : 'source-over';
  c.strokeStyle = '#fff'; c.lineWidth = RG.brush; c.lineCap = 'round'; c.beginPath(); c.moveTo(q[0], q[1]); c.lineTo(p[0], p[1]); c.stroke();
  c.globalCompositeOperation = 'source-over'; RG.last = p;
}
function touchPane(p) {
  const mode = S.rtouch || 'erase', ip = S.results['rig_inpaint:' + p.id];
  const running = S.jobs.some(j => j.kind === 'rig_inpaint' && j.meta.id === p.id && ['running', 'queued'].includes(j.status));
  const send = async what => {
    if (!RG.mask || !countPx(RG.mask)) { msg('붓으로 칠해 주세요'); return; }
    await rigPost('touch', { id: p.id, what, mask: maskUrl(RG.mask) }); RG.mask = null; RG.undo = [];
    msg(what === 'erase' ? '칠한 곳을 지웠어요' : 'v1 레이어에서 되살렸어요', true); render(); };
  const f = rigForm(p);
  return h('div', { class: 'toolpane', 'data-tool': 'touch' },
    h('div', { class: 'toolrow' }, h('b', {}, '방식 '), seg('rgTouch', [['erase', '지우기'], ['restore', 'v1에서 되살리기'], ['ai', 'AI로 다시 그리기']], mode, x => { S.rtouch = x; RG.cand = null; render(); })),
    h('ol', { class: 'steps' }, mode === 'erase' ? h('li', {}, '지울 곳을 붓으로 칠하고(빨강) ', h('b', {}, '칠한 곳 지우기'), '. 겹침 때문에 남은 자국·찌꺼기를 정리해요.')
      : mode === 'restore' ? h('li', {}, '되살릴 곳을 칠하고(초록) ', h('b', {}, '칠한 곳 되살리기'), `. 이 조각이 나온 v1 레이어(${p.v1})의 픽셀이 그대로 돌아와요. 이음매의 겹침을 넓히거나 잘못 지운 곳을 되돌릴 때 써요.`)
      : h('li', {}, '다시 그릴 곳을 칠하고(파랑) 프롬프트(영어)를 적어 ', h('b', {}, '다시 그리기 실행'), ' → 후보를 눌러 보고 ', h('b', {}, '이 후보 적용'), ' (한 장에 1~2분, 6단계와 같은 SDXL 인페인팅).'),
      h('li', {}, '보기는 ', h('b', {}, '이 조각만'), '이 편해요. 손질한 조각은 ', h('b', {}, '손질 되돌리기'), '로 손질 전 그림으로 돌아가요.')),
    h('div', { class: 'toolrow' }, seg('rgBm', [['paint', '칠하기 붓'], ['rub', '칠한 것 지우기 붓']], RG.bm, x => { RG.bm = x; }),
      ' 붓 크기 ', h('input', { type: 'range', id: 'rgBrush', min: 2, max: 160, value: RG.brush, oninput: e => { RG.brush = +e.target.value; } })),
    h('div', { class: 'toolrow' }, h('button', { id: 'rgBrushUndo', onclick: () => { const c = RG.undo.pop(); if (!c) return; RG.mask.getContext('2d').clearRect(0, 0, PAGE, PAGE); RG.mask.getContext('2d').drawImage(c, 0, 0); rigDraw(); } }, '붓 되돌리기'),
      h('button', { id: 'rgBrushClear', onclick: () => { RG.mask = null; RG.undo = []; rigDraw(); } }, '칠한 곳 모두 지우기'), h('span', { id: 'rgTouchPx', class: 'muted' }, '')),
    mode === 'erase' ? h('div', { class: 'toolrow' }, h('button', { id: 'rgErase', class: 'primary', onclick: () => send('erase') }, '칠한 곳 지우기'))
      : mode === 'restore' ? h('div', { class: 'toolrow' }, h('button', { id: 'rgRestore', class: 'primary', onclick: () => send('restore') }, '칠한 곳 되살리기'))
      : h('div', {},
        h('div', { class: 'toolrow' }, '프롬프트 ', h('input', { id: 'rgIpPrompt', size: 40, value: form(p, 'ipPrompt', 'anime illustration, ' + p.tag), oninput: keep(p, 'ipPrompt') })),
        h('div', { class: 'toolrow' }, '빼고 싶은 것 ', h('input', { id: 'rgIpNeg', size: 40, placeholder: '(비우면 도구 기본값)', value: form(p, 'ipNeg', ''), oninput: keep(p, 'ipNeg') })),
        h('div', { class: 'toolrow' }, h('label', {}, h('input', { type: 'checkbox', id: 'rgIpInside', checked: form(p, 'ipInside', true), onchange: keep(p, 'ipInside') }), ' 조각 밖은 그리지 않기')),
        seedPicker(p, 'rip'),
        h('div', { class: 'toolrow' }, h('button', { id: 'rgIpRun', class: 'primary', disabled: running, onclick: async () => {
          if (!RG.mask || !countPx(RG.mask)) { msg('다시 그릴 곳을 붓으로 칠해 주세요'); return; }
          const seeds = candSeeds(p, 'rip'); if (!seeds) return;
          await startJob('/api/rig/inpaint', { name: S.name, id: p.id, mask: maskUrl(RG.mask), prompt: $('#rgIpPrompt').value, negative: $('#rgIpNeg').value || null, candidates: seeds.length, seeds, inside: $('#rgIpInside').checked });
          msg('다시 그리기를 시작했어요', true); render(); } }, running ? '그리는 중…' : '다시 그리기 실행')),
        ip ? h('div', { class: 'thumbs', id: 'rgIpCands' }, h('p', {}, '후보를 누르면 그림에 보여요. 고른 뒤 적용하세요.'),
          ...ip.candidates.map((c, i) => h('div', { class: 'pick' + (RG.cand === i ? ' sel' : ''), onclick: () => { RG.cand = RG.cand === i ? null : i; render(); } },
            h('img', { class: 'checker', src: thumbUrl(c.file, squareBox(S.rig.boxes[p.id], 10), 140) }), h('br'), `후보 ${i + 1} (seed ${c.seed})`)),
          h('div', {}, h('button', { id: 'rgIpApply', class: 'apply primary', disabled: RG.cand == null, onclick: async () => {
            await rigPost('touch_png', { id: p.id, file: ip.candidates[RG.cand].path }); delete S.results['rig_inpaint:' + p.id]; RG.cand = null; RG.mask = null; RG.undo = [];
            msg('다시 그린 후보를 적용했어요', true); render(); } }, '이 후보 적용'),
            h('button', { onclick: () => { delete S.results['rig_inpaint:' + p.id]; RG.cand = null; render(); } }, '버리기'))) : ''),
    p.untouched ? h('div', { class: 'toolrow' }, h('button', { id: 'rgTouchReset', onclick: async () => {
      if (!confirm(`${p.name}: 손질(지우기·되살리기·다시 그리기)을 모두 버리고 손질 전 그림으로 돌릴까요?`)) return;
      await rigPost('touch_reset', { id: p.id }); msg('손질 전으로 되돌렸어요', true); render(); } }, '↺ 손질 되돌리기')) : '');
}

// the test bone a part moves with: the person can put a part on another piece's bone (a shoe on the shin)
// same rule as rig.own_bone: a bone its split made (thigh and shin) or one it owns (a forearm cut again at the wrist)
function boneOwned(p) { const b = S.rig.state.bones[p.bone] || {}; return b.owner === p.id || !!(p.group && b.group === p.group); }
// bones parent first, children indented under their parent (body > thigh_l > shin_l)
function boneTree() {
  const bones = S.rig.state.bones, out = [], kids = {};
  Object.keys(bones).forEach(b => { const q = bones[b].parent || ''; (kids[q] = kids[q] || []).push(b); });
  const walk = (b, d) => { out.push([b, d]); (kids[b] || []).forEach(c => walk(c, d + 1)); };
  (kids[''] || []).forEach(b => walk(b, 0));
  return out;
}
// shin_l ← thigh_l ← body
function boneChain(b) { const bones = S.rig.state.bones, out = []; while (b && bones[b] && out.length < 50) { out.push(b); b = bones[b].parent; } return out.join(' ← '); }
function boneSelect(p, id) {
  if (boneOwned(p)) return h('span', { class: 'muted small', title: '나눈 조각은 자기 뼈로 돌아요. 다른 조각을 이 뼈에 붙여요.' }, `${p.bone} (자기 뼈)`);
  return h('select', { id, class: 'bonesel', title: '이 조각이 같이 움직일 뼈. 예: 신발(footwear)은 같은 쪽 종아리(shin) 뼈',
    onchange: async e => { await rigPost('bone', { id: p.id, bone: e.target.value }); msg(`${p.name} → ${e.target.value} 뼈에 붙였어요`, true); render(); } },
    ...boneTree().map(([b, d]) => h('option', { value: b, selected: b === p.bone }, '\u00a0\u00a0'.repeat(d) + (d ? '└ ' : '') + b + (b === p.bone0 ? ' (처음 뼈)' : ''))));
}
function bonePanel() {
  const parts = rigParts(), moved = parts.filter(p => p.bone0).length;
  return h('details', { class: 'box', id: 'bonePanel', open: true }, h('summary', {}, h('b', {}, '조각을 다른 뼈에 붙이기 (같이 움직이기)'), moved ? ` · 옮긴 조각 ${moved}개` : ''),
    h('p', { class: 'muted small' }, '안 나눈 조각은 처음에 몸통(body)이나 머리(head) 뼈에 붙어 있어요. 신발처럼 나눈 조각을 따라 움직여야 하는 조각은 여기서 그 뼈를 골라요 (예: footwear-l → shin_l). 고르면 바로 저장되고, 위 자세 시험에 바로 보여요. final_v2에는 v2 다시 확정을 눌러야 들어가요.'),
    h('table', { class: 'bonetab', id: 'boneTable' }, h('tr', {}, h('th', {}, '조각'), h('th', {}, '태그'), h('th', {}, '같이 움직일 뼈'), h('th', {}, '부모 줄')),
      ...parts.filter(p => !p.joint_line).map(p => h('tr', { class: p.bone0 ? 'cur' : '' }, h('td', { style: 'text-align:left' }, p.name), h('td', { class: 'small muted' }, p.tag), h('td', {}, boneSelect(p, 'bs_' + p.id)), h('td', { class: 'small muted', style: 'text-align:left' }, boneChain(p.bone))))));
}

// ------------------------------------------------------------------ 9. confirm v2
function renderV2(m) {
  m.append(quick('v2', '9. v2 확정', [
    '<b>v2 확정</b>을 누르면 8단계에서 나눈 조각을 한 벌로 묶어요 (30초~1분): 레이어 PNG, PSD(바꿔 끼울 표정·안 자른 체인은 숨긴 그룹), Stretchy Studio용 PSD, rig.json.',
    '<b>v1과 차이</b>: 기본 자세가 v1과 같아야 해요. 빨간 점은 조각이 겹치는 가장자리에서 생기는 작은 차이예요.',
    '<b>자세 시험</b>: 시험용 뼈로 관절을 굽혀 봐요. 시트의 <span style="color:#c0a">자홍</span>은 굽힌 관절 근처에서 배경이 보이는 틈이에요. 크면 8단계에서 선을 다시 그어요.',
    '아래 슬라이더로 뼈마다 직접 돌려 보고(−180°~+180°), 표정도 바꿔 끼워 봐요.',
    '신발처럼 다리와 따로 노는 조각은 아래 <b>조각을 다른 뼈에 붙이기</b>에서 같이 움직일 뼈(예: shin_l)를 골라요. 8단계 조각 화면의 <b>같이 움직일 뼈</b>도 같은 기능이에요.',
    '<b>회전 중심</b>(그림의 빨간 점, 몸통은 파란 점)은 그 뼈가 도는 중심이에요. 점을 끌어 옮기면 저장되고, 다음 <b>v2 다시 확정</b>부터 rig.json·시험 자세에 쓰여요. <b>회전 중심 처음 위치로</b>로 되돌려요.'],
    '뼈는 시험용이에요. 실제 리깅은 리깅 도구에서 새로 잡으세요 (docs/RIGGING_TOOLS.md).'));
  if (!S.rig) { m.append(h('p', { class: 'muted' }, '불러오는 중…')); loadRig().then(() => { if (S.tab === 'v2') render(); }); return; }
  if (!S.rig.state) { m.append(h('p', { class: 'warnline' }, '8단계를 먼저 시작해 주세요.')); return; }
  const st = S.rig.state, r = S.rig.v2;
  const nexpr = Object.values(S.rig.expr || {}).filter(x => Object.keys(x.parts).length).length;
  m.append(h('div', { class: 'box' }, h('h3', {}, '나눈 조각을 v2 한 벌로'),
    h('p', {}, `조각 ${st.parts.length}개 · 시험용 뼈 ${Object.keys(st.bones).length}개 · 표정 ${nexpr}개 · 안 자른 체인 ${Object.keys(st.wholes).length}개 → 저장 위치: ${S.dir}/final_v2/`),
    h('button', { id: 'v2Go', class: 'primary', onclick: () => startJob('/api/rig/build', { name: S.name }) }, r ? 'v2 다시 확정' : 'v2 확정 (final_v2 만들기)')));
  if (r) {
    const d = r.v1_diff;
    m.append(h('div', { class: 'box', id: 'v2Result' }, h('h3', {}, '결과'),
      h('p', {}, h('a', { href: r.psd, download: `${S.name}_v2.psd` }, 'PSD 내려받기'), ' · ', h('a', { href: r.stretchy, download: `${S.name}_v2_stretchy.psd` }, 'Stretchy Studio용 PSD'), ' · ',
        h('a', { href: r.rig, target: '_blank' }, 'rig.json'), ' · 폴더 ', h('code', {}, r.dir)),
      h('p', { id: 'v2Diff' }, `레이어 ${r.layers}장 · 뼈 ${r.bones}개 · 표정 ${r.expressions.length}개 · v1과 다른 픽셀 ${d ? d.pixels_diff_gt24.toLocaleString() : '?'}px`),
      h('table', { id: 'v2Poses' }, h('tr', {}, h('th', {}, '시험 자세'), h('th', {}, '관절 근처 틈 (자홍)')), ...r.poses.map(x => h('tr', {}, h('td', { style: 'text-align:left' }, x.pose), h('td', { class: x.gap_px > 300 ? 'warnc' : '' }, x.gap_px.toLocaleString() + 'px')))),
      h('div', {}, h('img', { class: 'full', id: 'v2Sheet', src: r.sheet })),
      h('details', {}, h('summary', {}, '합성 / v1과 차이 그림'), h('div', { class: 'row' }, h('img', { class: 'full checker', src: r.composite, style: 'max-width:48%' }), h('img', { class: 'full', src: r.v1_diff_png, style: 'max-width:48%' })))));
  }
  m.append(poseBox());
  m.append(bonePanel());
  poseDraw();
}
function poseBox() {
  S.pose = S.pose || { ang: {}, expr: '', pivots: true };
  const bones = S.rig.state.bones, names = Object.keys(bones).filter(b => bones[b].parent);
  const kindLabel = { head: '머리', upper: '위 조각', joint: '관절', wrist: '손목', chain_root: '체인 뿌리', chain: '체인' };
  const v = viewer('poseCanvas', PAGE, PAGE, { label: '자세 시험 (시험용 뼈)', vh: 0.66 });
  v.cv.addEventListener('mousedown', poseDown); v.cv.addEventListener('mousemove', poseMove); v.cv.addEventListener('mouseup', poseUp); v.cv.addEventListener('mouseleave', poseUp);
  const moved = names.concat(Object.keys(bones).filter(b => !bones[b].parent)).filter(b => bones[b].pivot0);
  const sliders = h('div', { id: 'poseSliders', class: 'posesl' }, ...names.map(b => h('label', { class: 'slider' }, h('span', { class: 'bn', title: bones[b].from || '' }, `${b} `, h('small', { class: 'muted' }, kindLabel[bones[b].kind] || '')),
    h('input', { type: 'range', min: -180, max: 180, value: S.pose.ang[b] || 0, 'data-b': b, oninput: e => { S.pose.ang[b] = +e.target.value; e.target.nextSibling.textContent = `${e.target.value}°`; poseDraw(); } }), h('span', { class: 'deg' }, `${S.pose.ang[b] || 0}°`))));
  const preset = (fn) => () => { S.pose.ang = {}; names.forEach(b => { const a = fn(bones[b].kind); if (a) S.pose.ang[b] = a; }); render(); };
  const exprs = Object.keys(S.rig.expr || {}).filter(e => Object.keys(S.rig.expr[e].parts).length);
  return h('div', { class: 'box' }, h('h3', {}, '자세 시험 (뼈 슬라이더)'),
    h('div', { class: 'toolrow' }, h('button', { id: 'poseZero', onclick: preset(() => 0) }, '모두 0°'), h('button', { id: 'poseBend', onclick: preset(k => ({ joint: 30, chain: 12 })[k]) }, '관절 +30°'),
      h('button', { onclick: preset(k => ({ joint: -30, chain: -12 })[k]) }, '관절 −30°'), h('button', { onclick: preset(k => ({ head: 8, chain: 15 })[k]) }, '머리 기울이기'),
      exprs.length ? h('span', {}, ' 표정 ', h('select', { id: 'poseExpr', onchange: e => { S.pose.expr = e.target.value; poseDraw(); } }, h('option', { value: '' }, '기본'), ...exprs.map(e => h('option', { value: e, selected: S.pose.expr === e }, e)))) : '',
      h('label', { title: '빨간 점(몸통은 파란 점) = 뼈가 도는 회전 중심. 끌어서 옮길 수 있어요.' }, h('input', { type: 'checkbox', id: 'posePivots', checked: S.pose.pivots, onchange: e => { S.pose.pivots = e.target.checked; poseDraw(); } }), ' 회전 중심 보기 (끌어서 옮기기)'),
      moved.length ? h('button', { id: 'pivotReset', title: moved.join(', '), onclick: async () => { if (!confirm(`옮긴 회전 중심 ${moved.length}개를 처음 위치로 되돌릴까요?`)) return; await rigPost('pivot_reset', {}); msg('회전 중심을 처음 위치로 되돌렸어요', true); render(); } }, `회전 중심 처음 위치로 (${moved.length}개)`) : ''),
    S.rig.v2 && (S.rig.v2.pivot_changed || []).length ? h('p', { class: 'warnline', id: 'pivotStale' }, `회전 중심을 옮긴 뒤 아직 v2를 다시 확정하지 않았어요 (${S.rig.v2.pivot_changed.join(', ')}). `,
      h('b', {}, 'v2 다시 확정'), '을 눌러야 final_v2/rig.json·시험 자세 시트에 들어가요.') : '',
    h('div', { class: 'posegrid' }, v.el, h('div', {}, sliders,
      h('details', { class: 'small', id: 'poseSaveNote', open: true }, h('summary', {}, '저장되는 것 · 적용되는 범위'),
        h('ul', {},
          h('li', {}, h('b', {}, '슬라이더 각도'), ': 저장하지 않아요. 보기만 하는 시험이고, 새로고침하면 0°예요. rig.json·PSD에 안 들어가요.'),
          h('li', {}, h('b', {}, '회전 중심'), '(점 끌기): 놓는 순간 8단계 상태(rig/state.json)에 저장돼요. 이 화면의 자세 시험에는 바로 쓰여요.'),
          h('li', {}, h('b', {}, 'v2 다시 확정'), '을 눌러야 final_v2의 ', h('code', {}, 'rig.json'), '(뼈의 pivot)과 시험 자세 시트·틈 표에 들어가요.'),
          h('li', {}, h('b', {}, 'PSD·Stretchy PSD'), '에는 들어가지 않아요. PSD는 레이어 그림만 담고, 회전 중심은 그림을 바꾸지 않아요.'),
          h('li', {}, '뼈는 ', h('b', {}, '시험용'), '이에요. rig.json의 회전 중심은 리깅 도구에서 뼈를 잡을 때 참고로 쓰세요.'))))));
}
function boneMatrices(bones, ang) {
  const out = {};
  const get = b => { if (out[b]) return out[b]; const x = bones[b]; let M = x.parent ? get(x.parent) : new DOMMatrix();
    const a = ang[b] || 0; if (a) M = M.multiply(new DOMMatrix().translate(x.pivot[0], x.pivot[1]).rotate(-a).translate(-x.pivot[0], -x.pivot[1]));  // + = counter-clockwise, like rig.py
    return out[b] = M; };
  Object.keys(bones).forEach(get); return out;
}
async function poseDraw() {
  const cv = $('#poseCanvas'); if (!cv || !S.rig || !S.rig.state) return;
  const bones = S.rig.state.bones, M = boneMatrices(bones, S.pose.ang);
  const list = rigOrderFiles(S.pose.expr || null); const imgs = await Promise.all(list.map(x => loadImg(x.url)));
  const ctx = cv.getContext('2d'); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, PAGE, PAGE);
  list.forEach((x, i) => { const m = M[x.bone] || new DOMMatrix(); ctx.setTransform(m.a, m.b, m.c, m.d, m.e, m.f); ctx.drawImage(imgs[i], 0, 0, PAGE, PAGE); });
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  if (S.pose.pivots) for (const [b, x] of Object.entries(bones)) {
    const p = pivotAt(b, M), on = S.pose.drag && S.pose.drag.bone === b;
    ctx.fillStyle = x.parent ? '#e00' : '#06f'; ctx.beginPath(); ctx.arc(p.x, p.y, on ? 8 : 5, 0, 7); ctx.fill();
    if (x.pivot0 || on) { ctx.strokeStyle = '#000'; ctx.lineWidth = 1.5; ctx.stroke(); }
    ctx.font = '13px Malgun Gothic'; ctx.fillStyle = '#000'; ctx.fillText(b + (x.pivot0 ? ' (옮김)' : ''), p.x + 7, p.y - 5);
  }
}
// where a bone's pivot is drawn: the rotation about the pivot keeps it in place, so only the parent moves it
function pivotAt(b, M) { const x = S.rig.state.bones[b], pm = x.parent ? M[x.parent] : new DOMMatrix(); return pm.transformPoint(new DOMPoint(x.pivot[0], x.pivot[1])); }
function poseDown(e) {
  if (e.button !== 0 || S.space || !S.pose.pivots) return;
  const bones = S.rig.state.bones, M = boneMatrices(bones, S.pose.ang), q = edPos(e);
  let best = null, bd = 14 * PAGE / e.target.getBoundingClientRect().width;  // 14 screen px
  for (const b of Object.keys(bones)) { const p = pivotAt(b, M), d = Math.hypot(p.x - q[0], p.y - q[1]); if (d < bd) { bd = d; best = b; } }
  if (!best) return;
  e.preventDefault(); S.pose.drag = { bone: best, start: bones[best].pivot.slice() }; poseDraw();
}
function poseMove(e) {
  const d = S.pose && S.pose.drag; if (!d) return;
  const bones = S.rig.state.bones, x = bones[d.bone], M = boneMatrices(bones, S.pose.ang);
  const pm = x.parent ? M[x.parent] : new DOMMatrix(), q = edPos(e), r = pm.inverse().transformPoint(new DOMPoint(q[0], q[1]));
  x.pivot = [Math.round(r.x * 10) / 10, Math.round(r.y * 10) / 10]; poseDraw();
}
async function poseUp() {
  const d = S.pose && S.pose.drag; if (!d) return; S.pose.drag = null;
  const x = S.rig.state.bones[d.bone];
  if (Math.hypot(x.pivot[0] - d.start[0], x.pivot[1] - d.start[1]) < 0.5) { poseDraw(); return; }
  await rigPost('pivot', { bone: d.bone, xy: x.pivot }); msg(`${d.bone} 회전 중심을 옮겼어요 (${x.pivot.map(Math.round).join(', ')})`, true); render();
}
