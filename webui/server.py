"""Local web page for work-flow steps 1-9 (seeds -> pick layers -> compare -> colour -> touch-up -> final v1
-> split for rigging -> final v2; steps 8-9 are in rig.py).

  env\\Scripts\\python.exe webui\\server.py [--port 7860] [--open] [--job-mode detached|attached]

--job-mode (docs/WEBUI_SERVER.md): detached (default) = jobs run in their own process and go on when this
server closes; attached = jobs stop with the server. Either way jobs are kept on disk (jobstore.py) and a
job that could not finish shows as interrupted (중단됨) with a resume button.

Only listens on 127.0.0.1. The page calls the same tools as the command line (tools/run_seethrough.ps1,
tools/mix_layers.py, tools/text_layers.py, tools/amodal_complete.py) one job at a time.
For tests without a GPU: --fake-gen <a finished run folder> and --fake-tools (see fake_tools.py).
"""
import argparse
import base64
import collections
import io
import json
import mimetypes
import os
import os.path as osp
import shutil
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np
from PIL import Image

sys.path.insert(0, osp.dirname(osp.abspath(__file__)))
import core  # noqa: E402
import jobstore  # noqa: E402
import rig  # noqa: E402
from core import UserError  # noqa: E402

AB = ('A', 'Am', 'B', 'Bm')  # colour ways: A original colour, B generated, m = + colour match
STATIC = osp.join(osp.dirname(osp.abspath(__file__)), 'static')
HERE = osp.dirname(osp.abspath(__file__))


