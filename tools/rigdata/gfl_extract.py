"""소녀전선 chibi(Spine 2.1) 원본 → 자세별 전체 그림, 슬롯별 그림·마스크, 뼈 위치.

get-game-asset 의 렌더러(pixi.js + Spine 2.1 런타임)를 헤드리스 Chrome 에서 그대로 써요.
그래서 같은 자세면 data/rendered 의 프레임과 같은 그림이 나와요 (gfl_check.py 가 확인).

사용법:
  python tools/rigdata/gfl_extract.py --pick 20 --seed 0          # 무작위 20개 (고른 목록은 selection.json)
  python tools/rigdata/gfl_extract.py --only 6P62 M4A1
  python tools/rigdata/gfl_extract.py --all --frames 8 --shard 0/6   # 전체(exclude.json 제외), 6개로 나눈 것 중 0번
  경로: --assets (기본 I2L_ASSETS = get-game-asset 폴더), --out (기본 I2L_RIGDATA, 저장소 밖)

출력: <out>/gfl/<세트>__normal/
  skeleton.json                원본 스켈레톤 (바이너리를 JSON 으로)
  <자세>/full.png              전체 그림 (자세 = setup: 기본 자세, wait0: wait 애니메이션 0초)
  <자세>/slots/NNN_<슬롯>.png  그 슬롯만 그린 RGBA (NNN = 슬롯 번호)
  <자세>/labels.png            픽셀마다 가장 많이 보이는 슬롯 번호 + 1 (0 = 배경, 16비트)
  <자세>/info.json             캔버스 크기, 원점, 슬롯(그리는 순서·뼈·첨부물), 뼈(이미지 좌표·회전·길이)
  frames/<애니메이션>_<ms>/     (--frames) 애니메이션 중 고른 자세. full.png, labels.png, info.json 만 (슬롯별 그림 없음)
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import random
import re
import zlib
import sys
import threading
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import aliased_attachments, decode_data_url, env_path, label_map, safe_name  # noqa: E402

HERE = Path(__file__).resolve().parent
PAD = 4


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def normal_files(assets: Path, entry: dict) -> dict | None:
    """일반(normal) 변형의 skel/atlas/png. 하나라도 없으면 None."""
    n = entry.get("normal", {})
    if not {"skel", "atlas", "png"} <= n.keys():
        return None
    if not all((assets / "data" / n[k]["path"]).is_file() for k in ("skel", "atlas", "png")):
        return None
    return {k: "/data/" + n[k]["path"] for k in ("skel", "atlas", "png")}


def candidates(assets: Path) -> dict[str, dict]:
    """렌더링까지 끝난(complete + rendered/<dir>/normal/meta.json) 세트."""
    man = json.loads((assets / "data" / "manifest.json").read_text(encoding="utf-8"))
    out = {}
    for base, e in sorted(man.items()):
        if e.get("status") != "complete" or normal_files(assets, e) is None:
            continue
        if (assets / "data" / "rendered" / e["dir"] / "normal" / "meta.json").is_file():
            out[base] = e
    return out


def rendered_dirname(anim: str) -> str:
    """get-game-asset 의 safe_dirname 과 같게 (rendered/<세트>/normal/<애니메이션>/)."""
    return re.sub(r'[<>:"/\\|?*]', "_", anim).replace(" ", "_").rstrip(". ")


def pick_frames(name: str, anims: list[dict], k: int, fps: int) -> list[tuple[str, int]]:
    """세트마다 정해진(이름으로 seed) 애니메이션 프레임 k개 (애니메이션, 프레임 번호).
    rendered 와 같은 fps 격자라서 원본 렌더 프레임과 바로 비교할 수 있다."""
    rng = random.Random(zlib.crc32(name.encode("utf-8")))
    order = sorted(anims, key=lambda a: a["name"])
    out = []
    for i in range(k):
        a = order[i % len(order)]
        n = max(1, round(a["duration"] * fps))
        out.append((a["name"], rng.randrange(n)))
    return out


def compare_reference(page, pdir: Path, ref_path: Path, anim: str | None, t: float, canvas, fps: int) -> dict:
    """full.png 를 원본 렌더 프레임과 비교. 다르면 원본 렌더러 순서(모든 애니메이션 먼저)로 다시 그려 full_replay.png."""
    full = np.asarray(Image.open(pdir / "full.png").convert("RGBA")).astype(int)
    ref = np.asarray(Image.open(ref_path).convert("RGBA")).astype(int)
    out = {"rendered": str(ref_path), "max_diff": int(np.abs(full - ref).max()) if full.shape == ref.shape else 999}
    if out["max_diff"] > 2:
        page.evaluate("a => rigPose(a[0], a[1], a[2])", [anim, t, fps])
        page.evaluate("a => rigCanvas(...a)", list(canvas))
        Image.fromarray(decode_data_url(page.evaluate("() => rigRender(-1)"))).save(pdir / "full_replay.png")
        out["replay"] = "full_replay.png"
    return out


def extract_pose(page, out: Path, canvas: tuple[int, int, int, int], save_slots: bool = True) -> dict:
    w, h, ox, oy = canvas
    page.evaluate("a => rigCanvas(...a)", [w, h, ox, oy])
    info = page.evaluate("() => rigInfo()")
    slots_dir = out / "slots"
    (slots_dir if save_slots else out).mkdir(parents=True, exist_ok=True)
    full = decode_data_url(page.evaluate("() => rigRender(-1)"))
    Image.fromarray(full).save(out / "full.png")

    order = sorted((s for s in info["slots"]), key=lambda s: s["draw"])  # 뒤 → 앞
    alphas, drawn = [], []
    for s in order:
        s["file"] = None
        s["pixels"] = 0
        if not (s["visible"] and s["attachment"]):
            continue
        img = decode_data_url(page.evaluate("i => rigRender(i)", s["index"]))
        s["pixels"] = int((img[..., 3] > 0).sum())
        if s["pixels"] == 0:
            continue
        name = f"{s['index']:03d}_{safe_name(s['name'])}.png"
        if save_slots:
            Image.fromarray(img).save(slots_dir / name)
        s["file"] = "slots/" + name
        alphas.append(img[..., 3])
        drawn.append(s)
    labels = label_map(alphas) if alphas else np.zeros((h, w), np.int32)
    # 라벨 k(1부터) → 슬롯 번호로 바꿔 저장 (슬롯 번호 + 1)
    lut = np.array([0] + [s["index"] + 1 for s in drawn], np.uint16)
    Image.fromarray(lut[labels].astype(np.uint16)).save(out / "labels.png")
    for s in drawn:
        s["label_pixels"] = int((lut[labels] == s["index"] + 1).sum())
    for b in info["bones"]:
        b["img"] = [ox + b["x"], oy + b["y"]]
    meta = {"width": w, "height": h, "origin": [ox, oy], "pad": PAD,
            "draw_order_back_to_front": [s["index"] for s in order],
            "slots": sorted(info["slots"], key=lambda s: s["index"]), "bones": info["bones"]}
    (out / "info.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def extract_set(page, assets: Path, base: str, entry: dict, out_root: Path, frames: int = 0) -> dict:
    files = normal_files(assets, entry)
    load = page.evaluate("o => rigLoad(o)", files)
    out = out_root / f"{safe_name(entry['dir'])}__normal"
    out.mkdir(parents=True, exist_ok=True)
    (out / "skeleton.json").write_text(page.evaluate("() => rigSkeletonJson()"), encoding="utf-8")
    result = {"set": base, "dir": entry["dir"], "source": files,
              "animations": [a["name"] for a in load["animations"]], "poses": {}}

    # 기본 자세: renderer.js 와 같은 방법으로 캔버스와 원점을 정함
    b = page.evaluate("() => rigPose(null, 0)")
    if b["width"] > 0 and b["height"] > 0:
        w = int(np.ceil(b["width"])) + PAD * 2
        h = int(np.ceil(b["height"])) + PAD * 2
        ox, oy = round(-b["x"] + PAD), round(-b["y"] + PAD)
        m = extract_pose(page, out / "setup", (w, h, ox, oy))
        result["poses"]["setup"] = {"slots_drawn": sum(1 for s in m["slots"] if s["file"])}

    # wait 0초: data/rendered 와 같은 캔버스·원점으로 (비교용)
    if "wait" in result["animations"]:
        rmeta = json.loads((assets / "data" / "rendered" / entry["dir"] / "normal" / "meta.json")
                           .read_text(encoding="utf-8"))
        canvas = (rmeta["width"], rmeta["height"], *rmeta["origin"])
        page.evaluate("() => rigPose('wait', 0)")
        m = extract_pose(page, out / "wait0", canvas)
        result["poses"]["wait0"] = {"slots_drawn": sum(1 for s in m["slots"] if s["file"]),
                                    "rendered": f"data/rendered/{entry['dir']}/normal/wait/0000.png"}
        # 원본 렌더 프레임과 비교 (다르면 원본 렌더러 순서로 다시 그린 full_replay.png 도)
        ref = compare_reference(page, out / "wait0", assets / result["poses"]["wait0"]["rendered"], "wait", 0,
                                canvas, rmeta["fps"])
        if "replay" in ref:
            skel = json.loads((out / "skeleton.json").read_text(encoding="utf-8"))
            ref["aliased"] = aliased_attachments(skel, {s["name"]: s["attachment"] for s in m["slots"] if s["file"]})
            result["poses"]["wait0"].update(replay=ref["replay"], aliased=ref["aliased"])
        result["poses"]["wait0"]["max_diff"] = ref["max_diff"]
    # 애니메이션 자세 (학습용): rendered 와 같은 캔버스·원점·fps 격자, 원본 렌더 프레임과 비교
    if frames:
        rdir = assets / "data" / "rendered" / entry["dir"] / "normal"
        rmeta = json.loads((rdir / "meta.json").read_text(encoding="utf-8"))
        canvas = (rmeta["width"], rmeta["height"], *rmeta["origin"])
        fps = rmeta["fps"]
        result["frames"] = []
        for anim, i in pick_frames(base, load["animations"], frames, fps):
            t = i / fps
            fdir = out / "frames" / f"{safe_name(anim)}_{i:04d}"
            page.evaluate("a => rigPose(a[0], a[1])", [anim, t])
            extract_pose(page, fdir, canvas, save_slots=False)
            ref = rdir / rendered_dirname(anim) / f"{i:04d}.png"
            rec = {"anim": anim, "frame": i, "t": t, "dir": str(fdir.relative_to(out)).replace("\\", "/")}
            if ref.is_file():
                rec["reference"] = compare_reference(page, fdir, ref, anim, t, canvas, fps)
                rec["reference"]["rendered"] = str(ref.relative_to(assets)).replace("\\", "/")
            result["frames"].append(rec)
    (out / "extract.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--assets", help="get-game-asset 폴더 (기본 I2L_ASSETS)")
    ap.add_argument("--out", help="만든 데이터를 둘 폴더 (기본 I2L_RIGDATA, 저장소 밖)")
    ap.add_argument("--only", nargs="*", help="이 세트만")
    ap.add_argument("--pick", type=int, help="렌더링된 세트 중 무작위 N개")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--include", nargs="*", default=[], help="--pick 에 더할 세트 (형식 확인용)")
    ap.add_argument("--all", action="store_true", help="렌더링된 모든 세트 (<out>/gfl/exclude.json 은 뺌)")
    ap.add_argument("--shard", default="0/1", help="i/n: 세트 목록을 n 개로 나눈 것 중 i 번째만")
    ap.add_argument("--frames", type=int, default=0, help="애니메이션 자세 k 개 더 (학습용)")
    ap.add_argument("--redo", action="store_true", help="이미 끝난 세트도 다시")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()

    assets = env_path("I2L_ASSETS", args.assets).resolve()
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
    elif args.pick:
        names = sorted(random.Random(args.seed).sample(sorted(cands), args.pick)) + args.include
    else:
        raise SystemExit("--only, --all 또는 --pick 을 주세요")
    si, sn = (int(x) for x in args.shard.split("/"))
    names = names[si::sn]
    missing = [n for n in names if n not in cands]
    if missing:
        raise SystemExit(f"렌더링된 세트에 없음: {missing}")
    out_root.mkdir(parents=True, exist_ok=True)
    if args.pick:
        (out_root / "selection.json").write_text(json.dumps(
            {"pick": args.pick, "seed": args.seed, "include": args.include, "sets": names},
            ensure_ascii=False, indent=1), encoding="utf-8")

    from playwright.sync_api import sync_playwright
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(assets)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/render/renderer.html"
    js = (HERE / "gfl_extract.js").read_text(encoding="utf-8")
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
            done_p = out_root / f"{safe_name(cands[n]['dir'])}__normal" / "extract.json"
            if done_p.is_file() and not args.redo:
                prev = json.loads(done_p.read_text(encoding="utf-8"))
                if len(prev.get("frames", [])) >= args.frames:
                    continue
            try:
                r = extract_set(page, assets, n, cands[n], out_root, args.frames)
                print(f"{n}: " + ", ".join(f"{k} {v['slots_drawn']}슬롯" for k, v in r["poses"].items()), flush=True)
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
