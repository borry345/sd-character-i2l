"""마스크(부위 분할) + 관절(히트맵) 모델과 데이터 처리. 학습은 train_rigmodel.py, 평가는 eval_rigmodel.py.

모델이 내놓는 것은 픽셀마다 라벨 번호와 관절 좌표뿐이에요(그림을 만들지 않음, docs/rigging_plan/INTENT.md 기준).
"""
from __future__ import annotations

import math

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

SIZE = 384
STRIDE = 4
SIGMA = 2.0  # 히트맵 가우시안 (히트맵 칸 단위)


def flip_tables(classes: list[str], joints: list[str]) -> tuple[list[int], list[int]]:
    """좌우 반전할 때 바꿀 클래스·관절 번호 (_l ↔ _r)."""
    def swap(names):
        out = []
        for n in names:
            m = n[:-2] + ("_r" if n.endswith("_l") else "_l") if n[-2:] in ("_l", "_r") else n
            out.append(names.index(m))
        return out
    return swap(classes), swap(joints)


def crop_box(alpha: np.ndarray, margin: float = 0.08) -> tuple[float, float, float]:
    """알파 범위를 감싸는 정사각형 (중심 x, 중심 y, 한 변)."""
    ys, xs = np.nonzero(alpha > 10)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    side = max(x1 - x0, y1 - y0) * (1 + 2 * margin)
    return (x0 + x1) / 2, (y0 + y1) / 2, side


def affine(cx, cy, side, size=SIZE, scale=1.0, rot=0.0, dx=0.0, dy=0.0, flip=False) -> np.ndarray:
    """원본 → 입력(size×size) 2×3 행렬. 상자 중심을 입력 중심으로, 한 변 = size."""
    s = size / side * scale
    a = math.radians(rot)
    ca, sa = math.cos(a) * s, math.sin(a) * s
    fx = -1.0 if flip else 1.0
    M = np.array([[fx * ca, fx * sa, 0], [-sa, ca, 0]], np.float64)
    M[:, 2] = np.array([size / 2 + dx, size / 2 + dy]) - M[:, :2] @ np.array([cx, cy])
    return M


def warp_rgba(rgba: np.ndarray, M: np.ndarray, size=SIZE) -> np.ndarray:
    pm = rgba.astype(np.float32)
    pm[..., :3] *= pm[..., 3:4] / 255.0  # 미리 곱해서 가장자리가 검게 번지지 않게
    w = cv2.warpAffine(pm, M, (size, size), flags=cv2.INTER_LINEAR, borderValue=0)
    return w


def compose_bg(pm: np.ndarray, bg: tuple[float, float, float]) -> np.ndarray:
    """미리 곱한 RGBA(float) → 단색 배경 RGB float(0~255)."""
    a = pm[..., 3:4] / 255.0
    return pm[..., :3] + np.array(bg, np.float32) * (1 - a)


def heatmaps(joints: np.ndarray, valid: np.ndarray, size=SIZE) -> np.ndarray:
    h = size // STRIDE
    yy, xx = np.mgrid[:h, :h].astype(np.float32)
    out = np.zeros((len(joints), h, h), np.float32)
    for k, (x, y) in enumerate(joints / STRIDE):
        if valid[k]:
            out[k] = np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * SIGMA ** 2))
    return out


def normalize_img(rgb: np.ndarray) -> torch.Tensor:
    mean = np.array([0.485, 0.456, 0.406], np.float32) * 255
    std = np.array([0.229, 0.224, 0.225], np.float32) * 255
    return torch.from_numpy(((rgb - mean) / std).transpose(2, 0, 1).copy())


