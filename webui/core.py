"""Web UI core: projects, seed plans, layer slots -> mix_layers spec, layer building, line cut, jobs.

No web code here, so tests can call it directly. server.py puts HTTP on top.
"""
import hashlib
import json
import os
import os.path as osp
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

import cv2
import numpy as np
from PIL import Image

REPO = osp.dirname(osp.dirname(osp.abspath(__file__)))  # holds tools/, sources/, webui_projects/
PROJECTS = 'webui_projects'  # the page keeps its projects here, apart from result/ (command-line work)
TOOLS = osp.join(REPO, 'tools')
sys.path.insert(0, TOOLS)
import mix_layers  # noqa: E402  (build(), mid_dir())

SEED_MIN, SEED_MAX, SEED_DEFAULT = 3, 25, 10
RANDOM_SEED_LIMIT = 1_000_000  # random seeds stay short enough for folder names
IMG_EXT = ('.png', '.jpg', '.jpeg', '.webp')
SKIP_TAGS = {'head'}
A_FIRST = {'mouth'}  # tags that start with colour A
COLORS = {'A': (False, False), 'Am': (False, True), 'B': (True, False), 'Bm': (True, True)}  # keep_rgb, color_match
ID_RE = re.compile(r'[0-9A-Za-z_-]{1,32}')  # slot ids go into folder names (cut/, split/, amodal/)  # body-stage helper layer, has no depth map


class UserError(Exception):
    """A problem the person can fix (shown as-is in the page)."""


# ---------------------------------------------------------------- paths

def data_root():
    """Folder holding sources/ and webui_projects/ (the repo; tests point I2L_WEBUI_DATA at a temp folder)."""
    return os.environ.get('I2L_WEBUI_DATA') or REPO


def result_root():
    return osp.join(data_root(), PROJECTS)


def sources_root():
    return osp.join(data_root(), 'sources')


def rel(p):
    return osp.relpath(osp.abspath(p), data_root()).replace('\\', '/')


def safe_path(relpath, roots=(PROJECTS, 'sources')):
    """Resolve a data-relative path; refuse anything outside the allowed folders."""
    p = osp.realpath(osp.join(data_root(), relpath))
    for r in roots:
        base = osp.realpath(osp.join(data_root(), r))
        if p == base or p.startswith(base + os.sep):
            return p
    raise UserError(f'허용되지 않은 경로: {relpath}')


def safe_name(name):
    name = re.sub(r'[^0-9A-Za-z가-힣_.-]+', '_', name).strip('._')
    if not name:
        raise UserError('이름이 비었어요')
    return name[:80]


# ---------------------------------------------------------------- seeds

def plan_seeds(mode, n=SEED_DEFAULT, start=0, text='', rng=None):
    """Seeds to generate. mode: 'range' (start..start+n-1), 'random' (n distinct), 'list' (typed)."""
    if mode == 'list':
        vals = [int(v) for v in re.split(r'[\s,]+', str(text).strip()) if v != '']
        seeds = list(dict.fromkeys(vals))
        if len(seeds) != len(vals):
            raise UserError('같은 seed가 두 번 들어 있어요')
    else:
        try:
            n = int(n)
        except (TypeError, ValueError):
            raise UserError('개수는 숫자여야 해요')
        if not SEED_MIN <= n <= SEED_MAX:
            raise UserError(f'개수는 {SEED_MIN}~{SEED_MAX} 사이여야 해요 (지금 {n})')
        if mode == 'range':
            start = int(start)
            if start < 0:
                raise UserError('시작값은 0 이상이어야 해요')
            seeds = list(range(start, start + n))
        elif mode == 'random':
            rng = rng or random.Random()
            seeds = rng.sample(range(RANDOM_SEED_LIMIT), n)
        else:
            raise UserError(f'모르는 방식: {mode}')
    if not SEED_MIN <= len(seeds) <= SEED_MAX:
        raise UserError(f'seed는 {SEED_MIN}~{SEED_MAX}개여야 해요 (지금 {len(seeds)}개)')
    if any(s < 0 for s in seeds):
        raise UserError('seed는 0 이상이어야 해요')
    return seeds


# ---------------------------------------------------------------- projects

def project_dir(name):
    return osp.join(result_root(), safe_name(name))


def ui_dir(name):
    return osp.join(project_dir(name), 'webui')


def project_file(name):
    return osp.join(ui_dir(name), 'project.json')


def list_sources():
    d = sources_root()
    if not osp.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.lower().endswith(IMG_EXT))


def list_projects():
    d = result_root()
    if not osp.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if osp.isfile(osp.join(d, f, 'webui', 'project.json')))


