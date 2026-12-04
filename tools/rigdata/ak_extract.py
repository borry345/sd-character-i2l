"""Arknights build(기반시설 = 숙소) chibi(Spine 3.8) → 자세별 전체 그림, 슬롯별 그림·마스크, 뼈 위치.

get-game-asset-ak 의 렌더러(spine-ts 3.8 WebGL)를 헤드리스 Chrome 에서 그대로 써요.
gfl_extract.py 와 같은 출력 형식이라 gfl_check.py, slot_map.py, joints.py, build_dataset.py 를 그대로 써요.

자세 (원본 렌더와 같은 캔버스·원점 = 애니메이션마다 meta.json 의 width, height, origin):
  setup  = Default 0번 프레임 (Default 가 없으면 Relax 0번)   슬롯별 그림 저장
  wait0  = Relax 0번 프레임 (우리 wait 에 해당)                 슬롯별 그림 저장
  frames = --anims 의 애니메이션마다 반복 주기 안에서 고르게 --per-anim 장 (슬롯별 그림 없음)

사용법:
  python tools/rigdata/ak_extract.py --only build_char_002_amiya --anims Relax Sit Sleep Move Interact --per-anim 8
  python tools/rigdata/ak_extract.py --all --anims Relax Sit Sleep Move Interact --per-anim 8 --shard 0/6
  경로: --assets (기본 I2L_AK_ASSETS = get-game-asset-ak 폴더), --out (기본 I2L_RIGDATA, 저장소 밖)
출력: <out>/gfl/<세트>__build/   (폴더 이름 gfl 은 다른 도구와 맞추려고 그대로 씀)
"""
from __future__ import annotations

import argparse
import base64
import functools
import http.server
import json
import sys
import threading
from pathlib import Path
from urllib.parse import quote

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gfl_extract import _Quiet, compare_reference, extract_pose, pick_frames_even, rendered_dirname  # noqa: E402
from rigcommon import decode_data_url, env_path, safe_name  # noqa: E402

HERE = Path(__file__).resolve().parent


def candidates(assets: Path) -> dict[str, dict]:
    """세트 이름 → {char, meta, dir(rendered 세트 폴더)} (build 만)."""
    out = {}
    for meta_p in sorted((assets / "data" / "rendered").glob("*/build/*/meta.json")):
        out[meta_p.parent.name] = {"char": meta_p.parents[2].name, "rdir": meta_p.parent,
                                   "meta": json.loads(meta_p.read_text(encoding="utf-8"))}
    return out


def source_files(assets: Path, name: str, meta: dict) -> dict:
    skel = meta["source"]["skel"]
    atlas = meta["source"]["atlas"]
    d = str(Path(atlas).parent).replace("\\", "/")
    q = lambda x: quote(x, safe="/")  # 세트 이름의 '#' 등이 URL 조각으로 읽히지 않게
    return {"skel": q(f"/data/raw/{skel}"), "atlas": q(f"/data/raw/{atlas}"), "dir": q(f"/data/raw/{d}"),
            "png": q(f"/data/raw/{d}/{name}.png")}


