"""학습한 마스크 + 관절 모델 평가 (결정론적: 같은 가중치면 같은 숫자).

1. 소녀전선 검증 세트(학습에 안 쓴 캐릭터): mIoU, PCK@0.05 (train_rigmodel.evaluate 와 같음)
2. 우리 캐릭터 (진짜 목표): 손으로 만든 레이어로 정답 라벨을 만들어 비교
   - 미쿠 v2 (examples/miku/final_v2, 45레이어): 세부 라벨 mIoU + 큰 묶음 mIoU + 관절(rig.json 테스트 뼈) 오차
   - 테토 v2 (webui_projects/teto_chibi_sprite/final_v2, 있을 때만): 세부 라벨 + 큰 묶음 mIoU + 관절 오차.
     테토 손은 레이어가 없어서 미쿠 손을 옮겨 와 하박에서 나눠요 (eval_gt.py, eval_gt.json).
   손목 정답은 eval_gt.json (미쿠 = 손·하박 레이어 접점, 테토 = 미쿠에서 옮김).
   보이는 픽셀의 주인 = 앞 → 뒤로 쌓았을 때 가장 많이 보이는 레이어 (rigcommon.label_map)
큰 묶음: 앞머리(앞·옆머리) / 뒷머리(뒷머리·트윈테일) / 얼굴(얼굴·눈·입) / 모자 / 몸통 / 팔 l / 팔 r / 다리 l / 다리 r

사용법:
  python tools/rigdata/eval_rigmodel.py --name v1
출력: <I2L_RIGDATA>/models/<name>/eval/ (eval.json, miku.png, teto.png, gfl_val.png)
"""
from __future__ import annotations

import argparse
import colorsys
import json
import re
import sys
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont
from torch.utils.data import DataLoader

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import env_path, label_map  # noqa: E402
from eval_gt import teto_hand_mask  # noqa: E402
from rigmodel import RigNet, flip_tables, predict  # noqa: E402
from train_rigmodel import RigData, evaluate  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FONT = "C:/Windows/Fonts/malgun.ttf"
COARSE = {
    "앞머리": ["front_hair", "side_hair"], "뒷머리": ["back_hair", "tail_hair"],
    "얼굴": ["face", "eye_l", "eye_r", "eyes_both", "mouth"], "모자": ["headwear"], "몸통": ["torso"],
    "팔 l": ["arm_upper_l", "arm_lower_l", "hand_l"], "팔 r": ["arm_upper_r", "arm_lower_r", "hand_r"],
    "다리 l": ["leg_upper_l", "leg_lower_l"], "다리 r": ["leg_upper_r", "leg_lower_r"],
}
# 우리 레이어 이름 → 라벨 (정규식, 위에서부터)
LAYER_RULES = [
    (r"(cloth_)?upper(arm)?_?([lr])|cloth_upper_([lr])", "arm_upper_{s}"),
    (r"(cloth_lower|forearm)_([lr])(_joint_line)?", "arm_lower_{s}"),
    (r"hand_([lr])", "hand_{s}"), (r"thigh_([lr])", "leg_upper_{s}"),
    (r"shin_([lr])(_joint_line)?", "leg_lower_{s}"),
    (r"(eyelash|irides|eyewhite|eyebrow)(_\d+)?[_-]([lr])", "eye_{s}"),
    (r"front_hair.*", "front_hair"), (r"tail_.*", "tail_hair"), (r"back_center|back_hair.*", "back_hair"),
    (r"mouth.*", "mouth"), (r"face.*", "face"), (r"headwear.*", "headwear"),
    (r"(topwear|bottomwear|neck).*", "torso"),
    (r"handwear-([lr])", "ARM_{s}"), (r"legwear-([lr])", "LEG_{s}"),  # v1: 팔·다리 한 장 → 큰 묶음에서만
]


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def layer_label(name: str) -> str | None:
    n = re.sub(r"^\d+_", "", Path(name).stem).replace(" ", "_")
    for pat, lab in LAYER_RULES:
        m = re.fullmatch(pat, n)
        if m:
            side = next((g for g in m.groups() if g in ("l", "r")), "")
            return lab.replace("{s}", side)
    return None