class RigNet(nn.Module):
    """timm 인코더 + FPN 디코더(1/4 해상도) → 분할 로짓(입력 해상도로 키움) + 관절 히트맵(1/4)."""

    def __init__(self, n_classes: int, n_joints: int, backbone="convnext_tiny", pretrained=True, ch=128):
        super().__init__()
        import timm
        self.enc = timm.create_model(backbone, features_only=True, pretrained=pretrained, out_indices=(0, 1, 2, 3))
        chans = self.enc.feature_info.channels()
        self.lat = nn.ModuleList([nn.Conv2d(c, ch, 1) for c in chans])
        self.smooth = nn.Sequential(nn.Conv2d(ch, ch, 3, padding=1), nn.BatchNorm2d(ch), nn.ReLU(inplace=True),
                                    nn.Conv2d(ch, ch, 3, padding=1), nn.BatchNorm2d(ch), nn.ReLU(inplace=True))
        self.seg = nn.Conv2d(ch, n_classes, 1)
        self.kp = nn.Conv2d(ch, n_joints, 1)

    def forward(self, x):
        feats = self.enc(x)
        y = self.lat[-1](feats[-1])
        for f, lat in zip(reversed(feats[:-1]), reversed(self.lat[:-1])):
            y = F.interpolate(y, size=f.shape[-2:], mode="bilinear", align_corners=False) + lat(f)
        y = self.smooth(y)
        seg = F.interpolate(self.seg(y), size=x.shape[-2:], mode="bilinear", align_corners=False)
        return seg, self.kp(y)


def decode_heatmaps(hm: torch.Tensor) -> np.ndarray:
    """(J, h, w) → 입력 좌표 (J, 2) + 최댓값 (J,). 최댓값 주변 3×3 무게중심으로 소수점."""
    hm = hm.float().cpu().numpy()
    J, h, w = hm.shape
    out = np.zeros((J, 3), np.float32)
    for k in range(J):
        i = int(np.argmax(hm[k]))
        y, x = divmod(i, w)
        y0, y1, x0, x1 = max(y - 1, 0), min(y + 2, h), max(x - 1, 0), min(x + 2, w)
        patch = np.clip(hm[k, y0:y1, x0:x1], 0, None)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        sw = patch.sum() or 1.0
        out[k] = [((xx * patch).sum() / sw + 0.5) * STRIDE - 0.5, ((yy * patch).sum() / sw + 0.5) * STRIDE - 0.5,
                  hm[k, y, x]]
    return out


@torch.no_grad()
def predict(model, rgba: np.ndarray, flip_cls: list[int], flip_jt: list[int], device="cuda",
            bg=(255, 255, 255), tta=True) -> tuple[np.ndarray, np.ndarray]:
    """RGBA 그림 한 장 → (원본 크기 클래스 맵, 원본 좌표 관절 (J, 3)). 알파 0 은 배경(0).
    model 이 목록이면 앙상블(확률·히트맵 평균). tta = 좌우 반전 평균."""
    models = model if isinstance(model, (list, tuple)) else [model]
    cx, cy, side = crop_box(rgba[..., 3])
    M = affine(cx, cy, side)
    rgb = compose_bg(warp_rgba(rgba, M), bg)
    x = normalize_img(rgb)[None].to(device)
    probs, hms = [], []
    for m in models:
        seg, hm = m(x)
        if tta:
            seg2, hm2 = m(torch.flip(x, dims=[3]))
            seg = (seg + torch.flip(seg2, dims=[3])[:, flip_cls]) / 2
            hm = (hm + torch.flip(hm2, dims=[3])[:, flip_jt]) / 2
        probs.append(torch.softmax(seg[0].float(), 0))
        hms.append(hm.float())
    hm = torch.stack(hms).mean(0)
    prob = torch.stack(probs).mean(0).cpu().numpy()  # (C, S, S)
    Minv = cv2.invertAffineTransform(M)
    H, W = rgba.shape[:2]
    back = np.stack([cv2.warpAffine(p, Minv, (W, H), flags=cv2.INTER_LINEAR, borderValue=0) for p in prob])
    cls = back.argmax(0)
    cls[rgba[..., 3] < 128] = 0
    j = decode_heatmaps(hm[0])
    pts = np.concatenate([j[:, :2], np.ones((len(j), 1), np.float32)], 1) @ Minv.T
    return cls.astype(np.uint8), np.concatenate([pts, j[:, 2:]], 1)
