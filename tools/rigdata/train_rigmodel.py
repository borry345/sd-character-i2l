"""마스크 + 관절 모델 학습 (build_dataset.py 의 index.json 사용).

사용법:
  python tools/rigdata/train_rigmodel.py --epochs 15 --name v1
출력: <I2L_RIGDATA>/models/<name>/ (last.pt, best.pt, log.jsonl, config.json). 가중치는 저장소 밖, 공개하지 않아요.
검증: 에포크마다 검증 세트(캐릭터 단위로 나눔)의 mIoU 와 PCK@0.05 (관절 오차 ≤ 캐릭터 상자 한 변의 5%).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image
from torch.utils.data import DataLoader, Dataset

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import env_path  # noqa: E402
from rigmodel import (SIZE, RigNet, affine, compose_bg, crop_box, decode_heatmaps, flip_tables,  # noqa: E402
                      heatmaps, normalize_img, warp_rgba)


class RigData(Dataset):
    def __init__(self, root: Path, index: dict, split: str, train: bool):
        self.root = root
        self.items = [s for s in index["samples"] if s["split"] == split]
        self.train = train
        self.flip_cls, self.flip_jt = flip_tables(index["classes"], index["joints"])

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        it = self.items[i]
        d = self.root / it["dir"]
        rgba = np.asarray(Image.open(d / "full.png").convert("RGBA"))
        lab = np.array(it["lut"], np.uint8)[np.asarray(Image.open(d / "labels.png")).astype(np.int64)]
        jt = np.array(it["joints"], np.float64)
        cx, cy, side = crop_box(rgba[..., 3])
        rng = random.Random() if self.train else random.Random(i)
        if self.train:
            flip = rng.random() < 0.5
            M = affine(cx, cy, side, scale=rng.uniform(0.85, 1.15), rot=rng.uniform(-12, 12),
                       dx=rng.uniform(-20, 20), dy=rng.uniform(-20, 20), flip=flip)
            bg = (rng.uniform(0, 255),) * 3 if rng.random() < 0.3 else \
                tuple(rng.uniform(0, 255) for _ in range(3)) if rng.random() < 0.5 else (255, 255, 255)
        else:
            flip, M, bg = False, affine(cx, cy, side), (255, 255, 255)
        pm = warp_rgba(rgba, M)
        rgb = compose_bg(pm, bg)
        if self.train:  # 색조 돌리기 + 밝기·대비
            hsv = cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2HSV).astype(np.int32)
            hsv[..., 0] = (hsv[..., 0] + rng.randint(0, 179)) % 180 if rng.random() < 0.5 else hsv[..., 0]
            rgb = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB).astype(np.float32)
            rgb = np.clip((rgb - 128) * rng.uniform(0.8, 1.2) + 128 + rng.uniform(-20, 20), 0, 255)
        lab_w = cv2.warpAffine(lab, M, (SIZE, SIZE), flags=cv2.INTER_NEAREST, borderValue=0)
        lab_w[pm[..., 3] < 128] = np.where(lab_w[pm[..., 3] < 128] == 255, 255, 0)
        jt_w = np.concatenate([jt, np.ones((len(jt), 1))], 1) @ M.T
        if flip:
            lab_w = np.where(lab_w == 255, 255, np.array(self.flip_cls + [0] * (256 - len(self.flip_cls)), np.uint8)[lab_w])
            jt_w = jt_w[self.flip_jt]
        valid = ((jt_w >= 0) & (jt_w < SIZE)).all(1)
        return (normalize_img(rgb), torch.from_numpy(lab_w.astype(np.int64)),
                torch.from_numpy(heatmaps(jt_w, valid)), torch.from_numpy(jt_w.astype(np.float32)),
                torch.from_numpy(valid))


def evaluate(model, loader, n_cls, device) -> dict:
    """model 이 목록이면 앙상블(확률·히트맵 평균)."""
    models = model if isinstance(model, (list, tuple)) else [model]
    for m in models:
        m.eval()
    inter = np.zeros(n_cls)
    union = np.zeros(n_cls)
    hit, tot = 0, 0
    with torch.no_grad(), torch.autocast("cuda", dtype=torch.float16):
        for x, y, _, jt, valid in loader:
            outs = [m(x.to(device)) for m in models]
            seg = torch.stack([torch.softmax(o[0].float(), 1) for o in outs]).mean(0)
            hm = torch.stack([o[1].float() for o in outs]).mean(0)
            p = seg.argmax(1).cpu().numpy()
            g = y.numpy()
            m = g != 255
            for c in range(1, n_cls):
                pc, gc = (p == c) & m, (g == c) & m
                inter[c] += (pc & gc).sum()
                union[c] += (pc | gc).sum()
            for b in range(len(x)):
                pj = decode_heatmaps(hm[b])
                d = np.linalg.norm(pj[:, :2] - jt[b].numpy(), axis=1)
                v = valid[b].numpy()
                hit += int((d[v] <= 0.05 * SIZE).sum())
                tot += int(v.sum())
    present = union[1:] > 0
    iou = np.where(union > 0, inter / np.maximum(union, 1), np.nan)
    for m in models:
        m.train()
    return {"miou": float(np.nanmean(iou[1:][present])), "pck05": hit / max(tot, 1),
            "iou": [None if np.isnan(v) else round(float(v), 4) for v in iou]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--name", default="v1")
    ap.add_argument("--epochs", type=int, default=15)
    ap.add_argument("--bs", type=int, default=12)
    ap.add_argument("--lr", type=float, default=4e-4)
    ap.add_argument("--kp_weight", type=float, default=200.0)
    ap.add_argument("--backbone", default="convnext_tiny")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--index", default="index.json", help="<I2L_RIGDATA>/gfl/_dataset/ 안의 학습 목록 파일")
    args = ap.parse_args()
    torch.backends.cudnn.benchmark = True
    torch.manual_seed(args.seed)
    random.seed(args.seed)
    np.random.seed(args.seed)
    base = env_path("I2L_RIGDATA", args.out)
    root = base / "gfl"
    index = json.loads((root / "_dataset" / args.index).read_text(encoding="utf-8"))
    odir = base / "models" / args.name
    odir.mkdir(parents=True, exist_ok=True)
    (odir / "config.json").write_text(json.dumps({**vars(args), "classes": index["classes"],
                                                  "joints": index["joints"], "size": SIZE},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    tr = DataLoader(RigData(root, index, "train", True), batch_size=args.bs, shuffle=True,
                    num_workers=args.workers, drop_last=True, persistent_workers=True)
    va = DataLoader(RigData(root, index, "val", False), batch_size=args.bs, num_workers=args.workers,
                    persistent_workers=True)
    dev = "cuda"
    n_cls = len(index["classes"])
    model = RigNet(n_cls, len(index["joints"]), args.backbone).to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    steps = args.epochs * len(tr)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=steps, pct_start=0.05)
    scaler = torch.amp.GradScaler()
    best = -1.0
    log = open(odir / "log.jsonl", "a", encoding="utf-8")
    print(f"학습 {len(tr.dataset)}장, 검증 {len(va.dataset)}장, {steps}스텝", flush=True)
    for ep in range(args.epochs):
        t0, ls, lk, n = time.time(), 0.0, 0.0, 0
        for x, y, hm, _, valid in tr:
            x, y, hm, valid = x.to(dev), y.to(dev), hm.to(dev), valid.to(dev)
            with torch.autocast("cuda", dtype=torch.float16):
                seg, ph = model(x)
                l_seg = F.cross_entropy(seg.float(), y, ignore_index=255)
                l_kp = ((ph.float() - hm) ** 2).mean(dim=(2, 3))
                l_kp = (l_kp * valid).sum() / valid.sum().clamp(min=1)
                loss = l_seg + args.kp_weight * l_kp
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
            ls, lk, n = ls + l_seg.item(), lk + l_kp.item(), n + 1
        ev = evaluate(model, va, n_cls, dev)
        rec = {"epoch": ep + 1, "seg_loss": ls / n, "kp_loss": lk / n, "val_miou": ev["miou"],
               "val_pck05": ev["pck05"], "sec": round(time.time() - t0)}
        print(json.dumps(rec, ensure_ascii=False), flush=True)
        log.write(json.dumps({**rec, "val_iou": ev["iou"]}, ensure_ascii=False) + "\n")
        log.flush()
        torch.save(model.state_dict(), odir / "last.pt")
        score = ev["miou"] + ev["pck05"]
        if score > best:
            best = score
            torch.save(model.state_dict(), odir / "best.pt")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
