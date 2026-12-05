"""gfl_extract.py 결과 검증 + 한국어 확인 이미지.

검사 (모두 통과해야 PASS, 하나라도 실패하면 종료 코드 1):
  1. 렌더 일치: wait0/full.png 가 get-game-asset 의 data/rendered/.../wait/0000.png 와 같은가
     (채널 차이 최대 <= MAX_DIFF). 다르면서 같은 아틀라스 조각을 다른 변환으로 쓰는 첨부물이 보일 때는
     원본 렌더러 순서로 다시 그린 full_replay.png 가 같아야 통과 (차이 = 원본 렌더러의 스프라이트 캐시)
  2. 슬롯 합성: 슬롯별 그림을 그리는 순서대로 쌓으면 full.png 와 같은가 (PSNR >= MIN_PSNR dB)
  3. 라벨 덮음: full 알파 >= 128 인 픽셀 중 라벨이 없는(0) 비율 <= MAX_UNLABELED
  4. 뼈 좌표: region 첨부물의 중심(뼈 변환으로 계산)이 그 슬롯 그림의 범위(+2px) 안에 있는가

사용법:
  python tools/rigdata/gfl_check.py                 # <I2L_RIGDATA>/gfl 의 모든 세트
  python tools/rigdata/gfl_check.py --only 6P62
출력: <I2L_RIGDATA>/gfl/_check/<세트>.png, sheet_<n>.png, report.json
"""
from __future__ import annotations

import argparse
import colorsys
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import blend_name, composite, env_path, psnr, region_center, set_dirs, set_title  # noqa: E402

MAX_DIFF = 2
MIN_PSNR = 40.0
MAX_UNLABELED = 0.005
FONT = "C:/Windows/Fonts/malgun.ttf"


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def load(p: Path) -> np.ndarray:
    return np.asarray(Image.open(p).convert("RGBA"))


def render_diff(a: np.ndarray, b: np.ndarray) -> dict:
    if a.shape != b.shape:
        return {"ok": False, "why": f"크기 다름 {a.shape} vs {b.shape}"}
    d = np.abs(a.astype(int) - b.astype(int))
    return {"ok": int(d.max()) <= MAX_DIFF, "max_diff": int(d.max()), "diff_pixels": int((d.max(axis=2) > 0).sum())}


def check_pose(pdir: Path, rendered: Path | None, pose_meta: dict) -> dict:
    info = json.loads((pdir / "info.json").read_text(encoding="utf-8"))
    full = load(pdir / "full.png")
    r: dict = {}
    if rendered is not None:
        ref = load(rendered)
        # 슬롯을 숨기고 그린 자세(학습용, 예: 무기 뺌)는 숨기기 전 그림으로 원본과 비교
        orig = load(pdir / "full_orig.png") if (pdir / "full_orig.png").is_file() else full
        r["render"] = render_diff(orig, ref)
        if not r["render"]["ok"] and pose_meta.get("replay"):
            rep = render_diff(load(pdir / pose_meta["replay"]), ref)
            r["render"]["replay"] = rep
            r["render"]["aliased"] = sorted({f"{a['slot']}:{a['attachment']}" for a in pose_meta.get("aliased", [])})
            r["render"]["ok"] = rep["ok"]
    slots = {s["index"]: s for s in info["slots"]}
    order = [slots[i] for i in info["draw_order_back_to_front"] if slots[i]["file"]]
    if order:
        comp = composite([load(pdir / s["file"]) for s in order], [s["blend"] for s in order])
        blends = sorted({blend_name(s["blend"]) for s in order})
        r["composite"] = {"psnr": round(psnr(comp, full), 2), "blends": blends}
        r["composite"]["ok"] = r["composite"]["psnr"] >= MIN_PSNR
    else:
        r["composite"] = {"ok": False, "why": "그린 슬롯 없음"}
    labels = np.asarray(Image.open(pdir / "labels.png")).astype(np.int64)
    solid = full[..., 3] >= 128
    un = float(((labels == 0) & solid).sum() / max(1, solid.sum()))
    r["labels"] = {"ok": un <= MAX_UNLABELED, "unlabeled": round(un, 5)}
    bones = {b["name"]: b for b in info["bones"]}
    bad, n = [], 0
    for s in order:
        if s["type"] != "region" or "region" not in s:
            continue
        n += 1
        cx, cy = region_center(bones[s["bone"]], s["region"], info["origin"])
        ys, xs = np.nonzero(load(pdir / s["file"])[..., 3])
        if not (xs.min() - 2 <= cx <= xs.max() + 2 and ys.min() - 2 <= cy <= ys.max() + 2):
            bad.append(s["name"])
    r["bones"] = {"ok": not bad, "region_slots": n, "outside": bad}
    r["ok"] = all(v["ok"] for v in r.values() if isinstance(v, dict))
    return r


