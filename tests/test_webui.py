"""Tests for the web page back end (webui/core.py, webui/server.py). No GPU, no models.

  env\\Scripts\\python.exe -m pytest tests -q

A small synthetic run shaped like See-through output stands in for real seeds; generation, text_layers and
amodal_complete run through webui/fake_tools.py. mix_layers.py runs for real.
"""
import json
import os
import subprocess
import os.path as osp
import random
import sys
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pytest
from PIL import Image

REPO = osp.dirname(osp.dirname(osp.abspath(__file__)))
sys.path.insert(0, osp.join(REPO, 'webui'))
import core  # noqa: E402
import jobstore  # noqa: E402
import server  # noqa: E402

W = 256


def blob(x0, y0, x1, y1, color):
    im = np.zeros((W, W, 4), np.uint8)
    im[y0:y1, x0:x1] = (*color, 255)
    return im


def make_template(d):
    """A finished run: <d>/char.psd + <d>/char/<tag>.png, <tag>_depth.png, src_img.png, summary.txt."""
    mid = osp.join(d, 'char')
    os.makedirs(mid)
    tags = {
        'front hair': (blob(60, 20, 200, 80, (40, 160, 200)), 40),
        'face': (blob(80, 50, 180, 140, (250, 220, 200)), 90),
        'back hair': (np.maximum(blob(20, 30, 60, 220, (30, 120, 170)), blob(200, 30, 240, 220, (30, 120, 170))), 200),
        'legwear': (np.maximum(blob(90, 160, 125, 250, (20, 20, 20)), blob(135, 160, 170, 250, (20, 20, 20))), 120),
        'wings': (np.zeros((W, W, 4), np.uint8), 100),
    }
    src = np.zeros((W, W, 4), np.uint8)
    for name, (im, dep) in sorted(tags.items(), key=lambda kv: -kv[1][1]):
        Image.fromarray(im).save(osp.join(mid, f'{name}.png'))
        Image.fromarray(np.full((W, W), dep, np.uint8)).save(osp.join(mid, f'{name}_depth.png'))
        a = im[..., 3:] / 255
        src = (src * (1 - a) + im * a).astype(np.uint8)
    Image.fromarray(np.zeros((W, W, 4), np.uint8)).save(osp.join(mid, 'head.png'))  # no depth -> skipped
    Image.fromarray(src).save(osp.join(mid, 'src_img.png'))
    open(osp.join(d, 'char.psd'), 'wb').write(b'not a real psd; only the name is used')
    open(osp.join(d, 'summary.txt'), 'w').write('EXIT=0  SECONDS=1  PEAK_GPU_MB=0\n')
    return src


@pytest.fixture()
def data(tmp_path, monkeypatch):
    monkeypatch.setenv('I2L_WEBUI_DATA', str(tmp_path))
    os.makedirs(tmp_path / 'sources')
    os.makedirs(tmp_path / 'webui_projects')
    tpl = tmp_path / 'template'
    src = make_template(str(tpl))
    Image.fromarray(src).save(tmp_path / 'sources' / 'char.png')
    return tmp_path


@pytest.fixture(params=['attached', 'detached'])
def app(data, request):
    """Every test that uses the app runs with both job modes (docs/WEBUI_SERVER.md)."""
    return server.App(fake_gen=str(data / 'template'), fake_tools=True, job_mode=request.param)


def generated(app, seeds=(0, 1, 2)):
    p = core.new_project('char.png')
    j = app.generate(p['name'], list(seeds), 0)
    j = app.jobs.wait(j['id'], 120)
    assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()
    runs = core.runs_detail('char')
    p = core.init_slots(core.load_project('char'), runs)
    core.save_project(p)
    return p


def pick_all(p):
    """Each slot: the first run where its tag came out (fake_tools blanks 0-3 tags per seed)."""
    runs = core.runs_detail(p['name'])
    for s in p['slots']:
        s['run'] = next(r['run'] for r in runs if r['tags'].get(s['tag'], {}).get('px'))
    core.save_project(p)
    return p


# ------------------------------------------------------------------ seeds

def test_plan_range_default_and_bounds():
    assert core.plan_seeds('range', 10, 5) == list(range(5, 15))
    assert core.plan_seeds('range', 3, 0) == [0, 1, 2]
    assert len(core.plan_seeds('range', 25, 0)) == 25
    for n in (2, 26, 0, -1):
        with pytest.raises(core.UserError):
            core.plan_seeds('range', n, 0)
    with pytest.raises(core.UserError):
        core.plan_seeds('range', 5, -1)


def test_plan_random_distinct_and_reproducible():
    a = core.plan_seeds('random', 25, rng=random.Random(7))
    assert len(a) == 25 and len(set(a)) == 25 and all(0 <= s < core.RANDOM_SEED_LIMIT for s in a)
    assert a == core.plan_seeds('random', 25, rng=random.Random(7))


def test_plan_list():
    assert core.plan_seeds('list', text='7, 3 12') == [7, 3, 12]
    for bad in ('1 2', '1 1 2', ' '.join(map(str, range(26))), '1 2 -3'):
        with pytest.raises(core.UserError):
            core.plan_seeds('list', text=bad)


# ------------------------------------------------------------------ commands, paths

def test_seethrough_cmd_keeps_whole_extra_array():
    cmd = core.seethrough_cmd(r"C:\a b\it's.png", r'C:\out\seed3', 3, 2)
    assert cmd[cmd.index('-Command') - 2:cmd.index('-Command')] == ['-ExecutionPolicy', 'Bypass']
    line = cmd[-1]
    assert line.startswith('& ')
    assert "@('--no_group_offload','--tblr_split','--seed','3')" in line
    assert "-Src 'C:\\a b\\it''s.png'" in line and '-HeadGrow 2' in line
    assert '-File' not in cmd


def test_safe_path(data):
    assert core.safe_path('webui_projects/x.png').endswith('x.png')
    for bad in ('../secret.txt', 'webui_projects/../../x', 'result/x.png', 'env/python.exe', '/etc/passwd'):
        with pytest.raises(core.UserError):
            core.safe_path(bad)


def test_upload_does_not_overwrite(data):
    png = open(data / 'sources' / 'char.png', 'rb').read()
    assert core.save_upload('new one.png', png) == 'new_one.png'
    with pytest.raises(core.UserError):
        core.save_upload('char.png', png)
    with pytest.raises(core.UserError):
        core.save_upload('x.exe', b'MZ')


# ------------------------------------------------------------------ generation jobs

def test_generate_runs_seeds_in_order_and_skips_done(app):
    p = generated(app, (4, 1, 9))
    runs = core.list_runs('char')
    assert [r['seed'] for r in runs] == [1, 4, 9] and all(r['status'] == 'done' for r in runs)
    j = app.jobs.wait(app.generate('char', [1, 4, 9], 0)['id'])
    assert [s['status'] for s in j['steps']] == ['skipped'] * 3
    # one slot per non-empty tag, nothing picked for the person
    assert sorted(s['tag'] for s in p['slots']) == ['back hair', 'face', 'front hair', 'legwear']
    assert all(not s.get('run') for s in p['slots'])


def test_generate_rejects_bad_counts(app):
    core.new_project('char.png')
    with pytest.raises(core.UserError):
        app.generate('char', [1, 2], 0)
    with pytest.raises(core.UserError):
        app.generate('char', list(range(26)), 0)


@pytest.mark.parametrize('mode', ['attached', 'detached'])
def test_cancel_stops_running_and_later_steps(data, mode):
    jobs = jobstore.JobStore(mode)
    py = sys.executable
    marker = data / 'ran_b'
    j = jobs.add('t', 'x', 'sleep', [{'label': 'a', 'cmd': [py, '-c', 'import time; time.sleep(60)']},
                                     {'label': 'b', 'cmd': [py, '-c', f'open(r"{marker}", "w")']}])
    t0 = time.time()
    while jobs.get(j['id'])['status'] != 'running':
        time.sleep(0.05)
    time.sleep(0.5)
    jobs.cancel(j['id'])
    j = jobs.wait(j['id'], 30)
    assert j['status'] == 'cancelled' and time.time() - t0 < 30
    assert j['steps'][1]['status'] == 'queued' and not marker.exists()


@pytest.mark.parametrize('mode', ['attached', 'detached'])
def test_failed_step_reports_error(data, mode):
    jobs = jobstore.JobStore(mode)
    j = jobs.add('t', 'x', 'fail', [{'label': 'boom', 'cmd': [sys.executable, '-c', 'raise SystemExit(3)']}])
    j = jobs.wait(j['id'])
    assert j['status'] == 'failed' and '3' in j['error']


