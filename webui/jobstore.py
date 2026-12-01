"""Jobs kept on disk + the runner that works through them, one at a time (one GPU).

Every job is a JSON file next to its log:  webui_projects/<project>/webui/jobs/<id>.json, <id>.log
The runner takes the oldest queued job of any project, runs its steps (commands) and writes the state back.
Two ways to run it (docs/WEBUI_SERVER.md):
  attached  the runner is a thread inside the web server: closing the server stops the work
  detached  the runner is its own process: the server can close / crash / restart, the work goes on;
            it ends by itself when the queue is empty

  python webui/jobstore.py run  --data <folder>   run the queue (what `detached` starts, through `spawn`)
  python webui/jobstore.py stop --data <folder>   stop the runner and the step it is running

A job whose runner is gone while it was running or waiting is shown as 'interrupted' (중단됨).
"""
import argparse
import glob
import json
import os
import os.path as osp
import subprocess
import sys
import threading
import time
import uuid

import psutil

HERE = osp.dirname(osp.abspath(__file__))
REPO = osp.dirname(HERE)
PROJECTS = 'webui_projects'
END = ('done', 'failed', 'cancelled', 'interrupted')


def data_root():
    return os.environ.get('I2L_WEBUI_DATA') or REPO


def projects_root():
    return osp.join(data_root(), PROJECTS)


def jobs_dir(project):
    return osp.join(projects_root(), project, 'webui', 'jobs')


def runner_file():
    return osp.join(projects_root(), '.runner.json')


# ---------------------------------------------------------------- files

def read_json(path, tries=20):
    for i in range(tries):  # the runner replaces the file now and then; Windows may refuse for a moment
        try:
            with open(path, encoding='utf-8') as fh:
                return json.load(fh)
        except (PermissionError, json.JSONDecodeError):
            time.sleep(0.05)
        except FileNotFoundError:
            return None
    raise RuntimeError(f'cannot read {path}')


def write_json(path, data):
    tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    for i in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, path)


def job_path(project, jid):
    return osp.join(jobs_dir(project), jid + '.json')


def find_job_file(jid):
    if not jid or not all(c.isalnum() for c in jid):
        return None
    hits = glob.glob(osp.join(projects_root(), '*', 'webui', 'jobs', jid + '.json'))
    return hits[0] if hits else None


# ---------------------------------------------------------------- runner liveness

def proc_info(pid=None):
    p = psutil.Process(pid or os.getpid())
    return {'pid': p.pid, 'create_time': p.create_time()}


def alive(info):
    """Is this exact process (pid + start time, so a reused pid does not count) still running?"""
    if not info:
        return False
    try:
        p = psutil.Process(info['pid'])
        return abs(p.create_time() - info['create_time']) < 1 and p.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.AccessDenied, KeyError, TypeError):
        return False


def runner_info():
    r = read_json(runner_file())
    return r if r and alive(r) else None


def effective(job):
    """Status as the page should see it: running/queued without a live runner = interrupted."""
    if job['status'] in ('running', 'queued') and job.get('runner') is not None and not alive(job['runner']):
        return 'interrupted'
    if job['status'] == 'queued' and job.get('mode') == 'detached' and not runner_info() \
            and time.time() - job['created'] > 30:  # a detached queue with no runner for 30 s
        return 'interrupted'
    return job['status']


def public(job):
    j = dict(job)
    j['status'] = effective(job)
    if j['status'] == 'interrupted' and job['status'] != 'interrupted':
        j['error'] = j.get('error') or '작업을 돌리던 프로그램이 꺼졌어요 (서버 종료·메모리 부족·강제 종료 등). 이어서 하기를 누르세요.'
    return j


# ---------------------------------------------------------------- the store (used by the server)