def gt_from_layers(layer_dir: Path) -> tuple[np.ndarray, list[str], np.ndarray]:
    """레이어(파일 이름 번호 = 앞 → 뒤) → (합성 RGBA, 픽셀별 라벨 이름 배열 인덱스, 라벨 이름 목록)."""
    files = sorted(layer_dir.glob("*.png"))
    imgs = [np.asarray(Image.open(f).convert("RGBA")) for f in files]
    labs = [layer_label(f.name) for f in files]
    back_to_front = list(range(len(files)))[::-1]
    lm = label_map([imgs[k][..., 3] for k in back_to_front])  # 1부터, 뒤 → 앞 순서 번호
    names = ["background"] + [labs[k] or "?" for k in back_to_front]
    comp = np.zeros_like(imgs[0], np.float64)
    for k in back_to_front:
        a = imgs[k][..., 3:4] / 255.0
        comp[..., :3] = imgs[k][..., :3] * a + comp[..., :3] * (1 - a)
        comp[..., 3:4] = 255 * (a + comp[..., 3:4] / 255 * (1 - a))
    return comp.astype(np.uint8), names, lm


def coarse_of(label: str) -> str | None:
    if label.startswith("ARM_"):
        return "팔 " + label[-1]
    if label.startswith("LEG_"):
        return "다리 " + label[-1]
    for k, v in COARSE.items():
        if label in v:
            return k
    return None


def miou(pred: np.ndarray, gt: np.ndarray, names: list[str]) -> dict:
    """pred, gt: 같은 이름 목록(names)의 번호 배열, -1 = 무시. 배경(0) 제외 클래스 평균."""
    out = {}
    m = gt >= 0
    for c in range(1, len(names)):
        g, p = (gt == c) & m, (pred == c) & m
        u = (g | p).sum()
        if g.sum() > 0:
            out[names[c]] = round(float((g & p).sum() / u), 4)
    return {"miou": round(float(np.mean(list(out.values()))), 4) if out else None, "per_class": out}


def palette(n):
    return np.array([(245, 245, 245)] + [tuple(int(c * 255) for c in colorsys.hsv_to_rgb((i * 0.618) % 1, 0.65, 0.92))
                                         for i in range(n)], np.uint8)


