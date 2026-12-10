"""Web UI steps 8-9: split the confirmed v1 layers for rigging, then confirm v2 (docs/WORKFLOW.md 8-9).

  8. 리깅용 나누기 ✋  joint cut (knee, elbow, wrist: tools/split_joint.py), chain cut (twin tails:
                      tools/split_chain.py), left/right at a column (eyes), expression parts (an edited picture
                      -> See-through -> tools/face_parts.py)
  9. v2 확정          final_v2/: layers, rig.json, PSD (+ hidden variants), Stretchy PSD, v1 diff, pose sheet

State: webui_projects/<name>/rig/state.json. Paths in it are relative to the project folder.
The bones made here are TEST bones only (to see that the pieces bend without gaps); the rigging itself is out
of this project's scope (README). The CLI part (`python rig.py build --project NAME`) is what the step-9 job runs.
"""
import argparse
import io
import json
import os
import os.path as osp
import re
import shutil
import subprocess
import sys
import time
import uuid

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, osp.dirname(osp.abspath(__file__)))
import core  # noqa: E402
from core import UserError  # noqa: E402

HEAD_TAGS = {'front hair', 'back hair', 'face', 'irides', 'eyelash', 'eyewhite', 'eyebrow', 'mouth', 'nose', 'ears',
             'earwear', 'headwear', 'eyewear'}
EYES = ['eyelash', 'irides', 'eyewhite', 'eyebrow']
FACE_TAGS = EYES + ['mouth']
EX_GROUPS = {'eyes': ['eyelash', 'irides', 'eyewhite'], 'eyebrows': ['eyebrow'], 'mouth': ['mouth']}
EXTRAS = ['blush', 'sweat', 'tears']  # face_parts.py marks, drawn right in front of the face
SUBJECT = {'l': 'r', 'r': 'l'}  # our l/r = viewer side; Stretchy's skeleton uses the character's own side
STRETCHY_SIDED = {'handwear', 'legwear', 'footwear', 'ears', 'eyelash', 'irides', 'eyewhite', 'eyebrow'}
FONT = 'C:/Windows/Fonts/malgun.ttf'


# ---------------------------------------------------------------- paths / state

def rig_dir(name):
    return osp.join(core.project_dir(name), 'rig')


def state_file(name):
    return osp.join(rig_dir(name), 'state.json')


def v1_dir(name):
    return osp.join(core.project_dir(name), 'final_v1')


def v2_dir(name):
    return osp.join(core.project_dir(name), 'final_v2')


def prel(name, p):
    """project-relative path (what the state keeps)"""
    return osp.relpath(osp.abspath(p), core.project_dir(name)).replace('\\', '/')


def pabs(name, r):
    p = osp.realpath(osp.join(core.project_dir(name), r))
    if not p.startswith(osp.realpath(core.project_dir(name)) + os.sep):
        raise UserError(f'허용되지 않은 경로: {r}')
    return p


def load_rgba(p):
    return np.array(Image.open(p).convert('RGBA'))


def bbox(a):
    ys, xs = np.nonzero(a[..., 3] > 16)
    if not len(ys):
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def v1_layers(name):
    """final_v1 layers, front first: name, tag, side (from a -l/-r name), hidden, file."""
    mj = osp.join(v1_dir(name), 'mix.json')
    if not osp.isfile(mj):
        raise UserError('7단계 확정(final_v1)이 아직 없어요. 7단계에서 먼저 확정해 주세요.')
    m = json.load(open(mj, encoding='utf-8'))
    out = []
    for L in m['layers_front_to_back']:
        nm = L['name']
        side = nm[-1] if len(nm) > 2 and nm[-2] == '-' and nm[-1] in 'lr' else None
        out.append({'name': nm, 'tag': L.get('tag') or nm, 'side': side, 'hidden': bool(L.get('hidden')),
                    'file': osp.join(v1_dir(name), L['file'])})
    return out


def load_state(name, create=True):
    f = state_file(name)
    if osp.isfile(f):
        return json.load(open(f, encoding='utf-8'))
    if not create:
        return None
    return init_state(name)


def save_state(name, st):
    os.makedirs(rig_dir(name), exist_ok=True)
    tmp = state_file(name) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(st, fh, ensure_ascii=False, indent=1)
    for k in range(40):  # Windows: a reader may hold the file for a moment (same as core.save_project)
        try:
            os.replace(tmp, state_file(name))
            return st
        except PermissionError:
            if k == 39:
                raise
            time.sleep(0.05)


def new_id():
    return uuid.uuid4().hex[:8]


def top_centre(a, rows=12, down=10):
    ys, xs = np.nonzero(a[..., 3] > 16)
    m = ys < ys.min() + rows
    return [round(float(xs[m].mean()), 1), int(ys.min() + down)]


def init_state(name):
    """Start (or start again) from final_v1: every v1 layer becomes a part on the body or head test bone."""
    layers = v1_layers(name)
    d = rig_dir(name)
    if osp.isdir(d):
        for sub in ('parts', 'work'):
            shutil.rmtree(osp.join(d, sub), ignore_errors=True)
    os.makedirs(osp.join(d, 'parts'), exist_ok=True)
    old = load_state(name, create=False) if osp.isfile(state_file(name)) else None
    parts, imgs = [], {}
    for L in layers:
        pid = new_id()
        f = osp.join(d, 'parts', f'{pid}.png')
        shutil.copy(L['file'], f)
        imgs[pid] = load_rgba(f)
        parts.append({'id': pid, 'name': L['name'], 'tag': L['tag'], 'side': L['side'], 'hidden': L['hidden'],
                      'v1': L['name'], 'file': prel(name, f),
                      'bone': 'head' if L['tag'] in HEAD_TAGS else 'body'})
    union = np.zeros(next(iter(imgs.values())).shape[:2], bool)
    for p in parts:
        if p['bone'] == 'body':
            union |= imgs[p['id']][..., 3] > 16
    ys, xs = np.nonzero(union) if union.any() else (np.array([512]), np.array([512]))
    hip = next((p for p in parts if p['tag'] == 'bottomwear'), None)
    hy = bbox(imgs[hip['id']])[1] if hip and bbox(imgs[hip['id']]) else int(ys.min() + 0.6 * (ys.max() - ys.min()))
    bones = {'body': {'parent': None, 'pivot': [round(float(xs.mean()), 1), int(hy)], 'kind': 'root',
                      'from': 'estimated: middle of the body layers, top of the skirt (bottomwear)'}}
    face = next((p for p in parts if p['tag'] == 'face'), None)
    if face is not None and bbox(imgs[face['id']]):
        fy, fx = np.nonzero(imgs[face['id']][..., 3] > 16)
        hp = [round(float(fx[fy > fy.max() - 6].mean()), 1), int(fy.max())]
        hfrom = 'estimated: centre of the lowest 6 rows of the face layer'
    else:
        hp, hfrom = [bones['body']['pivot'][0], int(ys.min() + 0.4 * (ys.max() - ys.min()))], 'estimated (no face layer)'
    bones['head'] = {'parent': 'body', 'pivot': hp, 'kind': 'head', 'from': hfrom}
    st = {'v1_stamp': osp.getmtime(osp.join(v1_dir(name), 'mix.json')), 'created': time.strftime('%Y-%m-%d %H:%M:%S'),
          'parts': parts, 'bones': bones, 'groups': {}, 'wholes': {}, 'eye_split': None,
          'expr': (old or {}).get('expr', {})}  # expressions do not depend on the v1 layers: keep them
    return save_state(name, st)