class App:
    def __init__(self, fake_gen=None, fake_tools=False, fake_sleep=0.0, job_mode='detached'):
        self.jobs = jobstore.JobStore(job_mode)
        self.boot = f'{os.getpid()}-{time.time():.0f}'  # the page notices a restarted server
        self.results = {}  # (job id, finished) -> result
        self.fake_gen = osp.abspath(fake_gen) if fake_gen else None
        self.fake_tools = fake_tools
        self.fake_sleep = fake_sleep
        self.plock = threading.Lock()  # project.json read-modify-write
        self.thumbs = collections.OrderedDict()

    # ------------------------------------------------ commands (real or fake)
    def gen_cmd(self, src, out_dir, seed, head_grow):
        if self.fake_gen:
            return [core.python_exe(), osp.join(HERE, 'fake_tools.py'), 'gen', '--template', self.fake_gen,
                    '--out', out_dir, '--seed', str(seed), '--sleep', str(self.fake_sleep)]
        return core.seethrough_cmd(src, out_dir, seed, head_grow)

    def split_cmd(self, image, out_dir, parts):
        cmd = core.text_layers_cmd(image, out_dir, parts)
        if self.fake_tools:
            cmd = [core.python_exe(), osp.join(HERE, 'fake_tools.py'), 'text_layers'] + cmd[2:]
        return cmd

    def amodal_cmd(self, *a, **kw):
        cmd = core.amodal_cmd(*a, **kw)
        if self.fake_tools:
            cmd = [core.python_exe(), osp.join(HERE, 'fake_tools.py'), 'amodal'] + cmd[2:]
        return cmd

    def inpaint_cmd(self, *a, **kw):
        cmd = core.inpaint_cmd(*a, **kw)
        if self.fake_tools:
            cmd = [core.python_exe(), osp.join(HERE, 'fake_tools.py'), 'inpaint'] + cmd[2:]
        return cmd

    # ------------------------------------------------ project helpers
    def edit(self, name, fn):
        with self.plock:
            proj = core.load_project(name)
            proj = fn(proj) or proj
            core.save_project(proj)
            return proj

    def built_entry(self, proj, s):
        f, info = core.build_slot(proj, s)
        return {'id': s['id'], 'url': file_url(f), **info}

    # ------------------------------------------------ API
    def api(self, method, path, q, body):
        g = lambda k, d=None: (body or {}).get(k, q.get(k, [d])[0] if k in q else d)  # noqa: E731
        if path == '/api/env':
            r = jobstore.runner_info()
            return {**core.env_info(), 'job_mode': self.jobs.mode, 'boot': self.boot,
                    'runner': r['pid'] if r else None}
        if path == '/api/sources':
            return {'sources': core.list_sources(), 'projects': core.list_projects()}
        if path == '/api/project' and method == 'POST':
            return core.new_project(g('source'), g('name'))
        if path == '/api/project':
            name = g('name')
            proj = core.load_project(name)
            runs = core.runs_detail(name)
            src = core.src_img(name)
            return {'project': proj, 'runs': runs, 'src_img': file_url(src) if src else None,
                    'dir': core.rel(core.project_dir(name)),
                    'source_url': file_url(osp.join(core.data_root(), proj['source']))}
        if path == '/api/init_slots':
            runs = core.runs_detail(g('name'))
            return self.edit(g('name'), lambda p: core.init_slots(p, runs))
        if path == '/api/slots':
            def f(p):
                p['slots'] = core.clean_slots(g('slots'))
                if g('order_manual') is not None:
                    p['order_manual'] = bool(g('order_manual'))
                if g('rgb_thr') is not None:
                    p['rgb_thr'] = int(g('rgb_thr'))
                if g('edge_fix') is not None:
                    p['edge_fix'] = bool(g('edge_fix'))
            return self.edit(g('name'), f)
        if path == '/api/plan':
            return {'seeds': core.plan_seeds(g('mode', 'range'), g('n', core.SEED_DEFAULT), g('start', 0),
                                             g('text', ''))}
        if path == '/api/generate':
            return self.generate(g('name'), g('seeds'), int(g('head_grow', 0)))
        if path == '/api/jobs':
            return {'jobs': [self.with_result(j) for j in self.jobs.list(g('name'))], 'boot': self.boot}
        if path == '/api/job':
            j = self.with_result(self.jobs.get(g('id')))
            out = {**j, 'tail': core.log_tail(j['log'], int(g('lines', 40)))}
            if j['kind'] == 'generate':  # stages of the seed being made, in words (core.run_stages)
                run = [s for s in j['steps'] if s.get('status') == 'running']
                if run and run[0].get('skip_done_run'):
                    out['stages'] = core.run_stages(run[0]['skip_done_run'])
            return out
        if path == '/api/resume':
            return self.resume(g('id'))
        if path == '/api/cancel':
            return self.jobs.cancel(g('id'))
        if path == '/api/built':
            proj = core.load_project(g('name'))
            ids = g('ids')
            slots = [s for s in proj['slots'] if s.get('run') and (ids is None or s['id'] in ids)]
            return {'layers': [self.built_entry(proj, s) for s in slots],
                    'manual_depth': core.ordered_depths(proj, core.picked(proj)),
                    'covered': core.covered_by_slot(proj)}
        if path == '/api/mix':
            return self.mix(g('name'), g('kind', 'preview'))
        if path == '/api/mix_result':
            return mix_result(g('name'), g('kind', 'preview'))
        if path == '/api/mask':
            data = g('png').split(',', 1)[-1]
            return self.edit(g('name'), lambda p: core.save_mask(p, g('id'), base64.b64decode(data)))
        if path == '/api/cut':
            proj = core.load_project(g('name'))
            files = core.cut_slot(proj, g('id'), g('points'), int(g('width', 3)))
            return {'files': [file_url(osp.join(core.data_root(), f)) for f in files], 'paths': files}
        if path == '/api/apply_pieces':
            return self.edit(g('name'), lambda p: core.apply_pieces(p, g('id'), g('files'), g('names')))
        if path == '/api/from_src':
            if not g('mask'):
                raise UserError('가져올 곳을 붓으로 칠해 주세요')
            f, n = core.copy_from_src(core.load_project(g('name')), g('id'), _png(g('mask')))
            return {'path': f, 'file': file_url(osp.join(core.data_root(), f)), 'px': n}
        if path == '/api/reset':
            fn = {'touch': core.reset_touch, 'unsplit': core.unsplit}.get(g('what'))
            if not fn:
                raise UserError(f"모르는 초기화: {g('what')}")
            return self.edit(g('name'), lambda p: fn(p, g('id')))
        if path == '/api/apply_png':
            return self.edit(g('name'), lambda p: core.apply_png(p, g('id'), g('file'), g('despill')))
        if path == '/api/split':
            return self.split(g('name'), g('id'), g('parts'))
        if path == '/api/amodal':
            return self.amodal(g('name'), g('id'), g('front') or [], g('prompt', ''), g('negative'),
                               g('mode', 'key'), int(g('candidates', 3)), g('shape'), g('seeds'))
        if path == '/api/inpaint':
            return self.inpaint(g('name'), g('id'), g('mask'), g('prompt', ''), g('negative'), int(g('candidates', 3)),
                                g('inside', True) is not False, g('seeds'))
        if path == '/api/rig' or path.startswith('/api/rig/'):
            return self.rig_api(path, g)
        raise UserError(f'모르는 요청: {path}')

    # ------------------------------------------------ steps 8-9 (rig.py)
    def rig_api(self, path, g):
        name = g('name')
        core.load_project(name)  # checks the name
        act = path[len('/api/rig'):].lstrip('/') or 'view'

        def edit(fn):
            with self.plock:
                fn()
            return self.rig_view(name)
        if act == 'view':
            return self.rig_view(name)
        if act == 'init':
            return edit(lambda: rig.init_state(name))
        if act == 'order':
            return edit(lambda: rig.save_state(name, rig.set_order(rig.load_state(name), g('ids') or [])))
        if act == 'part':
            return edit(lambda: rig.save_state(name, rig.update_part(rig.load_state(name), g('id'), g('rename'),
                                                                    g('hidden'))))
        if act == 'bone':
            return edit(lambda: rig.save_state(name, rig.set_bone(rig.load_state(name), g('id'), g('bone'))))
        if act in ('joint', 'chain'):
            with self.plock:
                if act == 'joint':
                    r = rig.joint_preview(name, g('id'), g('cut'), g('names'), g('cap', True) is not False,
                                          g('front', 'second'), g('line'), g('cap_px'))
                else:
                    r = rig.chain_preview(name, g('id'), g('lines'), g('names'), g('front', 'top'),
                                          g('feather', 8), g('overlap', 14))
            pd = core.data_root()
            r['urls'] = [file_url(osp.join(pd, f)) for f in r['files']]
            r['check_url'] = file_url(osp.join(pd, r['check'])) if r['check'] else None
            return r
        if act == 'apply':
            return edit(lambda: rig.apply_preview(name, g('id'), g('names')))
        if act == 'lr_suggest':
            return {'x': rig.lr_suggest(name, g('ids') or [])}
        if act == 'lr':
            return edit(lambda: rig.lr_apply(name, g('ids') or [], g('x')))
        if act == 'undo':
            return edit(lambda: rig.undo(name, g('id')))
        if act == 'touch':
            if not g('mask'):
                raise UserError('붓으로 칠해 주세요')
            return edit(lambda: rig.touch(name, g('id'), g('what'), _png(g('mask'))))
        if act == 'touch_png':
            return edit(lambda: rig.touch_png(name, g('id'), g('file')))
        if act == 'touch_reset':
            return edit(lambda: rig.touch_reset(name, g('id')))
        if act == 'inpaint':
            return self.rig_inpaint(name, g('id'), g('mask'), g('prompt', ''), g('negative'),
                                    int(g('candidates', 3)), g('inside', True) is not False, g('seeds'))
        if act == 'pivot':
            return edit(lambda: rig.save_state(name, rig.move_pivot(rig.load_state(name), g('bone'), g('xy'))))
        if act == 'pivot_reset':
            return edit(lambda: rig.save_state(name, rig.reset_pivots(rig.load_state(name), g('bone'))))
        if act == 'expr_add':
            if not g('png'):
                raise UserError('표정 그림을 골라 주세요')
            return edit(lambda: rig.expr_add(name, g('expr'), _png(g('png'))))
        if act == 'expr_del':
            return edit(lambda: rig.expr_delete(name, g('expr')))
        if act == 'expr_exclude':
            return edit(lambda: rig.expr_exclude(name, g('expr'), g('group'), bool(g('base'))))
        if act == 'expr_gen':
            return self.rig_expr_job(name, g('expr'), g('seed'))
        if act == 'build':
            if not rig.load_state(name, create=False):
                raise UserError('8단계를 아직 시작하지 않았어요')
            cmd = [core.python_exe(), osp.join(HERE, 'rig.py'), 'build', '--project', name]
            return self.jobs.add('rig_build', name, 'v2 확정 (final_v2)', [{'label': 'v2 만들기', 'cmd': cmd}],
                                 meta={'request': {'api': '/api/rig/build', 'body': {'name': name}}})
        raise UserError(f'모르는 요청: {path}')

    def rig_inpaint(self, name, pid, mask, prompt, negative, candidates, inside=True, seeds=None):
        """칠한 곳 다시 그리기 on a step-8 piece: the same tool as step 7 (mask_inpaint.py), candidates in
        rig/work/<id>/inpaint/; the person picks one (touch_png)."""
        seeds = core.cand_seeds(seeds, candidates)
        if not mask:
            raise UserError('다시 그릴 곳을 붓으로 칠해 주세요')
        with self.plock:
            p = rig.find_part(rig.load_state(name), pid)
            d = rig.inpaint_dir(name, pid)
            if osp.isdir(d):
                shutil.rmtree(d)
            os.makedirs(d)
            img = osp.join(d, 'layer.png')
            shutil.copy(rig.pabs(name, p['file']), img)
        mf = osp.join(d, 'mask.png')
        if not core.save_brush_mask(mf, _png(mask), Image.open(img).size):
            raise UserError('다시 그릴 곳을 붓으로 칠해 주세요')
        if inside:
            m = np.array(Image.open(mf)) > 127
            m &= np.array(Image.open(img).convert('RGBA'))[..., 3] > 15
            if not m.any():
                raise UserError('칠한 곳이 모두 조각 밖이에요 ("조각 밖은 그리지 않기"를 끄면 밖에도 그려요)')
            Image.fromarray((m * 255).astype(np.uint8)).save(mf)
        n = len(seeds)
        steps = [{'label': f'후보 {k + 1}/{n} (seed {sd})', 'continue_on_error': True,
                  'cmd': self.inpaint_cmd(img, mf, osp.join(d, f'cand_{k}.png'), prompt, negative, sd)}
                 for k, sd in enumerate(seeds)]
        req = {'name': name, 'id': pid, 'mask': mask, 'prompt': prompt, 'negative': negative, 'candidates': n,
               'inside': inside, 'seeds': seeds}
        return self.jobs.add('rig_inpaint', name, f"조각 다시 그리기: {p['name']}", steps,
                             meta={'id': pid, 'dir': d, 'n': n, 'seeds': seeds, 'mode': 'inpaint',
                                   'request': {'api': '/api/rig/inpaint', 'body': req}})

    def rig_expr_job(self, name, e, seed):
        if seed in (None, ''):
            raise UserError('seed를 골라 주세요')
        with self.plock:
            fake = self.fake_tools
            wrap = (lambda c: [core.python_exe(), osp.join(HERE, 'fake_tools.py'), 'face_parts'] + c[1:]) if fake else None
            steps = rig.expr_steps(name, e, int(seed), self.gen_cmd, wrap)
        return self.jobs.add('rig_expr', name, f'표정 파츠: {e}', steps,
                             meta={'expr': e, 'request': {'api': '/api/rig/expr_gen',
                                                          'body': {'name': name, 'expr': e, 'seed': seed}}})

    def rig_view(self, name):
        """Everything the step 8/9 tabs show: the parts (front first) with picture urls and boxes, the test bones,
        expressions and the last v2."""
        st = rig.load_state(name, create=False)
        out = {'has_v1': osp.isfile(osp.join(rig.v1_dir(name), 'mix.json')), 'state': st,
               'seeds': [r['seed'] for r in core.list_runs(name) if r['status'] == 'done']}
        v2 = rig.v2_result(name)
        if v2:
            for k in ('composite', 'sheet', 'v1_diff_png', 'psd', 'stretchy', 'rig'):
                if v2.get(k):
                    v2[k] = file_url(osp.join(core.data_root(), v2[k]))
        out['v2'] = v2
        if not st:
            return out
        urls, boxes = {}, {}
        for p in st['parts']:
            f = rig.pabs(name, p['file'])
            urls[p['id']] = file_url(f)
            boxes[p['id']] = self.part_box(f)
        out.update(urls=urls, boxes=boxes, v1_changed=rig.v1_changed(name, st), face_seed=rig.face_seed_default(name, st))
        ex = {}
        for e, info in st['expr'].items():
            parts = rig.expr_parts(name, e)
            ex[e] = {'input': file_url(rig.pabs(name, info['input'])), 'iou': info.get('iou'),
                     'seed': info.get('seed'), 'exclude': info.get('exclude', {}),
                     'parts': {k: file_url(rig.pabs(name, f)) for k, f in parts.items()},
                     'set': {k: file_url(rig.pabs(name, f)) for k, f in rig.expr_set(st, name, e).items()}}
        out['expr'] = ex
        out['face_parts'] = [p['id'] for p in rig.face_slot_parts(st)]
        return out

    def part_box(self, f):
        key = ('box', f, osp.getmtime(f))
        if key not in self.thumbs:
            self.thumbs[key] = rig.bbox(rig.load_rgba(f))
        return self.thumbs[key]

    # ------------------------------------------------ jobs
    def generate(self, name, seeds, head_grow):
        proj = core.load_project(name)
        seeds = core.plan_seeds('list', text=' '.join(str(s) for s in (seeds or [])))
        if not 0 <= head_grow <= 5:
            raise UserError('HeadGrow는 0~5')
        src = osp.join(core.data_root(), proj['source'])

        def remember(p):  # the plan stays in the project, so "이어서 만들기" works after any stop
            p['last_gen'] = {'seeds': seeds, 'head_grow': head_grow, 'time': time.strftime('%Y-%m-%d %H:%M')}
        self.edit(name, remember)
        steps = []
        for s in seeds:
            out = core.seed_dir(name, s)
            steps.append({'label': f'seed {s}', 'cmd': self.gen_cmd(src, out, s, head_grow),
                          'skip_done_run': out, 'continue_on_error': True})
        return self.jobs.add('generate', name, f'seed {len(seeds)}개 생성', steps,
                             meta={'seeds': seeds, 'head_grow': head_grow,
                                   'request': {'api': '/api/generate', 'body': {'name': name, 'seeds': seeds,
                                                                               'head_grow': head_grow}}})

    def mix(self, name, kind):
        proj = core.load_project(name)
        mix_py = osp.join(core.TOOLS, 'mix_layers.py')
        if kind == 'preview':
            outs = [('preview', None, osp.join(core.ui_dir(name), 'mix_preview'))]
        elif kind == 'ab':  # the four colour ways side by side (step 5)
            outs = [(c, c, osp.join(core.ui_dir(name), 'mix_' + c)) for c in AB]
        elif kind == 'final':
            outs = [('final', None, osp.join(core.project_dir(name), 'final_v1'))]
        else:
            raise UserError(f'모르는 종류: {kind}')
        steps = []
        for label, color, out in outs:
            spec = core.write_spec(proj, label, color)
            steps.append({'label': f'합치기 {label}', 'cmd': [core.python_exe(), mix_py, '--spec', spec, '--out', out]})

        finish = [['copy', osp.join(core.ui_dir(name), 'spec_final.json'), osp.join(outs[0][2], 'spec.json')]] \
            if kind == 'final' else []
        title = {'preview': '원본 비교용 합치기', 'ab': '색 방식 미리보기 (4가지)', 'final': '확정 (final_v1)'}[kind]
        return self.jobs.add('mix', name, title, steps, finish=finish,
                             meta={'kind': kind, 'request': {'api': '/api/mix', 'body': {'name': name, 'kind': kind}}})

    def split(self, name, sid, parts):
        proj = core.load_project(name)
        s = core.find_slot(proj, sid)
        f, _ = core.build_slot(proj, s)
        d = osp.join(core.ui_dir(name), 'split', sid)
        if osp.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)
        inp = osp.join(d, 'input.png')
        shutil.copy(f, inp)
        out = osp.join(d, 'out')
        cmd = self.split_cmd(inp, out, [(p[0], p[1]) for p in parts or []])
        return self.jobs.add('split', name, f"글로 나누기: {s['name']}", [{'label': 'text_layers', 'cmd': cmd}],
                             meta={'id': sid, 'out': out,
                                   'request': {'api': '/api/split', 'body': {'name': name, 'id': sid, 'parts': parts}}})

    def amodal(self, name, sid, front, prompt, negative, mode, candidates, shape=None, seeds=None):
        seeds = core.cand_seeds(seeds, candidates)
        proj = core.load_project(name)
        s = core.find_slot(proj, sid)
        d = osp.join(core.ui_dir(name), 'amodal', sid)
        if osp.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)
        tgt = osp.join(d, 'target.png')
        shutil.copy(core.build_slot(proj, s)[0], tgt)
        fronts = []
        for k, fid in enumerate(front):
            fs = core.find_slot(proj, fid)
            if not fs.get('run'):
                raise UserError(f"{fs['name']}: seed를 고르지 않은 레이어예요")
            fp = osp.join(d, f'front_{k}.png')
            shutil.copy(core.build_slot(proj, fs)[0], fp)
            fronts.append(fp)
        shape_f = None
        if shape:  # painted on the page: where the hidden part may be drawn
            shape_f = osp.join(d, 'shape.png')
            if not core.save_brush_mask(shape_f, _png(shape), Image.open(tgt).size):
                raise UserError('범위 붓으로 칠한 곳이 없어요 (붓을 끄거나 칠해 주세요)')
        n = len(seeds)
        steps = []
        for k, sd in enumerate(seeds):
            out = osp.join(d, f'cand_{k}.png')
            steps.append({'label': f'후보 {k + 1}/{n} (seed {sd})', 'continue_on_error': True,
                          'cmd': self.amodal_cmd(tgt, fronts, out, prompt, negative, mode, sd, shape=shape_f)})
        req = {'name': name, 'id': sid, 'front': front, 'prompt': prompt, 'negative': negative, 'mode': mode,
               'candidates': n, 'shape': shape, 'seeds': seeds}
        return self.jobs.add('amodal', name, f"가려진 부분 그리기: {s['name']}", steps,
                             meta={'id': sid, 'dir': d, 'n': n, 'seeds': seeds, 'mode': mode,
                                   'request': {'api': '/api/amodal', 'body': req}})

    def inpaint(self, name, sid, mask, prompt, negative, candidates, inside=True, seeds=None):
        """Redraw the area painted on the page (any place, not only hidden parts): mask_inpaint.py."""
        seeds = core.cand_seeds(seeds, candidates)
        proj = core.load_project(name)
        s = core.find_slot(proj, sid)
        if not mask:
            raise UserError('다시 그릴 곳을 붓으로 칠해 주세요')
        d = osp.join(core.ui_dir(name), 'inpaint', sid)
        if osp.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)
        img = osp.join(d, 'layer.png')
        shutil.copy(core.build_slot(proj, s)[0], img)
        mf = osp.join(d, 'mask.png')
        if not core.save_brush_mask(mf, _png(mask), Image.open(img).size):
            raise UserError('다시 그릴 곳을 붓으로 칠해 주세요')
        if inside:  # real test 2026-12-01: a box painted beside the sleeve came back as an opaque white square
            m = np.array(Image.open(mf)) > 127
            m &= np.array(Image.open(img).convert('RGBA'))[..., 3] > 15
            if not m.any():
                raise UserError('칠한 곳이 모두 레이어 밖이에요 ("레이어 밖은 그리지 않기"를 끄면 밖에도 그려요)')
            Image.fromarray((m * 255).astype(np.uint8)).save(mf)
        n = len(seeds)
        steps = [{'label': f'후보 {k + 1}/{n} (seed {sd})', 'continue_on_error': True,
                  'cmd': self.inpaint_cmd(img, mf, osp.join(d, f'cand_{k}.png'), prompt, negative, sd)}
                 for k, sd in enumerate(seeds)]
        req = {'name': name, 'id': sid, 'mask': mask, 'prompt': prompt, 'negative': negative, 'candidates': n,
               'inside': inside, 'seeds': seeds}
        return self.jobs.add('inpaint', name, f"칠한 곳 다시 그리기: {s['name']}", steps,
                             meta={'id': sid, 'dir': d, 'n': n, 'seeds': seeds, 'mode': 'inpaint',
                                   'request': {'api': '/api/inpaint', 'body': req}})

    # ------------------------------------------------ results / resume
    def with_result(self, j):
        """A finished job's result, read from its files (the runner may be another process)."""
        if j['status'] != 'done':
            return j
        key = (j['id'], j.get('finished'))
        if key not in self.results:
            try:
                self.results[key] = ('ok', job_result(j))
            except Exception as e:  # noqa: BLE001  (shown on the page)
                self.results[key] = ('err', str(e))
        kind, val = self.results[key]
        if kind == 'ok':
            return {**j, 'result': val}
        return {**j, 'status': 'failed', 'error': f'결과 정리 실패: {val}'}

    def resume(self, jid):
        """Start a stopped job again with the same request. Generation skips the seeds already done."""
        j = self.jobs.get(jid)
        if j['status'] in ('running', 'queued'):
            raise UserError('아직 도는 작업이에요')
        req = (j.get('meta') or {}).get('request')
        if not req:
            raise UserError('이 작업은 다시 실행할 정보가 없어요')
        return self.api('POST', req['api'], {}, dict(req['body']))

    # ------------------------------------------------ images
    def thumb(self, p, box, w):
        key = (p, osp.getmtime(p), box, w)
        if key in self.thumbs:
            self.thumbs.move_to_end(key)
            return self.thumbs[key]
        im = Image.open(p).convert('RGBA')
        if box:
            x0, y0, x1, y1 = [int(float(v)) for v in box.split(',')]
            im = im.crop((x0, y0, x1, y1))
        if w:
            w = max(16, min(1024, int(w)))
            s = w / max(im.size)
            im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, 'PNG')
        data = buf.getvalue()
        self.thumbs[key] = data
        while len(self.thumbs) > 3000:
            self.thumbs.popitem(last=False)
        return data


