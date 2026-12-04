"""이름 없는 레이어 분할 (class-agnostic): SAM2 를 게임 슬롯 마스크로 미세조정하고 평가.

게임 슬롯 하나 = 작가가 나눈 레이어 한 장. 이름표(라벨 대응표) 없이 "보이는 슬롯 영역"을 정답으로 써요.
- 학습: SAM2.1 small, 이미지 인코더는 고정(특징만 뽑음), 마스크 디코더만 학습.
  그림마다 슬롯을 여러 개 골라 슬롯 안쪽 점 하나 → 그 슬롯의 보이는 영역 (단일 마스크).
- 예측: 캐릭터 위 격자 점마다 마스크 → 점수·안정성으로 거르고 겹침 제거 (SAM2 자동 마스크 생성기).
- 평가 (같은 가중치면 같은 숫자):
  - 정답 레이어마다 가장 잘 맞는 예측 덩어리의 IoU → 평균(재현 품질), IoU ≥ 0.5 / 0.75 비율
  - 예측 덩어리마다 가장 잘 맞는 정답 IoU 평균(정밀 품질), 예측 덩어리 수
  - 미쿠 v2 · 테토 v2: 레이어를 리깅 단위로 묶어 정답으로 (LAYER_GROUPS). 소녀전선 검증 그림 일부.

사용법:
  python tools/rigdata/layer_seg.py train --name sam_s --index index_wait_tail.json --epochs 2
  python tools/rigdata/layer_seg.py eval --name sam_s              # 미세조정한 디코더
  python tools/rigdata/layer_seg.py eval --name base_s --base       # 미세조정 없는 SAM2 small (기준선)
출력: <I2L_RIGDATA>/models/<이름>/ (decoder.pt, log.jsonl, eval/)
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import binary_erosion

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import env_path, label_map  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FONT = "C:/Windows/Fonts/malgun.ttf"
MODEL_IDS = {"small": "facebook/sam2.1-hiera-small", "large": "facebook/sam2.1-hiera-large",
             "tiny": "facebook/sam2.1-hiera-tiny"}
MIN_PIXELS = 40      # 학습에 쓰는 슬롯의 최소 보이는 픽셀
GT_MIN_PIXELS = 200  # 평가 정답 레이어의 최소 보이는 픽셀 (원본 크기 기준)
# 우리 레이어 이름 → 리깅 단위 묶음 (정규식, 위에서부터). 없으면 레이어 이름 그대로 한 묶음.
LAYER_GROUPS = [
    (r"(cloth_)?upper(arm)?_([lr])", "upperarm_{s}"), (r"cloth_upper_([lr])", "upperarm_{s}"),
    (r"(cloth_lower|forearm)_([lr])(_joint_line)?", "forearm_{s}"), (r"hand_([lr])", "hand_{s}"),
    (r"thigh_([lr])", "thigh_{s}"), (r"shin_([lr])(_joint_line)?", "shin_{s}"),
    (r"(eyelash|irides|eyewhite|eyebrow)(_\d+)?[_-]([lr])", "eye_{s}"),
    (r"tail_(left|right|l|r)_.*", "tail_{s}"),
    (r"handwear-([lr])", "arm_{s}"), (r"legwear-([lr])", "leg_{s}"),
]


def group_of(layer_name: str) -> str:
    n = re.sub(r"^\d+_", "", Path(layer_name).stem).replace(" ", "_")
    for pat, g in LAYER_GROUPS:
        m = re.fullmatch(pat, n)
        if m:
            side = next((x for x in m.groups() if x in ("l", "r", "left", "right")), "")
            return g.replace("{s}", side[0] if side else "")
    return n


def gt_layers(layer_dir: Path, hand_split: dict | None = None) -> tuple[np.ndarray, list[str], np.ndarray]:
    """레이어 폴더(번호 = 앞 → 뒤) → (합성 RGBA, 묶음 이름 목록, 픽셀별 묶음 번호 지도(0 = 배경))."""
    files = sorted(layer_dir.glob("*.png"))
    imgs = [np.asarray(Image.open(f).convert("RGBA")) for f in files]
    btf = list(range(len(files)))[::-1]
    lm = label_map([imgs[k][..., 3] for k in btf])
    groups = sorted({group_of(f.name) for f in files})
    names = ["background"] + groups
    lut = np.array([0] + [names.index(group_of(files[k].name)) for k in btf])
    gmap = lut[lm]
    if hand_split:  # 테토: 손 레이어가 없어 하박에서 나눔 (eval_gt.py)
        for side, mask in hand_split.items():
            names.append(f"hand_{side}")
            gmap[(gmap == names.index(f"forearm_{side}")) & mask] = len(names) - 1
    comp = np.zeros_like(imgs[0], np.float64)
    for k in btf:
        a = imgs[k][..., 3:4] / 255.0
        comp[..., :3] = imgs[k][..., :3] * a + comp[..., :3] * (1 - a)
        comp[..., 3:4] = 255 * (a + comp[..., 3:4] / 255 * (1 - a))
    return comp.astype(np.uint8), names, gmap


def crop_square(rgba: np.ndarray, margin: float = 0.06) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """캐릭터 범위를 감싸는 정사각형으로 자르기 (밖은 투명). (자른 RGBA, (x0, y0, x1, y1))."""
    ys, xs = np.nonzero(rgba[..., 3] > 10)
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    side = int(max(xs.max() - xs.min(), ys.max() - ys.min()) * (1 + 2 * margin)) + 2
    x0, y0 = int(round(cx - side / 2)), int(round(cy - side / 2))
    out = np.zeros((side, side, 4), np.uint8)
    H, W = rgba.shape[:2]
    sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(W, x0 + side), min(H, y0 + side)
    out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = rgba[sy0:sy1, sx0:sx1]
    return out, (x0, y0, x0 + side, y0 + side)


def on_bg(rgba: np.ndarray, bg=(255, 255, 255)) -> np.ndarray:
    a = rgba[..., 3:4] / 255.0
    return (rgba[..., :3] * a + np.array(bg) * (1 - a)).astype(np.uint8)


def load_predictor(size: str = "small", decoder: Path | None = None):
    from sam2.sam2_image_predictor import SAM2ImagePredictor
    pred = SAM2ImagePredictor.from_pretrained(MODEL_IDS[size], device="cuda")
    if decoder is not None:
        pred.model.sam_mask_decoder.load_state_dict(torch.load(decoder, map_location="cuda"))
    pred.model.eval()
    return pred


def decode(pred, points_xy: np.ndarray) -> tuple[torch.Tensor, torch.Tensor]:
    """set_image 한 그림에 점 N개(그림 좌표) → (마스크 로짓 N×256×256, 예측 IoU N). 기울기 흐름."""
    m = pred.model
    pts = torch.as_tensor(points_xy, dtype=torch.float32, device="cuda")[:, None, :]
    pts = pred._transforms.transform_coords(pts, normalize=True, orig_hw=pred._orig_hw[0])
    labels = torch.ones(pts.shape[:2], dtype=torch.int, device="cuda")
    sparse, dense = m.sam_prompt_encoder(points=(pts, labels), boxes=None, masks=None)
    hr = [f[0].unsqueeze(0) for f in pred._features["high_res_feats"]]
    low, iou, _, _ = m.sam_mask_decoder(
        image_embeddings=pred._features["image_embed"][0].unsqueeze(0), image_pe=m.sam_prompt_encoder.get_dense_pe(),
        sparse_prompt_embeddings=sparse, dense_prompt_embeddings=dense, multimask_output=False,
        repeat_image=pts.shape[0] > 1, high_res_features=hr)
    return low[:, 0], iou[:, 0]


def sample_instances(slotmap: np.ndarray, k: int, rng: random.Random) -> list[tuple[np.ndarray, tuple[int, int]]]:
    """슬롯 번호 지도 → (보이는 영역, 안쪽 점) 최대 k 개. 작은 슬롯은 뺌."""
    ids = [i for i in np.unique(slotmap) if i > 0]
    rng.shuffle(ids)
    out = []
    for i in ids:
        m = slotmap == i
        if m.sum() < MIN_PIXELS:
            continue
        core = binary_erosion(m, iterations=2)
        ys, xs = np.nonzero(core if core.any() else m)
        j = rng.randrange(len(xs))
        out.append((m, (int(xs[j]), int(ys[j]))))
        if len(out) >= k:
            break
    return out


def train(args) -> int:
    base = env_path("I2L_RIGDATA", args.out)
    root = base / "gfl"
    index = json.loads((root / "_dataset" / args.index).read_text(encoding="utf-8"))
    items = [s for s in index["samples"] if s["split"] == "train"]
    odir = base / "models" / args.name
    odir.mkdir(parents=True, exist_ok=True)
    (odir / "config.json").write_text(json.dumps({**vars(args), "kind": "layer_seg", "model": MODEL_IDS[args.size]},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    torch.manual_seed(args.seed)
    rng = random.Random(args.seed)
    pred = load_predictor(args.size)
    dec = pred.model.sam_mask_decoder
    for p in pred.model.parameters():
        p.requires_grad_(False)
    for p in dec.parameters():
        p.requires_grad_(True)
    dec.train()
    opt = torch.optim.AdamW(dec.parameters(), lr=args.lr, weight_decay=1e-4)
    steps = args.epochs * len(items)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=steps, pct_start=0.05)
    log = open(odir / "log.jsonl", "a", encoding="utf-8")
    print(f"학습 그림 {len(items)}장 × {args.epochs}에포크, 그림마다 슬롯 {args.k}개", flush=True)
    step, t0, acc = 0, time.time(), []
    for ep in range(args.epochs):
        rng.shuffle(items)
        for it in items:
            d = root / it["dir"]
            rgba = np.asarray(Image.open(d / "full.png").convert("RGBA"))
            slots = np.asarray(Image.open(d / "labels.png")).astype(np.int64)
            rgba_c, (x0, y0, x1, y1) = crop_square(rgba)
            sm = np.zeros(rgba_c.shape[:2], np.int64)
            H, W = slots.shape
            sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
            sm[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = slots[sy0:sy1, sx0:sx1]
            sm[rgba_c[..., 3] < 128] = 0
            if rng.random() < 0.5:  # 좌우 반전
                rgba_c, sm = rgba_c[:, ::-1].copy(), sm[:, ::-1].copy()
            bg = tuple(rng.randint(0, 255) for _ in range(3)) if rng.random() < 0.5 else (255, 255, 255)
            inst = sample_instances(sm, args.k, rng)
            if not inst:
                continue
            with torch.no_grad():
                pred.set_image(on_bg(rgba_c, bg))
            with torch.autocast("cuda", dtype=torch.bfloat16):
                low, iou_p = decode(pred, np.array([p for _, p in inst]))
            logits = F.interpolate(low[:, None].float(), size=sm.shape, mode="bilinear", align_corners=False)[:, 0]
            gt = torch.as_tensor(np.stack([m for m, _ in inst]), dtype=torch.float32, device="cuda")
            bce = F.binary_cross_entropy_with_logits(logits, gt)
            prob = torch.sigmoid(logits)
            inter = (prob * gt).sum((1, 2))
            dice = 1 - (2 * inter + 1) / (prob.sum((1, 2)) + gt.sum((1, 2)) + 1)
            with torch.no_grad():
                hard = (logits > 0).float()
                true_iou = (hard * gt).sum((1, 2)) / ((hard + gt).clamp(max=1).sum((1, 2)) + 1e-6)
            loss = bce * 20 + dice.mean() + F.mse_loss(iou_p.float(), true_iou)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            sched.step()
            step += 1
            acc.append(float(true_iou.mean()))
            if step % 200 == 0:
                rec = {"step": step, "epoch": ep + 1, "train_iou": round(float(np.mean(acc)), 4),
                       "sec": round(time.time() - t0)}
                acc = []
                print(json.dumps(rec), flush=True)
                log.write(json.dumps(rec) + "\n")
                log.flush()
        torch.save(dec.state_dict(), odir / "decoder.pt")
    return 0


@torch.no_grad()
def auto_layers(pred, rgba: np.ndarray, points_per_side: int = 32, min_area: int = 60) -> list[np.ndarray]:
    """그림 → 레이어 덩어리 목록(원본 크기 bool 마스크). 미세조정한 디코더는 단일 마스크로 학습해서 multimask 를 끔."""
    from sam2.automatic_mask_generator import SAM2AutomaticMaskGenerator
    rgba_c, (x0, y0, x1, y1) = crop_square(rgba)
    gen = SAM2AutomaticMaskGenerator(pred.model, points_per_side=points_per_side, pred_iou_thresh=0.7,
                                     stability_score_thresh=0.85, min_mask_region_area=min_area,
                                     multimask_output=pred_multimask(pred))
    anns = gen.generate(on_bg(rgba_c))
    H, W = rgba.shape[:2]
    out = []
    fg = rgba[..., 3] >= 128
    for a in anns:
        m = np.zeros((H, W), bool)
        seg = a["segmentation"]
        sx0, sy0, sx1, sy1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        m[sy0:sy1, sx0:sx1] = seg[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0]
        m &= fg
        if m.sum() >= min_area:
            out.append(m)
    return out


def pred_multimask(pred) -> bool:
    return not getattr(pred, "_finetuned", False)


def match_scores(gmap: np.ndarray, names: list[str], masks: list[np.ndarray], min_px: int) -> dict:
    gts = [(names[i], gmap == i) for i in range(1, len(names)) if (gmap == i).sum() >= min_px]
    best_gt = {}
    for n, g in gts:
        best_gt[n] = round(max((float((g & m).sum() / (g | m).sum()) for m in masks), default=0.0), 4)
    gt_masks = [g for _, g in gts]
    best_pred = [max((float((g & m).sum() / (g | m).sum()) for g in gt_masks), default=0.0) for m in masks]
    v = list(best_gt.values())
    return {"recall_miou": round(float(np.mean(v)), 4) if v else None,
            "recall_05": round(float(np.mean([x >= 0.5 for x in v])), 4) if v else None,
            "recall_075": round(float(np.mean([x >= 0.75 for x in v])), 4) if v else None,
            "precision_miou": round(float(np.mean(best_pred)), 4) if best_pred else None,
            "n_pred": len(masks), "n_gt": len(gts), "per_layer": best_gt}


def draw(rgba, masks, title) -> Image.Image:
    rng = np.random.default_rng(0)
    base = on_bg(rgba).astype(float)
    col = base * 0.35
    for m in sorted(masks, key=lambda m: -m.sum()):
        col[m] = base[m] * 0.35 + rng.integers(40, 230, 3) * 0.65
    col[rgba[..., 3] < 128] = 255
    im = Image.fromarray(col.astype(np.uint8))
    ImageDraw.Draw(im).text((8, 6), title, fill="black", font=ImageFont.truetype(FONT, max(16, im.width // 45)))
    return im


def evaluate(args) -> int:
    base = env_path("I2L_RIGDATA", args.out)
    odir = base / "models" / args.name
    edir = odir / "eval"
    edir.mkdir(parents=True, exist_ok=True)
    if args.base:
        pred = load_predictor(args.size)
        (odir / "config.json").write_text(json.dumps({"kind": "layer_seg_base", "model": MODEL_IDS[args.size]},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        cfg = json.loads((odir / "config.json").read_text(encoding="utf-8"))
        pred = load_predictor(cfg["size"], odir / "decoder.pt")
        pred._finetuned = True
    report = {"model": args.name, "base": args.base}
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from eval_gt import teto_hand_mask
    egt = json.loads((Path(__file__).resolve().parent / "eval_gt.json").read_text(encoding="utf-8"))
    teto = REPO / "webui_projects/teto_chibi_sprite/final_v2"
    tiles = []
    for key, layer_dir, split in [("miku_v2", REPO / "examples/miku/final_v2/layers", None),
                                  ("teto_v2", teto / "layers", {s: teto_hand_mask(egt, s) for s in "lr"})]:
        comp, names, gmap = gt_layers(layer_dir, split)
        masks = auto_layers(pred, comp)
        report[key] = match_scores(gmap, names, masks, GT_MIN_PIXELS)
        r = report[key]
        gt_masks = [gmap == i for i in range(1, len(names))]
        tiles += [draw(comp, gt_masks, f"{key} 정답 (리깅 단위 {r['n_gt']}개)"),
                  draw(comp, masks, f"예측 {r['n_pred']}개 · 재현 {r['recall_miou']} · 정밀 {r['precision_miou']}")]
    # 소녀전선 검증 그림 일부 (슬롯 = 정답 레이어)
    root = base / "gfl"
    idx_name = args.val_index
    index = json.loads((root / "_dataset" / idx_name).read_text(encoding="utf-8"))
    val = [s for s in index["samples"] if s["split"] == "val"][::max(1, args.val_every)]
    recs = []
    for s in val:
        d = root / s["dir"]
        rgba = np.asarray(Image.open(d / "full.png").convert("RGBA"))
        slots = np.asarray(Image.open(d / "labels.png")).astype(np.int64)
        slots[rgba[..., 3] < 128] = 0
        ids = [0] + [int(i) for i in np.unique(slots) if i > 0]
        gm = np.searchsorted(ids, slots)
        recs.append(match_scores(gm, [str(i) for i in ids], auto_layers(pred, rgba, min_area=MIN_PIXELS), MIN_PIXELS))
    report["gfl_val"] = {k: round(float(np.mean([r[k] for r in recs if r[k] is not None])), 4)
                         for k in ("recall_miou", "recall_05", "recall_075", "precision_miou", "n_pred", "n_gt")}
    report["gfl_val"]["images"] = len(recs)
    report["gfl_val"]["index"] = idx_name
    W = max(t.width for t in tiles)
    sheet = Image.new("RGB", (W * 2, sum(t.height for t in tiles[::2])), "white")
    y = 0
    for i in range(0, len(tiles), 2):
        sheet.paste(tiles[i], (0, y))
        sheet.paste(tiles[i + 1], (W, y))
        y += tiles[i].height
    sheet.save(edir / "layers.png")
    (edir / "eval.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: ({kk: vv for kk, vv in v.items() if kk != "per_layer"} if isinstance(v, dict) else v)
                      for k, v in report.items()}, ensure_ascii=False, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["train", "eval"])
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--name", required=True)
    ap.add_argument("--index", default="index_wait_tail.json")
    ap.add_argument("--val-index", default="index_wait_tail.json")
    ap.add_argument("--val-every", type=int, default=8, help="검증 그림을 n 장마다 하나 (평가 시간 줄이기)")
    ap.add_argument("--size", default="small", choices=list(MODEL_IDS))
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--k", type=int, default=12, help="그림마다 학습에 쓰는 슬롯 수")
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--base", action="store_true", help="eval: 미세조정 없는 SAM2 (기준선)")
    args = ap.parse_args()
    return train(args) if args.cmd == "train" else evaluate(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