def new_project(source, name=None):
    src = osp.join(sources_root(), osp.basename(source))
    if not osp.isfile(src):
        raise UserError(f'sources/에 없는 그림: {source}')
    name = safe_name(name or osp.splitext(osp.basename(source))[0])
    if osp.isfile(project_file(name)):
        return load_project(name)
    proj = {'name': name, 'source': rel(src), 'slots': [], 'order_manual': False, 'rgb_thr': 60,
            'created': time.strftime('%Y-%m-%d %H:%M:%S')}
    save_project(proj)
    return proj


def load_project(name):
    f = project_file(name)
    if not osp.isfile(f):
        raise UserError(f'프로젝트가 없어요: {name}')
    with open(f, encoding='utf-8') as fh:
        return json.load(fh)


def save_project(proj):
    os.makedirs(ui_dir(proj['name']), exist_ok=True)
    tmp = project_file(proj['name']) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(proj, fh, ensure_ascii=False, indent=1)
    for k in range(40):  # Windows refuses the replace while another thread is reading project.json
        try:
            os.replace(tmp, project_file(proj['name']))
            return
        except PermissionError:
            if k == 39:
                raise
            time.sleep(0.05)


def save_upload(filename, data):
    fn = safe_name(osp.basename(filename))
    if not fn.lower().endswith(IMG_EXT):
        raise UserError('png/jpg/webp 그림만 올릴 수 있어요')
    try:  # check before writing, so a bad file never lands in sources/
        Image.open(__import__('io').BytesIO(data)).verify()
    except Exception:
        raise UserError(f'그림 파일이 아니에요: {fn}')
    os.makedirs(sources_root(), exist_ok=True)
    out = osp.join(sources_root(), fn)
    if osp.exists(out):
        raise UserError(f'sources/에 같은 이름이 있어요: {fn} (원본은 덮어쓰지 않아요)')
    with open(out, 'wb') as fh:
        fh.write(data)
    return fn


# ---------------------------------------------------------------- runs (one per seed)

def seed_dir(name, seed):
    return osp.join(project_dir(name), f'seed{int(seed)}')


def run_status(run_dir):
    """'done' (EXIT=0 and a PSD), 'failed', 'interrupted' (started - run.log - but never finished), or 'none'."""
    s = osp.join(run_dir, 'summary.txt')
    has_psd = osp.isdir(run_dir) and any(f.endswith('.psd') and not f.endswith('_depth.psd') for f in os.listdir(run_dir))
    if osp.isfile(s):
        txt = open(s, encoding='utf-8', errors='replace').read()
        m = re.search(r'EXIT=(-?\d+)', txt)
        if m and m.group(1) == '0' and has_psd:
            return 'done'
        return 'failed'
    if has_psd:
        return 'done'
    return 'interrupted' if osp.isfile(osp.join(run_dir, 'run.log')) else 'none'


def run_progress(run_dir):
    """Where an unfinished run stopped: last 'k/n' step count in run.log and when it last wrote."""
    f = osp.join(run_dir, 'run.log')
    if not osp.isfile(f):
        return {}
    with open(f, 'rb') as fh:
        fh.seek(0, 2)
        fh.seek(max(0, fh.tell() - 20000))
        # run_seethrough.ps1 writes run.log as UTF-16 (a 0 byte after each ASCII char): drop the 0 bytes
        txt = fh.read().replace(b'\x00', b'').decode('utf-8', errors='replace')
    m = re.findall(r'(\d+)\s*/\s*(\d+)\s*\[', txt)
    info = {'last_write': time.strftime('%m-%d %H:%M', time.localtime(osp.getmtime(f)))}
    if m:
        info['progress'] = f'{m[-1][0]}/{m[-1][1]}'
    return info


GEN_STAGES = [  # (key, label, share of the time on a 6GB GPU: 1161 s = load ~140, body ~600, head ~300, ...)
    ('load', '모델 불러오기', 10), ('body', '몸 레이어 그리기', 52), ('head', '머리 레이어 그리기', 26),
    ('depth', '깊이(앞뒤) 계산', 6), ('psd', 'PSD 만들기', 3), ('end', '마무리', 3)]
TQDM = re.compile(r'(\d+)/(\d+) \[([\d:]+)<([\d:?]+)')
ERRORS = [('out of memory', 'GPU 메모리가 부족해요. GPU를 쓰는 다른 프로그램을 닫고 다시 해 보세요.'),
          ('Traceback (most recent call last)', '파이썬 오류로 멈췄어요. 아래 자세한 로그의 마지막 줄을 보세요.')]


def _secs(t):
    if '?' in t:
        return None
    v = 0
    for p in t.split(':'):
        v = v * 60 + int(p)
    return v