def panel(rgba, cls, pal, joints=None, gt_joints=None, title=""):
    a = rgba[..., 3:4] / 255.0
    base = (rgba[..., :3] * a + 255 * (1 - a)).astype(np.uint8)
    over = (base * 0.35 + pal[cls] * 0.65).astype(np.uint8)
    over[cls == 0] = base[cls == 0]
    im = Image.fromarray(over)
    d = ImageDraw.Draw(im)
    r = max(3, im.width // 150)
    if gt_joints:
        for x, y in gt_joints:
            d.rectangle([x - r, y - r, x + r, y + r], outline=(0, 0, 0), width=2)
    if joints is not None:
        for x, y, _ in joints:
            d.ellipse([x - r, y - r, x + r, y + r], fill=(220, 20, 20), outline="white")
    d.text((6, 4), title, fill="black", font=font(max(14, im.width // 40)))
    return im


def legend(names: list[str], pal: np.ndarray, width: int) -> Image.Image:
    rows = (len(names) - 1 + 5) // 6
    im = Image.new("RGB", (width, rows * 22 + 8), "white")
    d = ImageDraw.Draw(im)
    for i, n in enumerate(names[1:]):
        x, y = (i % 6) * (width // 6) + 6, (i // 6) * 22 + 4
        d.rectangle([x, y + 3, x + 14, y + 17], fill=tuple(int(v) for v in pal[i + 1]))
        d.text((x + 18, y + 2), n, fill="black", font=font(13))
    return im


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--name", default="v1")
    ap.add_argument("--ckpt", default="best.pt")
    ap.add_argument("--val-data", help="소녀전선 검증에 쓸 다른 데이터 폴더(I2L_RIGDATA 처럼). 기본은 이 모델의 데이터")
    ap.add_argument("--val-index", help="그 데이터의 _dataset/ 안 목록 파일. 기본은 모델 config 의 index")
    ap.add_argument("--tag", default="", help="결과를 eval<_tag>/ 에 (다른 검증 데이터로 채점할 때)")
    ap.add_argument("--ensemble", nargs="*", default=[], help="같이 평균 낼 다른 모델 폴더 (models/<이름> 또는 전체 경로). "
                    "결과는 --name 으로 정한 새 폴더에 (config 는 첫 모델 것)")
    args = ap.parse_args()
    base = env_path("I2L_RIGDATA", args.out)
    mdir = base / "models" / args.name
    srcs = [Path(e) if Path(e).is_absolute() else base / "models" / e for e in args.ensemble] or [mdir]
    cfg = json.loads((srcs[0] / "config.json").read_text(encoding="utf-8"))
    classes, jnames = cfg["classes"], cfg["joints"]
    models = []
    for src in srcs:
        c = json.loads((src / "config.json").read_text(encoding="utf-8"))
        assert c["classes"] == classes and c["joints"] == jnames, f"{src}: 클래스·관절이 다름"
        m = RigNet(len(classes), len(jnames), c["backbone"], pretrained=False).cuda()
        m.load_state_dict(torch.load(src / args.ckpt, map_location="cuda"))
        models.append(m.eval())
    mdir.mkdir(parents=True, exist_ok=True)
    if args.ensemble:
        (mdir / "ensemble.json").write_text(json.dumps({"models": [str(s) for s in srcs], "ckpt": args.ckpt},
                                                       ensure_ascii=False, indent=1), encoding="utf-8")
    fc, fj = flip_tables(classes, jnames)
    edir = mdir / f"eval{'_' + args.tag if args.tag else ''}"
    edir.mkdir(exist_ok=True)
    pal = palette(len(classes))
    report = {"model": args.name, "ckpt": args.ckpt, "ensemble": [str(s) for s in srcs] if args.ensemble else None}

    # 1. 소녀전선 검증 세트
    root = (Path(args.val_data) if args.val_data else base) / "gfl"
    index_name = args.val_index or cfg.get("index", "index.json")
    index = json.loads((root / "_dataset" / index_name).read_text(encoding="utf-8"))
    report["gfl_val_source"] = {"data": str(root), "index": index_name}
    va = RigData(root, index, "val", False)
    ev = evaluate(models, DataLoader(va, batch_size=12, num_workers=4), len(classes), "cuda")
    report["gfl_val"] = {"miou": round(ev["miou"], 4), "pck05": round(ev["pck05"], 4), "images": len(va),
                         "iou": dict(zip(classes, ev["iou"]))}
    picks = [it for it in va.items if it["dir"].endswith("/wait0")][:8]
    tiles = []
    for it in picks:
        d = root / it["dir"]
        rgba = np.asarray(Image.open(d / "full.png").convert("RGBA"))
        gt = np.array(it["lut"], np.uint8)[np.asarray(Image.open(d / "labels.png")).astype(np.int64)]
        gt = np.where(gt == 255, 0, gt)
        cls, jp = predict(models, rgba, fc, fj)
        sc = 2
        a = panel(rgba, gt, pal, None, [tuple(p) for p in it["joints"]], "정답")
        b = panel(rgba, cls, pal, jp, None, "예측")
        t = Image.new("RGB", (a.width * 2, a.height), "white")
        t.paste(a, (0, 0))
        t.paste(b, (a.width, 0))
        tiles.append(t.resize((t.width * sc, t.height * sc), Image.NEAREST))
    if tiles:
        W = max(t.width for t in tiles)
        rows_h = [max(t.height for t in tiles[i:i + 2]) for i in range(0, len(tiles), 2)]
        sheet = Image.new("RGB", (W * 2, sum(rows_h) + 80), "white")
        y = 0
        for i in range(0, len(tiles), 2):
            for j, t in enumerate(tiles[i:i + 2]):
                sheet.paste(t, (j * W, y))
            y += max(t.height for t in tiles[i:i + 2])
        sheet.paste(legend(classes, pal, sheet.width), (0, y))
        sheet.save(edir / "gfl_val.png")

    # 2. 우리 캐릭터
    coarse_names = ["background"] + list(COARSE)
    teto = REPO / "webui_projects/teto_chibi_sprite/final_v2"
    egt_p = Path(__file__).resolve().parent / "eval_gt.json"
    egt = json.loads(egt_p.read_text(encoding="utf-8")) if egt_p.is_file() else None
    for key, layer_dir, rig, merge in [
            ("miku_v2", REPO / "examples/miku/final_v2/layers", REPO / "examples/miku/final_v2/rig.json", {}),
            ("teto_v2", teto / "layers", teto / "rig.json", {})]:
        if not layer_dir.is_dir():
            continue
        comp, names, lm = gt_from_layers(layer_dir)
        cls, jp = predict(models, comp, fc, fj)
        cls_eval = np.array([classes.index(merge.get(c, c)) for c in classes])[cls] if merge else cls
        # 세부 라벨 (v2 처럼 레이어가 우리 라벨로 바로 바뀔 때만)
        gt_fine = np.array([classes.index(n) if n in classes else (0 if n == "background" else -1) for n in names])[lm]
        if key == "teto_v2" and egt:  # 테토 손: 미쿠 손을 옮겨 와 하박에서 나눔 (eval_gt.py)
            for sd in "lr":
                hm = teto_hand_mask(egt, sd)
                gt_fine[(gt_fine == classes.index(f"arm_lower_{sd}")) & hm] = classes.index(f"hand_{sd}")
        rec = {}
        if not any(n.startswith(("ARM_", "LEG_")) for n in names):
            rec["fine"] = miou(cls_eval.astype(np.int64), gt_fine, classes)
            if merge:
                rec["fine"]["merged"] = merge
        to_c = np.array([coarse_names.index(coarse_of(n)) if coarse_of(n) else (0 if n == "background" else -1)
                         for n in names])
        gt_c = to_c[lm]
        pc_map = np.array([coarse_names.index(coarse_of(c)) if coarse_of(c) else -1 for c in classes])
        pc_map[0] = 0
        pred_c = pc_map[cls]
        pred_c = np.where(pred_c < 0, 0, pred_c)  # 소품·무기 예측 = 큰 묶음에 없음 → 배경 취급
        rec["coarse"] = miou(pred_c, gt_c, coarse_names)
        gt_j = None
        if rig is not None:
            bones = json.loads(rig.read_text(encoding="utf-8"))["bones"]
            pairs = {"shoulder_l": "upperarm_l", "shoulder_r": "upperarm_r", "elbow_l": "forearm_l",
                     "elbow_r": "forearm_r", "leg_l": "thigh_l", "leg_r": "thigh_r", "knee_l": "shin_l",
                     "knee_r": "shin_r", "hip": "body", "head": "head"}
            ys, xs = np.nonzero(comp[..., 3] > 10)
            side = max(xs.max() - xs.min(), ys.max() - ys.min())
            gtp = {j: bones[b]["pivot"] for j, b in pairs.items()}
            if egt and key in egt:  # 손목 (eval_gt.py: 미쿠 = 손·하박 접점, 테토 = 미쿠에서 옮김)
                gtp.update(egt[key]["wrist"])
            errs = {j: round(float(np.linalg.norm(jp[jnames.index(j), :2] - np.array(p))) / side, 4)
                    for j, p in gtp.items()}
            limb = [errs[j] for j in gtp if j not in ("hip", "head")]
            rec["joints"] = {"error_over_box": errs, "pck05_limbs": round(float(np.mean([e <= 0.05 for e in limb])), 4),
                             "limbs": [j for j in gtp if j not in ("hip", "head")],
                             "note": "hip 은 손으로 대충 정한 값, head 는 미쿠=목(얼굴 아래)·소녀전선=머리 회전 중심이라 뜻이 달라 참고만"}
            gt_j = [tuple(p) for p in gtp.values()]
        report[key] = rec
        gt_show = np.where(gt_fine < 0, 0, gt_fine)
        a = panel(comp, gt_show if "fine" in rec else np.zeros_like(cls), pal, None, gt_j,
                  "정답 (손으로 만든 레이어)" if "fine" in rec else "입력")
        b = panel(comp, cls, pal, jp, None, "예측 (빨강 점 = 관절, 검은 네모 = 정답 관절)")
        t = Image.new("RGB", (a.width * 2, a.height), "white")
        t.paste(a, (0, 0))
        t.paste(b, (a.width, 0))
        lg = legend(classes, pal, t.width)
        out = Image.new("RGB", (t.width, t.height + lg.height), "white")
        out.paste(t, (0, 0))
        out.paste(lg, (0, t.height))
        out.save(edir / f"{key}.png")
    (edir / "eval.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: (v if not isinstance(v, dict) else {kk: (vv["miou"] if isinstance(vv, dict) and "miou" in vv else vv)
                                                              for kk, vv in v.items() if kk not in ("iou",)})
                      for k, v in report.items()}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