class JobStore:
    def __init__(self, mode='detached'):
        if mode not in ('attached', 'detached'):
            raise ValueError(mode)
        self.mode = mode
        self.wake = threading.Event()
        self.thread = None
        self.recover()
        if mode == 'attached':
            self.thread = threading.Thread(target=run_queue, kwargs={'stop_when_empty': False, 'wake': self.wake},
                                           daemon=True)
            self.thread.start()
        elif self.queued_exist():
            spawn_runner()

    def recover(self):
        """On start: jobs left running/queued by a runner that is gone are marked interrupted (on disk)."""
        live = runner_info()
        for f in glob.glob(osp.join(projects_root(), '*', 'webui', 'jobs', '*.json')):
            j = read_json(f)
            if not j or j['status'] not in ('running', 'queued'):
                continue
            if j['status'] == 'running' and alive(j.get('runner')):
                continue
            if j['status'] == 'queued' and live and j.get('mode') == 'detached':
                continue  # a live detached runner will take it
            j['status'] = 'interrupted'
            j['error'] = '서버가 꺼질 때 끝나지 않은 작업이에요. 이어서 하기를 누르세요.'
            j['finished'] = j.get('finished') or time.time()
            for s in j['steps']:
                if s['status'] in ('running', 'queued'):
                    s['status'] = 'interrupted' if s['status'] == 'running' else 'queued'
            write_json(f, j)

    def queued_exist(self):
        return any((read_json(f) or {}).get('status') == 'queued'
                   for f in glob.glob(osp.join(projects_root(), '*', 'webui', 'jobs', '*.json')))

    def add(self, kind, project, title, steps, meta=None, finish=None):
        """steps: [{'label', 'cmd', 'skip_done_run': run folder (skip when that See-through run is done),
        'continue_on_error'}]. finish: [['copy', src, dst], ...] after all steps succeeded."""
        os.makedirs(jobs_dir(project), exist_ok=True)
        jid = uuid.uuid4().hex[:10]
        j = {'id': jid, 'kind': kind, 'project': project, 'title': title, 'status': 'queued', 'mode': self.mode,
             'created': time.time(), 'step': -1, 'meta': meta or {}, 'finish': finish or [], 'error': None,
             'runner': None, 'log': osp.join(jobs_dir(project), jid + '.log'),
             'steps': [{'label': s['label'], 'cmd': s['cmd'], 'status': 'queued',
                        'skip_done_run': s.get('skip_done_run'), 'continue_on_error': bool(s.get('continue_on_error'))}
                       for s in steps]}
        write_json(job_path(project, jid), j)
        if self.mode == 'attached':
            self.wake.set()
        else:
            spawn_runner()
        return public(j)

    def list(self, project=None):
        pat = osp.join(projects_root(), project or '*', 'webui', 'jobs', '*.json')
        jobs = [j for j in (read_json(f) for f in glob.glob(pat)) if j]
        return [public(j) for j in sorted(jobs, key=lambda j: j['created'])]

    def get(self, jid):
        f = find_job_file(jid)
        j = read_json(f) if f else None
        if not j:
            from core import UserError
            raise UserError(f'작업이 없어요: {jid}')
        return public(j)

    def cancel(self, jid):
        j = self.get(jid)
        open(osp.join(jobs_dir(j['project']), jid + '.cancel'), 'w').close()  # the runner looks for this file
        if j['status'] == 'queued':
            raw = read_json(job_path(j['project'], jid))
            if raw['status'] == 'queued':
                raw['status'], raw['finished'] = 'cancelled', time.time()
                write_json(job_path(j['project'], jid), raw)
        return self.get(jid)

    def wait(self, jid, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            j = self.get(jid)
            if j['status'] in END:
                return j
            time.sleep(0.05)
        raise TimeoutError(jid)


# ---------------------------------------------------------------- the runner

def spawn_runner():
    """Start a detached runner unless one is alive. It must survive the server AND "end process tree" on it
    (Task Manager, Claude Code's clean-up): the server starts a short-lived helper ('spawn'), the helper
    starts the runner and exits at once, so the runner has no living parent and is in nobody's tree."""
    if runner_info():
        return
    os.makedirs(projects_root(), exist_ok=True)
    _detached([sys.executable, osp.abspath(__file__), 'spawn', '--data', data_root()]).wait(30)
    t0 = time.time()  # wait until it has registered, so a second request does not start another one
    while time.time() - t0 < 10 and not runner_info():
        time.sleep(0.1)


def _detached(cmd):
    log = open(osp.join(projects_root(), '.runner.log'), 'a', encoding='utf-8')
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1', I2L_WEBUI_DATA=data_root())
    if os.name == 'nt':
        # CREATE_NO_WINDOW, not DETACHED_PROCESS: a process without any console gets Windows to open a NEW,
        # VISIBLE console for each console program it starts (the venv python, every step). Closing that empty
        # black window killed the step and the runner ("forrtl: error (200): program aborting due to window-CLOSE
        # event", real use 2026-12-01). With CREATE_NO_WINDOW the runner owns a hidden console its children share.
        base = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        for flags in (base | subprocess.CREATE_BREAKAWAY_FROM_JOB, base):  # breakaway: leave a kill-on-close job
            try:
                return subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        env=env, creationflags=flags, close_fds=True, cwd=REPO)
            except OSError:
                continue
        raise OSError('cannot start the job runner')
    return subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                            start_new_session=True, close_fds=True, cwd=REPO)


def kill_tree(pid):
    try:
        p = psutil.Process(pid)
        kids = p.children(recursive=True)
        for k in kids + [p]:
            try:
                k.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(kids + [p], timeout=10)
    except psutil.NoSuchProcess:
        pass


def next_queued():
    best = None
    for f in glob.glob(osp.join(projects_root(), '*', 'webui', 'jobs', '*.json')):
        j = read_json(f)
        if j and j['status'] == 'queued' and not osp.exists(f[:-5] + '.claim') and (
                best is None or j['created'] < best[1]['created']):
            best = (f, j)
    return best