def job_result(j):
    m, name = j.get('meta') or {}, j['project']
    if j['kind'] == 'mix':
        return mix_result(name, m['kind'])
    if j['kind'] == 'split':
        out = m['out']
        files = sorted(x for x in os.listdir(out) if x[:2].isdigit() and x.endswith('.png')) if osp.isdir(out) else []
        if not files:
            raise RuntimeError('나눈 조각이 없어요')
        dbg = osp.join(out, 'debug_labels.png')
        return {'id': m['id'], 'paths': [core.rel(osp.join(out, x)) for x in files],
                'files': [file_url(osp.join(out, x)) for x in files],
                'names': [osp.splitext(x)[0].split('_', 1)[-1] for x in files],
                'debug': file_url(dbg) if osp.isfile(dbg) else None}
    if j['kind'] in ('amodal', 'inpaint', 'rig_inpaint'):
        d, cands = m['dir'], []
        seeds = m.get('seeds') or list(range(m['n']))  # jobs from before seeds could be picked: 0..n-1
        for k, sd in enumerate(seeds):
            out = osp.join(d, f'cand_{k}.png')
            if osp.isfile(out):
                chk = [c for c in (osp.join(d, f'cand_{k}_seed{sd}_check.png'), osp.join(d, f'cand_{k}_hull_check.png'),
                                   osp.join(d, f'cand_{k}_check.png')) if osp.isfile(c)]
                cands.append({'seed': sd, 'path': core.rel(out), 'file': file_url(out),
                              'check': file_url(chk[0]) if chk else None})
        if not cands:
            raise RuntimeError('후보 그림이 하나도 없어요 (로그를 보세요)')
        return {'id': m['id'], 'mode': m['mode'], 'candidates': cands}
    return None