def v1_changed(name, st):
    mj = osp.join(v1_dir(name), 'mix.json')
    return osp.isfile(mj) and abs(osp.getmtime(mj) - st.get('v1_stamp', 0)) > 1


def find_part(st, pid):
    if not core.ID_RE.fullmatch(str(pid)):
        raise UserError(f'조각 id가 이상해요: {pid!r}')
    for p in st['parts']:
        if p['id'] == pid:
            return p
    raise UserError(f'조각이 없어요: {pid}')


def part_name(nm):
    """a part name becomes a PSD layer and a file name: drop what a file name cannot hold (spaces stay, like v1)"""
    nm = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', str(nm or '')).strip(' ._')
    if not nm:
        raise UserError('이름이 비었어요')
    return nm[:80]


def unique(st, nm, skip=()):
    nm = part_name(nm)
    names = {p['name'] for p in st['parts'] if p['id'] not in skip}
    out, i = nm, 2
    while out in names:
        out, i = f'{nm}_{i}', i + 1
    return out


def unique_bone(st, nm):
    out, i = nm, 2
    while out in st['bones']:
        out, i = f'{nm}_{i}', i + 1
    return out


def work_dir(name, pid, op):
    d = osp.join(rig_dir(name), 'work', pid, op)
    if osp.isdir(d):
        shutil.rmtree(d)
    os.makedirs(d)
    return d


def run_tool(args, timeout=300):
    r = subprocess.run([core.python_exe(), *args], capture_output=True, text=True, timeout=timeout,
                       encoding='utf-8', errors='replace')
    if r.returncode:
        tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
        raise UserError('도구가 실패했어요: ' + ' / '.join(tail))
    return r.stdout


def set_order(st, ids):
    have = {p['id']: p for p in st['parts']}
    if sorted(ids) != sorted(have):
        raise UserError('조각 목록이 바뀌었어요. 새로고침해 주세요.')
    st['parts'] = [have[i] for i in ids]
    return st


def update_part(st, pid, new_name=None, hidden=None):
    p = find_part(st, pid)
    if new_name is not None and new_name != p['name']:
        p['name'] = unique(st, new_name, skip={pid})
    if hidden is not None:
        p['hidden'] = bool(hidden)
    return st


def own_bone(st, p):
    """the part turns on a bone of its own: a bone its split made (thigh and shin, a tail piece) or one it owns
    (a forearm cut again at the wrist keeps the forearm bone)"""
    b = st['bones'].get(p['bone']) or {}
    return b.get('owner') == p['id'] or bool(p.get('group') and b.get('group') == p['group'])


def set_bone(st, pid, bone):
    """The person puts a part on another test bone so it moves with that piece (a shoe on the shin, a hair clip on
    a twin tail). The first change keeps the automatic bone as bone0; picking it again drops the mark."""
    p = find_part(st, pid)
    bone = str(bone or '')
    if bone not in st['bones']:
        raise UserError(f'뼈가 없어요: {bone}')
    if bone == p['bone']:
        return st
    if own_bone(st, p):
        raise UserError('이 조각은 자기 뼈를 가진 조각이에요 (나눈 조각). 다른 조각을 이 뼈에 붙여 주세요.')
    if 'bone0' not in p:
        p['bone0'] = p['bone']
    p['bone'] = bone
    if p['bone'] == p['bone0']:
        p.pop('bone0')
    return st


# ---------------------------------------------------------------- joint (knee, elbow, wrist)

def _upper_point(cut):
    """a point a little above the middle of the cut line (which side is 'upper')"""
    x0, y0, x1, y1 = cut
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    n = np.array([-(y1 - y0), x1 - x0], float)
    n /= np.linalg.norm(n) + 1e-9
    if n[1] > 0:
        n = -n
    return mx + 20 * n[0], my + 20 * n[1]


def _points(v, least=2):
    try:
        pts = [[float(x), float(y)] for x, y in v or []]
    except (TypeError, ValueError):
        return None
    return pts if len(pts) >= least else None