def run_stages(run_dir):
    """What a See-through run is doing, for people who do not read logs: stages with done/running/todo,
    the step count of the running stage, a rough overall percent and the time left of the running stage.
    Read from run.log (UTF-16 from run_seethrough.ps1 or UTF-8)."""
    f = osp.join(run_dir, 'run.log')
    out = {'stages': [{'key': k, 'label': lb, 'state': 'todo'} for k, lb, _ in GEN_STAGES], 'percent': 0,
           'current': None}
    if not osp.isfile(f):
        return out
    with open(f, 'rb') as fh:
        raw = fh.read()
    txt = raw.replace(b'\x00', b'').decode('utf-8', errors='replace')
    lines = [l for l in re.split(r'[\r\n]+', txt) if l.strip()]
    cur, steps, body_runs, line = 'load', None, 0, ''
    for l in lines:
        if 'Running LayerDiff3D' in l:
            cur = 'body'
        elif 'Running Marigold' in l or 'Building Marigold' in l:
            cur, steps = 'depth', None
        elif 'Running PSD assembly' in l:
            cur, steps = 'psd', None
        elif 'psd saved to' in l or 'Stats saved' in l:
            cur, steps = 'end', None
        m = TQDM.search(l)
        if m and cur in ('body', 'head', 'depth') and 'Loading' not in l:
            k, n = int(m.group(1)), int(m.group(2))
            if cur in ('body', 'head') and k == 0 and n == 30:
                body_runs += 1
                cur = 'body' if body_runs == 1 else 'head'
            steps = (k, n, _secs(m.group(4)))
        if not m and 'Loading' not in l and 'Materializing' not in l and not l.endswith('[A'):
            line = l.strip()
    order = [k for k, _, _ in GEN_STAGES]
    i = order.index(cur)
    done_share = sum(w for _, _, w in GEN_STAGES[:i])
    st = out['stages']
    for j, s in enumerate(st):
        s['state'] = 'done' if j < i else 'running' if j == i else 'todo'
    if steps and cur in ('body', 'head', 'depth'):
        st[i]['steps'] = [steps[0], steps[1]]
        if steps[2] is not None:
            st[i]['left_s'] = steps[2]
        done_share += GEN_STAGES[i][2] * steps[0] / max(steps[1], 1)
    out['percent'] = round(min(done_share, 100), 1)
    out['current'] = cur
    out['line'] = line[:200]
    for key, msg in ERRORS:
        if key in txt[-20000:]:
            out['error'] = msg
            break
    return out


def summary_info(run_dir):
    s = osp.join(run_dir, 'summary.txt')
    if not osp.isfile(s):
        return {}
    txt = open(s, encoding='utf-8', errors='replace').read()
    return {k: v for k, v in re.findall(r'(\w+)=(\S*)', txt) if k in ('EXIT', 'SECONDS', 'PEAK_GPU_MB')}


def list_runs(name):
    d = project_dir(name)
    out = []
    if not osp.isdir(d):
        return out
    for f in os.listdir(d):
        m = re.fullmatch(r'seed(\d+)', f)
        if m and osp.isdir(osp.join(d, f)):
            rd = osp.join(d, f)
            st = run_status(rd)
            out.append({'run': f, 'seed': int(m.group(1)), 'status': st, **summary_info(rd),
                        **(run_progress(rd) if st == 'interrupted' else {})})
    return sorted(out, key=lambda r: r['seed'])


def tag_info(run_dir):
    """Per tag: pixel count, bbox, median depth. Cached next to the run (rebuilt when files change)."""
    mid = mix_layers.mid_dir(run_dir)
    cache = osp.join(run_dir, 'webui_tags.json')
    pngs = sorted(f for f in os.listdir(mid) if f.endswith('.png') and not f.endswith('_depth.png'))
    stamp = max(osp.getmtime(osp.join(mid, f)) for f in pngs)
    if osp.isfile(cache):
        c = json.load(open(cache, encoding='utf-8'))
        if c.get('stamp') == stamp:
            return _with_paths(c, mid)
    tags = {}
    for f in pngs:
        tag = f[:-4]
        dep = osp.join(mid, f'{tag}_depth.png')
        if tag in SKIP_TAGS or not osp.isfile(dep):
            continue
        a = np.array(Image.open(osp.join(mid, f)).convert('RGBA'))[..., 3] > 15
        px = int(a.sum())
        info = {'px': px}
        if px:
            ys, xs = np.nonzero(a)
            info['bbox'] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
            d = np.array(Image.open(dep).convert('L')).astype(np.float32) / 255
            info['depth'] = round(float(np.median(d[a])), 4)
        tags[tag] = info
    c = {'stamp': stamp, 'tags': tags}
    json.dump(c, open(cache, 'w', encoding='utf-8'), ensure_ascii=False)
    return _with_paths(c, mid)