def extract_pose_fast(page, out: Path, canvas: tuple[int, int, int, int]) -> dict:
    """슬롯별 그림을 저장하지 않는 자세: 라벨 지도를 브라우저 안에서 계산 (ak_extract.js rigLabels).
    결과 형식은 gfl_extract.extract_pose(save_slots=False) 와 같아요 (labels.png 값 = 슬롯 번호 + 1)."""
    w, h, ox, oy = canvas
    out.mkdir(parents=True, exist_ok=True)
    page.evaluate("a => rigCanvas(...a)", [w, h, ox, oy])
    info = page.evaluate("() => rigInfo()")
    Image.fromarray(decode_data_url(page.evaluate("() => rigRender(-1)"))).save(out / "full.png")
    r = page.evaluate("() => rigLabels()")
    lab = np.frombuffer(base64.b64decode(r["labels"]), dtype=np.uint16).reshape(h, w)
    Image.fromarray(lab).save(out / "labels.png")
    counts = {int(k): v for k, v in r["counts"].items()}
    order = sorted(info["slots"], key=lambda s: s["draw"])
    for s in info["slots"]:
        s["pixels"] = counts.get(s["index"], 0)
        s["file"] = f"slots/{s['index']:03d}_{safe_name(s['name'])}.png" if s["pixels"] else None
        if s["pixels"]:
            s["label_pixels"] = int((lab == s["index"] + 1).sum())
    for b in info["bones"]:
        b["img"] = [ox + b["x"], oy + b["y"]]
    meta = {"width": w, "height": h, "origin": [ox, oy], "pad": 0,
            "draw_order_back_to_front": [s["index"] for s in order],
            "slots": sorted(info["slots"], key=lambda s: s["index"]), "bones": info["bones"]}
    (out / "info.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def extract_set(page, assets: Path, name: str, c: dict, out_root: Path, anims: list[str], per_anim: int) -> dict:
    meta = c["meta"]
    files = source_files(assets, name, meta)
    load = page.evaluate("o => rigLoad(o)", files)
    by = {a["name"]: a for a in meta["animations"]}
    out = out_root / f"{safe_name(name)}__build"
    out.mkdir(parents=True, exist_ok=True)
    (out / "skeleton.json").write_text(page.evaluate("() => rigSkeletonJson()"), encoding="utf-8")
    result = {"set": name, "char": c["char"], "dir": name, "variant": "build", "rendered_variant": "build",
              "source": files, "animations": [a["name"] for a in load["animations"]], "poses": {}}
    fps = meta["fps"]
    rdir = c["rdir"]

    def canvas(anim):
        a = by[anim]
        return (a["width"], a["height"], a["origin"][0], a["origin"][1])

    def ref_of(anim, i):
        return rdir / rendered_dirname(anim) / f"{i:04d}.png"

    for pose, anim in (("setup", "Default" if "Default" in by else "Relax"), ("wait0", "Relax")):
        if anim not in by:
            continue
        page.evaluate("a => rigPose(a[0], a[1])", [anim, 0])
        m = extract_pose(page, out / pose, canvas(anim))
        ref = ref_of(anim, 0)
        rec = {"slots_drawn": sum(1 for s in m["slots"] if s["file"]), "anim": anim,
               "rendered": str(ref.relative_to(assets)).replace("\\", "/")}
        r = compare_reference(page, out / pose, ref, anim, 0, canvas(anim), fps)
        rec["max_diff"] = r["max_diff"]
        if "replay" in r:
            rec["replay"] = r["replay"]
        result["poses"][pose] = rec
    result["frames"] = []
    for anim, i in pick_frames_even(load["animations"], anims, per_anim, fps):
        if anim not in by:
            continue
        t = i / fps
        fdir = out / "frames" / f"{safe_name(anim)}_{i:04d}"
        page.evaluate("a => rigPose(a[0], a[1])", [anim, t])
        extract_pose_fast(page, fdir, canvas(anim))
        ref = ref_of(anim, i)
        rec = {"anim": anim, "frame": i, "t": t, "dir": str(fdir.relative_to(out)).replace("\\", "/")}
        if ref.is_file():
            rec["reference"] = compare_reference(page, fdir, ref, anim, t, canvas(anim), fps)
            rec["reference"]["rendered"] = str(ref.relative_to(assets)).replace("\\", "/")
        result["frames"].append(rec)
    (out / "extract.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--assets", help="get-game-asset-ak 폴더 (기본 I2L_AK_ASSETS)")
    ap.add_argument("--out", help="기본 I2L_RIGDATA (저장소 밖)")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--shard", default="0/1")
    ap.add_argument("--anims", nargs="*", default=["Relax", "Sit", "Sleep", "Move", "Interact"])
    ap.add_argument("--per-anim", type=int, default=8)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    assets = env_path("I2L_AK_ASSETS", args.assets).resolve()
    out_root = env_path("I2L_RIGDATA", args.out).resolve() / "gfl"
    repo = HERE.parent.parent.resolve()
    if out_root == repo or repo in out_root.parents:
        raise SystemExit("추출한 데이터는 저장소 밖에 두세요 (--out / I2L_RIGDATA)")
    cands = candidates(assets)
    if args.only:
        names = args.only
    elif args.all:
        ex_p = out_root / "exclude.json"
        exclude = json.loads(ex_p.read_text(encoding="utf-8")) if ex_p.is_file() else {}
        names = [n for n in sorted(cands) if n not in exclude]
    else:
        raise SystemExit("--only 또는 --all 을 주세요")
    si, sn = (int(x) for x in args.shard.split("/"))
    names = names[si::sn]
    missing = [n for n in names if n not in cands]
    if missing:
        raise SystemExit(f"렌더링된 세트에 없음: {missing}")
    out_root.mkdir(parents=True, exist_ok=True)

    from playwright.sync_api import sync_playwright
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(assets)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/render/renderer.html"
    js = (HERE / "ak_extract.js").read_text(encoding="utf-8")
    fails = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=not args.headed,
                                    args=["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        page = browser.new_page()
        page.on("pageerror", lambda e: print("  [page error]", e, file=sys.stderr))
        page.goto(url)
        page.wait_for_function("typeof window.loadChibi === 'function'")
        page.add_script_tag(content=js)
        for n in names:
            done = out_root / f"{safe_name(n)}__build" / "extract.json"
            if done.is_file() and not args.redo:
                continue
            try:
                r = extract_set(page, assets, n, cands[n], out_root, args.anims, args.per_anim)
                print(f"{n}: " + ", ".join(f"{k} {v['slots_drawn']}슬롯" for k, v in r["poses"].items())
                      + f", 프레임 {len(r['frames'])}", flush=True)
            except Exception as e:  # 세트 하나가 깨져도 나머지는 계속
                fails.append(f"{n}: {e}")
                print(f"FAIL {n}: {e}", file=sys.stderr, flush=True)
        browser.close()
    server.shutdown()
    print(f"완료 {len(names) - len(fails)}개, 실패 {len(fails)}개")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
