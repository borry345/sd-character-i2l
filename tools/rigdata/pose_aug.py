"""학습용 자세 늘리기: 추출한 세트의 wait 0초 자세에서 팔 뼈를 돌려 팔을 벌린 그림(A 포즈)을 새로 그려요.

몸 뒤에 숨은 팔(그림 오른쪽)이 드러나는 그림을 만들려는 것. 그림·라벨 지도·뼈 좌표가 그 자세 그대로 나와요.
원본 렌더가 없는 자세라 렌더 일치 검사는 못 해요. 돌리기 전(wait 0초)은 gfl_extract/gfl_check 가 원본과 비교해 둔 세트만 써요.

돌리는 뼈: joints.py 가 어깨·팔꿈치(shoulder/elbow)에 쓴 뼈(상완·하박). 원래 자세에 회전을 더하지 않고
목표 방향을 정해요: 상완(어깨→팔꿈치)은 "아래에서 바깥으로 a 도", 하박(팔꿈치→손목)은 상완과 bend 도 차이.
로컬 회전과 그림 속 방향의 관계(뼈가 뒤집힌 캐릭터가 있음)는 세트마다 조금 돌려 보고 재요.

검사(자세마다, aug.json 의 ok): 알파 >= 128 인 픽셀 중 라벨 지도가 비어 있는 것 ≤ MAX_UNCOVERED (gfl_check 와 같음),
상완 방향이 목표와 ANGLE_TOL 도 안. 통과한 자세만 build_dataset.py --aug 가 써요.

사용법:
  python tools/rigdata/pose_aug.py --src <rig-data-dorm> --pick 10 --angles 15 35 55 75   # 시험 (두 팔 같은 각도)
  python tools/rigdata/pose_aug.py --src <rig-data-dorm> --all --random 4 --shard 0/4     # 전체: 세트마다 무작위 4장
출력: <src>/gfl/<세트>/aug/arms_<왼쪽>_<오른쪽>/ (full.png, labels.png, info.json), <src>/gfl/_aug/sheet.png
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import random
import sys
import threading
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gfl_extract import PAD, _Quiet, extract_pose  # noqa: E402
from rigcommon import env_path  # noqa: E402

HERE = Path(__file__).resolve().parent
FONT = "C:/Windows/Fonts/malgun.ttf"
MAX_UNCOVERED = 0.005  # gfl_check 의 라벨 덮음 기준과 같음
ANGLE_TOL = 2.0
BEND = -10.0  # 하박을 상완보다 몸 쪽으로 조금 (팔꿈치가 살짝 굽은 A 포즈)


def bone_xy(page, names: list[str]) -> dict:
    info = page.evaluate("() => rigInfo()")
    return {b["name"]: (b["x"], b["y"]) for b in info["bones"] if b["name"] in names}


def seg_angle(xy: dict, a: str, b: str) -> float:
    """그림 좌표(y 아래)에서 뼈 a 원점 → 뼈 b 원점 방향. 0 = 똑바로 아래, + = 그림 오른쪽으로."""
    dx, dy = xy[b][0] - xy[a][0], xy[b][1] - xy[a][1]
    return float(np.degrees(np.arctan2(dx, dy)))


def wrap(d: float) -> float:
    return (d + 180.0) % 360.0 - 180.0


def aim(page, bend: list, bone: str, a: str, b: str, target: float, iters: int = 3) -> list:
    """bone 의 로컬 회전을 바꿔 a→b 방향이 target 이 되게. 앞서 정한 bend 목록 위에 더해요."""
    total = 0.0
    for _ in range(iters):
        page.evaluate("() => rigPose('wait', 0)")
        page.evaluate("p => rigBend(p)", bend + [[bone, total]])
        cur = seg_angle(bone_xy(page, [a, b]), a, b)
        page.evaluate("() => rigPose('wait', 0)")
        page.evaluate("p => rigBend(p)", bend + [[bone, total + 5.0]])
        nxt = seg_angle(bone_xy(page, [a, b]), a, b)
        gain = wrap(nxt - cur) / 5.0  # 로컬 1도당 그림 속 방향 변화 (보통 ±1)
        if abs(gain) < 0.2:
            raise ValueError(f"{bone} 를 돌려도 {a}→{b} 방향이 안 바뀜 (IK 등)")
        err = wrap(target - cur)
        if abs(err) < 0.5:
            break
        total += err / gain
    return bend + [[bone, total]]


def uncovered(pdir: Path) -> float:
    """gfl_check 의 라벨 덮음과 같음: 알파 >= 128 인 픽셀 중 라벨 지도가 0(배경)인 비율."""
    a = np.asarray(Image.open(pdir / "full.png").convert("RGBA"))[..., 3] >= 128
    lab = np.asarray(Image.open(pdir / "labels.png")) > 0
    return float((a & ~lab).sum() / max(1, a.sum()))


def bend_set(page, sdir: Path, joints: dict, angles: list[tuple[float, float]], hide: list[str] | None) -> list[dict]:
    ex = json.loads((sdir / "extract.json").read_text(encoding="utf-8"))
    page.evaluate("o => rigLoad(o)", ex["source"])
    src = joints["source"]
    up = {s: src[f"shoulder_{s}"]["bone"] for s in "lr"}
    wr = {s: src[f"wrist_{s}"]["bone"] for s in "lr"}
    lo = {s: src[f"elbow_{s}"]["bone"] for s in "lr"}
    if up["l"] == up["r"]:
        raise ValueError("좌우 상완 뼈가 같음")
    out = []
    for al, ar in angles:
        bend = []
        # 그림 왼쪽 팔은 바깥 = -x (방향 각도 음수), 오른쪽 팔은 +x
        for s, a, out_sign in (("l", al, -1), ("r", ar, 1)):
            bend = aim(page, bend, up[s], up[s], lo[s], out_sign * a)
            bend = aim(page, bend, lo[s], lo[s], wr[s], out_sign * (a + BEND))
        page.evaluate("() => rigPose('wait', 0)")
        if hide:
            page.evaluate("n => rigHide(n)", hide)
        b = page.evaluate("p => rigBend(p)", bend)
        w = int(np.ceil(b["width"])) + PAD * 2
        h = int(np.ceil(b["height"])) + PAD * 2
        ox, oy = round(-b["x"] + PAD), round(-b["y"] + PAD)
        pdir = sdir / "aug" / f"arms_{int(al)}_{int(ar)}"
        extract_pose(page, pdir, (w, h, ox, oy), save_slots=False)
        xy = bone_xy(page, [up["l"], up["r"], lo["l"], lo["r"], wr["l"], wr["r"]])
        got = [round(seg_angle(xy, up[s], lo[s]), 1) for s in "lr"]
        unc = uncovered(pdir)
        ok = unc <= MAX_UNCOVERED and abs(got[0] + al) <= ANGLE_TOL and abs(got[1] - ar) <= ANGLE_TOL
        out.append({"dir": str(pdir.relative_to(sdir)).replace("\\", "/"), "angles": [al, ar], "bend": bend,
                    "upper_arm_dir": got, "uncovered": round(unc, 5), "ok": bool(ok)})
    (sdir / "aug" / "aug.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def sheet(root: Path, rows: list[tuple[str, Path, list[dict]]], out: Path, cell: int = 220) -> None:
    font = ImageFont.truetype(FONT, 16)
    ncol = max(len(r[2]) for r in rows)
    img = Image.new("RGB", (cell * ncol, (cell + 24) * len(rows) + 30), "white")
    d = ImageDraw.Draw(img)
    d.text((6, 4), "팔 벌리기 시험 (각 칸: 왼쪽 팔 / 오른쪽 팔 벌림 각도, 아래 = 0°)", fill="black", font=font)
    for r, (name, sdir, recs) in enumerate(rows):
        y = 30 + r * (cell + 24)
        for c, rec in enumerate(recs):
            im = Image.open(sdir / rec["dir"] / "full.png").convert("RGBA")
            im.thumbnail((cell - 8, cell - 8))
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            bg.alpha_composite(im)
            img.paste(bg.convert("RGB"), (c * cell + 4, y + 20))
            d.text((c * cell + 4, y), f"{name}  {int(rec['angles'][0])}° / {int(rec['angles'][1])}°", fill="black",
                   font=font)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", help="추출한 데이터 폴더 (기본 I2L_RIGDATA)")
    ap.add_argument("--assets", help="get-game-asset 폴더 (기본 I2L_ASSETS)")
    ap.add_argument("--index", default="index_wait_tail.json", help="이 학습 목록에 들어간(검사 통과) 세트만")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--pick", type=int, default=10)
    ap.add_argument("--all", action="store_true", help="학습 목록의 모든 세트")
    ap.add_argument("--random", type=int, default=0, help="세트마다 무작위 각도 n 장 (좌우 따로, --min~--max)")
    ap.add_argument("--min", type=float, default=10)
    ap.add_argument("--max", type=float, default=60)
    ap.add_argument("--shard", default="0/1")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--angles", nargs="*", type=float, default=[15, 35, 55, 75], help="상완 벌림 각도(아래 = 0). 두 팔 같은 각도")
    args = ap.parse_args()
    root = env_path("I2L_RIGDATA", args.src).resolve() / "gfl"
    assets = env_path("I2L_ASSETS", args.assets).resolve()
    idx = json.loads((root / "_dataset" / args.index).read_text(encoding="utf-8"))
    sets = sorted({s["set"]: s["dir"].split("/")[0] for s in idx["samples"]}.items())
    if args.only:
        sets = [s for s in sets if s[0] in args.only]
    elif args.all:
        pass
    else:
        sets = sorted(random.Random(args.seed).sample(sets, args.pick))
    jres = json.loads((root / "_joints" / "setup" / "joints.json").read_text(encoding="utf-8"))["sets"]
    si, sn = (int(x) for x in args.shard.split("/"))
    sets = sets[si::sn]

    from playwright.sync_api import sync_playwright
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(assets)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/render/renderer.html"
    js = (HERE / "gfl_extract.js").read_text(encoding="utf-8")
    rows, fails = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True,
                                    args=["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        page = browser.new_page()
        page.on("pageerror", lambda e: print("  [page error]", e, file=sys.stderr))
        page.goto(url)
        page.wait_for_function("typeof window.loadChibi === 'function'")
        page.add_script_tag(content=js)
        for name, d in sets:
            try:
                if args.random:
                    rng = random.Random(f"{args.seed}:{name}")
                    angles = [(rng.randint(int(args.min), int(args.max)), rng.randint(int(args.min), int(args.max)))
                              for _ in range(args.random)]
                else:
                    angles = [(a, a) for a in args.angles]
                recs = bend_set(page, root / d, jres[name], angles, None)
                rows.append((name, root / d, recs))
                print(f"{name}: 상완 방향 " + " ".join(str(r["upper_arm_dir"]) for r in recs)
                      + f" 통과 {sum(r['ok'] for r in recs)}/{len(recs)}", flush=True)
            except Exception as e:
                fails.append(name)
                print(f"FAIL {name}: {e}", file=sys.stderr, flush=True)
        browser.close()
    server.shutdown()
    sh = root / "_aug" / (f"sheet_{si}.png" if args.all else "sheet.png")
    sheet(root, rows[:12], sh)
    print(f"완료 {len(rows)}개, 실패 {len(fails)}개 {fails} → {sh}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
