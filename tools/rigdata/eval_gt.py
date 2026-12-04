"""평가 정답 보강: 미쿠 v2 손목, 테토 v2 손(미쿠 팔을 옮겨 와서 나눔).

- 미쿠 v2: 손목 = 손 레이어와 하박 레이어가 맞닿는 픽셀의 가운데.
- 테토 v2: 손이 하박에 붙어 있고 손목 선이 없어요. 미쿠와 팔 의상이 거의 같아서(사용자 결정),
  좌우 팔마다 미쿠 팔 실루엣(소매·맨팔·손·관절선)을 테토 팔 실루엣(하박·상완·관절선)에 맞추는
  닮음 변환(크기·회전·이동)을 IoU 최대로 찾고, 그 변환으로 미쿠 손 레이어와 손목 점을 테토로 옮겨요.
  테토 하박 중 옮겨 온 미쿠 손과 겹치는 부분 = 테토 손.
원본 레이어 파일은 건드리지 않고, 변환값과 손목 점만 eval_gt.json 에 적어요(평가가 읽음).

사용법:
  python tools/rigdata/eval_gt.py            # eval_gt.json 다시 만들기 + 확인 그림
출력: tools/rigdata/eval_gt.json, <I2L_RIGDATA>/eval_gt_check.png (있을 때)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import binary_dilation
from scipy.optimize import minimize

REPO = Path(__file__).resolve().parents[2]
MIKU = REPO / "examples/miku/final_v2/layers"
TETO = REPO / "webui_projects/teto_chibi_sprite/final_v2/layers"
OUT = Path(__file__).resolve().parent / "eval_gt.json"
MIKU_ARM = {"l": ["00_cloth_lower_l", "01_cloth_upper_l", "02_cloth_lower_l_joint_line", "03_hand_l", "04_forearm_l",
                  "05_upperarm_l", "06_forearm_l_joint_line"],
            "r": ["32_cloth_lower_r", "33_cloth_upper_r", "34_cloth_lower_r_joint_line", "35_hand_r", "36_forearm_r",
                  "37_upperarm_r", "38_forearm_r_joint_line"]}
MIKU_HAND = {"l": "03_hand_l", "r": "35_hand_r"}
MIKU_FOREARM = {"l": "04_forearm_l", "r": "36_forearm_r"}
TETO_ARM = {"l": ["00_forearm_l", "01_upperarm_l", "02_forearm_l_joint_line"],
            "r": ["29_forearm_r", "30_upperarm_r", "31_forearm_r_joint_line"]}
TETO_FOREARM = {"l": "00_forearm_l", "r": "29_forearm_r"}


def alpha(folder: Path, stem: str) -> np.ndarray:
    return np.asarray(Image.open(folder / f"{stem}.png").convert("RGBA"))[..., 3] > 64


def union(folder: Path, stems: list[str]) -> np.ndarray:
    m = alpha(folder, stems[0])
    for s in stems[1:]:
        m = m | alpha(folder, s)
    return m


def contact_point(a: np.ndarray, b: np.ndarray) -> list[float]:
    """a 를 2px 키운 것과 b 가 겹치는 픽셀의 가운데."""
    ys, xs = np.nonzero(binary_dilation(a, iterations=2) & b)
    return [round(float(xs.mean()), 1), round(float(ys.mean()), 1)]


def sim_matrix(p: np.ndarray, center: np.ndarray) -> np.ndarray:
    """p = (log 크기, 회전(도), dx, dy). center 를 기준으로 돌리고 키운 뒤 이동."""
    s, th, dx, dy = np.exp(p[0]), np.radians(p[1]), p[2], p[3]
    c, si = np.cos(th) * s, np.sin(th) * s
    M = np.array([[c, -si, 0.0], [si, c, 0.0]])
    M[:, 2] = center - M[:, :2] @ center + np.array([dx, dy])
    return M


def warp(mask: np.ndarray, M: np.ndarray) -> np.ndarray:
    h, w = mask.shape
    return cv2.warpAffine(mask.astype(np.uint8), M, (w, h), flags=cv2.INTER_NEAREST) > 0


def iou(a: np.ndarray, b: np.ndarray) -> float:
    return float((a & b).sum() / max(1, (a | b).sum()))


def fit(src: np.ndarray, dst: np.ndarray) -> tuple[np.ndarray, float]:
    """src 를 dst 에 맞추는 닮음 변환 (IoU 최대). 무게중심·넓이로 시작해서 Nelder-Mead 로 다듬어요."""
    ys, xs = np.nonzero(src)
    c_src = np.array([xs.mean(), ys.mean()])
    yd, xd = np.nonzero(dst)
    c_dst = np.array([xd.mean(), yd.mean()])
    p0 = np.array([0.5 * np.log(dst.sum() / src.sum()), 0.0, *(c_dst - c_src)])
    best = None
    for th0 in (-10.0, 0.0, 10.0):  # 회전 시작점 몇 개 (지역 최적 피하기)
        p = p0.copy()
        p[1] = th0
        r = minimize(lambda q: -iou(warp(src, sim_matrix(q, c_src)), dst), p, method="Nelder-Mead",
                     options={"xatol": 0.05, "fatol": 1e-4, "maxiter": 600, "initial_simplex": None})
        if best is None or r.fun < best.fun:
            best = r
    return sim_matrix(best.x, c_src), -best.fun


def build() -> dict:
    out = {"miku_v2": {"wrist": {}}, "teto_v2": {"wrist": {}, "hand_from_miku": {}}}
    for s in "lr":
        out["miku_v2"]["wrist"][f"wrist_{s}"] = contact_point(alpha(MIKU, MIKU_HAND[s]), alpha(MIKU, MIKU_FOREARM[s]))
        M, score = fit(union(MIKU, MIKU_ARM[s]), union(TETO, TETO_ARM[s]))
        w = np.array(out["miku_v2"]["wrist"][f"wrist_{s}"] + [1.0])
        out["teto_v2"]["wrist"][f"wrist_{s}"] = [round(float(v), 1) for v in M @ w]
        out["teto_v2"]["hand_from_miku"][s] = {"matrix": [[round(float(v), 6) for v in row] for row in M],
                                               "arm_iou": round(score, 4), "miku_hand": MIKU_HAND[s],
                                               "teto_forearm": TETO_FOREARM[s]}
    out["note"] = ("미쿠 손목 = 손·하박 레이어 접점. 테토 손·손목 = 미쿠 팔을 테토 팔에 맞춘 닮음 변환으로 옮김 "
                   "(사용자 결정: 두 캐릭터 팔 의상이 거의 같음). 원본 레이어는 그대로.")
    return out


def teto_hand_mask(gt: dict, side: str) -> np.ndarray:
    """테토 하박 중 옮겨 온 미쿠 손과 겹치는 부분 (평가 정답의 테토 손)."""
    h = gt["teto_v2"]["hand_from_miku"][side]
    moved = warp(alpha(MIKU, h["miku_hand"]), np.array(h["matrix"]))
    return moved & alpha(TETO, h["teto_forearm"])


def check_image(gt: dict, path: Path) -> None:
    f = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 20)
    tiles = []
    for key, folder in (("miku_v2", MIKU), ("teto_v2", TETO)):
        comp = Image.open(folder.parent / "composite.png").convert("RGBA")
        bg = Image.new("RGBA", comp.size, (255, 255, 255, 255))
        bg.alpha_composite(comp)
        arr = np.asarray(bg.convert("RGB")).astype(float)
        for s in "lr":
            hand = alpha(MIKU, MIKU_HAND[s]) if key == "miku_v2" else teto_hand_mask(gt, s)
            arr[hand] = arr[hand] * 0.4 + np.array([230, 40, 40]) * 0.6
            if key == "teto_v2":  # 옮겨 온 미쿠 팔 윤곽
                h = gt["teto_v2"]["hand_from_miku"][s]
                moved = warp(union(MIKU, MIKU_ARM[s]), np.array(h["matrix"]))
                edge = moved & ~cv2.erode(moved.astype(np.uint8), np.ones((3, 3))).astype(bool)
                arr[edge] = [30, 90, 220]
        im = Image.fromarray(arr.astype(np.uint8))
        d = ImageDraw.Draw(im)
        for k, (x, y) in gt[key]["wrist"].items():
            d.ellipse([x - 7, y - 7, x + 7, y + 7], outline=(0, 0, 0), width=3)
        title = "미쿠 v2: 빨강 = 손, 검은 원 = 손목" if key == "miku_v2" else \
            "테토 v2: 빨강 = 옮겨 온 손, 파랑 = 옮겨 온 미쿠 팔 윤곽 (IoU l {:.2f} · r {:.2f})".format(
                gt["teto_v2"]["hand_from_miku"]["l"]["arm_iou"], gt["teto_v2"]["hand_from_miku"]["r"]["arm_iou"])
        im = im.crop((280, 380, 780, 760)).resize((1000, 760))
        d = ImageDraw.Draw(im)
        d.text((10, 8), title, fill="black", font=f)
        tiles.append(im)
    sheet = Image.new("RGB", (2000, 760), "white")
    for i, t in enumerate(tiles):
        sheet.paste(t, (i * 1000, 0))
    sheet.save(path)


def main() -> int:
    gt = build()
    OUT.write_text(json.dumps(gt, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v.get("wrist") for k, v in gt.items() if isinstance(v, dict)}, ensure_ascii=False))
    print("팔 실루엣 IoU:", {s: gt["teto_v2"]["hand_from_miku"][s]["arm_iou"] for s in "lr"})
    base = os.environ.get("I2L_RIGDATA")
    if base:
        check_image(gt, Path(base) / "eval_gt_check.png")
        print(Path(base) / "eval_gt_check.png")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