def joint_preview(name, pid, cut, names, cap=True, front='second', line=None, cap_px=None):
    """cut = x0,y0,x1,y1 (straight) or line = [[x,y], ...] (curve). cap False = no cap;
    cap_px = the cap radius (None = half the part width at the cut)."""
    st = load_state(name)
    p = find_part(st, pid)
    if line is not None:
        line = _points(line)
        if not line:
            raise UserError('곡선은 점이 2개 이상이어야 해요')
        if len(line) == 2:  # two points: a straight cut
            cut, line = line[0] + line[1], None
    if line is not None:
        cut = line[0] + line[-1]  # only for "which side is upper"
    try:
        cut = [float(v) for v in cut]
    except (TypeError, ValueError):
        cut = []
    if len(cut) != 4 or (cut[0] - cut[2]) ** 2 + (cut[1] - cut[3]) ** 2 < 25:
        raise UserError('자를 선을 그어 주세요 (그림에서 두 점을 클릭)')
    if cap_px not in (None, ''):
        try:
            cap_px = int(cap_px)
        except (TypeError, ValueError):
            raise UserError('관절 캡 크기는 숫자(px)로 적어 주세요')
        if not 1 <= cap_px <= 400:
            raise UserError('관절 캡 크기는 1~400px이에요 (비우면 자동)')
    else:
        cap_px = None
    names = [core.safe_name(n) for n in (names or [])]
    if len(names) != 2 or names[0] == names[1]:
        raise UserError('위·아래 조각 이름을 서로 다르게 적어 주세요')
    if front not in ('first', 'second'):
        raise UserError(f'모르는 앞 조각: {front}')
    d = work_dir(name, pid, 'joint')
    fs = _upper_point(cut)
    args = [osp.join(core.TOOLS, 'split_joint.py'), '--layer', pabs(name, p['file']), '--out_dir', d,
            '--names', ','.join(names), '--first_side', f'{fs[0]:.1f},{fs[1]:.1f}', '--front', front]
    if line is not None:
        args += ['--line', ','.join(f'{v:.1f}' for q in line for v in q)]
    else:
        args += ['--cut', ','.join(f'{v:.1f}' for v in cut)]
    if not cap:
        args += ['--cap', '0']
    elif cap_px:
        args += ['--cap', str(cap_px)]
    try:
        run_tool(args)
    except UserError as e:
        if 'does not cross' in str(e):
            raise UserError('선이 이 조각을 지나가지 않아요. 조각 위를 가로지르게 그어 주세요.')
        raise
    info = json.load(open(osp.join(d, 'joint.json'), encoding='utf-8'))
    info.update(kind='joint', names=names, cap=bool(cap), front=front, input=line or cut)
    json.dump(info, open(osp.join(d, 'preview.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    return preview_result(name, d, info)


def preview_result(name, d, info):
    files = [osp.join(d, n + '.png') for n in info['order_front_to_back']]
    chk = [c for c in ('joint_check.png', 'chain_check.png') if osp.isfile(osp.join(d, c))]
    return {'kind': info['kind'], 'names': info['order_front_to_back'], 'sent': info['names'],
            'files': [core.rel(f) for f in files], 'check': core.rel(osp.join(d, chk[0])) if chk else None,
            'info': {k: info[k] for k in ('pivot', 'joints', 'width_px', 'cap_px', 'overlap_px', 'feather_px')
                     if k in info}}


def _copy_piece(name, src, pid):
    f = osp.join(rig_dir(name), 'parts', f'{pid}.png')
    shutil.copy(src, f)
    return prel(name, f)


def _piece_bone(st, p, img, gid, added, kind, name, rows=12, down=10):
    """Bone for the upper/first piece: the part's own bone when it already has one (a forearm cut again at the
    wrist), else a new bone under the part's bone at the top of the piece (shoulder, hip, root of a tail)."""
    b = st['bones'].get(p['bone'])
    if b and b.get('owner') == p['id']:
        return p['bone'], ('owner', p['bone'], p['id'])
    bn = unique_bone(st, name)
    st['bones'][bn] = {'parent': p['bone'], 'pivot': top_centre(img, rows, down), 'kind': kind, 'group': gid,
                       'from': f'estimated: centre of the top {rows} rows of {name}, {down}px down'}
    added.append(bn)
    return bn, None


def apply_preview(name, pid, names=None):
    """Replace the part by the pieces of its last preview (joint or chain)."""
    st = load_state(name)
    p = find_part(st, pid)
    i = st['parts'].index(p)
    d = None
    for op in ('joint', 'chain'):
        cand = osp.join(rig_dir(name), 'work', pid, op, 'preview.json')
        if osp.isfile(cand) and (d is None or osp.getmtime(cand) > osp.getmtime(osp.join(d, 'preview.json'))):
            d = osp.dirname(cand)
    if d is None:
        raise UserError('먼저 미리보기를 만들어 주세요')
    info = json.load(open(osp.join(d, 'preview.json'), encoding='utf-8'))
    gid, added = new_id(), []
    rename = dict(zip(info['names'], names or info['names']))
    pieces = []
    if info['kind'] == 'joint':
        up, lo = info['names']
        up_img = load_rgba(osp.join(d, up + '.png'))
        ids = {n: new_id() for n in info['order_front_to_back']}
        ub, owner = _piece_bone(st, p, up_img, gid, added, 'upper', rename[up])
        lb = unique_bone(st, rename[lo])
        st['bones'][lb] = {'parent': ub, 'pivot': info['pivot'], 'kind': 'joint' if info['cap'] else 'wrist',
                           'owner': ids[lo], 'group': gid,
                           'from': 'cut line drawn by the person (middle of the line inside the part)'}
        added.append(lb)
        if owner:
            st['bones'][ub]['owner'] = ids[up]
        for n in info['order_front_to_back']:
            is_line = n.endswith('_joint_line')
            base = n[:-len('_joint_line')] if is_line else n
            nm = rename.get(base, base) + ('_joint_line' if is_line else '')
            pieces.append({**{k: p[k] for k in ('tag', 'side', 'v1', 'hidden')}, 'id': ids[n],
                           'name': unique(st, nm, skip={p['id']}), 'bone': ub if base == up else lb,
                           'file': _copy_piece(name, osp.join(d, n + '.png'), ids[n]), 'group': gid,
                           **({'joint_line': True} if is_line else {})})
            st['parts'].append(pieces[-1])  # temporarily, so unique() sees the new names
    else:  # chain: names top to bottom, each piece turns around the line above it
        top = info['names_top_to_bottom']
        ids = {n: new_id() for n in top}
        bones, owner = {}, None
        for k, n in enumerate(top):
            if k == 0:
                bones[n], owner = _piece_bone(st, p, load_rgba(osp.join(d, n + '.png')), gid, added, 'chain_root',
                                              rename[n], rows=12, down=6)
                if owner:
                    st['bones'][bones[n]]['owner'] = ids[n]
            else:
                bn = unique_bone(st, rename[n])
                st['bones'][bn] = {'parent': bones[top[k - 1]], 'pivot': info['joints'][k - 1]['pivot'],
                                   'kind': 'chain', 'owner': ids[n], 'group': gid,
                                   'from': 'line drawn by the person (middle of its two ends)'}
                added.append(bn)
                bones[n] = bn
        for n in info['order_front_to_back']:
            pieces.append({**{k: p[k] for k in ('tag', 'side', 'v1', 'hidden')}, 'id': ids[n],
                           'name': unique(st, rename[n], skip={p['id']}), 'bone': bones[n],
                           'file': _copy_piece(name, osp.join(d, n + '.png'), ids[n]), 'group': gid})
            st['parts'].append(pieces[-1])
        whole = osp.join(rig_dir(name), 'parts', f'{gid}_whole.png')
        shutil.copy(pabs(name, p['file']), whole)  # the uncut part, a swap-in variant (tails_whole)
        st['wholes'][gid] = {'name': p['name'], 'file': prel(name, whole)}
    new_ids = {x['id'] for x in pieces}
    st['parts'] = [x for x in st['parts'] if x['id'] not in new_ids]
    k = st['parts'].index(p)
    st['parts'][k:k + 1] = pieces
    st['groups'][gid] = {'from': p, 'bones_added': added, 'owner': owner, 'kind': info['kind'], 'at': i,
                         'pieces': [x['id'] for x in pieces]}
    shutil.rmtree(d, ignore_errors=True)
    return save_state(name, st)


# ---------------------------------------------------------------- chain (twin tails)

def _per_line(v, n, what, default):
    """one number for every line or one per line -> list of n ints (0..200)"""
    if v in (None, '', []):
        v = default
    v = v if isinstance(v, list) else [v]
    try:
        v = [int(float(x)) for x in v]
    except (TypeError, ValueError):
        raise UserError(f'{what}은(는) 숫자(px)로 적어 주세요')
    if len(v) == 1:
        v = v * n
    if len(v) != n or any(not 0 <= x <= 200 for x in v):
        raise UserError(f'{what}: 선마다 0~200px (선 {n}개)')
    return v


def chain_preview(name, pid, lines, names, front='top', feather=8, overlap=14):
    st = load_state(name)
    p = find_part(st, pid)
    lines = [ln for ln in (lines or []) if len(ln) >= 2]
    if not lines:
        raise UserError('자를 선을 하나 이상 그어 주세요 (점을 2개 이상 찍고 "이 선 끝내기")')
    names = [core.safe_name(n) for n in (names or [])]
    if len(names) != len(lines) + 1 or len(set(names)) != len(names):
        raise UserError(f'선이 {len(lines)}개라 조각 이름 {len(lines) + 1}개가 서로 달라야 해요 (위에서 아래 순서)')
    if front not in ('top', 'bottom'):
        raise UserError(f'모르는 앞 조각: {front}')
    overlap = _per_line(overlap, len(lines), '겹침', 14)
    feather = _per_line(feather, len(lines), '흐림', 8)
    img = load_rgba(pabs(name, p['file']))
    d = work_dir(name, pid, 'chain')
    lined = img.copy()
    for ln in lines:  # the tool reads pure red lines drawn on a copy of the layer
        pts = np.array([[int(round(x)), int(round(y))] for x, y in ln], np.int32)
        cv2.polylines(lined, [pts], False, (255, 0, 0, 255), thickness=3)
    lf = osp.join(d, 'lined.png')
    Image.fromarray(lined).save(lf)
    try:
        run_tool([osp.join(core.TOOLS, 'split_chain.py'), '--layer', pabs(name, p['file']), '--lined', lf,
                  '--out_dir', d, '--names', ','.join(names), '--front', front,
                  '--feather', ','.join(map(str, feather)), '--overlap', ','.join(map(str, overlap))])
    except UserError as e:
        if 'do not split' in str(e):
            raise UserError(f'선이 조각을 {len(lines) + 1}개로 나누지 못했어요. 선마다 조각을 끝에서 끝까지 가로지르게 그어 주세요.')
        raise
    info = json.load(open(osp.join(d, 'chain.json'), encoding='utf-8'))
    info.update(kind='chain', names=names, input=lines)
    json.dump(info, open(osp.join(d, 'preview.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    return preview_result(name, d, info)


# ---------------------------------------------------------------- left / right at a column (eyes)

def lr_suggest(name, ids):
    """Column between the two halves with the fewest pixels (middle 40% of the span), like face_parts.eye_cut."""
    st = load_state(name)
    u = None
    for pid in ids or []:
        a = load_rgba(pabs(name, find_part(st, pid)['file']))[..., 3] > 16
        u = a.astype(np.int32) if u is None else u + a
    if u is None or not u.any():
        raise UserError('나눌 조각을 골라 주세요')
    cols = u.sum(0)
    xs = np.nonzero(cols)[0]
    lo, hi = int(xs.min() + (xs.max() - xs.min()) * 0.3), int(xs.min() + (xs.max() - xs.min()) * 0.7)
    if hi <= lo:
        return int(xs.min())
    return lo + int(np.argmin(cols[lo:hi]))


def lr_apply(name, ids, x):
    st = load_state(name)
    x = int(x)
    if not ids:
        raise UserError('나눌 조각을 골라 주세요')
    for pid in ids:
        p = find_part(st, pid)
        img = load_rgba(pabs(name, p['file']))
        if not 0 < x < img.shape[1]:
            raise UserError(f'나눌 위치가 그림 밖이에요: x={x}')
        l, r = img.copy(), img.copy()
        l[:, x:] = 0
        r[:, :x] = 0
        if not (l[..., 3] > 16).any() or not (r[..., 3] > 16).any():
            raise UserError(f"{p['name']}: x={x}에서 나누면 한쪽이 비어요")
        gid = new_id()
        pieces = []
        for side, a in (('l', l), ('r', r)):
            nid = new_id()
            f = osp.join(rig_dir(name), 'parts', f'{nid}.png')
            Image.fromarray(a).save(f)
            pieces.append({**{k: p[k] for k in ('tag', 'v1', 'hidden', 'bone')}, 'side': side, 'id': nid,
                           'name': unique(st, f"{p['name']}_{side}"), 'file': prel(name, f), 'group': gid})
            st['parts'].append(pieces[-1])
        new_ids = {q['id'] for q in pieces}
        st['parts'] = [q for q in st['parts'] if q['id'] not in new_ids]
        k = st['parts'].index(p)
        st['parts'][k:k + 1] = pieces
        st['groups'][gid] = {'from': p, 'bones_added': [], 'owner': None, 'kind': 'lr', 'x': x,
                             'pieces': [q['id'] for q in pieces]}
        if p['tag'] in EYES:
            st['eye_split'] = x
    return save_state(name, st)


# ---------------------------------------------------------------- undo / expressions

def undo(name, pid):
    """나누기 전으로: the pieces of the part's last split go back to the one part."""
    st = load_state(name)
    p = find_part(st, pid)
    gid = p.get('group')
    g = st['groups'].get(gid) if gid else None
    if not g:
        raise UserError('나눈 조각이 아니에요')
    pieces = [x for x in st['parts'] if x.get('group') == gid]
    gone = [i for i in g.get('pieces', []) if i not in {x['id'] for x in pieces}]
    if gone:  # a piece of this split was split again: undo that first, or the parts would be doubled
        raise UserError('이 조각과 같이 나뉜 조각 중 또 나눈 것이 있어요. 그쪽을 먼저 나누기 전으로 되돌려 주세요.')
    put_back = []  # parts the person put on a bone of this split (a shoe on the shin) go back
    for b in g['bones_added']:
        put_back += [x for x in st['parts'] if x['bone'] == b and x.get('group') != gid and 'bone0' in x]
        users = [x['name'] for x in st['parts'] if x['bone'] == b and x.get('group') != gid and 'bone0' not in x]
        kids = [k for k, v in st['bones'].items() if v.get('parent') == b and v.get('group') != gid]
        if users or kids:
            raise UserError(f"이 조각을 또 나눈 조각이 있어요 ({', '.join(users + kids)}). 그쪽을 먼저 나누기 전으로 되돌려 주세요.")
    k = st['parts'].index(pieces[0])
    st['parts'] = [x for x in st['parts'] if x.get('group') != gid]
    st['parts'][k:k] = [g['from']]
    for b in g['bones_added']:
        st['bones'].pop(b, None)
    for x in put_back:  # its first bone when that is still there, else the uncut part's bone
        x['bone'] = x['bone0'] if x['bone0'] in st['bones'] else g['from']['bone']
        if x['bone'] == x['bone0']:
            x.pop('bone0')
    if g.get('owner'):
        _, bn, old = g['owner']
        if bn in st['bones']:
            st['bones'][bn]['owner'] = old
    st['wholes'].pop(gid, None)
    st['groups'].pop(gid)
    for x in pieces:
        for k in ('file', 'untouched'):
            try:
                if x.get(k):
                    os.remove(pabs(name, x[k]))
            except OSError:
                pass
    return save_state(name, st)


# ---------------------------------------------------------------- touch up a piece (erase, restore, redraw)

def _mask(png_bytes, size):
    """a mask painted on the page -> bool array at the picture size"""
    m = Image.open(io.BytesIO(png_bytes)).convert('RGBA')
    if m.size != size:
        m = m.resize(size, Image.NEAREST)
    a = np.array(m)
    return (a[..., 3] > 0) & (a[..., :3].max(-1) > 0)


def _set_piece(name, st, p, img):
    """the piece gets a new picture (a new file, so the page shows it at once); the first touch keeps the picture
    from before as 'untouched' (손질 되돌리기)"""
    old = p['file']
    f = osp.join(rig_dir(name), 'parts', f"{p['id']}_{new_id()}.png")
    Image.fromarray(img).save(f)
    if not p.get('untouched'):
        p['untouched'] = old
    elif old != p['untouched']:
        try:
            os.remove(pabs(name, old))
        except OSError:
            pass
    p['file'] = prel(name, f)
    return save_state(name, st)


def v1_layer_of(name, p):
    for L in v1_layers(name):
        if L['name'] == p['v1']:
            return L['file']
    raise UserError(f"v1 레이어 {p['v1']}을(를) 찾지 못했어요 (7단계 확정이 바뀌었으면 처음부터 다시)")


def touch(name, pid, what, mask_png):
    """erase: the painted pixels become transparent. restore: the painted pixels come back from the v1 layer the
    piece was cut from (a wider overlap at a cut, or what was erased by mistake)."""
    st = load_state(name)
    p = find_part(st, pid)
    img = load_rgba(pabs(name, p['file']))
    m = _mask(mask_png, (img.shape[1], img.shape[0]))
    if what == 'erase':
        m &= img[..., 3] > 0
        if not m.any():
            raise UserError('칠한 곳에 이 조각이 없어요 (조각 위를 칠해 주세요)')
        img[m] = 0
    elif what == 'restore':
        src = load_rgba(v1_layer_of(name, p))
        if src.shape != img.shape:
            raise UserError('v1 레이어와 크기가 달라요')
        m &= src[..., 3] > 0
        if not m.any():
            raise UserError(f"칠한 곳에 v1 레이어 {p['v1']}이(가) 없어요")
        img[m] = src[m]
    else:
        raise UserError(f'모르는 손질: {what}')
    return _set_piece(name, st, p, img)


def inpaint_dir(name, pid):
    return osp.join(rig_dir(name), 'work', pid, 'inpaint')


def touch_png(name, pid, f):
    """use a redrawn candidate (rig/work/<id>/inpaint/cand_N.png) as the piece"""
    st = load_state(name)
    p = find_part(st, pid)
    src = osp.realpath(osp.join(core.data_root(), str(f or '')))
    if not src.startswith(osp.realpath(inpaint_dir(name, pid)) + os.sep) or not osp.isfile(src):
        raise UserError('이 조각의 다시 그리기 후보가 아니에요')
    return _set_piece(name, st, p, load_rgba(src))


def touch_reset(name, pid):
    st = load_state(name)
    p = find_part(st, pid)
    if not p.get('untouched'):
        raise UserError('손질한 적이 없어요')
    try:
        os.remove(pabs(name, p['file']))
    except OSError:
        pass
    p['file'] = p.pop('untouched')
    return save_state(name, st)


# ---------------------------------------------------------------- test bones: move a pivot

def move_pivot(st, bone, xy):
    """The person moves a test bone's pivot (rest pose coordinates). The first move keeps the estimate as pivot0."""
    b = st['bones'].get(str(bone))
    if not b:
        raise UserError(f'뼈가 없어요: {bone}')
    try:
        x, y = [round(float(v), 1) for v in xy]
    except (TypeError, ValueError):
        raise UserError('회전 중심 위치가 이상해요')
    if not (-2048 <= x <= 4096 and -2048 <= y <= 4096):
        raise UserError('회전 중심이 그림에서 너무 멀어요')
    if 'pivot0' not in b:
        b['pivot0'], b['from0'] = b['pivot'], b.get('from')
    b['pivot'], b['from'] = [x, y], 'moved by the person on the pose test'
    return st


def reset_pivots(st, bone=None):
    for k, b in st['bones'].items():
        if (bone is None or k == bone) and 'pivot0' in b:
            b['pivot'], b['from'] = b.pop('pivot0'), b.pop('from0', None)
    return st


def expr_dir(name, e):
    return osp.join(rig_dir(name), 'expr', e)


def check_expr_name(e):
    e = str(e or '').strip()
    if not core.ID_RE.fullmatch(e):
        raise UserError('표정 이름은 영문·숫자·_·- 로 적어 주세요 (예: smile, ah)')
    if e == 'base':
        raise UserError('base는 쓸 수 없는 이름이에요')
    return e


def silhouette_iou(a, b):
    """overlap of two pictures' shapes (alpha, or non-white when there is no alpha)"""
    def mask(im):
        im = np.asarray(im.convert('RGBA'))
        if (im[..., 3] < 250).mean() > 0.01:
            return im[..., 3] > 16
        return im[..., :3].min(2) < 240
    ma, mb = mask(a), mask(b)
    u = (ma | mb).sum()
    return round(float((ma & mb).sum() / u), 3) if u else 0.0


def expr_add(name, e, data):
    """An expression picture made outside (image edit AI: 'same pose, only the expression'). Must be the same
    size as the original; the silhouette overlap (IoU) shows when the editor redrew the whole character."""
    e = check_expr_name(e)
    proj = core.load_project(name)
    src = Image.open(osp.join(core.data_root(), proj['source']))
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:
        raise UserError('그림 파일이 아니에요')
    if im.size != src.size:
        raise UserError(f'원본과 크기가 달라요 (원본 {src.size[0]}×{src.size[1]}, 올린 그림 {im.size[0]}×{im.size[1]}). '
                        '편집 AI에 "크기·구도 그대로"로 다시 받아 주세요.')
    d = expr_dir(name, e)
    if osp.isdir(d):
        shutil.rmtree(d)
    os.makedirs(d)
    im.convert('RGBA').save(osp.join(d, 'input.png'))
    st = load_state(name)
    st['expr'][e] = {'input': prel(name, osp.join(d, 'input.png')), 'iou': silhouette_iou(im, src),
                     'exclude': {}, 'added': time.strftime('%Y-%m-%d %H:%M')}
    return save_state(name, st)


def expr_delete(name, e):
    e = check_expr_name(e)
    st = load_state(name)
    st['expr'].pop(e, None)
    shutil.rmtree(expr_dir(name, e), ignore_errors=True)
    shutil.rmtree(osp.join(rig_dir(name), 'face', e), ignore_errors=True)
    return save_state(name, st)


def expr_exclude(name, e, group, use_base):
    e = check_expr_name(e)
    if group not in EX_GROUPS:
        raise UserError(f'모르는 부위: {group}')
    st = load_state(name)
    if e not in st['expr']:
        raise UserError(f'표정이 없어요: {e}')
    ex = st['expr'][e].setdefault('exclude', {})
    if use_base:
        ex[group] = 'base'
    else:
        ex.pop(group, None)
    return save_state(name, st)


def face_seed_default(name, st):
    """seed of the v1 eye/mouth layers (the expression run should use the same seed and HeadGrow)"""
    proj = core.load_project(name)
    seeds = [s['run'] for s in proj['slots'] if s.get('run') and s['tag'] in FACE_TAGS]
    if not seeds:
        return None
    return int(max(set(seeds), key=seeds.count)[4:])


def head_grow_of(run_dir):
    s = osp.join(run_dir, 'summary.txt')
    if osp.isfile(s):
        m = re.search(r'HEAD_GROW=(\d+)', open(s, encoding='utf-8', errors='replace').read())
        if m:
            return int(m.group(1))
    return 0


def expr_steps(name, e, seed, gen_cmd, face_cmd_wrap=None):
    """Job steps: See-through on the expression picture (same seed and HeadGrow as the base), then face_parts.py."""
    e = check_expr_name(e)
    st = load_state(name)
    if e not in st['expr']:
        raise UserError(f'표정이 없어요: {e}')
    base_run = core.seed_dir(name, seed)
    if core.run_status(base_run) != 'done':
        raise UserError(f'seed{seed}가 완료되지 않았어요')
    hg = head_grow_of(base_run)
    d = expr_dir(name, e)
    run = osp.join(d, 'run')
    out = osp.join(rig_dir(name), 'face')
    face = [osp.join(core.TOOLS, 'face_parts.py'), '--base', core.mix_layers.mid_dir(base_run),
            '--expr', f'{e}={osp.join(run, "input")}', '--out', out, '--char', name]
    if st.get('eye_split'):
        face += ['--eye_split', str(int(st['eye_split']))]
    face = (face_cmd_wrap or (lambda c: [core.python_exe(), *c]))(face)
    st['expr'][e].update(seed=int(seed), head_grow=hg)
    save_state(name, st)
    return [{'label': f'See-through ({e}, seed {seed})', 'cmd': gen_cmd(pabs(name, st['expr'][e]['input']), run, seed, hg),
             'skip_done_run': run},
            {'label': f'표정 파츠 ({e})', 'cmd': face}]


def expr_parts(name, e):
    """{part: project-relative file} of one expression made by face_parts.py"""
    d = osp.join(rig_dir(name), 'face', e)
    if not osp.isdir(d):
        return {}
    return {f[:-4]: prel(name, osp.join(d, f)) for f in sorted(os.listdir(d)) if f.endswith('.png')}


def face_slot_parts(st):
    return [p for p in st['parts'] if p['tag'] in FACE_TAGS and not p.get('joint_line')]


def expr_set(st, name, e):
    """The swap set of an expression: {part key: file}. Excluded groups (✋ 안 씀) borrow the default layers
    (key 'base:<part name>')."""
    parts = expr_parts(name, e)
    ex = st['expr'].get(e, {}).get('exclude', {})
    out = {}
    for k, f in parts.items():
        tag = k.rsplit('_', 1)[0] if k.endswith(('_l', '_r')) else k
        grp = next((g for g, tags in EX_GROUPS.items() if tag in tags), None)
        if grp and ex.get(grp) == 'base':
            continue
        out[k] = f
    for grp, use in ex.items():
        if use == 'base':
            for p in face_slot_parts(st):
                if p['tag'] in EX_GROUPS.get(grp, []):
                    out['base:' + p['name']] = p['file']
    return out


# ---------------------------------------------------------------- posing (test bones)

def world(bones, angles):
    """{bone: 2x3 affine} for the angles (degrees, + = counter-clockwise on screen), parents first."""
    out = {}

    def get(b):
        if b in out:
            return out[b]
        bb = bones[b]
        M = np.eye(3)
        if bb.get('parent'):
            M = get(bb['parent']).copy()
        a = angles.get(b, 0)
        if a:
            R = np.vstack([cv2.getRotationMatrix2D(tuple(map(float, bb['pivot'])), a, 1.0), [0, 0, 1]])
            M = M @ R
        out[b] = M
        return M
    for b in bones:
        get(b)
    return out


def render(layers, bones, angles, size, M=None):
    """layers: [(rgba, bone, hidden)] front first -> posed RGBA composite (straight alpha, like a PSD)"""
    W, H = size
    M = M or world(bones, angles)
    comp = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    for a, b, hid in reversed(layers):
        if hid:
            continue
        m = M.get(b, np.eye(3))
        im = a if np.allclose(m, np.eye(3)) else cv2.warpAffine(a, m[:2], (W, H), flags=cv2.INTER_LINEAR,
                                                                    borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        comp.alpha_composite(Image.fromarray(im))
    return np.array(comp)


GAP_R = 80  # px around a turned joint where a gap counts


def gaps(base, posed, bones, angles, M, close=15):
    """Background showing through the posed character near a turned joint: opaque in the default pose, (nearly)
    empty in the pose, inside the pose's closed outline and within GAP_R of a turned bone's pivot (so a twin tail
    that merely swung away from the head is not counted)."""
    H, W = base.shape[:2]
    near = np.zeros((H, W), np.uint8)
    for b, ang in angles.items():
        if ang and b in bones:
            x, y = (M[b] @ np.array([*bones[b]['pivot'], 1.0]))[:2]
            cv2.circle(near, (int(round(x)), int(round(y))), GAP_R, 1, -1)
    k = np.ones((close, close), np.uint8)
    inside = cv2.morphologyEx((posed[..., 3] > 128).astype(np.uint8), cv2.MORPH_CLOSE, k) > 0
    return (base[..., 3] > 128) & (posed[..., 3] < 32) & inside & (near > 0)


def test_poses(bones):
    kinds = {b: v.get('kind') for b, v in bones.items()}
    bend = {'joint': 30, 'wrist': 0, 'chain': 12}
    poses = [('기본 자세', {})]
    if any(k in ('joint', 'chain') for k in kinds.values()):
        poses.append(('관절 +30°, 체인 +12°', {b: bend.get(k, 0) for b, k in kinds.items() if bend.get(k)}))
        poses.append(('관절 -30°, 체인 -12°', {b: -bend.get(k, 0) for b, k in kinds.items() if bend.get(k)}))
    swing = {b: 15 for b, k in kinds.items() if k == 'chain'}
    poses.append(('머리 +8°' + (', 체인 +15°' if swing else ''), {'head': 8, **swing}))
    poses.append(('머리 -8°' + (', 체인 -15°' if swing else ''), {'head': -8, **{b: -v for b, v in swing.items()}}))
    return poses


def pose_sheet(layers, bones, size, out_png):
    """Test poses side by side; magenta = gap near a turned joint (gaps()). Returns per pose stats."""
    W, H = size
    base = render(layers, bones, {}, size)
    union = base[..., 3] > 16
    cells, stats = [], []
    for title, ang in test_poses(bones):
        M = world(bones, ang)
        posed = render(layers, bones, ang, size, M)
        g = gaps(base, posed, bones, ang, M)
        union |= posed[..., 3] > 16
        cells.append((title, posed, g))
        stats.append({'pose': title, 'angles': ang, 'gap_px': int(g.sum())})
    ys, xs = np.nonzero(union)
    pad = 20
    x0, y0, x1, y1 = max(0, xs.min() - pad), max(0, ys.min() - pad), min(W, xs.max() + pad), min(H, ys.max() + pad)
    cw, ch = x1 - x0, y1 - y0
    sc = min(1.0, 420 / ch)
    tw, th = int(cw * sc), int(ch * sc)
    font = ImageFont.truetype(FONT, 16)
    sheet = Image.new('RGB', (tw * len(cells), th + 48), 'white')
    dr = ImageDraw.Draw(sheet)
    yy, xx = np.mgrid[0:ch, 0:cw]
    chk = np.where(((yy // 8 + xx // 8) % 2)[..., None] == 0, 255, 222).astype(np.uint8).repeat(3, 2)
    for i, (title, posed, g) in enumerate(cells):
        bg = Image.fromarray(chk.copy()).convert('RGBA')
        bg.alpha_composite(Image.fromarray(posed[y0:y1, x0:x1]))
        im = np.array(bg.convert('RGB'))
        gg = cv2.dilate(g[y0:y1, x0:x1].astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        im[gg] = (255, 0, 255)
        sheet.paste(Image.fromarray(im).resize((tw, th), Image.LANCZOS), (i * tw, 48))
        dr.text((i * tw + 6, 4), title, font=font, fill='black')
        dr.text((i * tw + 6, 24), f'틈(자홍) {stats[i]["gap_px"]:,}px', font=font,
                fill=(200, 0, 160) if stats[i]['gap_px'] else (0, 120, 0))
    sheet.save(out_png)
    return stats


# ---------------------------------------------------------------- 9. v2

def stretchy_name(p):
    """Stretchy Studio reads See-through tag names; every piece of one arm must be named exactly 'handwear-l'
    (character side: our image-left _l -> '-r'). docs/RIGGING_TOOLS.md"""
    tag = p['tag']
    if p.get('side') in ('l', 'r') and tag in STRETCHY_SIDED:
        return f"{tag}-{SUBJECT[p['side']]}"
    return tag


def write_psd(path, layers, groups=(), size=(1024, 1024), crop=False):
    """layers: [(name, rgba, hidden)] front first. groups: [(group name, [(name, rgba)])] put hidden below."""
    from psd_tools import PSDImage
    from psd_tools.api.layers import Group, PixelLayer
    W, H = size
    psd = PSDImage.new('RGBA', (W, H))
    if groups:
        vg = Group.new(psd, 'variants (hidden)', open_folder=False)
        for gname, items in groups:
            g = Group.new(vg, gname, open_folder=False)
            for n, a in items:
                g.append(PixelLayer.frompil(Image.fromarray(a), psd, n))
            g.visible = False
        vg.visible = False
    for n, a, hid in reversed(layers):
        if crop:  # Stretchy guesses the skeleton from each layer's bounds: no full-canvas layers
            ys, xs = np.nonzero(a[..., 3] > 0)
            if not len(ys):
                continue
            t, l, bt, r = ys.min(), xs.min(), ys.max() + 1, xs.max() + 1
            L = PixelLayer.frompil(Image.fromarray(a[t:bt, l:r]), psd, n, top=int(t), left=int(l))
        else:
            L = PixelLayer.frompil(Image.fromarray(a), psd, n)
        if hid:
            L.visible = False
        psd.append(L)
    psd.save(path)


def build_v2(name):
    st = load_state(name, create=False)
    if not st:
        raise UserError('8단계를 아직 시작하지 않았어요')
    out = v2_dir(name)
    if osp.isdir(out):
        shutil.rmtree(out)
    os.makedirs(osp.join(out, 'layers'))
    parts = st['parts']
    imgs = {p['id']: load_rgba(pabs(name, p['file'])) for p in parts}
    H, W = next(iter(imgs.values())).shape[:2]
    order = []
    for i, p in enumerate(parts):
        fn = f"{i:02d}_{p['name']}.png"
        Image.fromarray(imgs[p['id']]).save(osp.join(out, 'layers', fn))
        order.append({'name': p['name'], 'file': f'layers/{fn}', 'bone': p['bone'], 'tag': p['tag'],
                      **({'side': p['side']} if p.get('side') else {}), **({'hidden': True} if p.get('hidden') else {}),
                      **({'joint_line': True} if p.get('joint_line') else {})})
    # variants: expressions, uncut chains
    var_groups, slots = [], {}
    exprs = {}
    for e in st['expr']:
        sset = expr_set(st, name, e)
        if not sset:
            continue
        d = osp.join(out, 'variants', 'expressions', e)
        os.makedirs(d)
        files, items = {}, []
        for k, f in sset.items():
            if k.startswith('base:'):
                files[k[5:]] = next(o['file'] for o in order if o['name'] == k[5:])  # borrowed: the default layer
                continue
            a = load_rgba(pabs(name, f))
            a[a[..., 3] <= 15] = 0
            Image.fromarray(a).save(osp.join(d, k + '.png'))
            files[k] = f'variants/expressions/{e}/{k}.png'
            items.append((k, a))
        exprs[e] = files
        var_groups.append((f'expr_{e}', items))
    if exprs:
        fp = face_slot_parts(st)
        slots['face'] = {'layers': [p['name'] for p in fp], 'swap': exprs,
                         'borrowed': {e: v['exclude'] for e, v in st['expr'].items() if v.get('exclude')},
                         'extras_place': {x: 'right in front of face' for x in EXTRAS},
                         'note': 'replace these layers with the expression set; a part missing in a set = hide it. '
                                 'Borrowed parts (안 씀) point at the default layer.'}
    if st['wholes']:
        d = osp.join(out, 'variants', 'whole')
        os.makedirs(d)
        wh, items = {}, []
        for gid, w in st['wholes'].items():
            a = load_rgba(pabs(name, w['file']))
            Image.fromarray(a).save(osp.join(d, w['name'] + '.png'))
            pieces = [p['name'] for p in parts if p.get('group') == gid]
            wh[w['name']] = {'file': f"variants/whole/{w['name']}.png", 'instead_of': pieces}
            items.append((w['name'], a))
        slots['whole'] = {'swap': wh, 'note': 'uncut chain (e.g. a twin tail in one piece): use instead of its pieces'}
        var_groups.append(('whole', items))
    skip = ('owner', 'group', 'pivot0', 'from0')
    bones = {k: {kk: vv for kk, vv in v.items() if kk not in skip} for k, v in st['bones'].items()}
    used = {p['bone'] for p in parts}
    rig = {'purpose': 'deliverable = layers_front_to_back + slots (layers split for rigging). bones = temporary TEST '
                      'bones only, to check that the split pieces bend without gaps; not a production rig (set bones '
                      'again in the rigging tool)',
           'canvas': [W, H], 'l_r': 'l/r = viewer side (image left / image right)',
           'layers_front_to_back': order,
           'bones': {k: v for k, v in bones.items() if k in used or any(b.get('parent') == k for b in bones.values())},
           'slots': slots,
           'joint_lines': 'a *_joint_line layer moves with its bone but is drawn behind the piece above it',
           'made': time.strftime('%Y-%m-%d %H:%M:%S'), 'from': 'final_v1 (web page step 8)'}
    json.dump(rig, open(osp.join(out, 'rig.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    L = [(p['name'], imgs[p['id']], bool(p.get('hidden'))) for p in parts]
    comp = render([(a, 'body', h) for _, a, h in L], {'body': {'parent': None, 'pivot': [0, 0]}}, {}, (W, H))
    Image.fromarray(comp).save(osp.join(out, 'composite.png'))
    diff = v1_diff(name, comp, out)
    write_psd(osp.join(out, f'{name}_v2.psd'), L, var_groups, (W, H))
    shown = [(p, imgs[p['id']]) for p in parts if not p.get('hidden')]
    st_tab = [{'layer': p['name'], 'stretchy_name': stretchy_name(p)} for p, _ in shown]
    write_psd(osp.join(out, f'{name}_v2_stretchy.psd'), [(stretchy_name(p), a, False) for p, a in shown], (), (W, H),
              crop=True)
    json.dump({'front_to_back': st_tab, 'note': 'names = See-through tags, l/r = character side (Stretchy)'},
              open(osp.join(out, f'{name}_v2_stretchy.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    stats = pose_sheet([(imgs[p['id']], p['bone'], bool(p.get('hidden'))) for p in parts], st['bones'], (W, H),
                       osp.join(out, 'sheet.png'))
    summary = {'layers': len(parts), 'bones': len(rig['bones']), 'expressions': sorted(exprs), 'wholes': len(st['wholes']),
               'v1_diff': diff, 'poses': stats}
    json.dump(summary, open(osp.join(out, 'v2.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps(summary))
    return summary


def v1_diff(name, comp, out):
    """the v2 default pose must look like v1: pixels that differ by more than 24 (red in v1_diff.png)"""
    f = osp.join(v1_dir(name), 'composite.png')
    if not osp.isfile(f):
        return None
    v1 = np.array(Image.open(f).convert('RGBA')).astype(int)
    c = comp.astype(int)
    a1, a2 = v1[..., 3:] / 255, c[..., 3:] / 255  # compare on white (composite.png has alpha)
    d = np.abs((v1[..., :3] * a1 + 255 * (1 - a1)) - (c[..., :3] * a2 + 255 * (1 - a2))).max(2)
    diff = d > 24
    ys, xs = np.nonzero(diff)
    vis = ((np.array(Image.open(f).convert('RGBA').convert('RGB')) * 0.35) + 165).astype(np.uint8)
    vis[diff] = (255, 0, 0)
    Image.fromarray(vis).save(osp.join(out, 'v1_diff.png'))
    info = {'pixels_diff_gt24': int(diff.sum()),
            'bbox': [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if diff.any() else None}
    json.dump(info, open(osp.join(out, 'v1_diff.json'), 'w'), indent=1)
    return info


def v2_result(name):
    out = v2_dir(name)
    f = osp.join(out, 'v2.json')
    if not osp.isfile(f):
        return None
    r = json.load(open(f, encoding='utf-8'))
    for k, fn in (('composite', 'composite.png'), ('sheet', 'sheet.png'), ('v1_diff_png', 'v1_diff.png'),
                  ('psd', f'{name}_v2.psd'), ('stretchy', f'{name}_v2_stretchy.psd'), ('rig', 'rig.json')):
        if osp.isfile(osp.join(out, fn)):
            r[k] = core.rel(osp.join(out, fn))
    r['dir'] = core.rel(out)
    # pivots moved on the pose test after this v2 was made (the page asks to confirm v2 again)
    st, rj = load_state(name, create=False), osp.join(out, 'rig.json')
    if st and osp.isfile(rj):
        built = json.load(open(rj, encoding='utf-8')).get('bones', {})
        r['pivot_changed'] = sorted(k for k, b in built.items() if k in st['bones'] and
                                    [round(float(v), 1) for v in st['bones'][k]['pivot']] != [round(float(v), 1) for v in b['pivot']])
    return r


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build', help='9. v2 확정: final_v2 from the step-8 state')
    b.add_argument('--project', required=True)
    a = ap.parse_args()
    if a.cmd == 'build':
        try:
            build_v2(a.project)
        except UserError as e:
            print(f'오류: {e}', file=sys.stderr)
            sys.exit(1)


if __name__ == '__main__':
    main()