def _png(data_url):
    return base64.b64decode(str(data_url).split(',', 1)[-1])


def file_url(p):
    v = int(osp.getmtime(p)) if osp.isfile(p) else 0
    return f'/file?p={core.rel(p)}&v={v}'


def mix_result(name, kind):
    d = {'preview': osp.join(core.ui_dir(name), 'mix_preview'), 'final': osp.join(core.project_dir(name), 'final_v1')}
    if kind == 'ab':
        return {c: mix_result_dir(osp.join(core.ui_dir(name), 'mix_' + c)) for c in AB}
    return mix_result_dir(d[kind])


def mix_result_dir(d):
    mj = osp.join(d, 'mix.json')
    if not osp.isfile(mj):
        return None
    m = json.load(open(mj, encoding='utf-8'))
    res = {'dir': core.rel(d), 'psnr': m.get('psnr_white_db'), 'missing_px': m.get('missing_px'),
           'extra_px': m.get('extra_px'), 'layers': []}
    for f in ('composite.png', 'check.png', 'sheet.png', 'hidden.png', 'mix.psd', 'spec.json'):
        if osp.isfile(osp.join(d, f)):
            res[f.split('.')[0] if f != 'mix.psd' else 'psd'] = file_url(osp.join(d, f))
    for L in m['layers_front_to_back']:
        fp = osp.join(d, L['file'])
        res['layers'].append({'name': L['name'], 'file': file_url(fp), 'depth': L.get('depth_median'),
                              'px': L.get('px'), 'hidden': bool(L.get('hidden'))})
    return res