def check_frame(fdir: Path, rendered: Path, rec: dict) -> dict:
    """애니메이션 프레임: 렌더 일치(원본 렌더 프레임, 다르면 full_replay.png) + 라벨 덮음. 슬롯별 그림은 저장 안 해서 합성·뼈는 없음."""
    full = load(fdir / "full.png")
    orig = load(fdir / "full_orig.png") if (fdir / "full_orig.png").is_file() else full
    r = {"render": render_diff(orig, load(rendered))}
    if not r["render"]["ok"] and rec.get("replay"):
        rep = render_diff(load(fdir / rec["replay"]), load(rendered))
        r["render"]["replay"] = rep
        r["render"]["aliased"] = []
        r["render"]["ok"] = rep["ok"]
    labels = np.asarray(Image.open(fdir / "labels.png")).astype(np.int64)
    solid = full[..., 3] >= 128
    un = float(((labels == 0) & solid).sum() / max(1, solid.sum()))
    r["labels"] = {"ok": un <= MAX_UNLABELED, "unlabeled": round(un, 5)}
    r["ok"] = all(v["ok"] for v in r.values() if isinstance(v, dict))
    return r


def palette(n: int) -> list[tuple[int, int, int]]:
    return [tuple(int(c * 255) for c in colorsys.hsv_to_rgb((i * 0.618) % 1, 0.65, 0.95)) for i in range(n)]