def test_jobs_are_kept_on_disk(data):
    jobs = jobstore.JobStore('attached')
    j = jobs.wait(jobs.add('t', 'x', 'ok', [{'label': 'a', 'cmd': [sys.executable, '-c', 'print(1)']}])['id'])
    f = data / 'webui_projects' / 'x' / 'webui' / 'jobs' / (j['id'] + '.json')
    assert f.is_file() and json.load(open(f, encoding='utf-8'))['status'] == 'done'
    assert jobstore.JobStore('attached').get(j['id'])['status'] == 'done'  # a new server sees it


def test_unfinished_run_is_interrupted(data):
    d = data / 'webui_projects' / 'p' / 'seed9'
    os.makedirs(d)
    assert core.run_status(str(d)) == 'none'
    (d / 'run.log').write_text('LayerDiff3D...\r 47%| | 14/30 [14:56<35:06, 131.64s/it]', encoding='utf-8')
    assert core.run_status(str(d)) == 'interrupted'
    assert core.run_progress(str(d))['progress'] == '14/30'


# ------------------------------------------------------------------ the server dies (real processes)

def free_port():
    import socket
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def start_server(data, mode, sleep=4):
    port = free_port()
    env = dict(os.environ, I2L_WEBUI_DATA=str(data), PYTHONIOENCODING='utf-8')
    p = subprocess.Popen([sys.executable, osp.join(REPO, 'webui', 'server.py'), '--port', str(port), '--job-mode', mode,
                          '--fake-gen', str(data / 'template'), '--fake-sleep', str(sleep)], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f'http://127.0.0.1:{port}'
    for _ in range(100):
        try:
            urllib.request.urlopen(base + '/api/env', timeout=1)
            return p, base
        except OSError:
            time.sleep(0.1)
    raise RuntimeError('server did not start')


def post(base, path, body):
    r = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    return json.load(urllib.request.urlopen(r))


def kill_server(p):
    jobstore.kill_tree(p.pid)  # like closing its window / Task Manager "end process tree"


def test_detached_generation_goes_on_after_the_server_is_killed(data):
    p, base = start_server(data, 'detached')
    post(base, '/api/project', {'source': 'char.png'})
    j = post(base, '/api/generate', {'name': 'char', 'seeds': [0, 1, 2], 'head_grow': 0})
    time.sleep(2)
    kill_server(p)  # seed 0 is still running in fake_tools
    assert core.run_status(str(data / 'webui_projects' / 'char' / 'seed2')) == 'none'
    store = jobstore.JobStore('detached')  # what a restarted server sees
    assert store.get(j['id'])['status'] in ('running', 'queued')
    j = store.wait(j['id'], 120)
    assert j['status'] == 'done'
    assert [core.run_status(str(data / 'webui_projects' / 'char' / f'seed{s}')) for s in (0, 1, 2)] == ['done'] * 3


def test_attached_generation_stops_with_the_server_and_resumes(data):
    p, base = start_server(data, 'attached')
    post(base, '/api/project', {'source': 'char.png'})
    j = post(base, '/api/generate', {'name': 'char', 'seeds': [0, 1, 2], 'head_grow': 0})
    for _ in range(300):  # wait until seed 0 is done and seed 1 has started
        if core.run_status(str(data / 'webui_projects' / 'char' / 'seed1')) == 'interrupted':  # run.log, no result yet
            break
        time.sleep(0.1)
    time.sleep(1)
    kill_server(p)
    time.sleep(5)  # longer than the fake run: had it survived, seed 1 would finish now
    assert core.run_status(str(data / 'webui_projects' / 'char' / 'seed1')) != 'done'
    p2, base2 = start_server(data, 'attached')
    try:
        jobs = json.load(urllib.request.urlopen(base2 + '/api/jobs?name=char'))['jobs']
        assert jobs[0]['status'] == 'interrupted' and jobs[0]['error']
        runs = json.load(urllib.request.urlopen(base2 + '/api/project?name=char'))['runs']
        assert [r['status'] for r in runs][:2] == ['done', 'interrupted']
        j2 = post(base2, '/api/resume', {'id': j['id']})
        assert j2['meta']['seeds'] == [0, 1, 2]
        for _ in range(300):
            st = json.load(urllib.request.urlopen(base2 + '/api/job?id=' + j2['id']))
            if st['status'] in jobstore.END:
                break
            time.sleep(0.1)
        assert st['status'] == 'done' and [s['status'] for s in st['steps']] == ['skipped', 'done', 'done']
    finally:
        kill_server(p2)


# ------------------------------------------------------------------ spec

def test_spec_colour_modes_and_manual_order(app):
    p = pick_all(generated(app))
    p['slots'][0]['keep_rgb'] = False  # A for the first layer
    p['slots'][1]['hidden'] = True
    core.save_project(p)
    spec = core.build_spec(p)
    assert spec['visible_rgb'] == 'src' and osp.isfile(spec['src'])
    assert 'keep_rgb' not in spec['layers'][0] and spec['layers'][2]['keep_rgb'] is True
    assert spec['layers'][1]['hidden'] is True
    assert all('keep_rgb' not in L for L in core.build_spec(p, 'A')['layers'])
    assert all(L['keep_rgb'] for L in core.build_spec(p, 'B')['layers'])
    assert all('depth' not in L for L in spec['layers'])  # automatic order = mix_layers depth
    p['order_manual'] = True
    d = [L['depth'] for L in core.build_spec(p)['layers']]
    assert d == sorted(d) and len(set(d)) == len(d)


def test_spec_needs_a_pick(app):
    p = generated(app)
    with pytest.raises(core.UserError):
        core.build_spec(p)


def test_clean_slots_unique_names_and_bad_split():
    out = core.clean_slots([{'tag': 'face'}, {'tag': 'face', 'name': 'face'}, {'tag': 'face', 'junk': 1}])
    assert [s['name'] for s in out] == ['face', 'face_2', 'face_3'] and 'junk' not in out[2]
    with pytest.raises(core.UserError):
        core.clean_slots([{'tag': 'face', 'split': 'middle'}])


def test_mix_preview_ab_final_run_mix_layers(app, data):
    p = pick_all(generated(app))
    for kind in ('preview', 'ab', 'final'):
        j = app.jobs.wait(app.mix('char', kind)['id'], 180)
        assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()
    r = server.mix_result('char', 'final')
    assert r['psnr'] is not None and len(r['layers']) == 4
    fin = data / 'webui_projects' / 'char' / 'final_v1'
    assert (fin / 'mix.psd').is_file() and (fin / 'spec.json').is_file() and (fin / 'check.png').is_file()
    ab = server.mix_result('char', 'ab')
    assert all(ab[c] and len(ab[c]['layers']) == 4 for c in server.AB)  # A, A+match, B, B+match
    # all layers come from one seed of a composite-exact template -> composite equals the original
    assert r['missing_px'] == 0 and r['extra_px'] == 0


# ------------------------------------------------------------------ touch-up

def test_cut_by_line_pieces_add_up():
    im = blob(50, 50, 150, 150, (200, 10, 10))
    pieces = core.cut_by_line(im, [(100, 0), (100, 255)], width=3)
    assert len(pieces) == 2
    total = sum((p[..., 3] > 0).astype(int) for p in pieces)
    assert (total == (im[..., 3] > 0)).all()  # every pixel in exactly one piece, wall pixels included
    sizes = sorted(int((p[..., 3] > 0).sum()) for p in pieces)
    assert abs(sizes[0] - sizes[1]) < 400
    with pytest.raises(core.UserError):
        core.cut_by_line(im, [(10, 10), (40, 40)])  # line misses the layer
    with pytest.raises(core.UserError):
        core.cut_by_line(im, [(10, 10)])


def test_cut_apply_pieces_and_erase(app):
    p = pick_all(generated(app))
    face = next(s for s in p['slots'] if s['tag'] == 'face')
    files = core.cut_slot(p, face['id'], [(130, 0), (130, 255)])
    assert len(files) == 2, files
    p = core.apply_pieces(p, face['id'], files, ['face_l', 'face_l'])
    names = [s['name'] for s in p['slots']]
    assert 'face_l' in names and 'face_l_2' in names and 'face' not in names, names
    core.save_project(p)
    piece = next(s for s in p['slots'] if s['name'] == 'face_l')
    _, before = core.build_slot(p, piece)
    mask = np.zeros((W, W), np.uint8)
    mask[50:140, 80:100] = 255
    import io
    buf = io.BytesIO()
    Image.fromarray(mask).save(buf, 'PNG')
    p = core.save_mask(p, piece['id'], buf.getvalue())
    _, after = core.build_slot(p, next(s for s in p['slots'] if s['name'] == 'face_l'))
    assert after['px'] == before['px'] - 90 * 20, (before, after, piece)  # unreproduced flake 2026-12-01: keep the values
    j = app.jobs.wait(app.mix('char', 'preview')['id'], 120)
    assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()


def test_split_left_right_builds_two_layers(app):
    p = pick_all(generated(app))
    legs = next(s for s in p['slots'] if s['tag'] == 'legwear')
    i = p['slots'].index(legs)
    p['slots'][i:i + 1] = [dict(legs, name='leg-l', split='left'), dict(legs, id='x2', name='leg-r', split='right')]
    p['slots'] = core.clean_slots(p['slots'])
    core.save_project(p)
    a = core.build_slot(p, p['slots'][i])[1]
    b = core.build_slot(p, p['slots'][i + 1])[1]
    assert a['bbox'][2] <= 126 and b['bbox'][0] >= 135 and a['px'] == b['px'] == 35 * 90


def test_text_split_and_amodal_jobs(app):
    p = pick_all(generated(app))
    hair = next(s for s in p['slots'] if s['tag'] == 'back hair')
    j = app.with_result(app.jobs.wait(app.split('char', hair['id'], [['tail_l', 'twin tail@left'], ['tail_r', 'twin tail@right']])['id']))
    assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()
    assert j['result']['names'] == ['tail_l', 'tail_r'] and len(j['result']['paths']) == 2
    with pytest.raises(core.UserError):
        app.split('char', hair['id'], [])
    face = next(s for s in p['slots'] if s['tag'] == 'face')
    front = next(s for s in p['slots'] if s['tag'] == 'front hair')
    j = app.with_result(app.jobs.wait(app.amodal('char', face['id'], [front['id']], 'anime face', None, 'key', 2)['id']))
    assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()
    c = j['result']['candidates']
    assert [x['seed'] for x in c] == [0, 1]
    p = core.apply_png(core.load_project('char'), face['id'], c[1]['path'], 'magenta')
    s = core.find_slot(p, face['id'])
    assert s['png'].startswith('webui/applied/') and s['despill'] == 'magenta'
    picked_px = np.array(Image.open(osp.join(core.data_root(), c[1]['path'])))
    assert (np.array(Image.open(osp.join(core.project_dir('char'), s['png']))) == picked_px).all()
    with pytest.raises(core.UserError):
        app.amodal('char', face['id'], [], 'x', None, 'key', 1)
    with pytest.raises(core.UserError):
        core.apply_png(p, face['id'], '../../outside.png')


# ------------------------------------------------------------------ HTTP

@pytest.fixture()
def http(data):
    srv = server.make_server(0, fake_gen=str(data / 'template'), fake_tools=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_address[1]}'
    srv.shutdown()


def req(url, body=None):
    r = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                               headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(r) as f:
            return f.status, f.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_http_basics(http):
    code, body = req(http + '/')
    assert code == 200 and b'sd-character-i2l' in body
    code, body = req(http + '/static/app.js')
    assert code == 200
    code, body = req(http + '/api/plan', {'mode': 'range', 'n': 3, 'start': 2})
    assert json.loads(body)['seeds'] == [2, 3, 4]
    code, body = req(http + '/api/plan', {'mode': 'range', 'n': 30})
    assert code == 400 and '3~25' in json.loads(body)['error']
    assert req(http + '/file?p=../README.md')[0] == 400
    assert req(http + '/static/../server.py')[0] == 404
    code, body = req(http + '/api/project', {'source': 'char.png'})
    assert code == 200 and json.loads(body)['name'] == 'char'
    code, body = req(http + '/file?p=sources/char.png&w=64')
    assert code == 200 and Image.open(__import__('io').BytesIO(body)).size == (64, 64)


# ------------------------------------------------------------------ review findings (2026-11-30)

def test_slot_id_cannot_escape_folders(app, data):
    """A slot id like '../..' used to reach rmtree() in split/cut/amodal and delete webui_projects/<name>."""
    p = pick_all(generated(app))
    with pytest.raises(core.UserError):
        core.clean_slots([{'id': '../..', 'tag': 'face'}])
    p['slots'][0]['id'] = '../..'
    core.save_project(p)  # even if a bad id got into project.json
    with pytest.raises(core.UserError):
        app.split('char', '../..', [['a', 'x']])
    with pytest.raises(core.UserError):
        core.cut_slot(p, '../..', [(0, 0), (255, 255)])
    assert (data / 'webui_projects' / 'char' / 'seed0').is_dir() and (data / 'webui_projects' / 'char' / 'webui' / 'project.json').is_file()


def test_bad_upload_leaves_nothing(data):
    with pytest.raises(core.UserError):
        core.save_upload('bad.png', b'not an image')
    assert not (data / 'sources' / 'bad.png').exists()
    good = open(data / 'sources' / 'char.png', 'rb').read()
    assert core.save_upload('bad.png', good) == 'bad.png'


def test_cross_site_posts_refused(http):
    def post(headers):
        r = urllib.request.Request(http + '/api/project', data=json.dumps({'source': 'char.png'}).encode(), headers=headers)
        try:
            return urllib.request.urlopen(r).status
        except urllib.error.HTTPError as e:
            return e.code
    assert post({'Content-Type': 'application/json', 'Origin': 'http://evil.example'}) == 403
    assert post({'Content-Type': 'text/plain'}) == 403  # a form/no-cors request from another site
    assert post({'Content-Type': 'application/json', 'Host': 'evil.example'}) == 403  # DNS rebinding
    assert post({'Content-Type': 'application/json', 'Origin': http}) == 200


def test_covered_pct_flags_a_layer_hidden_behind_another():
    """Real test 2026-11-30: automatic depth put the mouth behind the face -> no mouth in the composite."""
    face = np.zeros((W, W), np.uint8)
    face[50:150, 50:150] = 255
    mouth = np.zeros((W, W), np.uint8)
    mouth[120:130, 90:110] = 255
    assert core.covered_pct([face, mouth]) == [0.0, 100.0]   # mouth behind face: fully covered
    assert core.covered_pct([mouth, face]) == [0.0, 2.0]     # mouth in front: face 2% covered
    assert core.covered_pct([face, mouth], [True, False]) == [0.0, 0.0]  # hidden layers cover nothing


def test_built_reports_coverage_in_final_order(app):
    p = pick_all(generated(app))
    cov = core.covered_by_slot(p)
    assert set(cov) == {s['id'] for s in p['slots']}
    face = next(s for s in p['slots'] if s['tag'] == 'face')
    hair = next(s for s in p['slots'] if s['tag'] == 'front hair')
    # template: front hair (depth 40) in front of face (90) and overlapping it
    assert cov[hair['id']] == 0.0 and cov[face['id']] > 0
    # manual order with face first -> face not covered any more
    p['order_manual'] = True
    p['slots'].sort(key=lambda s: s['id'] != face['id'])
    assert core.covered_by_slot(p)[face['id']] == 0.0


def test_second_server_on_the_same_port_fails(data):
    """Real test 2026-12-01: on Windows a second server could bind the same port (SO_REUSEADDR)."""
    a = server.make_server(0, job_mode='attached')
    try:
        with pytest.raises(OSError):
            server.make_server(a.server_address[1], job_mode='attached')
    finally:
        a.server_close()


# ------------------------------------------------------------------ feedback round 2026-12-01 (colour, progress, races)

def test_run_stages_reads_a_utf16_see_through_log(tmp_path):
    """The page shows the See-through stages in words; run_seethrough.ps1 writes run.log as UTF-16."""
    body = ''.join(f'\r {k * 100 // 30}%| | {k}/30 [00:{k:02d}<10:00, 20s/it]' for k in range(31))
    head = ''.join(f'\r {k * 100 // 30}%| | {k}/30 [00:{k:02d}<0{9 - k // 4}:00, 9s/it]' for k in range(13))
    log = ('Building LayerDiff3D pipeline...\nLoading weights: 10%| | 50/517 [00:00<00:01]\n'
           'Running LayerDiff3D (body + head)...\n' + body + '\n' + head)
    (tmp_path / 'run.log').write_bytes(log.encode('utf-16'))
    st = core.run_stages(str(tmp_path))
    state = {s['key']: s['state'] for s in st['stages']}
    assert state == {'load': 'done', 'body': 'done', 'head': 'running', 'depth': 'todo', 'psd': 'todo', 'end': 'todo'}
    head_st = [s for s in st['stages'] if s['key'] == 'head'][0]
    assert head_st['steps'] == [12, 30] and head_st['left_s'] == 6 * 60
    assert 62 < st['percent'] < 88 and 'error' not in st
    (tmp_path / 'run.log').write_bytes((log + '\ntorch.OutOfMemoryError: CUDA out of memory.\n').encode('utf-16'))
    assert 'GPU 메모리' in core.run_stages(str(tmp_path))['error']
    assert core.run_stages(str(tmp_path / 'nothing'))['percent'] == 0


def test_generate_job_reports_stages_and_remembers_the_plan(data):
    app = server.App(fake_gen=str(data / 'template'), fake_tools=True, fake_sleep=4, job_mode='attached')
    p = core.new_project('char.png')
    j = app.generate(p['name'], [4, 5, 6], 2)
    assert core.load_project('char')['last_gen']['seeds'] == [4, 5, 6]
    assert core.load_project('char')['last_gen']['head_grow'] == 2
    seen = set()
    t0 = time.time()
    while time.time() - t0 < 60:
        d = app.api('GET', '/api/job', {'id': [j['id']]}, None)
        if d.get('stages'):
            seen.add(d['stages']['current'])
        if d['status'] == 'done':
            break
        time.sleep(0.2)
    assert {'body', 'head'} <= seen, seen


def test_edge_fix_takes_the_original_colour_on_semi_transparent_edges():
    """Real case (teto mouth, seed1): B kept a grey (167,157,151) ring of alpha ~94 on skin (244,232,223)."""
    import mix_layers
    src = np.zeros((40, 40, 4), np.uint8)
    src[...] = (244, 232, 223, 255)
    im = np.zeros((40, 40, 4), np.uint8)
    im[10:30, 10:30] = (200, 60, 60, 255)
    im[9, 9:31] = im[30, 9:31] = (167, 157, 151, 94)  # grey halo rows
    open_ = np.ones((40, 40), bool)
    open_[30] = False  # this row is under a front layer: takes the layer's own nearest colour
    n = mix_layers.edge_fix(im, src, open_)
    assert n == 2 * 22
    assert tuple(im[9, 15, :3]) == (244, 232, 223) and im[9, 15, 3] == 94
    assert tuple(im[30, 15, :3]) == (200, 60, 60)
    assert tuple(im[20, 20, :3]) == (200, 60, 60)  # opaque pixels untouched


def test_color_match_shifts_hidden_parts_too():
    """Generated colour is paler than the original where it shows; the shift is applied to the whole layer."""
    import cv2
    import mix_layers
    orig = np.array([[[220, 30, 80]]], np.uint8)  # saturated pink-red
    pale = np.array([[[200, 110, 130]]], np.uint8)  # what the generator made
    src = np.zeros((40, 40, 4), np.uint8)
    src[..., :3] = orig
    src[..., 3] = 255
    im = np.zeros((40, 40, 4), np.uint8)
    im[:, :, :3] = pale
    im[:, :, 3] = 255
    ref = np.zeros((40, 40), bool)
    ref[:, :20] = True  # left half shows; right half is hidden behind something
    info = mix_layers.color_match(im, src, ref)
    assert info and info['ds'] > 0.2
    hsv = lambda x: cv2.cvtColor(x[None, None, :3].astype(np.uint8), cv2.COLOR_RGB2HSV_FULL)[0, 0].astype(int)  # noqa: E731
    for px in (im[5, 5], im[5, 35]):  # shown and hidden part both close to the original now
        assert np.abs(hsv(px) - hsv(orig[0, 0])).max() <= 6, (px, orig)
    few = np.zeros((40, 40), bool)
    few[0, :5] = True
    assert mix_layers.color_match(im.copy(), src, few) is None  # too few pixels to judge


def test_colour_ways_in_spec_and_mouth_starts_with_A(app):
    p = pick_all(generated(app))
    spec = core.build_spec(p)
    assert spec['edge_fix'] is True
    assert all(L.get('color_match') for L in core.build_spec(p, 'Bm')['layers'])
    assert all(L.get('color_match') and 'keep_rgb' not in L for L in core.build_spec(p, 'Am')['layers'])
    assert not any(L.get('color_match') for L in core.build_spec(p, 'B')['layers'])
    p['slots'][0]['color_match'] = True
    p['slots'] = core.clean_slots(p['slots'])
    assert core.build_spec(p)['layers'][0]['color_match'] is True
    with pytest.raises(core.UserError):
        core.build_spec(p, 'C')
    q = core.init_slots({'slots': []}, [{'tags': {'mouth': {'px': 9}, 'face': {'px': 9}}}])
    assert {s['tag']: s['keep_rgb'] for s in q['slots']} == {'mouth': False, 'face': True}


def test_build_slot_survives_an_old_build_still_open(app):
    """Real e2e failure 2026-12-01: removing the previous build while the page was loading it raised
    PermissionError [WinError 32] on Windows, so /api/built answered 500."""
    p = pick_all(generated(app))
    s = p['slots'][0]
    f1, _ = core.build_slot(p, s)
    fh = open(f1, 'rb')  # the page (another thread) is still reading the old build
    try:
        s['split'] = 'left'
        f2, _ = core.build_slot(p, s)
    finally:
        fh.close()
    assert f2 != f1 and osp.isfile(f2)
    errs = []

    def build():
        try:
            core.build_slot(p, dict(s, split='right'))
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=build) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs


