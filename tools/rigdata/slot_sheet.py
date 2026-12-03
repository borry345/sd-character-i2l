"""세트마다 슬롯을 한 칸씩: 흐리게 한 전체 그림 위에 그 슬롯만 빨갛게 + 이름 + 붙은 라벨.
--map 을 주면 라벨별 모음(행 = 라벨, 열 = 세트, 칸 = 그 라벨 슬롯만 모아 그린 것)도 만들어요.

사용법:
  python tools/rigdata/slot_sheet.py [--map <slot_map.py 의 mapping.json>] [--only 세트 ...]
출력: <I2L_RIGDATA>/gfl/_slots/<세트>.png, (--map) <I2L_RIGDATA>/gfl/_map/labels_gallery.png
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import env_path  # noqa: E402

FONT = "C:/Windows/Fonts/malgun.ttf"
CELL = 150


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def sheet(sdir: Path, pose: str, labels: dict[str, str] | None) -> Image.Image:
    pdir = sdir / pose
    info = json.loads((pdir / "info.json").read_text(encoding="utf-8"))
    full = np.asarray(Image.open(pdir / "full.png").convert("RGBA")).astype(float)
    ys, xs = np.nonzero(full[..., 3] > 10)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    a = full[..., 3:4] / 255
    gray = full[..., :3].mean(axis=2, keepdims=True)
    base = (gray * 0.35 + 255 * 0.65) * a + 255 * (1 - a)
    order = [s for s in sorted(info["slots"], key=lambda s: -s["draw"]) if s["file"]]  # 앞 → 뒤
    cols = 7
    rows = (len(order) + cols - 1) // cols
    head = 36
    img = Image.new("RGB", (cols * CELL, head + rows * (CELL + 34)), "white")
    d = ImageDraw.Draw(img)
    d.text((8, 6), f"{sdir.name.replace('__normal', '')} · 슬롯 {len(order)}개 (앞 → 뒤, 빨강 = 그 슬롯)",
           fill="black", font=font(18))
    sc = min((CELL - 8) / (x1 - x0), (CELL - 8) / (y1 - y0))
    for k, s in enumerate(order):
        sa = np.asarray(Image.open(pdir / s["file"]).convert("RGBA"))[..., 3:4] / 255.0
        cell = base * (1 - sa) + np.array([230, 30, 30]) * sa
        c = Image.fromarray(cell[y0:y1, x0:x1].astype(np.uint8))
        c = c.resize((max(1, int((x1 - x0) * sc)), max(1, int((y1 - y0) * sc))), Image.LANCZOS)
        cx, cy = (k % cols) * CELL, head + (k // cols) * (CELL + 34)
        img.paste(c, (cx + (CELL - c.width) // 2, cy + (CELL - c.height) // 2))
        d.rectangle([cx, cy, cx + CELL - 1, cy + CELL + 33], outline=(210, 210, 210))
        d.text((cx + 4, cy + CELL), s["name"][:20], fill="black", font=font(12))
        if labels is not None:
            lab = labels.get(s["name"], "?")
            d.text((cx + 4, cy + CELL + 15), lab, fill=(0, 90, 200) if lab != "?" else (200, 0, 0), font=font(12))
    return img


def gallery(root: Path, mapping: dict, labels: dict[str, str], pose: str) -> Image.Image:
    """행 = 라벨, 열 = 세트. 칸마다 그 세트에서 그 라벨이 붙은 슬롯만 그리는 순서대로 쌓은 그림."""
    sets = list(mapping)
    dirs = {json.loads((p / "extract.json").read_text(encoding="utf-8"))["set"]: p
            for p in root.iterdir() if p.name.endswith("__normal")}
    cell, lw, top = 84, 150, 28
    img = Image.new("RGB", (lw + cell * len(sets), top + cell * len(labels)), "white")
    d = ImageDraw.Draw(img)
    yy, xx = np.mgrid[:cell - 4, :cell - 4]
    checker = np.where(((yy // 6 + xx // 6) % 2)[..., None] == 0, 240, 222).repeat(3, 2).astype(float)
    for j, name in enumerate(sets):
        d.text((lw + j * cell + 2, 4), name[:11], fill="black", font=font(11))
        pdir = dirs[name] / pose
        info = json.loads((pdir / "info.json").read_text(encoding="utf-8"))
        by = {s["name"]: s for s in info["slots"]}
        order = [by[n] for n in (info["slots"][i]["name"] for i in info["draw_order_back_to_front"])
                 if n in mapping[name]]
        for i, lab in enumerate(labels):
            picks = [s for s in order if mapping[name][s["name"]]["label"] == lab]
            x, y = lw + j * cell, top + i * cell
            if not picks:
                d.rectangle([x + 2, y + 2, x + cell - 3, y + cell - 3], outline=(235, 235, 235))
                continue
            acc = None
            for s in picks:
                im = np.asarray(Image.open(pdir / s["file"]).convert("RGBA")).astype(float)
                if acc is None:
                    acc = np.zeros_like(im)
                a = im[..., 3:4] / 255
                acc[..., :3] = im[..., :3] * a + acc[..., :3] * (1 - a)
                acc[..., 3:4] = 255 * (a + acc[..., 3:4] / 255 * (1 - a))
            ys, xs = np.nonzero(acc[..., 3] > 10)
            crop = acc[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            sc = min((cell - 4) / crop.shape[1], (cell - 4) / crop.shape[0])
            t = Image.fromarray(crop.astype(np.uint8), "RGBA").resize(
                (max(1, int(crop.shape[1] * sc)), max(1, int(crop.shape[0] * sc))), Image.LANCZOS)
            bg = Image.fromarray(checker.astype(np.uint8))
            bg.paste(t, ((cell - 4 - t.width) // 2, (cell - 4 - t.height) // 2), t)
            img.paste(bg, (x + 2, y + 2))
    for i, (lab, ko) in enumerate(labels.items()):
        d.text((4, top + i * cell + cell // 2 - 16), ko, fill="black", font=font(13))
        d.text((4, top + i * cell + cell // 2 + 2), lab, fill=(110, 110, 110), font=font(11))
    return img


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--map", help="slot_map.py 가 만든 mapping.json (있으면 라벨도 적음)")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--pose", default="wait0")
    args = ap.parse_args()
    root = env_path("I2L_RIGDATA", args.out) / "gfl"
    mapping = json.loads(Path(args.map).read_text(encoding="utf-8"))["sets"] if args.map else None
    odir = root / "_slots"
    odir.mkdir(exist_ok=True)
    for sdir in sorted(p for p in root.iterdir() if p.name.endswith("__normal")):
        name = json.loads((sdir / "extract.json").read_text(encoding="utf-8"))["set"]
        if args.only and name not in args.only:
            continue
        if mapping is not None and name not in mapping:
            continue
        labels = {k: v["label"] for k, v in mapping[name].items()} if mapping is not None else None
        sheet(sdir, args.pose, labels).save(odir / f"{sdir.name}.png")
        print(odir / f"{sdir.name}.png")
    if mapping is not None and not args.only:
        mp = json.loads(Path(args.map).read_text(encoding="utf-8"))
        labs = {k: v for k, v in mp["labels"].items() if k != "ignore"}
        g = gallery(root, mapping, labs, args.pose)
        g.save(root / "_map" / "labels_gallery.png")
        print(root / "_map" / "labels_gallery.png", g.size)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