def _with_paths(c, mid):
    c['src_img'] = rel(osp.join(mid, 'src_img.png'))
    for t, i in c['tags'].items():
        i['file'] = rel(osp.join(mid, f'{t}.png'))
    return c


def runs_detail(name):
    res = []
    for r in list_runs(name):
        if r['status'] == 'done':
            r = {**r, **tag_info(seed_dir(name, r['seed']))}
        res.append(r)
    return res


def src_img(name):
    for r in list_runs(name):
        if r['status'] == 'done':
            return osp.join(mix_layers.mid_dir(seed_dir(name, r['seed'])), 'src_img.png')
    return None


# ---------------------------------------------------------------- slots

SLOT_KEYS = ('id', 'name', 'tag', 'run', 'split', 'split_cut', 'keep_rgb', 'hidden', 'erase', 'png', 'despill',
             'depth', 'needs_split', 'note', 'color_match', 'group', 'from_slot', 'base')
TOUCH_KEYS = ('erase', 'png', 'despill', 'split', 'split_cut')  # what "손질 초기화" clears
CAND_MAX = 8


def new_slot(tag, name=None, run=None, **kw):
    s = {'id': uuid.uuid4().hex[:8], 'name': name or tag, 'tag': tag, 'run': run, 'keep_rgb': True}
    s.update(kw)
    return s


def init_slots(proj, runs):
    """One slot per tag that is non-empty in at least one run. Nothing is picked: the person picks."""
    have = {s['tag'] for s in proj['slots']}
    tags = []
    for r in runs:
        for t, i in r.get('tags', {}).items():
            if i['px'] and t not in tags:
                tags.append(t)
    for t in tags:
        if t not in have:  # mouth: A recommended (small, and its generated colour drifts most)
            proj['slots'].append(new_slot(t, keep_rgb=t not in A_FIRST))
    return proj


def clean_slots(slots):
    """Validate slots from the page; keep only known keys; make names unique (they name PSD layers/files)."""
    out, names = [], set()
    for s in slots:
        if not s.get('tag'):
            raise UserError('태그가 없는 레이어가 있어요')
        s = {k: s[k] for k in SLOT_KEYS if k in s and s[k] is not None}
        s.setdefault('id', uuid.uuid4().hex[:8])
        if not ID_RE.fullmatch(str(s['id'])):
            raise UserError(f"레이어 id가 이상해요: {s['id']!r}")
        base = (s.get('name') or s['tag']).strip() or s['tag']
        nm, i = base, 2
        while nm in names:
            nm, i = f'{base}_{i}', i + 1
        names.add(nm)
        s['name'] = nm
        if 'from_slot' in s:
            if not isinstance(s['from_slot'], dict):
                raise UserError('from_slot이 이상해요')
            s['from_slot'] = clean_slots([s['from_slot']])[0]
        if 'base' in s:  # what 손질 초기화 goes back to for a piece
            if not isinstance(s['base'], dict) or set(s['base']) - {'png', 'split', 'split_cut'}:
                raise UserError('base가 이상해요')
            if s['base'].get('split') not in (None, 'left', 'right', 'top', 'bottom'):
                raise UserError(f"모르는 나누기: {s['base']['split']}")
            bp = str(s['base'].get('png', 'webui/x.png')).replace('\\', '/')
            if osp.isabs(bp) or '..' in bp.split('/') or not bp.startswith('webui/'):
                raise UserError(f'base 그림 경로가 이상해요: {bp}')
        if 'group' in s and not ID_RE.fullmatch(str(s['group'])):
            raise UserError(f"group이 이상해요: {s['group']!r}")
        if s.get('split') not in (None, 'left', 'right', 'top', 'bottom', 'top-left', 'top-right', 'bottom-left',
                                  'bottom-right'):
            raise UserError(f"모르는 나누기: {s['split']}")
        out.append(s)
    return out


def slot_layer(name, s, color=None):
    """One mix_layers spec layer for a slot. color: None (slot choice) or forced 'A', 'Am', 'B', 'Bm'
    (m = color_match: the whole layer shifted toward the original's colour, mix_layers.color_match)."""
    pd = project_dir(name)
    L = {'name': s['name'], 'run': seed_dir(name, int(s['run'][4:])) if s.get('run') else None, 'tag': s['tag']}
    for k in ('split', 'split_cut', 'despill', 'depth', 'hidden'):
        if s.get(k) not in (None, False, ''):
            L[k] = s[k]
    for k in ('png', 'erase'):
        if s.get(k):
            L[k] = osp.join(pd, s[k])
    if color is None:
        keep, match = s.get('keep_rgb', True), bool(s.get('color_match'))
    elif color in COLORS:
        keep, match = COLORS[color]
    else:
        raise UserError(f'모르는 색 방식: {color}')
    if keep:
        L['keep_rgb'] = True
    if match:
        L['color_match'] = True
    return L