def test_save_project_waits_for_a_reader(data):
    """Real e2e failure 2026-12-01: quick picks -> os.replace refused (WinError 5) while project.json was open."""
    p = core.new_project('char.png')
    fh = open(core.project_file('char'), 'rb')
    threading.Timer(0.3, fh.close).start()
    p['note'] = 'x'
    core.save_project(p)
    assert core.load_project('char')['note'] == 'x'


# ------------------------------------------------------------------ brush range for amodal, redraw a painted area

def _mask_url(box, size=W):
    import base64
    import io
    m = np.zeros((size, size, 4), np.uint8)
    x0, y0, x1, y1 = box
    m[y0:y1, x0:x1] = (255, 255, 0, 255)  # painted (any colour, opaque)
    buf = io.BytesIO()
    Image.fromarray(m).save(buf, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


def test_amodal_and_inpaint_cmds():
    a = core.amodal_cmd('t.png', ['f.png'], 'o.png', 'hair', shape='s.png')
    assert a[a.index('--shape') + 1] == 's.png'
    assert '--shape' not in core.amodal_cmd('t.png', ['f.png'], 'o.png', 'hair')
    c = core.inpaint_cmd('l.png', 'm.png', 'o.png', 'hand', 'blurry', 3)
    assert c[1].endswith('mask_inpaint.py') and c[c.index('--mask') + 1] == 'm.png' and c[c.index('--seed') + 1] == '3'
    with pytest.raises(core.UserError):
        core.inpaint_cmd('l.png', 'm.png', 'o.png', ' ')


def test_amodal_range_limits_where_it_draws(app):
    p = pick_all(generated(app))
    hair = [s for s in p['slots'] if s['tag'] == 'back hair'][0]
    face = [s for s in p['slots'] if s['tag'] == 'face'][0]
    # front hair (x 60-200, y 20-80) covers the top of the face (x 80-180, y 50-140). Range = left half only
    fh = [s for s in p['slots'] if s['tag'] == 'front hair'][0]
    full = app.jobs.wait(app.amodal('char', face['id'], [fh['id']], 'face', None, 'key', 1)['id'], 60)
    out_full = np.array(Image.open(osp.join(full['meta']['dir'], 'cand_0.png')))
    j = app.jobs.wait(app.amodal('char', face['id'], [fh['id']], 'face', None, 'key', 1,
                                 shape=_mask_url((0, 0, W // 2, W)))['id'], 60)
    assert j['status'] == 'done'
    d = j['meta']['dir']
    assert osp.isfile(osp.join(d, 'shape.png'))
    assert j['meta']['request']['body']['shape'].startswith('data:image/png')  # resumable
    out = np.array(Image.open(osp.join(d, 'cand_0.png')))
    mag = lambda x: (x[..., 0] == 255) & (x[..., 1] == 0) & (x[..., 2] == 255)  # noqa: E731  (fake: painted magenta)
    assert mag(out_full)[:, W // 2:].any() and not mag(out)[:, W // 2:].any() and mag(out)[:, :W // 2].any()
    with pytest.raises(core.UserError):  # range on but nothing painted
        app.amodal('char', hair['id'], [fh['id']], 'hair', None, 'key', 1, shape=_mask_url((0, 0, 0, 0)))


def test_inpaint_job_candidates_and_apply(app):
    p = pick_all(generated(app))
    s = [x for x in p['slots'] if x['tag'] == 'face'][0]
    j = app.jobs.wait(app.inpaint('char', s['id'], _mask_url((100, 60, 140, 100)), 'face', None, 2)['id'], 60)
    assert j['status'] == 'done' and j['kind'] == 'inpaint'
    r = server.job_result(j)
    assert len(r['candidates']) == 2 and r['candidates'][0]['check']
    im = np.array(Image.open(osp.join(core.data_root(), r['candidates'][1]['path'])))
    assert (im[100 - 1, 139, :3] == (0, 160, 255)).all() and (im[59, 100, :3] == (250, 220, 200)).all()  # painted area only (fake: blue)
    p = core.apply_png(core.load_project('char'), s['id'], r['candidates'][1]['path'])
    core.save_project(p)
    f, info = core.build_slot(p, [x for x in p['slots'] if x['id'] == s['id']][0])
    assert info['px'] > 0 and [x for x in p['slots'] if x['id'] == s['id']][0]['png'].startswith('webui/applied/')
    # real bug found here: a second run on the same layer wiped inpaint/<id>/ and with it the applied picture
    app.jobs.wait(app.inpaint('char', s['id'], _mask_url((90, 60, 100, 70)), 'face', None, 1)['id'], 60)
    assert core.build_slot(core.load_project('char'), s)[1]['px'] == info['px']
    with pytest.raises(core.UserError):
        app.inpaint('char', s['id'], _mask_url((0, 0, 0, 0)), 'face', None, 1)
    with pytest.raises(core.UserError):
        app.inpaint('char', s['id'], None, 'face', None, 1)


def test_inpaint_stays_inside_the_layer_unless_asked(app):
    """Real test 2026-12-01: a box painted beside the sleeve came back as an opaque white square."""
    p = pick_all(generated(app))
    s = [x for x in p['slots'] if x['tag'] == 'face'][0]  # face: x 80-180, y 50-140
    half_out = _mask_url((160, 100, 200, 120))  # half on the face, half outside
    j = app.jobs.wait(app.inpaint('char', s['id'], half_out, 'face', None, 1)['id'], 60)
    m = np.array(Image.open(osp.join(j['meta']['dir'], 'mask.png'))) > 127
    assert m[110, 170] and not m[110, 190]
    out = np.array(Image.open(osp.join(j['meta']['dir'], 'cand_0.png')))
    assert out[110, 190, 3] == 0  # nothing new outside the layer
    j = app.jobs.wait(app.inpaint('char', s['id'], half_out, 'face', None, 1, inside=False)['id'], 60)
    assert np.array(Image.open(osp.join(j['meta']['dir'], 'cand_0.png')))[110, 190, 3] == 255
    with pytest.raises(core.UserError):
        app.inpaint('char', s['id'], _mask_url((200, 200, 240, 240)), 'face', None, 1)  # all outside


# ------------------------------------------------------------------ candidate seeds, layer reset

def test_cand_seeds():
    assert core.cand_seeds(None, 3) == [0, 1, 2] and core.cand_seeds([], 2) == [0, 1]
    assert core.cand_seeds([7, '21', 300]) == [7, 21, 300]
    for bad in ([1, 1], list(range(9)), [-1], ['x']):
        with pytest.raises(core.UserError):
            core.cand_seeds(bad)


def test_drawing_jobs_use_the_picked_seeds(app):
    p = pick_all(generated(app))
    face = [s for s in p['slots'] if s['tag'] == 'face'][0]
    fh = [s for s in p['slots'] if s['tag'] == 'front hair'][0]
    j = app.jobs.wait(app.amodal('char', face['id'], [fh['id']], 'face', None, 'key', 3, seeds=[7, 42])['id'], 60)
    assert [st['cmd'][st['cmd'].index('--seed') + 1] for st in j['steps']] == ['7', '42']
    r = server.job_result(j)
    assert [c['seed'] for c in r['candidates']] == [7, 42] and all(c['check'] for c in r['candidates'])
    assert j['meta']['request']['body']['seeds'] == [7, 42]  # 다시 실행 uses the same seeds
    j = app.jobs.wait(app.inpaint('char', face['id'], _mask_url((100, 60, 140, 100)), 'face', None, 1, seeds=[5])['id'], 60)
    assert [c['seed'] for c in server.job_result(j)['candidates']] == [5]
    with pytest.raises(core.UserError):
        app.inpaint('char', face['id'], _mask_url((100, 60, 140, 100)), 'face', None, 1, seeds=[3, 3])


def test_reset_touch_keeps_seed_name_colour(app):
    p = pick_all(generated(app))
    s = [x for x in p['slots'] if x['tag'] == 'legwear'][0]
    before = core.build_slot(p, s)[1]['px']
    core.save_mask(p, s['id'], _png_bytes((90, 160, 125, 250)))
    s.update(split='left', split_cut=True, name='legs', keep_rgb=False, hidden=True)
    core.save_project(p)
    assert core.build_slot(p, s)[1]['px'] < before
    p = core.reset_touch(core.load_project('char'), s['id'])
    r = core.find_slot(p, s['id'])
    assert not any(k in r for k in core.TOUCH_KEYS)
    assert r['name'] == 'legs' and r['keep_rgb'] is False and r['hidden'] is True and r['run'] == s['run']
    assert core.build_slot(p, r)[1]['px'] == before


def test_unsplit_brings_back_the_layer(app):
    p = pick_all(generated(app))
    s = [x for x in p['slots'] if x['tag'] == 'back hair'][0]
    core.save_mask(p, s['id'], _png_bytes((20, 200, 30, 210)))  # a touch-up from before the split comes back too
    erase = s['erase']
    files = core.cut_slot(p, s['id'], [[128, 0], [128, 255]])
    n_before = len(p['slots'])
    p = core.apply_pieces(p, s['id'], files, ['l', 'r'])
    pieces = [x for x in p['slots'] if x.get('group')]
    assert len(pieces) == 2 and pieces[0]['from_slot']['id'] == s['id'] and len(p['slots']) == n_before + 1
    # cut one piece again: a nested split, undone one level at a time
    p = core.apply_pieces(p, pieces[0]['id'], core.cut_slot(p, pieces[0]['id'], [[0, 128], [255, 128]]))
    inner = [x for x in p['slots'] if x.get('from_slot', {}).get('id') == pieces[0]['id']]
    assert len(inner) == 2
    p = core.unsplit(p, inner[0]['id'])
    assert core.find_slot(p, pieces[0]['id'])['name'] == 'l'
    p = core.unsplit(p, pieces[1]['id'])
    back = core.find_slot(p, s['id'])
    assert len(p['slots']) == n_before and back['erase'] == erase and not back.get('group')
    with pytest.raises(core.UserError):
        core.unsplit(p, s['id'])
    # left/right split made by the page (slots sent with group + from_slot) goes back the same way
    lr = [dict(back, name='bh-l', split='left', group='abcd1234', from_slot=dict(back)),
          dict(back, id=None, name='bh-r', split='right', group='abcd1234', from_slot=dict(back))]
    i = p['slots'].index(back)
    p['slots'][i:i + 1] = lr
    p['slots'] = core.clean_slots(p['slots'])
    p = core.unsplit(p, p['slots'][i + 1]['id'])
    assert len(p['slots']) == n_before and core.find_slot(p, s['id'])['name'] == back['name']
    with pytest.raises(core.UserError):
        core.clean_slots([{'tag': 'x', 'group': '../x'}])


def _png_bytes(box, size=W):
    import io
    m = np.zeros((size, size), np.uint8)
    x0, y0, x1, y1 = box
    m[y0:y1, x0:x1] = 255
    buf = io.BytesIO()
    Image.fromarray(m).save(buf, 'PNG')
    return buf.getvalue()



def test_reset_of_a_piece_goes_back_to_the_piece(app):
    """손질 초기화 on a piece must not turn it into the whole layer again (it would overlap the other pieces)."""
    p = pick_all(generated(app))
    s = [x for x in p['slots'] if x['tag'] == 'back hair'][0]
    p = core.apply_pieces(p, s['id'], core.cut_slot(p, s['id'], [[128, 0], [128, 255]]), ['l', 'r'])
    core.save_project(p)
    piece = [x for x in p['slots'] if x['name'] == 'l'][0]
    piece_px = core.build_slot(p, piece)[1]['px']
    core.save_mask(p, piece['id'], _png_bytes((20, 30, 60, 100)))
    p = core.apply_png(p, piece['id'], 'webui_projects/char/' + piece['png'], 'magenta')  # e.g. an amodal result applied on top
    assert core.find_slot(p, piece['id'])['png'] != piece['base']['png']
    p = core.reset_touch(p, piece['id'])
    r = core.find_slot(p, piece['id'])
    assert r['png'] == piece['base']['png'] and 'erase' not in r and 'despill' not in r
    assert core.build_slot(p, r)[1]['px'] == piece_px
    lr = core.clean_slots([dict(s, id='aaaa1111', split='right', erase='webui/masks/x.png', group='g1', from_slot=dict(s),
                                base={'split': 'right', 'split_cut': True})])[0]
    proj = {'name': 'char', 'slots': [lr]}
    lr2 = core.find_slot(core.reset_touch(proj, 'aaaa1111'), 'aaaa1111')
    assert lr2['split'] == 'right' and lr2['split_cut'] is True and 'erase' not in lr2
    for bad in ({'png': '../../x.png'}, {'png': 'C:/x.png'}, {'name': 'x'}, {'split': 'middle'}):
        with pytest.raises(core.UserError):
            core.clean_slots([dict(s, base=bad)])



@pytest.mark.skipif(os.name != 'nt', reason='Windows console windows')
def test_detached_steps_open_no_console_window(data):
    """Real use 2026-12-01: each step of the detached runner opened an empty black console window; closing it
    killed the step and the runner ("forrtl: error (200): program aborting due to window-CLOSE event")."""
    out = data / 'probe.txt'
    probe = ("import ctypes,sys; k=ctypes.windll.kernel32; u=ctypes.windll.user32; h=k.GetConsoleWindow(); "
             "open(sys.argv[1],'w').write(str(bool(h and u.IsWindowVisible(h))))")
    store = jobstore.JobStore('detached')
    j = store.add('test', 'char', 'console probe', [{'label': 'probe', 'cmd': [sys.executable, '-c', probe, str(out)]}])
    j = store.wait(j['id'], 60)
    assert j['status'] == 'done' and out.read_text() == 'False'



def test_copy_from_src_puts_back_the_original_pixels(app):
    """원본에서 가져오기 (real case 2026-12-01: the 04 tattoo on teto's arm the model could not redraw)."""
    p = pick_all(generated(app))
    s = [x for x in p['slots'] if x['tag'] == 'face'][0]  # face: x 80-180, y 50-140, colour (250, 220, 200)
    j = app.jobs.wait(app.inpaint('char', s['id'], _mask_url((90, 60, 170, 130)), 'face', None, 1)['id'], 60)
    p = core.apply_png(core.load_project('char'), s['id'], server.job_result(j)['candidates'][0]['path'])
    core.save_project(p)
    s = core.find_slot(p, s['id'])
    lay = np.array(Image.open(core.build_slot(p, s)[0]))
    assert tuple(lay[100, 120, :3]) == (255, 160, 0)  # the fake redraw painted it orange
    f, n = core.copy_from_src(p, s['id'], _png_bytes((100, 90, 140, 110)))
    out = np.array(Image.open(osp.join(core.data_root(), f)))
    src = np.array(Image.open(core.src_img('char')).convert('RGBA'))
    assert n == 40 * 20
    assert (out[100, 120, :3] == src[100, 120, :3]).all()  # inside: the original
    assert tuple(out[80, 120, :3]) == (255, 160, 0)  # outside the painted area: untouched
    assert (out[..., 3] == lay[..., 3]).all()  # the layer keeps its shape
    p = core.apply_png(p, s['id'], f)
    assert core.find_slot(p, s['id'])['png'].startswith('webui/applied/')
    with pytest.raises(core.UserError):
        core.copy_from_src(p, s['id'], _png_bytes((0, 0, 30, 30)))  # no layer there


# ------------------------------------------------------------------ steps 8-9: split for rigging, v2 (webui/rig.py)
import rig  # noqa: E402


def final_v1(app):
    p = pick_all(generated(app))
    j = app.jobs.wait(app.mix('char', 'final')['id'], 180)
    assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()
    return p


def by_name(st, nm):
    return next(x for x in st['parts'] if x['name'] == nm)


def test_rig_needs_final_v1(app):
    pick_all(generated(app))
    with pytest.raises(core.UserError, match='7단계'):
        rig.init_state('char')
    assert app.api('GET', '/api/rig', {'name': ['char']}, None)['has_v1'] is False


def test_rig_joint_chain_lr_undo(app, data):
    final_v1(app)
    st = rig.init_state('char')
    v1 = rig.v1_layers('char')
    assert [x['name'] for x in st['parts']] == [x['name'] for x in v1]
    assert by_name(st, 'face')['bone'] == 'head' and by_name(st, 'legwear')['bone'] == 'body'
    hp = st['bones']['head']['pivot']
    assert abs(hp[0] - 129.5) <= 1 and hp[1] == 139  # bottom middle of the face blob (x 80..180, y ..140)
    # joint: a line across the left leg (x 90..125); the upper side is the thigh
    leg = by_name(st, 'legwear')['id']
    r = rig.joint_preview('char', leg, [80, 200, 130, 200], ['thigh', 'shin'])
    assert r['names'] == ['shin', 'thigh', 'shin_joint_line'] and r['sent'] == ['thigh', 'shin'] and r['check']
    st = rig.apply_preview('char', leg, ['thigh_l', 'shin_l'])
    names = [x['name'] for x in st['parts']]
    i = names.index('shin_l')
    assert names[i:i + 3] == ['shin_l', 'thigh_l', 'shin_l_joint_line'] and 'legwear' not in names
    b = st['bones']
    assert b['shin_l']['parent'] == 'thigh_l' and b['thigh_l']['parent'] == 'body' and b['shin_l']['kind'] == 'joint'
    assert abs(b['shin_l']['pivot'][1] - 200) <= 1
    assert by_name(st, 'shin_l_joint_line')['bone'] == 'shin_l'
    # cutting the shin again (an ankle / wrist, no cap) keeps the shin bone and adds one under it
    shin = by_name(st, 'shin_l')['id']
    rig.joint_preview('char', shin, [80, 230, 130, 230], ['shin2', 'foot'], cap=False)
    st = rig.apply_preview('char', shin)
    assert st['bones']['foot']['parent'] == 'shin_l' and st['bones']['foot']['kind'] == 'wrist'
    assert by_name(st, 'shin2')['bone'] == 'shin_l' and 'shin2_joint_line' not in [x['name'] for x in st['parts']]
    # left/right: back hair is two blobs (x 20..60, 200..240)
    bh = by_name(st, 'back hair')['id']
    assert 60 <= rig.lr_suggest('char', [bh]) <= 200
    st = rig.lr_apply('char', [bh], 128)
    assert by_name(st, 'back hair_l')['side'] == 'l' and by_name(st, 'back hair_r')['bone'] == 'head'
    # chain on the left tail: 2 lines -> 3 pieces, each turning around the line above it
    tl = by_name(st, 'back hair_l')['id']
    with pytest.raises(core.UserError, match='이름 3개'):
        rig.chain_preview('char', tl, [[[10, 90], [70, 90]], [[10, 160], [70, 160]]], ['a', 'b'])
    r = rig.chain_preview('char', tl, [[[10, 90], [70, 90]], [[10, 160], [70, 160]]], ['tail_root', 'tail_mid', 'tail_tip'])
    assert r['names'] == ['tail_root', 'tail_mid', 'tail_tip']
    st = rig.apply_preview('char', tl)
    b = st['bones']
    assert b['tail_mid']['parent'] == 'tail_root' and b['tail_tip']['parent'] == 'tail_mid' and b['tail_root']['parent'] == 'head'
    assert abs(b['tail_mid']['pivot'][1] - 90) <= 2 and len(st['wholes']) == 1
    # undo: the left/right split cannot go back while its left piece is cut into a chain
    with pytest.raises(core.UserError, match='먼저'):
        rig.undo('char', by_name(st, 'back hair_r')['id'])
    st = rig.undo('char', by_name(st, 'tail_mid')['id'])
    assert 'back hair_l' in [x['name'] for x in st['parts']] and 'tail_mid' not in st['bones'] and not st['wholes']
    st = rig.undo('char', by_name(st, 'back hair_r')['id'])
    assert 'back hair' in [x['name'] for x in st['parts']]
    # the thigh cannot go back while the shin is cut again
    with pytest.raises(core.UserError, match='먼저'):
        rig.undo('char', by_name(st, 'thigh_l')['id'])
    st = rig.undo('char', by_name(st, 'foot')['id'])
    st = rig.undo('char', by_name(st, 'thigh_l')['id'])
    assert [x['name'] for x in st['parts']] == [x['name'] for x in v1] and set(st['bones']) == {'body', 'head'}


def test_rig_put_a_part_on_another_bone(app):
    """a shoe stays on the body bone: the person puts it on the shin so it bends with the leg"""
    final_v1(app)
    st = rig.init_state('char')
    leg = by_name(st, 'legwear')['id']
    rig.joint_preview('char', leg, [80, 200, 130, 200], ['thigh', 'shin'])
    st = rig.apply_preview('char', leg, ['thigh_l', 'shin_l'])
    # cutting the shin again may keep its name: the piece being cut is not a name clash (no 'shin_l_2')
    rig.joint_preview('char', by_name(st, 'shin_l')['id'], [80, 230, 130, 230], ['shin', 'foot'], cap=False)
    st = rig.apply_preview('char', by_name(st, 'shin_l')['id'], ['shin_l', 'foot_l'])
    assert 'shin_l' in [x['name'] for x in st['parts']] and 'shin_l_2' not in [x['name'] for x in st['parts']]
    st = rig.undo('char', by_name(st, 'foot_l')['id'])
    face = by_name(st, 'face')['id']
    v = app.api('POST', '/api/rig/bone', {}, {'name': 'char', 'id': face, 'bone': 'shin_l'})
    p = [x for x in v['state']['parts'] if x['id'] == face][0]
    assert p['bone'] == 'shin_l' and p['bone0'] == 'head'
    with pytest.raises(core.UserError, match='뼈가 없어요'):
        rig.set_bone(rig.load_state('char'), face, 'nope')
    with pytest.raises(core.UserError, match='자기 뼈'):  # a cut piece turns on its own bone
        rig.set_bone(rig.load_state('char'), by_name(st, 'shin_l')['id'], 'body')
    with pytest.raises(core.UserError, match='자기 뼈'):  # the upper piece too (its bone was made by the same cut)
        rig.set_bone(rig.load_state('char'), by_name(st, 'thigh_l')['id'], 'body')
    # it moves with the shin in a pose
    st = rig.load_state('char')
    M = rig.world(st['bones'], {'shin_l': 30})
    assert not np.allclose(M[by_name(st, 'face')['bone']], np.eye(3))
    # back to the first bone drops the mark; undoing the split puts a moved part back on its first bone
    st = rig.save_state('char', rig.set_bone(st, face, 'head'))
    assert 'bone0' not in by_name(st, 'face')
    st = rig.save_state('char', rig.set_bone(st, face, 'shin_l'))
    st = rig.undo('char', by_name(st, 'thigh_l')['id'])
    assert by_name(st, 'face')['bone'] == 'head' and 'bone0' not in by_name(st, 'face')
    assert set(st['bones']) == {'body', 'head'}


def test_rig_bad_cut_lines(app):
    final_v1(app)
    st = rig.init_state('char')
    leg = by_name(st, 'legwear')['id']
    with pytest.raises(core.UserError, match='지나가지 않아요'):
        rig.joint_preview('char', leg, [0, 10, 40, 10], ['a', 'b'])  # above the legs
    with pytest.raises(core.UserError, match='선을 그어'):
        rig.joint_preview('char', leg, [100, 100, 101, 100], ['a', 'b'])
    with pytest.raises(core.UserError, match='먼저 미리보기'):
        rig.apply_preview('char', leg)


def test_pose_math_turns_around_the_pivot():
    bones = {'body': {'parent': None, 'pivot': [0, 0]}, 'arm': {'parent': 'body', 'pivot': [100, 100]},
             'hand': {'parent': 'arm', 'pivot': [150, 100]}}
    M = rig.world(bones, {'arm': 90})
    p = M['hand'] @ np.array([150, 100, 1.0])
    assert np.allclose(p[:2], [100, 50], atol=1e-6)  # +90 = counter-clockwise on screen: right of the pivot goes up
    im = np.zeros((W, W, 4), np.uint8)
    im[98:103, 148:153] = 255
    out = rig.render([(im, 'hand', False)], bones, {'arm': 90}, (W, W))
    ys, xs = np.nonzero(out[..., 3] > 128)
    assert abs(xs.mean() - 100) < 1 and abs(ys.mean() - 50) < 1


def test_rig_expressions_and_v2(app, data):
    final_v1(app)
    rig.init_state('char')
    src = (data / 'sources' / 'char.png').read_bytes()
    with pytest.raises(core.UserError, match='영문'):
        rig.expr_add('char', '웃음', src)
    buf = __import__('io').BytesIO()
    Image.new('RGBA', (100, 100)).save(buf, 'PNG')
    with pytest.raises(core.UserError, match='크기가 달라요'):
        rig.expr_add('char', 'smile', buf.getvalue())
    st = rig.expr_add('char', 'smile', src)
    assert st['expr']['smile']['iou'] == 1.0
    j = app.api('POST', '/api/rig/expr_gen', {}, {'name': 'char', 'expr': 'smile', 'seed': 0})
    j = app.jobs.wait(j['id'], 120)
    assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()
    v = app.api('GET', '/api/rig', {'name': ['char']}, None)
    assert list(v['expr']['smile']['parts']) == ['mouth'] and v['expr']['smile']['set']['mouth']
    # 안 씀: the mouth group then borrows the default mouth layer (the small test v1 has none: the set is empty)
    v = app.api('POST', '/api/rig/expr_exclude', {}, {'name': 'char', 'expr': 'smile', 'group': 'mouth', 'base': True})
    assert v['expr']['smile']['set'] == {} and v['state']['expr']['smile']['exclude'] == {'mouth': 'base'}
    app.api('POST', '/api/rig/expr_exclude', {}, {'name': 'char', 'expr': 'smile', 'group': 'mouth', 'base': False})
    # a joint, then v2
    st = rig.load_state('char')
    leg = by_name(st, 'legwear')['id']
    rig.joint_preview('char', leg, [80, 200, 130, 200], ['thigh', 'shin'])
    rig.apply_preview('char', leg)
    j = app.jobs.wait(app.api('POST', '/api/rig/build', {}, {'name': 'char'})['id'], 300)
    assert j['status'] == 'done', open(j['log'], encoding='utf-8').read()
    out = data / 'webui_projects' / 'char' / 'final_v2'
    rj = json.load(open(out / 'rig.json', encoding='utf-8'))
    assert [L['name'] for L in rj['layers_front_to_back']] == [x['name'] for x in rig.load_state('char')['parts']]
    assert rj['slots']['face']['swap']['smile'] == {'mouth': 'variants/expressions/smile/mouth.png'}
    assert rj['bones']['shin']['parent'] == 'thigh' and (out / 'variants' / 'expressions' / 'smile' / 'mouth.png').is_file()
    from psd_tools import PSDImage
    psd = PSDImage.open(out / 'char_v2.psd')
    tops = [L.name for L in psd]
    assert tops[0] == 'variants (hidden)' and not psd[0].visible and len(tops) == 1 + len(rj['layers_front_to_back'])
    sp = PSDImage.open(out / 'char_v2_stretchy.psd')
    assert all(L.width < W or L.height < W for L in sp)  # cropped to the pixels (Stretchy reads the bounds)
    s = json.load(open(out / 'v2.json', encoding='utf-8'))
    assert s['v1_diff']['pixels_diff_gt24'] < 200 and (out / 'sheet.png').is_file() and s['poses'][0]['gap_px'] == 0
    v = app.api('GET', '/api/rig', {'name': ['char']}, None)
    assert v['v2']['psd'].startswith('/file?') and v['v2']['layers'] == len(rj['layers_front_to_back'])


def test_rig_order_rename_hide(app):
    final_v1(app)
    st = rig.init_state('char')
    ids = [x['id'] for x in st['parts']]
    v = app.api('POST', '/api/rig/order', {}, {'name': 'char', 'ids': ids[::-1]})
    assert [x['id'] for x in v['state']['parts']] == ids[::-1]
    with pytest.raises(core.UserError):
        app.api('POST', '/api/rig/order', {}, {'name': 'char', 'ids': ids[1:]})
    face = by_name(st, 'face')['id']
    v = app.api('POST', '/api/rig/part', {}, {'name': 'char', 'id': face, 'rename': 'legwear', 'hidden': True})
    p = [x for x in v['state']['parts'] if x['id'] == face][0]
    assert p['hidden'] and p['name'] == 'legwear_2'  # names stay unique (PSD layers, files)
    with pytest.raises(core.UserError):
        app.api('POST', '/api/rig/part', {}, {'name': 'char', 'id': '../x', 'hidden': True})


def _piece(r, nm):
    return np.array(Image.open(osp.join(core.data_root(), r['files'][r['names'].index(nm)])).convert('RGBA'))[..., 3]


def test_rig_curved_joint_and_cap_size(app):
    final_v1(app)
    st = rig.init_state('char')
    leg = by_name(st, 'legwear')['id']
    org = rig.load_rgba(rig.pabs('char', by_name(st, 'legwear')['file']))[..., 3]
    # a V across the left leg (x 90..125): y 190 at the sides, 215 in the middle. No cap: the pieces add up exactly
    r = rig.joint_preview('char', leg, None, ['thigh', 'shin'], cap=False, line=[[80, 190], [107, 215], [132, 190]])
    th, sh = _piece(r, 'thigh'), _piece(r, 'shin')
    assert th[205, 107] > 0 and sh[205, 107] == 0  # below a straight line at 200, but above the V: thigh
    assert sh[210, 95] > 0 and th[210, 95] == 0 and sh[225, 107] > 0
    assert ((th > 16) & (sh > 16)).sum() == 0 and ((th > 16) | (sh > 16)).sum() == (org > 16).sum()
    assert th[200, 150] > 0 or sh[200, 150] > 0  # the other leg (not crossed) goes to the nearest piece, whole
    assert (th[160:250, 135:170] > 16).all() or (sh[160:250, 135:170] > 16).all()
    st = rig.apply_preview('char', leg)
    assert 190 <= st['bones']['shin']['pivot'][1] <= 215 and st['bones']['shin']['parent'] == 'thigh'
    st = rig.undo('char', by_name(st, 'shin')['id'])
    leg = by_name(st, 'legwear')['id']
    # two points sent as a "curve" = a straight cut; the cap radius can be set (default: half the width)
    r = rig.joint_preview('char', leg, None, ['thigh', 'shin'], line=[[80, 200], [130, 200]])
    assert abs(r['info']['cap_px'] - r['info']['width_px'] / 2) <= 1
    r = rig.joint_preview('char', leg, [80, 200, 130, 200], ['thigh', 'shin'], cap_px=6)
    assert r['info']['cap_px'] == 6
    for bad in (0, 401, 'abc'):
        with pytest.raises(core.UserError, match='캡'):
            rig.joint_preview('char', leg, [80, 200, 130, 200], ['thigh', 'shin'], cap_px=bad)
    with pytest.raises(core.UserError, match='지나가지 않아요'):  # a curve beside the part
        rig.joint_preview('char', leg, None, ['a', 'b'], line=[[0, 10], [20, 12], [40, 10]])
    # through the page: the curve and the cap size go to the tool
    v = app.api('POST', '/api/rig/joint', {}, {'name': 'char', 'id': leg, 'line': [[80, 190], [107, 215], [132, 190]],
                                               'names': ['up', 'lo'], 'cap_px': 9})
    assert v['info']['cap_px'] == 9 and v['check_url']


def test_rig_chain_overlap_per_line(app):
    final_v1(app)
    st = rig.init_state('char')
    st = rig.lr_apply('char', [by_name(st, 'back hair')['id']], 128)
    tl = by_name(st, 'back hair_l')['id']  # x 20..60, y 30..220
    lines = [[[10, 90], [70, 90]], [[10, 160], [70, 160]]]
    r = rig.chain_preview('char', tl, lines, ['a', 'b', 'c'], overlap=[0, 30], feather=[0, 0])
    b, c = _piece(r, 'b'), _piece(r, 'c')
    assert not (b[:86] > 16).any()  # line 1: no overlap, the middle piece starts at the line
    assert (c[135:150, 30:50] > 16).all() and not (c[:125] > 16).any()  # line 2: the tip reaches 30px up
    r = rig.chain_preview('char', tl, lines, ['a', 'b', 'c'], overlap=3, feather=0)  # one number for every line
    assert not (_piece(r, 'c')[:150] > 16).any()
    for ov in ([1, 2, 3], [5, 300], ['x']):
        with pytest.raises(core.UserError, match='겹침'):
            rig.chain_preview('char', tl, lines, ['a', 'b', 'c'], overlap=ov)
    v = app.api('POST', '/api/rig/chain', {}, {'name': 'char', 'id': tl, 'lines': lines, 'names': ['a', 'b', 'c'],
                                               'overlap': [0, 30], 'feather': [0, 4]})
    assert v['info']['overlap_px'] == [0, 30] and v['info']['feather_px'] == [0, 4]


def test_rig_touch_up_and_pivot(app):
    import base64
    final_v1(app)
    st = rig.init_state('char')
    pid = by_name(st, 'legwear')['id']
    f0 = by_name(st, 'legwear')['file']
    a0 = rig.load_rgba(rig.pabs('char', f0))
    # erase a box on the left leg; then bring half of it back from the v1 layer
    v = app.api('POST', '/api/rig/touch', {}, {'name': 'char', 'id': pid, 'what': 'erase', 'mask': _mask_url((90, 200, 125, 220))})
    p = [x for x in v['state']['parts'] if x['id'] == pid][0]
    a = rig.load_rgba(rig.pabs('char', p['file']))
    assert p['untouched'] == f0 and p['file'] != f0 and not (a[200:220, 90:125, 3]).any() and a[230, 100, 3] > 0
    st = rig.touch('char', pid, 'restore', base64.b64decode(_mask_url((90, 200, 125, 210)).split(',')[1]))
    p = by_name(st, 'legwear')
    a = rig.load_rgba(rig.pabs('char', p['file']))
    assert (a[200:210, 90:125] == a0[200:210, 90:125]).all() and not a[210:220, 90:125, 3].any()
    assert p['untouched'] == f0 and len(os.listdir(osp.dirname(rig.pabs('char', f0)))) == len(st['parts']) + 1
    with pytest.raises(core.UserError, match='조각이 없어요'):  # nothing of the piece under the brush
        rig.touch('char', pid, 'erase', base64.b64decode(_mask_url((0, 0, 10, 10)).split(',')[1]))
    with pytest.raises(core.UserError):
        rig.touch('char', pid, 'paint', base64.b64decode(_mask_url((90, 200, 125, 210)).split(',')[1]))
    with pytest.raises(core.UserError, match='후보가 아니에요'):  # only this piece's redraw candidates
        rig.touch_png('char', pid, p['file'])
    # 칠한 곳 다시 그리기: the step-6 tool on the piece, candidates in rig/work/<id>/inpaint
    j = app.jobs.wait(app.api('POST', '/api/rig/inpaint', {}, {'name': 'char', 'id': pid, 'mask': _mask_url((90, 230, 125, 245)),
                                                               'prompt': 'black sock', 'candidates': 2})['id'], 60)
    assert j['status'] == 'done' and j['kind'] == 'rig_inpaint'
    r = server.job_result(j)
    assert len(r['candidates']) == 2
    st = rig.touch_png('char', pid, r['candidates'][1]['path'])
    a = rig.load_rgba(rig.pabs('char', by_name(st, 'legwear')['file']))
    assert (a[235, 100, :3] == (0, 160, 255)).all()  # fake inpaint: painted blue
    st = rig.touch_reset('char', pid)
    p = by_name(st, 'legwear')
    assert p['file'] == f0 and 'untouched' not in p
    with pytest.raises(core.UserError, match='손질한 적'):
        rig.touch_reset('char', pid)
    # pivots: moved by the person (the estimate is kept), back with reset; rig.json has no pivot0
    hp = st['bones']['head']['pivot']
    v = app.api('POST', '/api/rig/pivot', {}, {'name': 'char', 'bone': 'head', 'xy': [120, 130]})
    b = v['state']['bones']['head']
    assert b['pivot'] == [120.0, 130.0] and b['pivot0'] == hp and 'moved' in b['from']
    app.api('POST', '/api/rig/pivot', {}, {'name': 'char', 'bone': 'head', 'xy': [121, 131]})
    assert rig.load_state('char')['bones']['head']['pivot0'] == hp  # the first estimate, not the last move
    for bad in ({'bone': 'nope', 'xy': [1, 2]}, {'bone': 'head', 'xy': ['a', 2]}, {'bone': 'head', 'xy': [9999, 0]}):
        with pytest.raises(core.UserError):
            app.api('POST', '/api/rig/pivot', {}, {'name': 'char', **bad})
    assert rig.v2_result('char') is None  # no v2 yet: nothing to compare
    rig.build_v2('char')
    rj = json.load(open(osp.join(rig.v2_dir('char'), 'rig.json'), encoding='utf-8'))
    assert rj['bones']['head']['pivot'] == [121.0, 131.0] and 'pivot0' not in rj['bones']['head']
    assert rig.v2_result('char')['pivot_changed'] == []
    v = app.api('POST', '/api/rig/pivot_reset', {}, {'name': 'char'})
    assert v['state']['bones']['head']['pivot'] == hp and 'pivot0' not in v['state']['bones']['head']
    assert v['v2']['pivot_changed'] == ['head']  # moved after this v2: the page asks to confirm v2 again