class Handler(BaseHTTPRequestHandler):
    app = None

    def log_message(self, fmt, *a):  # quiet
        pass

    def send(self, code, data, ctype='application/json; charset=utf-8'):
        if not isinstance(data, (bytes, bytearray)):
            data = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, method):
        """Only this page may call the server: Host must be ours (DNS rebinding), and a POST must come from our
        own origin with a content type a cross-site form/no-cors request cannot send (CSRF)."""
        port = self.server.server_address[1]
        ours = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if self.headers.get('Host') not in ours:
            return False
        if method == 'POST':
            origin = self.headers.get('Origin')
            if origin and origin.split('//', 1)[-1] not in ours:
                return False
            ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if ctype in ('', 'text/plain', 'multipart/form-data', 'application/x-www-form-urlencoded'):
                return False
        return True

    def handle_any(self, method):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self.allowed(method):
            n = int(self.headers.get('Content-Length') or 0)
            if 0 < n <= 64 << 20:
                self.rfile.read(n)  # read the body first, or the client sees a reset instead of the 403
            self.close_connection = True
            return self.send(403, {'error': 'forbidden'})
        try:
            if u.path == '/' or u.path.startswith('/static/'):
                f = osp.join(STATIC, 'index.html' if u.path == '/' else u.path[len('/static/'):])
                f = osp.realpath(f)
                if not f.startswith(osp.realpath(STATIC)) or not osp.isfile(f):
                    return self.send(404, {'error': 'not found'})
                ctype = mimetypes.guess_type(f)[0] or 'application/octet-stream'
                if ctype.startswith('text/') or ctype.endswith('javascript'):
                    ctype += '; charset=utf-8'
                return self.send(200, open(f, 'rb').read(), ctype)
            if u.path == '/file':
                p = core.safe_path(q['p'][0])
                if not osp.isfile(p):
                    return self.send(404, {'error': 'not found'})
                box, w = q.get('box', [None])[0], q.get('w', [None])[0]
                if box or w:
                    return self.send(200, self.app.thumb(p, box, w), 'image/png')
                ctype = mimetypes.guess_type(p)[0] or 'application/octet-stream'
                return self.send(200, open(p, 'rb').read(), ctype)
            if u.path == '/api/upload':
                n = int(self.headers.get('Content-Length', 0))
                return self.send(200, {'file': core.save_upload(q['filename'][0], self.rfile.read(n))})
            if u.path.startswith('/api/'):
                body = None
                if method == 'POST':
                    n = int(self.headers.get('Content-Length', 0))
                    body = json.loads(self.rfile.read(n) or b'{}')
                return self.send(200, self.app.api(method, u.path, q, body))
            return self.send(404, {'error': 'not found'})
        except UserError as e:
            return self.send(400, {'error': str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.send(500, {'error': f'{type(e).__name__}: {e}'})

    def do_GET(self):
        self.handle_any('GET')

    def do_POST(self):
        self.handle_any('POST')


class Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second server bind the same port and take requests from the first.
    # Without it a second start fails (address in use) instead.
    allow_reuse_address = os.name != 'nt'


def make_server(port=7860, **kw):
    Handler.app = App(**kw)
    return Server(('127.0.0.1', port), Handler)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=7860)
    ap.add_argument('--open', action='store_true', help='open the page in the default browser')
    ap.add_argument('--fake-gen', default=None, help='test mode: copy this finished run instead of See-through')
    ap.add_argument('--fake-tools', action='store_true', help='test mode: fake text_layers / amodal_complete')
    ap.add_argument('--fake-sleep', type=float, default=0.0)
    ap.add_argument('--job-mode', choices=['detached', 'attached'], default='detached',
                    help='detached: jobs go on when this server closes; attached: they stop with it')
    a = ap.parse_args()
    try:
        srv = make_server(a.port, fake_gen=a.fake_gen, fake_tools=a.fake_tools, fake_sleep=a.fake_sleep,
                          job_mode=a.job_mode)
    except OSError as e:
        print(f'포트 {a.port}를 쓸 수 없어요 (이미 켜진 서버가 있나요? http://127.0.0.1:{a.port}/ 를 열어 보세요): {e}')
        sys.exit(1)
    url = f'http://127.0.0.1:{a.port}/'
    print(f'sd-character-i2l 웹 페이지: {url}  (끄려면 Ctrl+C)', flush=True)
    if a.job_mode == 'detached':
        print('작업 방식: detached - 이 창을 닫아도 돌던 작업(생성 등)은 끝까지 가요.', flush=True)
    else:
        print('작업 방식: attached - 이 창을 닫으면 돌던 작업도 멈춰요.', flush=True)
    if a.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