def picked(proj):
    return [s for s in proj['slots'] if s.get('run')]


def ordered_depths(proj, slots):
    """Manual order: depth = position (front = small). Returns {id: depth} or {}."""
    if not proj.get('order_manual'):
        return {}
    n = len(slots)
    return {s['id']: round((i + 1) / (n + 1), 4) for i, s in enumerate(slots)}


def build_spec(proj, color=None):
    slots = picked(proj)
    if not slots:
        raise UserError('고른 레이어가 없어요 (2·3단계에서 seed를 골라 주세요)')
    src = src_img(proj['name'])
    if not src:
        raise UserError('완료된 seed가 없어요')
    dep = ordered_depths(proj, slots)
    layers = []
    for s in slots:
        L = slot_layer(proj['name'], s, color)
        if s['id'] in dep:
            L['depth'] = dep[s['id']]
        layers.append(L)
    # edge_fix: B layers' semi-transparent edge takes the original colour (no grey ring, mix_layers.edge_fix)
    return {'src': src, 'visible_rgb': 'src', 'rgb_thr': int(proj.get('rgb_thr', 60)),
            'edge_fix': bool(proj.get('edge_fix', True)), 'layers': layers,
            'note': f"webui {time.strftime('%Y-%m-%d %H:%M:%S')} color={color or 'per-layer'}"}


