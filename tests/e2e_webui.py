"""Browser test of the web page: clicks through steps 1-9 and saves screenshots at several zoom levels.

  env\\Scripts\\python.exe tests\\e2e_webui.py [--template result\\_install_test] [--shots <dir>]

Needs `pip install playwright` and an installed Edge or Chrome (no browser download: channel msedge/chrome).
Generation and the GPU tools are faked (webui/fake_tools.py): the seed runs are copies of --template (a real
See-through output) with 0-3 tags blanked per seed. mix_layers.py, cutting, erasing, colour ways run for real.
Data goes to a temp folder (I2L_WEBUI_DATA), not webui_projects/. Exit code 0 = every check passed.
"""
import argparse
import json
import os
import os.path as osp
import shutil
import sys
import tempfile
import threading
import time
import urllib.request

import numpy as np
from PIL import Image

REPO = osp.dirname(osp.dirname(osp.abspath(__file__)))
sys.path.insert(0, osp.join(REPO, 'webui'))

CHECKS = []
# browser zoom = CSS pixels per screen pixel: 67 % on a 1920 screen is a 2880-wide page at scale 0.667
SIZES = [('z67', 2880, 1620, 0.667), ('z100', 1920, 1080, 1), ('z150', 1280, 720, 1.5), ('z200', 960, 540, 2),
         ('narrow', 1000, 800, 1)]