def claim(f):
    """Take a queued job for this runner. Two runners can be alive for a moment (both checked .runner.json
    before either wrote it, e.g. a slow start under load): without this they ran the same job twice at once and
    clobbered each other's files (seen in the tests, 2026-12-01). Creating the .claim file is atomic."""
    try:
        os.close(os.open(f[:-5] + '.claim', os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        return False


def run_status_done(run_dir):
    sys.path.insert(0, HERE)
    import core
    return core.run_status(run_dir) == 'done'


def run_job(f, j, me, hidden=False):
    cancel_file = f[:-5] + '.cancel'
    if osp.exists(cancel_file):
        j['status'], j['finished'] = 'cancelled', time.time()
        write_json(f, j)
        return
    j.update(status='running', started=time.time(), runner=me, heartbeat=time.time())
    write_json(f, j)
    ok, cancelled = True, False
    with open(j['log'], 'a', encoding='utf-8', errors='replace') as log:
        for i, st in enumerate(j['steps']):
            j['step'] = i
            if osp.exists(cancel_file):
                cancelled = True
                break
            if st.get('skip_done_run') and run_status_done(st['skip_done_run']):
                st['status'] = 'skipped'
                log.write(f"== {st['label']}: 이미 있어서 건너뜀\n")
                write_json(f, j)
                continue
            st['status'], st['started'] = 'running', time.time()
            write_json(f, j)
            log.write(f"== {st['label']}\n$ {subprocess.list2cmdline(st['cmd'])}\n")
            log.flush()
            env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
            try:
                # detached runner: steps get no window either (see _detached). Attached: they share the server's
                # console on purpose, so they stop with it
                flags = subprocess.CREATE_NO_WINDOW if hidden and os.name == 'nt' else 0
                p = subprocess.Popen(st['cmd'], cwd=REPO, stdout=log, stderr=subprocess.STDOUT, env=env,
                                     stdin=subprocess.DEVNULL, creationflags=flags)
                while p.poll() is None:
                    time.sleep(0.5)
                    if osp.exists(cancel_file):
                        kill_tree(p.pid)
                        cancelled = True
                    if time.time() - j['heartbeat'] > 5:
                        j['heartbeat'] = time.time()
                        write_json(f, j)
                rc = p.returncode
            except OSError as e:
                log.write(f'실행 못 함: {e}\n')
                rc = -1
            st['seconds'] = round(time.time() - st['started'], 1)
            if cancelled:
                st['status'] = 'cancelled'
                break
            st['status'] = 'done' if rc == 0 else 'failed'
            log.write(f'== 종료 코드 {rc}\n')
            log.flush()
            write_json(f, j)
            if rc != 0:
                ok = False
                if not st.get('continue_on_error'):
                    j['error'] = f"{st['label']} 실패 (종료 코드 {rc})"
                    break
        if not cancelled and ok:
            import shutil
            for act in j.get('finish', []):
                try:
                    if act[0] == 'copy':
                        shutil.copy(act[1], act[2])
                except OSError as e:
                    ok, j['error'] = False, f'마무리 실패: {e}'
    j['status'] = 'cancelled' if cancelled else ('done' if ok else 'failed')
    if j['status'] == 'failed' and not j['error']:
        j['error'] = '일부 단계 실패'
    j['finished'] = time.time()
    write_json(f, j)


def run_queue(stop_when_empty=True, wake=None):
    """Work through queued jobs, oldest first. Detached: register in .runner.json, end when the queue is empty."""
    me = proc_info()
    if stop_when_empty:
        os.makedirs(projects_root(), exist_ok=True)
        other = runner_info()
        if other and other['pid'] != me['pid']:
            print(f'[runner] another runner is alive (pid {other["pid"]}), leaving', flush=True)
            return
        write_json(runner_file(), {**me, 'started': time.time(), 'data': data_root()})
    try:
        while True:
            nx = next_queued()
            if nx:
                if not claim(nx[0]):
                    continue  # another runner took it
                nx = (nx[0], read_json(nx[0]) or nx[1])  # as it is now (it may have been cancelled meanwhile)
                if nx[1]['status'] != 'queued':
                    continue
                print(f"[runner] {nx[1]['project']}: {nx[1]['title']}", flush=True)
                run_job(nx[0], nx[1], me, hidden=stop_when_empty)
                continue
            if stop_when_empty:
                time.sleep(2)  # a job added right now
                if next_queued():
                    continue
                return
            wake.wait(2)
            wake.clear()
    finally:
        if stop_when_empty:
            r = read_json(runner_file())
            if r and r.get('pid') == me['pid']:
                os.remove(runner_file())


def stop_runner():
    r = runner_info()
    if not r:
        return False
    for f in glob.glob(osp.join(projects_root(), '*', 'webui', 'jobs', '*.json')):
        j = read_json(f)
        if j and j['status'] in ('running', 'queued'):
            open(f[:-5] + '.cancel', 'w').close()
    kill_tree(r['pid'])
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['run', 'spawn', 'stop', 'status'])
    ap.add_argument('--data', default=None)
    a = ap.parse_args()
    if a.data:
        os.environ['I2L_WEBUI_DATA'] = a.data
    if a.cmd == 'run':
        run_queue(stop_when_empty=True)
    elif a.cmd == 'spawn':  # helper: start the runner and leave at once (see spawn_runner)
        _detached([sys.executable, osp.abspath(__file__), 'run', '--data', data_root()])
    elif a.cmd == 'stop':
        print('stopped' if stop_runner() else 'no runner')
    else:
        r = runner_info()
        print(f"runner pid {r['pid']}" if r else 'no runner')


if __name__ == '__main__':
    main()