def write_spec(proj, kind, color=None):
    spec = build_spec(proj, color)
    d = ui_dir(proj['name'])
    f = osp.join(d, f'spec_{kind}.json')
    json.dump(spec, open(f, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return f


# ---------------------------------------------------------------- building one layer (for the page)

def _stamp(p):
    return osp.getmtime(p) if p and osp.isfile(p) else 0


_BUILD_LOCKS = {}
_BUILD_LOCKS_LOCK = threading.Lock()


def build_slot(proj, s):
    """Build the slot's layer like mix_layers (no original colour) + its erase mask. Cached PNG.
    One build per slot at a time (the page asks for the same slot from several requests at once)."""
    with _BUILD_LOCKS_LOCK:
        lock = _BUILD_LOCKS.setdefault((proj['name'], s.get('id')), threading.Lock())
    with lock:
        return _build_slot(proj, s)


def _build_slot(proj, s):
    L = slot_layer(proj['name'], s, 'B')
    fix = bool(proj.get('edge_fix', True))
    key = json.dumps({k: v for k, v in L.items() if k != 'name'}, sort_keys=True) + str(
        [_stamp(L.get('png')), _stamp(L.get('erase')), fix, 'v2'])
    h = hashlib.sha1(key.encode()).hexdigest()[:16]
    d = osp.join(ui_dir(proj['name']), 'built')
    os.makedirs(d, exist_ok=True)
    out = osp.join(d, f"{s['id']}_{h}.png")
    meta = out[:-4] + '.json'
    if osp.isfile(out) and osp.isfile(meta):
        return out, json.load(open(meta))
    for f in os.listdir(d):  # drop older builds of this slot (one being sent to the page stays until next time)
        if f.startswith(s['id'] + '_'):
            try:
                os.remove(osp.join(d, f))
            except OSError:
                pass
    src = np.array(Image.open(src_img(proj['name'])).convert('RGBA'))
    im, depth = mix_layers.build(dict(L), src)
    if fix:
        mix_layers.edge_fix(im, src, src[..., 3] > 15)
    if L.get('erase'):
        em = np.array(Image.open(L['erase']).convert('L')) > 127
        im[em] = 0
    Image.fromarray(im).save(out)
    a = im[..., 3] > 15
    info = {'depth': round(float(depth), 4), 'px': int(a.sum())}
    if a.any():
        ys, xs = np.nonzero(a)
        info['bbox'] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    json.dump(info, open(meta, 'w'))
    return out, info


def covered_pct(alphas, hidden=None):
    """alphas: layer alpha arrays, FRONT first. Percent of each layer's pixels under shown layers in front
    (alpha >= 128), like hidden.png in mix_layers.py. ~100 = the layer does not show in the composite."""
    hidden = hidden or [False] * len(alphas)
    front, out = None, []
    for a, hid in zip(alphas, hidden):
        own = a > 15
        n = int(own.sum())
        cov = int((own & front).sum()) if front is not None else 0
        out.append(round(100 * cov / n, 1) if n else 0.0)
        if not hid:
            front = (a >= 128) if front is None else (front | (a >= 128))
    return out


def covered_by_slot(proj):
    """{slot id: percent covered} for the picked slots, in the order the final PSD will use."""
    slots = picked(proj)
    built = {s['id']: build_slot(proj, s) for s in slots}
    dep = ordered_depths(proj, slots)
    order = sorted(slots, key=lambda s: dep.get(s['id'], s.get('depth', built[s['id']][1]['depth'])))
    alphas = [np.array(Image.open(built[s['id']][0]))[..., 3] for s in order]
    pct = covered_pct(alphas, [bool(s.get('hidden')) for s in order])
    return {s['id']: p for s, p in zip(order, pct)}


def find_slot(proj, sid):
    if not ID_RE.fullmatch(str(sid)):
        raise UserError(f'레이어 id가 이상해요: {sid!r}')
    for s in proj['slots']:
        if s['id'] == sid:
            return s
    raise UserError(f'레이어가 없어요: {sid}')


def save_mask(proj, sid, png_bytes):
    s = find_slot(proj, sid)
    d = osp.join(ui_dir(proj['name']), 'masks')
    os.makedirs(d, exist_ok=True)
    m = Image.open(__import__('io').BytesIO(png_bytes)).convert('L')
    src = Image.open(src_img(proj['name']))
    if m.size != src.size:
        m = m.resize(src.size, Image.NEAREST)
    a = np.array(m) > 127
    if not a.any():
        s.pop('erase', None)
        return proj
    f = osp.join(d, f"{s['id']}_erase.png")
    Image.fromarray((a * 255).astype(np.uint8)).save(f)
    s['erase'] = osp.relpath(f, project_dir(proj['name'])).replace('\\', '/')
    return proj


# ---------------------------------------------------------------- line cut

def cut_by_line(im, points, width=3, min_px=50):
    """Split an RGBA layer along a drawn polyline. Returns piece images (largest first).

    The line is a wall; pieces are the 4-connected parts left over. Wall pixels and crumbs under min_px
    go to the nearest real piece, so the pieces add up to the layer exactly."""
    H, W = im.shape[:2]
    wall = np.zeros((H, W), np.uint8)
    pts = np.array([[int(round(x)), int(round(y))] for x, y in points], np.int32)
    if len(pts) < 2:
        raise UserError('선은 점이 2개 이상이어야 해요')
    cv2.polylines(wall, [pts], False, 1, thickness=max(1, int(width)))
    body = (im[..., 3] > 0)
    n, cc, st, _ = cv2.connectedComponentsWithStats((body & (wall == 0)).astype(np.uint8), connectivity=4)
    big = [i for i in range(1, n) if st[i, cv2.CC_STAT_AREA] >= min_px]
    if len(big) < 2:
        raise UserError('선이 레이어를 둘 이상으로 나누지 못했어요 (선을 레이어 끝까지 그어 주세요)')
    big.sort(key=lambda i: -st[i, cv2.CC_STAT_AREA])
    lab = np.zeros((H, W), np.int32)
    for k, i in enumerate(big, 1):
        lab[cc == i] = k
    # nearest piece for the rest of the layer (wall pixels, crumbs)
    rest = body & (lab == 0)
    if rest.any():
        _, idx = cv2.distanceTransformWithLabels((lab == 0).astype(np.uint8), cv2.DIST_L2, 5,
                                                 labelType=cv2.DIST_LABEL_PIXEL)
        seeds = np.zeros(idx.max() + 1, np.int32)
        seeds[idx[lab > 0]] = lab[lab > 0]
        lab[rest] = seeds[idx[rest]]
    pieces = []
    for k in range(1, len(big) + 1):
        p = im.copy()
        p[lab != k] = 0
        pieces.append(p)
    return pieces


def cut_slot(proj, sid, points, width=3):
    s = find_slot(proj, sid)
    f, _ = build_slot(proj, s)
    pieces = cut_by_line(np.array(Image.open(f).convert('RGBA')), points, width)
    d = osp.join(ui_dir(proj['name']), 'cut', s['id'])
    if osp.isdir(d):
        shutil.rmtree(d)
    os.makedirs(d)
    files = []
    for i, p in enumerate(pieces, 1):
        out = osp.join(d, f'{i:02d}.png')
        Image.fromarray(p).save(out)
        files.append(rel(out))
    return files


def cand_seeds(seeds=None, candidates=3):
    """Seeds for the drawing candidates (amodal / inpaint): the person's list, or 0..n-1."""
    if seeds is None or seeds == []:
        return list(range(max(1, min(CAND_MAX, int(candidates)))))
    try:
        seeds = [int(s) for s in seeds]
    except (TypeError, ValueError):
        raise UserError('seed는 숫자여야 해요')
    if not 1 <= len(seeds) <= CAND_MAX:
        raise UserError(f'후보 seed는 1~{CAND_MAX}개여야 해요 (지금 {len(seeds)}개)')
    if len(set(seeds)) != len(seeds):
        raise UserError('같은 seed가 두 번 들어 있어요')
    if any(not 0 <= s < 2 ** 31 for s in seeds):
        raise UserError('seed는 0 이상이어야 해요')
    return seeds


def copy_from_src(proj, sid, mask_png):
    """원본에서 가져오기: inside the painted area, the layer takes the ORIGINAL picture's colour pixel for pixel
    (e.g. a small tattoo or a logo the image model cannot redraw). The layer keeps its own shape (alpha).
    No model, so it is instant. Returns (data-relative path of the preview, copied px)."""
    s = find_slot(proj, sid)
    lay = np.array(Image.open(build_slot(proj, s)[0]).convert('RGBA'))
    src = np.array(Image.open(src_img(proj['name'])).convert('RGBA'))
    d = osp.join(ui_dir(proj['name']), 'fromsrc')
    os.makedirs(d, exist_ok=True)
    mf = osp.join(d, f"{s['id']}_mask.png")
    if not save_brush_mask(mf, mask_png, (lay.shape[1], lay.shape[0])):
        raise UserError('가져올 곳을 붓으로 칠해 주세요')
    m = (np.array(Image.open(mf)) > 127) & (lay[..., 3] > 0) & (src[..., 3] > 0)
    if not m.any():
        raise UserError('칠한 곳에 이 레이어가 없어요 (레이어 위를 칠해 주세요)')
    out = lay.copy()
    out[m, :3] = src[m, :3]
    f = osp.join(d, f"{s['id']}_{uuid.uuid4().hex[:6]}.png")
    for old in os.listdir(d):  # one preview per layer
        if old.startswith(s['id'] + '_') and not old.endswith('_mask.png'):
            try:
                os.remove(osp.join(d, old))
            except OSError:
                pass
    Image.fromarray(out).save(f)
    return rel(f), int(m.sum())


def reset_touch(proj, sid):
    """손질 초기화: back to the seed's own layer (erase mask, applied picture, despill, left/right split go).
    Name, seed, colour way, order and PSD on/off stay."""
    s = find_slot(proj, sid)
    for k in TOUCH_KEYS:
        s.pop(k, None)
    s.update(s.get('base') or {})  # a piece goes back to the piece (its shape from the split), not the whole layer
    return proj


def unsplit(proj, sid):
    """나누기 전으로: replace every piece of the slot's group by the slot as it was before the split."""
    s = find_slot(proj, sid)
    if not s.get('group') or not s.get('from_slot'):
        raise UserError('나눈 조각이 아니에요')
    group = [x for x in proj['slots'] if x.get('group') == s['group']]
    i = proj['slots'].index(group[0])
    orig = dict(s['from_slot'])
    proj['slots'] = [x for x in proj['slots'] if x.get('group') != s['group']]
    proj['slots'][i:i] = [orig]
    proj['slots'] = clean_slots(proj['slots'])
    return proj


def keep_applied(proj, p, sid):
    """Copy a picked result into webui/applied/: the job folders (cut/, split/, amodal/, inpaint/) are wiped
    when the same layer runs again, which would take the layer's picture with them."""
    d = osp.join(ui_dir(proj['name']), 'applied')
    os.makedirs(d, exist_ok=True)
    out = osp.join(d, f'{sid}_{uuid.uuid4().hex[:8]}.png')
    shutil.copy(p, out)
    return osp.relpath(out, project_dir(proj['name'])).replace('\\', '/')


def apply_pieces(proj, sid, files, names=None):
    """Replace a slot by pieces (each keeps run/tag for depth; png = the piece; split/erase already applied)."""
    s = find_slot(proj, sid)
    i = proj['slots'].index(s)
    new = []
    gid = uuid.uuid4().hex[:8]  # the pieces remember the slot they came from (나누기 전으로)
    for k, f in enumerate(files):
        p = safe_path(f, roots=(PROJECTS,))
        nm = (names[k] if names and k < len(names) and names[k] else f"{s['name']}_{k + 1}")
        ns = {kk: vv for kk, vv in s.items() if kk not in ('split', 'split_cut', 'erase', 'png', 'needs_split',
                                                            'depth')}
        nid = uuid.uuid4().hex[:8]
        png = keep_applied(proj, p, nid)
        ns.update(id=nid, name=nm, png=png, group=gid, from_slot=dict(s), base={'png': png})
        new.append(ns)
    proj['slots'][i:i + 1] = new
    proj['slots'] = clean_slots(proj['slots'])
    return proj


def apply_png(proj, sid, f, despill=None):
    s = find_slot(proj, sid)
    p = safe_path(f, roots=(PROJECTS,))
    for k in ('split', 'split_cut', 'erase'):
        s.pop(k, None)
    s['png'] = keep_applied(proj, p, s['id'])
    if despill:
        s['despill'] = despill
    return proj


# ---------------------------------------------------------------- tool commands

def python_exe():
    return sys.executable


def ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def seethrough_cmd(src, out_dir, seed, head_grow=0):
    ps = 'powershell' if os.name == 'nt' else 'pwsh'
    script = osp.join(TOOLS, 'run_seethrough.ps1')
    extra = "@('--no_group_offload','--tblr_split','--seed','%d')" % int(seed)
    # -Command with & keeps the -Extra array whole (-File passes only its first value, docs/INSTALL.md)
    line = f"& {ps_quote(script)} -Src {ps_quote(src)} -OutDir {ps_quote(out_dir)} -Extra {extra} -HeadGrow {int(head_grow)}"
    return [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', line]


def text_layers_cmd(image, out_dir, parts):
    cmd = [python_exe(), osp.join(TOOLS, 'text_layers.py'), '--image', image, '--out', out_dir]
    if not parts:
        raise UserError('나눌 부위를 하나 이상 적어 주세요')
    for nm, txt in parts:
        nm, txt = safe_name(nm), str(txt).strip()
        if not txt:
            raise UserError(f'{nm}: 설명이 비었어요')
        cmd += ['--part', f'{nm}={txt}']
    return cmd


def save_brush_mask(path, png_bytes, size):
    """A mask painted on the page (any opaque, non-black pixel = on) -> white/black PNG at the page size.
    Returns the number of pixels that are on."""
    m = Image.open(__import__('io').BytesIO(png_bytes)).convert('RGBA')
    if m.size != size:
        m = m.resize(size, Image.NEAREST)
    a = np.array(m)
    on = (a[..., 3] > 0) & (a[..., :3].max(-1) > 0)
    Image.fromarray((on * 255).astype(np.uint8)).save(path)
    return int(on.sum())


def inpaint_cmd(image, mask, out, prompt, negative=None, seed=0):
    """Redraw the painted area of a layer (tools/mask_inpaint.py), one candidate per call."""
    if not str(prompt).strip():
        raise UserError('프롬프트를 적어 주세요')
    cmd = [python_exe(), osp.join(TOOLS, 'mask_inpaint.py'), '--image', image, '--mask', mask, '--out', out,
           '--prompt', str(prompt), '--seed', str(int(seed))]
    if negative:
        cmd += ['--negative', str(negative)]
    return cmd


def amodal_cmd(target, fronts, out, prompt, negative=None, mode='key', seed=0, shape=None):
    """One candidate per call (--candidates 1 --seed N), so the person can pick among them.
    shape: optional mask (white = the part may be drawn there), painted on the page."""
    if mode not in ('key', 'hull'):
        raise UserError(f'모르는 방식: {mode}')
    if not fronts:
        raise UserError('앞 레이어를 하나 이상 골라 주세요')
    if not str(prompt).strip():
        raise UserError('프롬프트를 적어 주세요')
    cmd = [python_exe(), osp.join(TOOLS, 'amodal_complete.py'), '--mode', mode, '--candidates', '1',
           '--seed', str(int(seed)), '--target', target, '--out', out, '--prompt', str(prompt)]
    for f in fronts:
        cmd += ['--front', f]
    if shape:
        cmd += ['--shape', shape]
    if negative:
        cmd += ['--negative', str(negative)]
    return cmd


# ---------------------------------------------------------------- jobs: see jobstore.py

def log_tail(path, n=40):
    if not osp.isfile(path):
        return ''
    with open(path, 'rb') as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - 16000))
        txt = fh.read().decode('utf-8', errors='replace')
    lines = re.split(r'[\r\n]+', txt)  # tqdm uses \r
    return '\n'.join(lines[-n:])


# ---------------------------------------------------------------- environment check

def env_info():
    info = {'python': sys.executable, 'repo': REPO, 'os': os.name}
    root = os.environ.get('I2L_ROOT') or REPO
    info['i2l_root'] = root
    info['see_through'] = osp.isdir(osp.join(root, 'see-through'))
    info['hf_cache'] = osp.isdir(osp.join(root, 'hf_cache'))
    try:
        r = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,memory.used', '--format=csv,noheader'],
                           capture_output=True, text=True, timeout=10)
        info['gpu'] = r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        info['gpu'] = ''
    return info