def on_checker(img: np.ndarray) -> Image.Image:
    h, w = img.shape[:2]
    yy, xx = np.mgrid[:h, :w]
    bg = np.where(((yy // 8 + xx // 8) % 2)[..., None] == 0, 235, 205).astype(np.uint8).repeat(3, 2)
    a = img[..., 3:4] / 255.0
    return Image.fromarray((img[..., :3] * a + bg * (1 - a)).astype(np.uint8))


def set_image(sdir: Path, pose: str, res: dict, scale: int) -> Image.Image:
    pdir = sdir / pose
    info = json.loads((pdir / "info.json").read_text(encoding="utf-8"))
    full = load(pdir / "full.png")
    h, w = full.shape[:2]
    labels = np.asarray(Image.open(pdir / "labels.png")).astype(np.int64)
    pal = np.array([(0, 0, 0)] + palette(len(info["slots"])), np.uint8)
    lab = pal[labels]
    lab_img = Image.fromarray(np.where((labels > 0)[..., None], lab, 250).astype(np.uint8))
    bone_img = on_checker(full).convert("RGB")
    bone_img = Image.blend(bone_img, Image.new("RGB", bone_img.size, (255, 255, 255)), 0.45)
    panels = [on_checker(full), lab_img, bone_img]
    panels = [p.resize((w * scale, h * scale), Image.NEAREST) for p in panels]
    d = ImageDraw.Draw(panels[2])
    bones = {b["name"]: b for b in info["bones"]}
    for b in info["bones"]:
        x, y = b["img"][0] * scale, b["img"][1] * scale
        if b["parent"]:
            p = bones[b["parent"]]["img"]
            d.line([(p[0] * scale, p[1] * scale), (x, y)], fill=(40, 90, 220), width=2)
    for b in info["bones"]:
        x, y = b["img"][0] * scale, b["img"][1] * scale
        d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=(220, 30, 30))
    ox, oy = info["origin"]
    d.line([(ox * scale - 8, oy * scale), (ox * scale + 8, oy * scale)], fill=(0, 160, 0), width=2)
    d.line([(ox * scale, oy * scale - 8), (ox * scale, oy * scale + 8)], fill=(0, 160, 0), width=2)

    head = 54
    sheet = Image.new("RGB", (w * scale * 3 + 40, h * scale + head + 26), "white")
    dd = ImageDraw.Draw(sheet)
    title = f"{set_title(sdir)}  [{ '기본 자세' if pose == 'setup' else 'wait 0초'}]"
    dd.text((10, 6), title, fill="black", font=font(20))
    dd.text((10, 32), summary_line(res), fill=(0, 120, 0) if res["ok"] else (200, 0, 0), font=font(14))
    for i, (p, cap) in enumerate(zip(panels, ["전체 그림", "슬롯 라벨 (가장 많이 보이는 슬롯)", "뼈 (빨강 = 관절, 초록 + = 원점)"])):
        x = 10 + i * (w * scale + 10)
        sheet.paste(p, (x, head))
        dd.text((x, head + h * scale + 4), cap, fill="black", font=font(13))
    return sheet


def summary_line(r: dict) -> str:
    parts = ["통과" if r["ok"] else "실패"]
    if "render" in r:
        parts.append(f"렌더 일치 최대차 {r['render'].get('max_diff', '-')}")
        if "replay" in r["render"]:
            parts.append(f"(원본 순서로 다시 그리면 최대차 {r['render']['replay'].get('max_diff', '-')}: "
                         f"원본 렌더러 캐시 차이 {', '.join(r['render']['aliased']) or '-'})")
    parts.append(f"합성 PSNR {r['composite'].get('psnr', '-')}dB")
    parts.append(f"라벨 없음 {r['labels']['unlabeled'] * 100:.2f}%")
    parts.append(f"뼈 {r['bones']['region_slots'] - len(r['bones']['outside'])}/{r['bones']['region_slots']}")
    return " · ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--assets", help="get-game-asset 폴더 (기본 I2L_ASSETS)")
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--scale", type=int, default=2)
    ap.add_argument("--no-images", action="store_true", help="확인 그림 없이 숫자만 (전체 세트용)")
    args = ap.parse_args()
    assets = env_path("I2L_ASSETS", args.assets)
    root = env_path("I2L_RIGDATA", args.out) / "gfl"
    sets = set_dirs(root)
    if args.only:
        sets = [p for p in sets if set_title(p) in {s.replace(" ", "_") for s in args.only}
                or json.loads((p / "extract.json").read_text(encoding="utf-8"))["set"] in args.only]
    cdir = root / "_check"
    cdir.mkdir(exist_ok=True)
    report, imgs = {}, []
    for sdir in sets:
        ex = json.loads((sdir / "extract.json").read_text(encoding="utf-8"))
        report[ex["set"]] = {}
        for pose in ex["poses"]:
            rendered = assets / ex["poses"][pose]["rendered"] if pose == "wait0" else None
            res = check_pose(sdir / pose, rendered, ex["poses"][pose])
            report[ex["set"]][pose] = res
            print(f"{ex['set']:<24} {pose:<6} {summary_line(res)}"
                  + ("" if res["ok"] else f"  {json.dumps({k: v for k, v in res.items() if isinstance(v, dict) and not v['ok']}, ensure_ascii=False)}"))
            if args.no_images:
                continue
            img = set_image(sdir, pose, res, args.scale)
            img.save(cdir / f"{sdir.name}_{pose}.png")
            if pose == "wait0":
                imgs.append(img)
        for fr in ex.get("frames", []):  # 애니메이션 프레임 (원본 렌더 프레임이 있을 때)
            ref = fr.get("reference")
            if not ref:
                continue
            res = check_frame(sdir / fr["dir"], assets / ref["rendered"], ref)
            report[ex["set"]][fr["dir"]] = res
            if not res["ok"]:
                print(f"{ex['set']:<24} {fr['dir']} 실패  {json.dumps({k: v for k, v in res.items() if isinstance(v, dict) and not v['ok']}, ensure_ascii=False)}")
    # 묶음 시트 (세트 5개씩 세로로)
    for k in range(0, len(imgs), 5):
        part = imgs[k:k + 5]
        sh = Image.new("RGB", (max(i.width for i in part), sum(i.height for i in part)), "white")
        y = 0
        for i in part:
            sh.paste(i, (0, y))
            y += i.height
        sh.save(cdir / f"sheet_{k // 5 + 1}.png")
    ok = all(r["ok"] for s in report.values() for r in s.values())
    n = sum(len(s) for s in report.values())
    bad = sum(1 for s in report.values() for r in s.values() if not r["ok"])
    (cdir / "report.json").write_text(json.dumps({"pass": ok, "checked": n, "failed": bad,
                                                   "thresholds": {"max_diff": MAX_DIFF, "min_psnr": MIN_PSNR,
                                                                  "max_unlabeled": MAX_UNLABELED},
                                                   "sets": report}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{'PASS' if ok else 'FAIL'}: 검사 {n}개 중 실패 {bad}개 → {cdir}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