def check(cond, what):
    CHECKS.append((bool(cond), what))
    print(('PASS ' if cond else 'FAIL ') + what, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--template', default=osp.join(REPO, 'result', '_install_test'))
    ap.add_argument('--shots', default=osp.join(REPO, 'webui_projects', '_tests', 'e2e'))
    ap.add_argument('--channel', default='msedge')
    ap.add_argument('--headed', action='store_true')
    a = ap.parse_args()
    if not osp.isdir(a.template):
        sys.exit(f'template run not found: {a.template} (run See-through once, docs/INSTALL.md step 8)')
    data = tempfile.mkdtemp(prefix='i2l_e2e_')
    os.environ['I2L_WEBUI_DATA'] = data
    os.makedirs(osp.join(data, 'webui_projects'))
    os.makedirs(osp.join(data, 'sources'))
    shutil.copy(osp.join(REPO, 'examples', 'miku', 'input', 'miku_chibi_sprite.png'), osp.join(data, 'sources', 'miku.png'))
    if osp.isdir(a.shots):
        shutil.rmtree(a.shots)
    os.makedirs(a.shots)

    import server
    srv = server.make_server(0, fake_gen=a.template, fake_tools=True, fake_sleep=8, job_mode='attached')
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{srv.server_address[1]}'

    def get(path):
        return json.load(urllib.request.urlopen(base + path))

    def jobs():
        return get('/api/jobs?name=miku')['jobs']

    def project():
        return get('/api/project?name=miku')['project']

    seen = [0]

    def wait_jobs(timeout=300):
        """Wait for the job the last click started: a NEW job must appear (the click's request may not have
        reached the server yet) and every job must be finished."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            js = jobs()
            if len(js) > seen[0] and all(j['status'] in ('done', 'failed', 'cancelled') for j in js):
                seen[0] = len(js)
                return js
            time.sleep(0.3)
        raise TimeoutError('jobs')

    from playwright.sync_api import sync_playwright
    errors = []
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel=a.channel, headless=not a.headed)
        pg = br.new_page(viewport={'width': 1500, 'height': 1000})
        def on_console(m):  # printed as it happens (with the url), so a failure can be placed in the flow
            if m.type == 'error':
                errors.append(m.text); print(f"  console error: {m.text} {m.location.get('url', '')}", flush=True)
        pg.on('console', on_console)
        pg.on('pageerror', lambda e: (errors.append(str(e)), print(f'  page error: {e!r}', flush=True)))
        pg.on('dialog', lambda d: d.accept())
        shot = lambda n, full=True: pg.screenshot(path=osp.join(a.shots, n), full_page=full)  # noqa: E731

        def wait_sel(sel, timeout=30000):
            try:
                pg.wait_for_selector(sel, timeout=timeout)
            except Exception:
                shot('FAIL.png')
                print('FAILWAIT', sel, '| ERRORS:', errors, '| MSG:', pg.inner_text('#msg'), '| results:',
                      pg.evaluate('Object.keys(S.results)'), '| JOBS:', [(j['title'], j['status']) for j in jobs()])
                raise

        def canvas_px(sel):
            return pg.evaluate(f"(() => {{ const c = document.querySelector('{sel}'); const d = c.getContext('2d').getImageData(0,0,c.width,c.height).data; let n=0; for (let i=3;i<d.length;i+=4) if (d[i]>0) n++; return n; }})()")

        def css_w(sel):
            return pg.evaluate(f"document.querySelector('{sel}').getBoundingClientRect().width")

        # ---- project
        pg.goto(base + '/')
        pg.select_option('#srcSel', 'miku.png')
        pg.click('#newProj')
        pg.wait_for_selector('#gN')
        check(pg.input_value('#gN') == '10', '생성 개수 기본값 10')
        check(pg.get_attribute('#gN', 'min') == '3' and pg.get_attribute('#gN', 'max') == '25', '개수 범위 3~25')
        check(pg.query_selector('#quick_gen[open]') is not None, '1단계 사용 방법이 열려 있음')

        # ---- 1. generate: bounds, modes
        pg.fill('#gN', '2'); pg.click('#gPlan')
        pg.wait_for_selector('#msg:not(.hidden)')
        check('3~25' in pg.inner_text('#msg'), 'n=2 거부 메시지')
        pg.fill('#gN', '26'); pg.click('#gPlan'); time.sleep(0.3)
        check('3~25' in pg.inner_text('#msg'), 'n=26 거부 메시지')
        pg.fill('#gN', '25'); pg.check('input[name=gMode][value=random]'); pg.click('#gPlan')
        pg.wait_for_selector('#gPlanText')
        rnd = [int(x) for x in pg.inner_text('#gPlanText').replace('→', '').split(',')]
        check(len(rnd) == 25 and len(set(rnd)) == 25, f'무작위 25개 서로 다름 ({len(set(rnd))})')
        pg.check('input[name=gMode][value=list]'); pg.fill('#gList', '5 9 2'); pg.click('#gPlan')
        pg.wait_for_function("document.querySelector('#gPlanText').textContent.includes('5, 9, 2')")
        check(True, '직접 입력 seed 5 9 2')
        pg.fill('#gN', '3'); pg.check('input[name=gMode][value=range]'); pg.fill('#gStart', '0'); pg.click('#gPlan')
        pg.wait_for_function("document.querySelector('#gPlanText').textContent.includes('0, 1, 2')")
        check(pg.inner_text('#gPlanOut').count('새로 만듦') == 3, 'seed 목록에 "새로 만듦" 3개')
        shot('01_generate_plan.png')

        # ---- generate with readable progress, stop after the first seed, resume
        pg.click('#gGo')
        pg.wait_for_function("document.querySelector('#genProgress') && document.querySelector('#genProgress').innerText.includes('몸 레이어 그리기')", timeout=30000)
        pg.wait_for_function("document.querySelector('#genProgress li.running')", timeout=30000)
        txt = pg.inner_text('#genProgress')
        check('지금: seed 0' in txt and '모델 불러오기' in txt, '진행 상황: 지금 seed와 단계 이름 표시')
        check(pg.query_selector('#genProgress .pbar') is not None and pg.query_selector('#jobBar .pbar') is not None, '진행 막대 (진행 상황 + 아래 작업 막대)')
        shot('02_generate_progress.png')
        pg.wait_for_function("document.querySelector('#genProgress').innerText.includes('머리 레이어 그리기') && document.querySelector('#genProgress li.running') && document.querySelector('#genProgress li.running').innerText.includes('머리')", timeout=30000)
        check(True, '단계가 몸 → 머리로 넘어감')
        t0 = time.time()
        while time.time() - t0 < 60 and not any(r['status'] == 'done' for r in get('/api/project?name=miku')['runs']):
            time.sleep(0.3)
        pg.click('#jobBar button:has-text("멈추기")')
        js = wait_jobs()
        check(js[-1]['status'] == 'cancelled', '생성 멈추기 → 멈춤')
        pg.reload(); wait_sel('#resumeBox')
        rb = pg.inner_text('#resumeBox')
        check('남은 seed' in rb and '1, 2' in rb.replace(' ', ' '), f'이어서 만들기 상자: 남은 seed 1, 2 ({rb.splitlines()[-1][:60]})')
        shot('03_generate_resume_box.png')
        pg.click('#gResume')
        js = wait_jobs()
        st = [s['status'] for s in js[-1]['steps']]
        check(js[-1]['status'] == 'done' and st[0] == 'skipped', f'이어서 만들기: 끝난 seed 0은 건너뛰고 완료 ({st})')
        pg.wait_for_function("(document.querySelector('#genTable').innerText.match(/완료/g) || []).length === 3", timeout=15000)
        check(pg.query_selector('#resumeBox') is None, '모두 끝나면 이어서 만들기 상자 사라짐')
        pg.fill('#gN', '3'); pg.fill('#gStart', '0'); pg.click('#gPlan')  # same settings as before
        pg.wait_for_function("document.querySelector('#gPlanOut').innerText.includes('건너뜀')")
        check(pg.inner_text('#gPlanOut').count('있음 → 건너뜀') == 3, '같은 설정 다시 계획 → 3개 모두 건너뜀 표시')
        shot('04_generate_done.png')

        # ---- 2·3. pick
        pg.click('nav button[data-tab=pick]')
        wait_sel('#pickGrid')
        proj = project()
        mouth = [s for s in proj['slots'] if s['tag'] == 'mouth']
        check(not mouth or mouth[0].get('keep_rgb') is False, '입 레이어는 처음부터 색 A')
        rows = pg.query_selector_all('#pickGrid tr[data-id]')
        check(len(rows) >= 10, f'레이어 칸 {len(rows)}개')
        pg.evaluate("document.querySelector('#pickGrid').dataset.mark = 'same'")
        n_pick = 0
        for i in range(len(rows)):
            row = pg.query_selector_all('#pickGrid tr[data-id]')[i]
            cells = row.query_selector_all('.cell.checker')
            if cells:
                cells[i % len(cells)].click()  # mix seeds: row i takes a different seed
                pg.wait_for_function(f"document.querySelectorAll('#pickGrid tr[data-id]')[{i}].querySelector('.cell.checker.sel')")
                n_pick += 1
        try:  # drawing is async (images load): wait until the composite is there
            pg.wait_for_function("(() => { const c = document.querySelector('#pickCanvas'); const d = c.getContext('2d').getImageData(0,0,c.width,c.height).data; let n=0; for (let i=3;i<d.length;i+=4) if (d[i]>0) n++; return n > 20000; })()", timeout=15000)
        except Exception:
            pass
        check(pg.evaluate("document.querySelector('#pickGrid').dataset.mark") == 'same', '칸을 골라도 표를 다시 그리지 않음 (새로고침 없음)')
        cnt = pg.inner_text('#pickCount')
        check(f'{n_pick}개' in cnt, f'고른 레이어 수 표시 ({cnt.strip()})')
        filled = canvas_px('#pickCanvas')
        check(filled > 20000, f'합성 미리보기에 그림이 그려짐 ({filled}px)')
        check(pg.query_selector_all('#layerList tr[data-id]').__len__() == n_pick, '2·3단계에 레이어 순서 목록')
        shot('05_pick_grid.png')
        # zoom
        w0 = css_w('#pickCanvas'); pg.click('#pickCanvasScroll >> xpath=.. >> button.zin'); time.sleep(0.3)
        w1 = css_w('#pickCanvas')
        check(abs(w1 / w0 - 1.25) < 0.02, f'+ 버튼으로 확대 ({w0:.0f} → {w1:.0f}px)')
        pg.click('#pickCanvasScroll >> xpath=.. >> button:has-text("맞춤")'); time.sleep(0.3)
        check(abs(css_w('#pickCanvas') - w0) < 2, '맞춤으로 되돌림')
        # half view with a slider
        check(pg.is_hidden('#pickSplitWrap'), '반반이 아니면 슬라이더 숨김')
        pg.click('#pickView button[data-v=both]'); time.sleep(0.6)
        check(pg.is_visible('#pickSplit'), '반반 → 빨간 선 슬라이더 보임')
        pg.evaluate("(() => { const r = document.querySelector('#pickSplit'); r.value = 25; r.dispatchEvent(new Event('input')); })()"); time.sleep(0.8)
        red = pg.evaluate("(() => { const d = document.querySelector('#pickCanvas').getContext('2d').getImageData(255, 500, 2, 1).data; return d[0] > 200 && d[1] < 80; })()")
        check(red, '슬라이더 25% → 빨간 선이 x=256에')
        shot('06_pick_half_slider.png')
        # horizontal scroll with many seeds: narrow window, first column stays
        pg.set_viewport_size({'width': 430, 'height': 900}); time.sleep(0.5)
        sw = pg.evaluate("(() => { const w = document.querySelector('#pickWrap'); return [w.scrollWidth, w.clientWidth]; })()")
        check(sw[0] > sw[1], f'좁은 창: 표가 가로 스크롤 ({sw[0]} > {sw[1]})')
        pg.evaluate("document.querySelector('#pickWrap').scrollLeft = 400"); time.sleep(0.3)
        x = pg.evaluate("document.querySelector('#pickGrid tr[data-id] td.stick').getBoundingClientRect().left - document.querySelector('#pickWrap').getBoundingClientRect().left")
        check(abs(x) < 3, f'가로로 넘겨도 레이어 이름 칸은 고정 ({x:.0f}px)')
        shot('07_pick_hscroll.png', full=False)
        pg.set_viewport_size({'width': 1500, 'height': 1000}); time.sleep(0.5)
        pg.click('#pickView button[data-v=comp]')
        # focus a row
        pg.click('#pickGrid tr[data-id] td a')
        time.sleep(0.5)
        check(pg.query_selector('#pickGrid tr.focus') is not None, '레이어 이름 클릭 → 강조')
        pg.click('#pickGrid tr.focus td a')
        # drag to reorder
        names = lambda: [e.inner_text().split(' ', 1)[1] for e in pg.query_selector_all('#layerList tr[data-id] a')]  # noqa: E731
        before = names()
        pg.drag_and_drop('#layerList tr[data-id]:nth-of-type(4) .grip', '#layerList tr[data-id]:nth-of-type(2)', target_position={'x': 20, 'y': 2})
        pg.wait_for_function("document.querySelector('.orderpanel').innerText.includes('직접 정함')")
        after = names()
        check(after[0] == before[2] and project()['order_manual'], f'☰ 끌어서 순서 바꿈 ({before[2]} → 맨 앞)')
        shot('08_pick_drag_order.png')
        # tick two and remove them at once
        keep_tags = ('topwear', 'bottomwear', 'legwear', 'back hair', 'face')
        drop = [r.get_attribute('data-id') for r in pg.query_selector_all('#layerList tr[data-id]')
                if not any(t in r.inner_text() for t in keep_tags)][:2]
        for d in drop:
            pg.check(f'#layerList tr[data-id="{d}"] .selbox')
        check('2개' in pg.inner_text('#removeSel'), '여러 개 선택 → "선택한 2개 빼기"')
        pg.click('#removeSel')
        pg.wait_for_function(f"document.querySelectorAll('#layerList tr[data-id]').length === {n_pick - 2}")
        check(sum(1 for s in project()['slots'] if s.get('run')) == n_pick - 2, '선택한 2개를 한꺼번에 뺌')

        # ---- 4. compare
        pg.click('nav button[data-tab=compare]')
        wait_sel('#cmpCanvas'); time.sleep(1)
        check(pg.is_hidden('#cmpOpWrap'), '나란히: 겹치기 투명도 숨김')
        shot('09_compare_side.png')
        pg.click('#cmpMode button[data-v=overlay]'); time.sleep(0.8)
        check(pg.is_visible('#cmpOp'), '겹치기: 투명도 슬라이더 보임')
        shot('10_compare_overlay.png')
        pg.click('#cmpMode button[data-v=split]'); time.sleep(0.8)
        check(pg.is_hidden('#cmpOpWrap') and pg.is_visible('#cmpSplit'), '반반: 투명도 숨김, 선 슬라이더 보임')
        pg.click('#cmpMode button[data-v=diff]')
        pg.wait_for_function("document.querySelector('#cmpStat').textContent.includes('빠짐')")
        check('빠짐' in pg.inner_text('#cmpStat'), f"차이 통계 ({pg.inner_text('#cmpStat').strip()})")
        shot('11_compare_diff.png')
        pg.click('text=정밀 검사 실행')
        js = wait_jobs()
        check(js[-1]['status'] == 'done', '정밀 검사(mix_layers) 완료')
        wait_sel('#res_preview img')
        check('PSNR' in pg.inner_text('#res_preview'), 'PSNR 표시')

        # ---- 5. colour
        pg.click('nav button[data-tab=color]')
        pg.click('#abGo')
        js = wait_jobs()
        check(js[-1]['status'] == 'done' and len(js[-1]['steps']) == 4, '색 미리보기 4가지 완료')
        wait_sel('#abTable img')
        check(len(pg.query_selector_all('#abTable tr[data-id]')[0].query_selector_all('.cell.ab')) == 4, '레이어마다 4칸 (A, A+맞춤, B, B+맞춤)')
        if mouth:
            check(pg.query_selector('#abTable .rec') is not None, '입 줄에 "A 권장" 표시')
        first = pg.query_selector('#abTable tr[data-id]').get_attribute('data-id')
        pg.click(f'#abTable tr[data-id="{first}"] .cell.ab[data-c=Bm]'); time.sleep(0.8)
        s0 = [s for s in project()['slots'] if s['id'] == first][0]
        check(s0.get('keep_rgb') is True and s0.get('color_match') is True, 'B + 색 맞춤 칸 클릭 → 저장됨')
        check(canvas_px('#colorCanvas') > 20000, '색 방식 합성 창에 그림')
        w0 = css_w('#colorCanvas'); pg.click('#colorCanvasScroll >> xpath=.. >> button.zin'); time.sleep(0.3)
        check(css_w('#colorCanvas') > w0 * 1.2, '색 방식 합성 창 확대')
        shot('12_color_ways.png')
        pg.click('button:has-text("권장 (입 A, 나머지 B)")'); time.sleep(1)
        check(all((s.get('keep_rgb') is False) == (s['tag'] == 'mouth') for s in project()['slots']), '권장 버튼: 입만 A')

        # ---- 6. touch-up
        pg.click('nav button[data-tab=touch]')
        wait_sel('#edCanvas'); time.sleep(1)
        ed = pg.evaluate("(() => { const a = document.querySelector('.touchleft').getBoundingClientRect(), b = document.querySelector('#editor').getBoundingClientRect(); return [a.right, b.left, a.top, b.top]; })()")
        check(ed[1] >= ed[0] and abs(ed[3] - ed[2]) < 5, '편집 창이 순서 목록 옆에 (아래로 안 내려감)')
        for v in ('solo', 'all'):
            pg.click(f'#edView button[data-v={v}]'); time.sleep(0.6)
        pg.click('#edBg button[data-v=black]'); pg.check('#edSolid'); time.sleep(0.6)
        shot('13_touch_all_black_solid.png')
        pg.click('#edBg button[data-v=checker]'); pg.uncheck('#edSolid'); pg.click('#edView button[data-v=dim]')

        def select_layer(tag_text):
            for el in pg.query_selector_all('#layerList tr[data-id]'):
                if tag_text in el.inner_text():
                    el.query_selector('a').click()
                    pg.wait_for_function(f"document.querySelector('#editor h3').textContent.includes('{tag_text}')")
                    time.sleep(0.6)
                    return True
            return False

        def layer_box():
            return pg.evaluate("(() => { const c = document.querySelector('#edCanvas'); c.scrollIntoView({ block: 'center' }); const r = c.getBoundingClientRect(); return [r.left, r.top, r.width]; })()")

        def info_px():
            return int(pg.inner_text('#edInfo').split('·')[2].strip().replace(',', '').replace('px', ''))

        # erase: paint, undo, paint again, save
        select_layer('topwear')
        check(pg.is_visible('.toolpane[data-tool=erase]') and pg.is_hidden('.toolpane[data-tool=split]'), '도구가 3개 탭으로 나뉨 (지우기만 보임)')
        bb = pg.evaluate("S.built[S.cur].bbox")
        L, T, Wd = layer_box()
        yy = T + Wd * (bb[1] + bb[3]) / 2 / 1024
        px_before = info_px()
        stroke = lambda: (pg.mouse.move(L + Wd * bb[0] / 1024, yy), pg.mouse.down(), pg.mouse.move(L + Wd * bb[2] / 1024, yy, steps=4), pg.mouse.up())  # noqa: E731
        stroke()
        check(pg.evaluate('ED.undo.length') == 1, '칠하면 되돌리기 기록 1개')
        pg.click('#edUndo')
        check(pg.evaluate("(() => { const d = ED.mask.getContext('2d').getImageData(0,0,1024,1024).data; for (let i=3;i<d.length;i+=4) if (d[i]) return false; return true; })()"), '되돌리기 → 칠한 곳 없어짐')
        stroke()
        shot('14_touch_erase_paint.png')
        pg.click('#edSaveMask')
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('지운 곳을 저장')")
        time.sleep(0.6)
        px_after = info_px()
        check(px_after < px_before, f'지우개 저장 후 픽셀 감소 ({px_before} → {px_after})')
        check('지움' in pg.inner_text('#layerList'), '레이어 목록에 "지움" 표시')

        # line cut: numbered points, undo a point, colour preview of the pieces
        select_layer('bottomwear')
        pg.click('#edTool button[data-v=split]')
        bb = pg.evaluate("S.built[S.cur].bbox")
        L, T, Wd = layer_box()
        xm = L + Wd * (bb[0] + bb[2]) / 2 / 1024
        pg.mouse.click(xm, T + Wd * (bb[1] - 10) / 1024)
        pg.mouse.click(xm + 30, T + Wd * (bb[1] + bb[3]) / 2 / 1024)
        check('2개' in pg.inner_text('#edPts'), '점 2개 찍음 표시')
        pg.click('#edUndoPt')
        check('1개' in pg.inner_text('#edPts'), '마지막 점 취소 → 1개')
        pg.mouse.click(xm, T + Wd * (bb[3] + 10) / 1024)  # top to bottom through the middle
        pg.click('#edCut')
        wait_sel('#pieces_cut')
        pg.wait_for_function('ED.pieces && ED.pieces.length >= 2')
        n_pieces = len(pg.query_selector_all('#pieces_cut .pick'))
        check(n_pieces >= 2 and len(pg.query_selector_all('#pieces_cut .chipc')) == n_pieces, f'조각 미리보기: 조각 {n_pieces}개, 색 번호')
        check(pg.evaluate('ED.points.length') == 2, '미리보기 뒤에도 그은 선(점 2개)이 그림에 남음')
        shot('15_touch_cut_preview.png')
        pg.click('#pieces_cut button.apply')
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('조각으로')")
        check('bottomwear_1' in pg.inner_text('#layerList') and 'bottomwear_2' in pg.inner_text('#layerList'), '조각 적용 → bottomwear_1, _2')

        # left/right split of legwear
        select_layer('legwear')
        pg.click('#edTool button[data-v=split]')
        pg.click('#edLR')
        pg.wait_for_function("document.querySelector('#layerList').innerText.includes('legwear-l')")
        check('legwear-r' in pg.inner_text('#layerList'), '좌우 두 레이어로 (legwear-l, legwear-r)')

        # text split (faked tool)
        select_layer('back hair')
        pg.click('#edTool button[data-v=split]')
        pg.fill('#edParts', 'tail_left=twin tail@left\ntail_right=twin tail@right')
        pg.click('#edSplitRun')
        js = wait_jobs()
        check(js[-1]['status'] == 'done', '글로 나누기 작업 완료 (가짜 도구)')
        wait_sel('#pieces_split')
        pg.click('#pieces_split button.apply')
        pg.wait_for_function("document.querySelector('#layerList').innerText.includes('tail_left')")
        check('tail_right' in pg.inner_text('#layerList'), '글로 나누기 적용 → tail_left, tail_right')

        # amodal (faked tool): fronts are suggested, covered part shows green
        # the layer most covered by layers in front of it (a real case for drawing hidden parts)
        target = pg.evaluate("ordered().filter(s => S.built[s.id] && S.built[s.id].px > 2000 && (S.covered[s.id] || 0) > 5 && S.covered[s.id] < 95).sort((a, b) => S.covered[b.id] - S.covered[a.id])[0].id")
        tname = pg.evaluate(f"S.proj.slots.find(s => s.id === '{target}').name")
        pg.click(f'#layerList tr[data-id="{target}"] a')
        pg.wait_for_function(f"S.cur === '{target}' && document.querySelector('#editor')")
        pg.click('#edTool button[data-v=amodal]')
        pg.wait_for_function("ED.cover && document.querySelector('#edCoverPx').textContent.includes('px')")
        n_sug = len(pg.query_selector_all('#edFronts input:checked'))
        cover = int(''.join(ch for ch in pg.inner_text('#edCoverPx') if ch.isdigit()) or 0)
        check(n_sug >= 1, f'{tname}: 앞에서 겹치는 레이어 자동 체크 ({n_sug}개)')
        check(cover > 100, f"{tname}: 새로 그려질 곳(초록) 약 {cover}px")
        shot('16_touch_amodal_cover.png')

        def brush(x0, x1, y0, y1, step=40):
            # paint horizontal strokes over a page box (1024 coords) on the editor canvas
            L, T, Wd = layer_box()
            for y in range(int(y0), int(y1) + 1, step):
                pg.mouse.move(L + Wd * x0 / 1024, T + Wd * y / 1024); pg.mouse.down()
                pg.mouse.move(L + Wd * x1 / 1024, T + Wd * y / 1024, steps=3); pg.mouse.up()

        # range brush: only the left half of the green area may be drawn
        # box of the green (automatic) area, in page coordinates
        gx = pg.evaluate("(() => { const d = ED.cover.getContext('2d').getImageData(0, 0, 512, 512).data; let a = 1e9, b = -1, c = 1e9, e = -1; for (let i = 3; i < d.length; i += 4) if (d[i]) { const p = (i - 3) / 4, x = p % 512, y = Math.floor(p / 512); a = Math.min(a, x); b = Math.max(b, x); c = Math.min(c, y); e = Math.max(e, y); } return [a * 2, b * 2, c * 2, e * 2]; })()")
        pg.click('#amRange button[data-v=brush]')
        pg.wait_for_function("document.querySelector('#edCoverPx').textContent.includes('칠해')")
        check(pg.is_visible('#amBrush'), '범위 붓: 붓 도구가 보이고 "범위를 칠해 주세요"')
        pg.evaluate("ED.brush = 50")
        brush(gx[0] - 30, (gx[0] + gx[1]) / 2, gx[2] - 20, gx[3] + 20, step=30)
        try:
            pg.wait_for_function("document.querySelector('#edCoverPx').textContent.includes('px')", timeout=10000)
        except Exception:
            print('DEBUG', errors, pg.evaluate("[countPx(brushes(S.cur).shape), S.amShape, S.tool, document.querySelector('#edCoverPx').textContent]"), gx); shot('FAIL.png'); raise
        part = int(''.join(ch for ch in pg.inner_text('#edCoverPx') if ch.isdigit()) or 0)
        check(0 < part < cover, f'범위를 칠하면 초록이 칠한 곳만큼 줄어듦 ({cover} → {part}px)')
        shot('16b_touch_amodal_range.png')
        pg.click('#amUndo'); time.sleep(0.5)
        after_undo = int(''.join(ch for ch in pg.inner_text('#edCoverPx') if ch.isdigit()) or 0)
        check(after_undo >= part, f'범위 되돌리기 ({part} → {after_undo}px)')
        brush(gx[0] - 30, (gx[0] + gx[1]) / 2, gx[2] - 20, gx[3] + 20, step=30)
        pg.click('#edSeedMode button[data-v=list]')
        pg.fill('#edSeedList', '7 3')
        check('seed 7, 3' in pg.inner_text('#edSeedOut'), f"후보 seed 직접 입력 → {pg.inner_text('#edSeedOut').strip()}")
        pg.click('#edSeedMode button[data-v=random]')
        r1 = pg.inner_text('#edSeedOut'); pg.click('#edReroll'); r2 = pg.inner_text('#edSeedOut')
        check(r1 != r2 and r2.count(',') == 2, f'무작위 seed 다시 뽑기 ({r1.strip()} → {r2.strip()})')
        pg.click('#edSeedMode button[data-v=list]')
        pg.click('#edAmodal')
        js = wait_jobs()
        check(js[-1]['status'] == 'done', '가려진 부분 그리기 작업 완료 (가짜 도구)')
        check(osp.isfile(osp.join(js[-1]['meta']['dir'], 'shape.png')) and js[-1]['meta']['request']['body']['shape'], '칠한 범위가 --shape로 넘어감')
        wait_sel('#amodalCands')
        labels = pg.inner_text('#amodalCands')
        check(len(pg.query_selector_all('#amodalCands .pick')) == 2 and 'seed 7' in labels and 'seed 3' in labels, '후보 2개, 고른 seed 7·3으로 그림')
        pg.query_selector_all('#amodalCands .pick')[1].click()
        pg.click('#amodalCands button.apply')
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('가려진 부분을 적용')")
        tgt = [s for s in project()['slots'] if s['id'] == target][0]
        check(tgt.get('png', '').startswith('webui/applied/') and tgt.get('despill') == 'magenta', '두 번째 후보 적용 + despill (applied/에 보관)')

        # redraw a painted area (mask_inpaint, faked)
        pg.click('#edTool button[data-v=inpaint]')
        check(pg.is_visible('.toolpane[data-tool=inpaint]') and pg.is_hidden('.toolpane[data-tool=amodal]'), '도구 탭 4개: 칠한 곳 다시 그리기')
        bb = pg.evaluate("S.built[S.cur].bbox")
        cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
        brush(cx - 40, cx + 40, cy - 20, cy + 20, step=20)
        ip = lambda: int(''.join(ch for ch in pg.inner_text('#ipPx') if ch.isdigit()) or 0)  # noqa: E731
        n1 = ip()
        check(n1 > 1000, f'칠한 곳 표시 ({n1}px)')
        pg.click('#ipUndo'); time.sleep(0.3)
        check(ip() < n1, f'되돌리기 → 칠한 곳 줄어듦 ({n1} → {ip()}px)')
        brush(cx - 40, cx + 40, cy - 20, cy + 20, step=20)
        shot('17_touch_inpaint_paint.png')
        png_before = tgt['png']
        pg.fill('#ipCand', '2'); pg.fill('#ipSeedStart', '10')
        pg.click('#ipRun')
        js = wait_jobs()
        check(js[-1]['status'] == 'done' and js[-1]['kind'] == 'inpaint', '칠한 곳 다시 그리기 작업 완료 (가짜 도구)')
        wait_sel('#inpaintCands')
        check(len(pg.query_selector_all('#inpaintCands .pick')) == 2 and 'seed 11' in pg.inner_text('#inpaintCands'), '다시 그리기 후보 2개 (seed 10, 11)')
        pg.query_selector_all('#inpaintCands .pick')[1].click()
        shot('18_touch_inpaint_cands.png')
        pg.click('#inpaintCands button.apply')
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('다시 그린 후보를 적용')")
        tgt = [s for s in project()['slots'] if s['id'] == target][0]
        check(tgt['png'] != png_before and tgt['png'].startswith('webui/applied/'), '다시 그린 그림 적용 (applied/에 새 파일)')
        check(osp.isfile(osp.join(data, 'webui_projects', 'miku', png_before)), '앞서 적용한 그림 파일도 그대로 남음')

        # copy the original's pixels back over the (fake, blue/orange) redraw
        pg.click('#edTool button[data-v=inpaint]')
        pg.click('#ipMode button[data-v=src]')
        check(pg.is_visible('#srcRun') and pg.is_hidden('#ipRun'), '방식 "원본에서 가져오기": AI 설정은 숨고 미리보기 버튼')
        brush(cx - 40, cx + 40, cy - 20, cy + 20, step=20)
        pg.click('#srcRun')
        wait_sel('#fromsrcResult')
        check(pg.evaluate('!!ED.preview') and '가져왔어요' in pg.inner_text('#fromsrcResult'), f"원본 픽셀 미리보기 ({pg.inner_text('#fromsrcResult').splitlines()[0]})")
        shot('18b_touch_from_src.png')
        png_ai = tgt['png']
        pg.click('#srcApply')
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('원본에서 가져온')")
        tgt = [s for s in project()['slots'] if s['id'] == target][0]
        im = np.array(Image.open(osp.join(data, 'webui_projects', 'miku', tgt['png'])))
        srcim = np.array(Image.open(osp.join(data, 'webui_projects', 'miku', 'seed0', [d for d in os.listdir(osp.join(data, 'webui_projects', 'miku', 'seed0')) if osp.isdir(osp.join(data, 'webui_projects', 'miku', 'seed0', d))][0], 'src_img.png')).convert('RGBA'))
        yy, xx = int(cy), int(cx)
        check(tgt['png'] != png_ai and im[yy, xx, 3] > 0 and (im[yy, xx, :3] == srcim[yy, xx, :3]).all(), '적용: 칠한 곳 픽셀 = 원본 픽셀')

        # ---- 7. final
        pg.click('nav button[data-tab=final]')
        pg.click('#finalGo')
        js = wait_jobs()
        check(js[-1]['status'] == 'done', '확정 작업 완료')
        wait_sel('#finalBox a[download]')
        time.sleep(1)
        shot('19_final.png')
        fin = osp.join(data, 'webui_projects', 'miku', 'final_v1')
        check(osp.isfile(osp.join(fin, 'mix.psd')) and osp.isfile(osp.join(fin, 'spec.json')), 'final_v1/mix.psd, spec.json 생성')
        spec = json.load(open(osp.join(fin, 'spec.json'), encoding='utf-8'))
        names_ = [L['name'] for L in spec['layers']]
        check({'tail_left', 'tail_right', 'legwear-l', 'legwear-r', 'bottomwear_1'} <= set(names_), '확정 spec에 손질 결과 반영')
        check(any(L.get('erase') for L in spec['layers']) and spec.get('edge_fix') is True, '확정 spec에 지우개 마스크·가장자리 고치기 반영')
        from psd_tools import PSDImage
        check(len(list(PSDImage.open(osp.join(fin, 'mix.psd')))) == len(names_), f'PSD 레이어 수 = spec 레이어 수 ({len(names_)})')
        pg.reload(); pg.wait_for_selector('#finalBox'); time.sleep(1)
        check('PSNR' in pg.inner_text('#finalBox'), '새로고침 후에도 결과 유지')

        # ---- reset per layer (after the final, so the checks above keep their pieces)
        pg.click('nav button[data-tab=touch]'); wait_sel('#edCanvas'); time.sleep(0.8)
        select_layer('legwear-l')
        check(pg.is_visible('#edUnsplit') and 'legwear' in pg.inner_text('#edUnsplit'), '조각에 "나누기 전으로" 버튼')
        pg.click('#edUnsplit')
        pg.wait_for_function("!document.querySelector('#layerList').innerText.includes('legwear-l')")
        names_now = [s['name'] for s in project()['slots'] if s.get('run')]
        check('legwear' in names_now and 'legwear-r' not in names_now, '좌우 나눈 다리 → 나누기 전 한 장(legwear)으로')
        select_layer('bottomwear_1')
        pg.click('#edUnsplit')
        pg.wait_for_function("!document.querySelector('#layerList').innerText.includes('bottomwear_1')")
        check('bottomwear' in [s['name'] for s in project()['slots'] if s.get('run')], '선으로 자른 조각 → bottomwear 한 장으로')
        shot('20_touch_unsplit.png')
        select_layer('tail_right')
        check(not pg.is_enabled('#edReset') and pg.is_visible('#edUnsplit'), '막 나눈 조각: 초기화할 손질 없음(조각 모양이 기준), 나누기 전으로는 있음')
        select_layer('topwear')
        check(pg.is_enabled('#edReset'), '지운 레이어: 손질 초기화 버튼 켜짐')
        px_erased = info_px()
        pg.click('#edReset')
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('초기화')")
        time.sleep(0.6)
        tw = [s for s in project()['slots'] if s['name'] == 'topwear'][0]
        check('erase' not in tw and info_px() > px_erased, f'손질 초기화 → 지운 곳 되살아남 ({px_erased} → {info_px()}px)')
        check(not pg.is_enabled('#edReset'), '초기화한 뒤에는 버튼 꺼짐')

        # ---- 8. split for rigging (from final_v1 above)
        pg.click('nav button[data-tab=rig]')
        wait_sel('#rigStart')
        shot('21_rig_start.png')
        pg.click('#rigStart')
        wait_sel('#rgCanvas'); time.sleep(0.8)
        rig_dir = osp.join(data, 'webui_projects', 'miku', 'rig')
        rstate = lambda: json.load(open(osp.join(rig_dir, 'state.json'), encoding='utf-8'))  # noqa: E731
        v1n = [L['name'] for L in json.load(open(osp.join(fin, 'mix.json'), encoding='utf-8'))['layers_front_to_back']]
        check([p['name'] for p in rstate()['parts']] == v1n, f'v1 레이어 {len(v1n)}장을 조각 목록으로 가져옴')

        def rig_select(name):
            pg.click(f'#rigList a.nm[title="{name}"]'); time.sleep(0.6)

        def rig_click(pts):
            pg.evaluate("window.scrollTo(0, document.querySelector('#rgCanvas').getBoundingClientRect().top + scrollY - 10)")
            time.sleep(0.3)
            bx = pg.query_selector('#rgCanvas').bounding_box(); sc = bx['width'] / 1024
            for x, y in pts:
                pg.mouse.click(bx['x'] + x * sc, bx['y'] + y * sc); time.sleep(0.05)

        def rbox(name):
            pid = [p for p in rstate()['parts'] if p['name'] == name][0]['id']
            return pg.evaluate(f"S.rig.boxes['{pid}']")

        # joint: a line across the left leg
        rig_select('legwear-l')
        b = rbox('legwear-l'); ym = b[1] + (b[3] - b[1]) * 0.55
        rig_click([(b[0] - 15, ym), (b[2] + 15, ym)])
        check('2/2' in pg.inner_text('#rgPts'), '관절 선: 점 2개')
        check(pg.input_value('#rgUp') == 'thigh_l' and pg.input_value('#rgLo') == 'shin_l', '다리 조각 이름 기본값 thigh_l / shin_l')
        pg.click('#rgJointGo'); wait_sel('#rgCheckBox')
        check(len(pg.query_selector_all('#rgPreview .pick')) == 3, '관절 미리보기: 조각 3개 (종아리, 허벅지, 관절 외곽선) + 확인 그림')
        shot('22_rig_joint_preview.png')
        pg.click('#rgApply')
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('적용')")
        st_ = rstate(); nm_ = [p['name'] for p in st_['parts']]
        check({'thigh_l', 'shin_l', 'shin_l_joint_line'} <= set(nm_) and 'legwear-l' not in nm_, '관절 적용: legwear-l → thigh_l, shin_l, shin_l_joint_line')
        check(st_['bones']['shin_l']['parent'] == 'thigh_l', '시험용 뼈: shin_l의 부모 = thigh_l')
        # joint, curve: a V across the right leg, cap size 20px
        rig_select('legwear-r')
        pg.click('#rgJShape button[data-v=curve]'); time.sleep(0.3)
        b = rbox('legwear-r'); ym = b[1] + (b[3] - b[1]) * 0.55
        rig_click([(b[0] - 15, ym - 10), ((b[0] + b[2]) / 2, ym + 12), (b[2] + 15, ym - 10)])
        check('찍은 점 3개' in pg.inner_text('#rgPts'), '곡선 관절 선: 점 3개')
        pg.fill('#rgCap', '20')
        pg.click('#rgJointGo'); wait_sel('#rgCheckBox')
        check(pg.evaluate("RG.prev.info.cap_px") == 20 and '캡 20px' in pg.inner_text('#rigEditor'), '곡선 관절 미리보기: 캡 크기 20px')
        shot('22b_rig_joint_curve.png')
        pg.click('#rgApply')
        pg.wait_for_function("rigParts().some(p => p.name === 'shin_r')")
        check(rstate()['bones']['shin_r']['parent'] == 'thigh_r', '곡선 관절 적용: shin_r의 부모 = thigh_r')
        pg.click('#rgJShape button[data-v=line]'); time.sleep(0.3)
        # chain: two lines across the left twin tail
        rig_select('tail_left'); pg.click('#rgTool button[data-v=chain]'); time.sleep(0.4)
        b = rbox('tail_left')
        for f in (0.35, 0.65):
            y = b[1] + (b[3] - b[1]) * f
            rig_click([(b[0] - 15, y), ((b[0] + b[2]) / 2, y + 8), (b[2] + 15, y)])
            pg.click('#rgEndLine'); time.sleep(0.3)
        check('끝낸 선 2개' in pg.inner_text('#rgPts') and pg.input_value('#rgCNames') == 'tail_left_root, tail_left_mid, tail_left_tip',
              '체인 선 2개 → 조각 이름 3개 (부위 이름 + root/mid/tip)')
        check(len(pg.query_selector_all('#rgWidths .rgOv')) == 2, '선마다 겹침·흐림 칸 2줄')
        pg.fill('#rgWidths .rgOv >> nth=0', '0'); pg.fill('#rgWidths .rgOv >> nth=1', '30')
        pg.click('#rgChainGo'); wait_sel('#rgCheckBox')
        check(pg.evaluate("RG.prev.info.overlap_px") == [0, 30] and pg.evaluate("RG.prev.info.feather_px") == [8, 8], '체인 미리보기: 선마다 겹침 0px / 30px')
        shot('23_rig_chain_preview.png')
        pg.click('#rgApply')
        pg.wait_for_function("rigParts().some(p => p.name === 'tail_left_mid')")  # the joint's message may still be shown
        st_ = rstate()
        tails = [p['name'] for p in st_['parts'] if p['name'].startswith('tail_left_')]
        check(tails == ['tail_left_root', 'tail_left_mid', 'tail_left_tip'] and len(st_['wholes']) == 1, f'체인 적용: {tails} + 안 자른 한 장 보관')
        # undo the chain, then cut it again (undo works)
        rig_select('tail_left_mid')
        pg.click('#rgUndo'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('되돌렸')")
        check('tail_left' in [p['name'] for p in rstate()['parts']] and not rstate()['wholes'], '나누기 전으로: 체인 조각 → tail_left 한 장')
        # touch up a piece: erase with the brush, bring it back from v1, redraw with (fake) AI, undo the touch-ups
        rig_select('thigh_l'); pg.click('#rgTool button[data-v=touch]'); time.sleep(0.4)
        pg.click('#rgView button[data-v=solo]'); time.sleep(0.3)

        def rig_paint(x0, y0, x1, y1):
            pg.evaluate("window.scrollTo(0, document.querySelector('#rgCanvas').getBoundingClientRect().top + scrollY - 10)")
            time.sleep(0.3)
            bx = pg.query_selector('#rgCanvas').bounding_box(); sc = bx['width'] / 1024
            pg.mouse.move(bx['x'] + x0 * sc, bx['y'] + y0 * sc); pg.mouse.down()
            for k in range(1, 11):
                pg.mouse.move(bx['x'] + (x0 + (x1 - x0) * k / 10) * sc, bx['y'] + (y0 + (y1 - y0) * k / 10) * sc)
            pg.mouse.up(); time.sleep(0.2)

        b = rbox('thigh_l'); cy = (b[1] + b[3]) / 2
        tl_file = [p for p in rstate()['parts'] if p['name'] == 'thigh_l'][0]['file']
        rig_paint(b[0] - 5, cy, b[2] + 5, cy)
        check(pg.evaluate("countPx(RG.mask)") > 100, '손질: 붓으로 칠함')
        shot('24a_rig_touch.png', full=False)
        pg.click('#rgErase'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('지웠어요')")
        tp = [p for p in rstate()['parts'] if p['name'] == 'thigh_l'][0]
        check(tp.get('untouched') == tl_file and tp['file'] != tl_file, '손질 지우기: 새 그림 + 손질 전 그림 보관')
        pg.click('#rgTouch button[data-v=restore]'); time.sleep(0.3)
        rig_paint(b[0] - 5, cy, b[2] + 5, cy)
        pg.click('#rgRestore'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('되살렸어요')")
        pg.click('#rgTouch button[data-v=ai]'); time.sleep(0.3)
        rig_paint(b[0] + 5, cy, b[2] - 5, cy)
        pg.click('#rgIpRun')
        js = wait_jobs()
        check(js[-1]['kind'] == 'rig_inpaint' and js[-1]['status'] == 'done', '조각 다시 그리기 작업 완료 (가짜)')
        wait_sel('#rgIpCands .pick')
        pg.click('#rgIpCands .pick >> nth=0'); time.sleep(0.6)
        shot('24b_rig_touch_ai.png', full=False)
        pg.click('#rgIpApply'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('후보를 적용')")
        pg.click('#rgTouchReset'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('손질 전으로')")
        tp = [p for p in rstate()['parts'] if p['name'] == 'thigh_l'][0]
        check(tp['file'] == tl_file and 'untouched' not in tp, '손질 되돌리기: 처음 조각 그림으로')
        # left / right on the eyes
        eyes = [p['name'] for p in rstate()['parts'] if p['tag'] in ('eyelash', 'irides', 'eyewhite', 'eyebrow')]
        rig_select(rstate()['parts'][0]['name']); pg.click('#rgTool button[data-v=lr]'); time.sleep(0.4)
        check(len(pg.query_selector_all('#rgLrList input:checked')) == len(eyes), f'좌우 나누기: 눈 {len(eyes)}장이 미리 체크됨')
        pg.click('#rgLrAuto'); pg.wait_for_function("document.querySelector('#rgLrX').textContent.startsWith('x =')")
        shot('24_rig_lr.png', full=False)
        pg.click('#rgLrGo'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('좌우로')")
        nm_ = [p['name'] for p in rstate()['parts']]
        check(all(f'{e}_l' in nm_ and f'{e}_r' in nm_ for e in eyes) and rstate()['eye_split'], f'눈 좌우 나눔 (x={rstate()["eye_split"]})')
        # expressions: upload a picture the size of the original, make the parts (fake See-through + fake face_parts)
        pg.click('#rgTool button[data-v=expr]'); time.sleep(0.4)
        pg.fill('#exName', 'smile')
        pg.set_input_files('#exFile', osp.join(data, 'sources', 'miku.png'))
        pg.click('#exAdd'); wait_sel('#exTable tr[data-e=smile]')
        check(pg.inner_text('#exTable tr[data-e=smile] td:nth-child(3)').startswith('1'), '표정 올리기: 윤곽 겹침 IoU 1.0')
        pg.click('#exTable tr[data-e=smile] .exGen')
        js = wait_jobs()
        check(js[-1]['kind'] == 'rig_expr' and js[-1]['status'] == 'done', '표정 파츠 작업 완료 (See-through → face_parts, 가짜)')
        check('--seed' in ' '.join(js[-1]['steps'][0]['cmd']) and 'face_parts' in ' '.join(js[-1]['steps'][1]['cmd']), '표정 작업: 같은 seed로 See-through 다음 face_parts')
        wait_sel('#exTable tr[data-e=smile] .exView:not([disabled])')
        pg.click('#exTable tr[data-e=smile] .exView'); time.sleep(1)
        check(pg.evaluate("RG.expr") == 'smile', '표정 보기: 얼굴에 바꿔 끼움')
        shot('25_rig_expr.png')
        pg.click('#exTable tr[data-e=smile] input[type=checkbox] >> nth=2'); time.sleep(0.8)
        check(rstate()['expr']['smile']['exclude'] == {'mouth': 'base'}, '안 씀 ✋: 입 → 기본 레이어')

        # ---- 9. v2
        pg.click('nav button[data-tab=v2]'); wait_sel('#v2Go')
        pg.click('#v2Go')
        js = wait_jobs(400)
        check(js[-1]['kind'] == 'rig_build' and js[-1]['status'] == 'done', 'v2 확정 작업 완료')
        wait_sel('#v2Result'); time.sleep(1)
        v2d = osp.join(data, 'webui_projects', 'miku', 'final_v2')
        rj = json.load(open(osp.join(v2d, 'rig.json'), encoding='utf-8'))
        check(len(rj['layers_front_to_back']) == len(rstate()['parts']) and 'smile' in rj['slots']['face']['swap'], f"v2: 레이어 {len(rj['layers_front_to_back'])}장 + 표정 슬롯")
        psd2 = PSDImage.open(osp.join(v2d, 'miku_v2.psd'))
        check(psd2[0].name == 'variants (hidden)' and not psd2[0].visible and len(list(psd2)) == 1 + len(rj['layers_front_to_back']), 'v2 PSD: 기본 레이어 + 숨긴 variants 그룹')
        check(osp.isfile(osp.join(v2d, 'miku_v2_stretchy.psd')) and osp.isfile(osp.join(v2d, 'sheet.png')), 'Stretchy PSD, 자세 시트')
        dpx = json.load(open(osp.join(v2d, 'v2.json'), encoding='utf-8'))['v1_diff']['pixels_diff_gt24']
        check(dpx < 3000, f'기본 자세가 v1과 거의 같음 (다른 픽셀 {dpx}px)')
        check(len(pg.query_selector_all('#v2Poses tr')) >= 4 and pg.is_visible('#v2Sheet'), '시험 자세 표·시트 보임')
        before = canvas_px('#poseCanvas')
        img0 = pg.evaluate("document.querySelector('#poseCanvas').toDataURL()")
        pg.click('#poseBend'); time.sleep(1)
        img1 = pg.evaluate("document.querySelector('#poseCanvas').toDataURL()")
        check(before > 1000 and img0 != img1 and pg.evaluate("S.pose.ang.shin_l") == 30, '자세 시험: 관절 +30° → 그림이 바뀜')
        shot('26_v2.png')
        pg.select_option('#poseExpr', 'smile'); time.sleep(0.5)
        check(pg.evaluate("S.pose.expr") == 'smile', '자세 시험에서 표정 바꿔 끼우기')
        sl = pg.query_selector('#poseSliders input[data-b=shin_l]')
        check(sl.get_attribute('min') == '-180' and sl.get_attribute('max') == '180', '뼈 슬라이더 범위 -180°~+180°')
        # drag the shin's pivot (red dot) 30px to the right on the page
        pv0 = rstate()['bones']['shin_l']['pivot']
        pg.evaluate("window.scrollTo(0, document.querySelector('#poseCanvas').getBoundingClientRect().top + scrollY - 10)"); time.sleep(0.3)
        pt = pg.evaluate("(() => { const p = pivotAt('shin_l', boneMatrices(S.rig.state.bones, S.pose.ang)); return [p.x, p.y]; })()")
        bx = pg.query_selector('#poseCanvas').bounding_box(); sc = bx['width'] / 1024
        pg.mouse.move(bx['x'] + pt[0] * sc, bx['y'] + pt[1] * sc); pg.mouse.down()
        for k in range(1, 7):
            pg.mouse.move(bx['x'] + pt[0] * sc + 5 * k, bx['y'] + pt[1] * sc)
        pg.mouse.up()
        pg.wait_for_function("document.querySelector('#msg').textContent.includes('회전 중심을 옮겼어요')")
        bn = rstate()['bones']['shin_l']
        moved = ((bn['pivot'][0] - pv0[0]) ** 2 + (bn['pivot'][1] - pv0[1]) ** 2) ** 0.5
        check(bn.get('pivot0') == pv0 and abs(moved - 30 / sc) < 3, f'회전 중심 끌어 옮기기: {pv0} → {bn["pivot"]} (화면 30px)')
        check('shin_l' in pg.inner_text('#pivotStale') and pg.is_visible('#poseSaveNote'), '옮긴 뒤 "v2 다시 확정" 안내 + 저장·적용 범위 설명')
        shot('26b_v2_pivot.png')
        pg.click('#pivotReset'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('처음 위치로')")
        check(rstate()['bones']['shin_l']['pivot'] == pv0 and 'pivot0' not in rstate()['bones']['shin_l'], '회전 중심 처음 위치로')
        check(not pg.query_selector('#pivotStale'), '처음 위치로 돌리면 다시 확정 안내가 사라짐')
        # put a body part (a shoe, here the first part on the body bone) on the shin bone, then back
        bp = next(x for x in rstate()['parts'] if x['bone'] == 'body')
        pg.select_option(f'#bs_{bp["id"]}', 'shin_l'); pg.wait_for_function("document.querySelector('#msg').textContent.includes('뼈에 붙였어요')")
        bp2 = next(x for x in rstate()['parts'] if x['id'] == bp['id'])
        check(bp2['bone'] == 'shin_l' and bp2['bone0'] == 'body' and pg.is_visible('#bonePanel'), f"조각을 다른 뼈에 붙이기: {bp['name']} → shin_l")
        check('자기 뼈' in pg.inner_text('#boneTable') and not pg.query_selector(f'#bs_{next(x for x in rstate()["parts"] if x["name"] == "thigh_l")["id"]}'), '나눈 위 조각(thigh_l)도 자기 뼈: 고르는 칸 없음')
        shot('26c_v2_bone.png')
        pg.select_option(f'#bs_{bp["id"]}', 'body'); time.sleep(0.8)
        check('bone0' not in next(x for x in rstate()['parts'] if x['id'] == bp['id']), '처음 뼈로 되돌리면 표시가 사라짐')
        pg.close()

        # ---- every tab at several zoom levels / window sizes
        for nm, w, hh, dsf in SIZES:
            p2 = br.new_page(viewport={'width': w, 'height': hh}, device_scale_factor=dsf)
            p2.on('console', on_console)
            p2.on('pageerror', lambda e: (errors.append(str(e)), print(f'  page error ({nm}): {e!r}', flush=True)))
            p2.goto(base + '/#gen'); p2.wait_for_selector('#projSel option[value=miku]', state='attached')
            p2.select_option('#projSel', 'miku'); p2.wait_for_selector('#genTable table')
            for tab in ('gen', 'pick', 'compare', 'color', 'touch', 'final', 'rig', 'v2'):
                p2.click(f'nav button[data-tab={tab}]'); time.sleep(1.2)
                p2.screenshot(path=osp.join(a.shots, f'size_{nm}_{tab}.png'))
                if tab == 'touch':
                    r = p2.evaluate("(() => { const a = document.querySelector('.touchleft').getBoundingClientRect(), b = document.querySelector('#editor').getBoundingClientRect(); return [a.right, b.left, a.top, b.top, window.innerWidth]; })()")
                    over = p2.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    check(r[1] >= r[0] - 1 and abs(r[3] - r[2]) < 5 and over <= 1, f'{nm}: 편집 창이 목록 옆, 가로 넘침 없음 ({over}px)')
                if tab == 'rig':
                    p2.wait_for_selector('#rigEditor')
                    r = p2.evaluate("(() => { const a = document.querySelector('.touchleft').getBoundingClientRect(), b = document.querySelector('#rigEditor').getBoundingClientRect(); return [a.right, b.left, a.top, b.top]; })()")
                    over = p2.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    check((r[1] >= r[0] - 1 and abs(r[3] - r[2]) < 5 or w < 700) and over <= 1, f'{nm}: 8단계 편집 창이 조각 목록 옆, 가로 넘침 없음 ({over}px)')
                    hd = p2.query_selector('#rigEditor .box')  # the part's name row with 같이 움직일 뼈
                    hd.screenshot(path=osp.join(a.shots, f'size_{nm}_rig_bone.png'))
                    r = p2.evaluate("(() => { const s = document.querySelector('#rgBone') || document.querySelector('#rgInfo'), b = document.querySelector('#rigEditor .box').getBoundingClientRect(), q = s.getBoundingClientRect(); return [q.right, b.right, q.width]; })()")
                    check(r[0] <= r[1] + 1 and r[2] > 0, f'{nm}: 8단계 같이 움직일 뼈 칸이 상자 안에 보임')
                if tab == 'v2':
                    p2.wait_for_selector('#poseCanvas')
                    over = p2.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    check(over <= 1 and p2.evaluate("document.querySelector('#poseCanvas').getBoundingClientRect().width") > 200, f'{nm}: 9단계 가로 넘침 없음, 자세 그림 보임 ({over}px)')
                    bp = p2.query_selector('#bonePanel'); bp.scroll_into_view_if_needed(); time.sleep(0.3)
                    bp.screenshot(path=osp.join(a.shots, f'size_{nm}_v2_bone.png'))
                    r = p2.evaluate("(() => { const t = document.querySelector('#boneTable').getBoundingClientRect(), b = document.querySelector('#bonePanel').getBoundingClientRect(); return [t.right, b.right]; })()")
                    cols = p2.evaluate("(() => [...document.querySelectorAll('#boneTable tr')].slice(1).map(tr => [...tr.cells].filter(c => c.offsetWidth > 0).length))()")
                    chain = p2.evaluate("(() => { const tr = [...document.querySelectorAll('#boneTable tr')].find(t => t.cells[0].textContent === 'shin_l'); return tr && tr.cells[3].offsetWidth > 0 ? tr.cells[3].textContent : ''; })()")
                    check(r[0] <= r[1] + 1 and set(cols) == {4} and chain == 'shin_l ← thigh_l ← body', f'{nm}: 9단계 뼈 붙이기 표가 상자 안, 네 칸 모두 보임 (부모 줄 {chain!r})')
            p2.close()
        br.close()
    srv.shutdown()
    # the n=2 / n=26 checks above get HTTP 400 on purpose; the browser logs those two
    unexpected = [e for e in errors if 'status of 400' not in e]
    check(not unexpected and len(errors) <= 2, f'브라우저 콘솔 오류 없음 (의도한 400 {len(errors) - len(unexpected)}개 제외) {unexpected[:3]}')
    shutil.rmtree(data, ignore_errors=True)
    bad = [w for ok, w in CHECKS if not ok]
    print(f'\n{len(CHECKS) - len(bad)}/{len(CHECKS)} checks passed. screenshots: {a.shots}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
