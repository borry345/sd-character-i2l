"""Browser test: the server is killed while a generation runs (docs/WEBUI_SERVER.md).

  env\\Scripts\\python.exe tests\\e2e_lifecycle.py [--template result\\_install_test] [--shots <dir>]

Real processes: the server runs as its own process and is killed with its whole process tree (like Task
Manager "end process tree" or a clean-up tool), then started again. Generation is faked (fake_tools.py,
~8 s per seed) so it runs without a GPU. Checks, for both job modes:
  - the page shows the "cannot reach the server" bar while the server is down, and drops it when it is back
  - detached: the generation finishes while the server is down
  - attached: the job and the unfinished seed show as 중단됨; "이어서 하기" finishes it, skipping done seeds
Exit code 0 = every check passed.
"""
import argparse
import json
import os
import os.path as osp
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = osp.dirname(osp.dirname(osp.abspath(__file__)))
sys.path.insert(0, osp.join(REPO, 'webui'))
import jobstore  # noqa: E402

CHECKS = []


def check(cond, what):
    CHECKS.append((bool(cond), what))
    print(('PASS ' if cond else 'FAIL ') + what, flush=True)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--template', default=osp.join(REPO, 'result', '_install_test'))
    ap.add_argument('--shots', default=osp.join(REPO, 'webui_projects', '_tests', 'lifecycle'))
    ap.add_argument('--channel', default='msedge')
    a = ap.parse_args()
    if osp.isdir(a.shots):
        shutil.rmtree(a.shots)
    os.makedirs(a.shots)
    port = free_port()
    base = f'http://127.0.0.1:{port}'

    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel=a.channel)
        for mode in ('detached', 'attached'):
            data = tempfile.mkdtemp(prefix=f'i2l_life_{mode}_')
            os.makedirs(osp.join(data, 'sources'))
            shutil.copy(osp.join(REPO, 'examples', 'miku', 'input', 'miku_chibi_sprite.png'), osp.join(data, 'sources', 'miku.png'))
            env = dict(os.environ, I2L_WEBUI_DATA=data, PYTHONIOENCODING='utf-8')

            def start():
                p = subprocess.Popen([sys.executable, osp.join(REPO, 'webui', 'server.py'), '--port', str(port),
                                      '--job-mode', mode, '--fake-gen', a.template, '--fake-sleep', '8'],
                                     env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(100):
                    try:
                        urllib.request.urlopen(base + '/api/env', timeout=1)
                        return p
                    except OSError:
                        time.sleep(0.1)
                raise RuntimeError('server did not start')

            def run_status(s):
                os.environ['I2L_WEBUI_DATA'] = data
                import core
                return core.run_status(osp.join(data, 'webui_projects', 'miku', f'seed{s}'))

            srv = start()
            pg = br.new_page(viewport={'width': 1400, 'height': 900})
            errs = []
            pg.on('pageerror', lambda e: errs.append(str(e)))
            shot = lambda n: pg.screenshot(path=osp.join(a.shots, f'{mode}_{n}'), full_page=True)  # noqa: E731
            pg.goto(base + '/#gen')
            pg.select_option('#srcSel', 'miku.png')
            pg.click('#newProj')
            pg.wait_for_selector('#gN')
            check(mode in pg.inner_text('#envInfo'), f'[{mode}] 머리줄에 작업 방식 표시')
            pg.fill('#gN', '3'); pg.check('input[name=gMode][value=range]'); pg.fill('#gStart', '0'); pg.select_option('#gHG', '0')
            pg.click('#gPlan')
            pg.wait_for_function("document.querySelector('#gPlanOut').textContent.includes('0, 1, 2')")
            pg.click('#gGo')
            for _ in range(300):  # seed 0 done, seed 1 started
                if run_status(1) == 'interrupted':
                    break
                time.sleep(0.1)
            time.sleep(1)
            jobstore.kill_tree(srv.pid)
            srv.wait()
            pg.wait_for_selector('#connBar:not(.hidden)', timeout=15000)
            bar = pg.inner_text('#connBar')
            check('연결할 수 없어요' in bar and mode in bar, f'[{mode}] 서버가 꺼지면 연결 끊김 막대 표시')
            shot('1_server_down.png')
            if mode == 'detached':
                for _ in range(400):  # the generation goes on without the server
                    if run_status(2) == 'done':
                        break
                    time.sleep(0.1)
                check(run_status(2) == 'done', '[detached] 서버가 꺼진 동안에도 seed 1·2 생성 완료')
            else:
                time.sleep(12)
                check(run_status(1) != 'done', '[attached] 서버가 꺼지면 생성도 멈춤')
            srv = start()
            pg.wait_for_selector('#connBar.hidden', state='attached', timeout=15000)
            check(True, f'[{mode}] 서버를 다시 켜면 막대가 사라짐')
            time.sleep(2)
            pg.click('nav button[data-tab=gen]')
            time.sleep(1)
            table = pg.inner_text('#genTable')
            shot('2_server_back.png')
            if mode == 'detached':
                check(table.count('완료') == 3, '[detached] 다시 켜니 seed 3개 완료로 보임')
            else:
                check('중단됨' in table, '[attached] 끝나지 못한 seed가 "중단됨"으로 보임 (단계·시각 포함)')
                check('시작 안 함' in table, '[attached] 계획했지만 시작 못 한 seed 2도 표에 보임')
                check('중단됨' in pg.inner_text('#jobBar') and pg.query_selector('#resumeBtn'), '[attached] 작업 막대에 중단됨 + 이어서 하기 버튼')
                shot('3_interrupted.png')
                pg.click('#resumeBtn')
                for _ in range(600):
                    js = json.load(urllib.request.urlopen(base + '/api/jobs?name=miku'))['jobs']
                    if len(js) == 2 and js[-1]['status'] in jobstore.END:
                        break
                    time.sleep(0.1)
                steps = [s['status'] for s in js[-1]['steps']]
                check(js[-1]['status'] == 'done' and steps == ['skipped', 'done', 'done'], f'[attached] 이어서 하기 → 끝난 seed 건너뛰고 완료 {steps}')
                pg.wait_for_function("(document.querySelector('#genTable').innerText.match(/완료/g) || []).length === 3", timeout=15000)
                shot('4_resumed.png')
            check(not errs, f'[{mode}] 페이지 오류 없음 {errs[:2]}')
            pg.close()
            jobstore.kill_tree(srv.pid)
            srv.wait()
            os.environ['I2L_WEBUI_DATA'] = data
            jobstore.stop_runner()
            shutil.rmtree(data, ignore_errors=True)
        br.close()
    bad = [w for ok, w in CHECKS if not ok]
    print(f'\n{len(CHECKS) - len(bad)}/{len(CHECKS)} checks passed. screenshots: {a.shots}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
