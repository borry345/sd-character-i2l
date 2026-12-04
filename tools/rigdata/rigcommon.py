"""게임 에셋 변환에서 쓰는 순수 함수 (브라우저·파일 없이 시험할 수 있는 부분)."""
from __future__ import annotations

import base64
import io
import os
import re
from pathlib import Path

import numpy as np
from PIL import Image


def env_path(name: str, given: str | None) -> Path:
    """인자로 받은 경로, 없으면 환경 변수. 둘 다 없으면 오류."""
    v = given or os.environ.get(name)
    if not v:
        raise SystemExit(f"{name} 환경 변수나 인자로 경로를 알려 주세요")
    return Path(v)


SET_DIR = re.compile(r"__(normal|dorm|build)$")


def set_dirs(root: Path) -> list[Path]:
    """<root> 안의 세트 폴더(<세트>__normal 또는 <세트>__dorm), 추출이 끝난(extract.json 있는) 것만."""
    return sorted(p for p in root.iterdir() if p.is_dir() and SET_DIR.search(p.name) and (p / "extract.json").is_file())


def set_title(p: Path) -> str:
    """폴더 이름에서 변형 꼬리를 뗀 것 (그림 제목용)."""
    return SET_DIR.sub("", p.name)


def safe_name(s: str) -> str:
    """파일 이름에 쓸 수 없는 문자를 '_'로."""
    return re.sub(r'[<>:"/\\|?*\s]', "_", s).rstrip(". ") or "_"


def decode_data_url(url: str) -> np.ndarray:
    """canvas.toDataURL PNG → RGBA uint8 (H, W, 4)."""
    raw = base64.b64decode(url.split(",", 1)[1])
    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA"))


_PIXI_BLEND = {0: "normal", 1: "additive", 2: "multiply", 3: "screen"}


def blend_name(v) -> str:
    """슬롯 블렌드 값 → 이름. 런타임이 PIXI 번호(1 = ADD)로 줄 때가 있어요."""
    if isinstance(v, (int, float)):
        return _PIXI_BLEND.get(int(v), f"pixi{int(v)}")
    return v or "normal"


def composite(layers: list[np.ndarray], blends: list) -> np.ndarray:
    """뒤 → 앞 순서의 RGBA(직선 알파) 레이어를 쌓는다. normal 과 additive(가산)만 정확히 다룬다."""
    h, w = layers[0].shape[:2] if layers else (1, 1)
    rgb = np.zeros((h, w, 3), np.float64)  # 미리 곱한 색
    a = np.zeros((h, w, 1), np.float64)
    for img, blend in zip(layers, blends):
        blend = blend_name(blend)
        sa = img[..., 3:4] / 255.0
        sc = img[..., :3] / 255.0 * sa
        if blend == "additive":
            rgb = rgb + sc
        else:
            rgb = sc + rgb * (1 - sa)
            a = sa + a * (1 - sa)
    rgb = np.clip(rgb, 0, 1)
    out_rgb = np.where(a > 0, rgb / np.maximum(a, 1e-9), 0)
    return np.concatenate([np.round(out_rgb * 255), np.round(a * 255)], axis=2).astype(np.uint8)


def label_map(alphas_back_to_front: list[np.ndarray], min_alpha: float = 0.5) -> np.ndarray:
    """픽셀마다 가장 많이 보이는 슬롯 번호(1부터, 0 = 배경).

    보이는 양 = 그 슬롯 알파 × (앞 슬롯들이 덮지 않은 비율). 전체 알파가 min_alpha 보다 작으면 배경.
    """
    if not alphas_back_to_front:
        raise ValueError("빈 슬롯 목록")
    h, w = alphas_back_to_front[0].shape
    remain = np.ones((h, w))
    best = np.zeros((h, w))
    label = np.zeros((h, w), np.int32)
    for k in range(len(alphas_back_to_front) - 1, -1, -1):  # 앞 → 뒤
        al = alphas_back_to_front[k] / 255.0
        vis = al * remain
        better = vis > best
        best = np.where(better, vis, best)
        label = np.where(better, k + 1, label)
        remain = remain * (1 - al)
    label[(1 - remain) < min_alpha] = 0
    return label


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    """알파를 미리 곱한 RGB + 알파로 비교한 PSNR(dB). 같으면 inf."""
    def premul(x):
        x = x.astype(np.float64)
        return np.concatenate([x[..., :3] * x[..., 3:4] / 255.0, x[..., 3:4]], axis=2)
    mse = np.mean((premul(a) - premul(b)) ** 2)
    return float("inf") if mse == 0 else float(10 * np.log10(255.0 ** 2 / mse))


def region_center(bone: dict, region: dict, origin: tuple[float, float]) -> tuple[float, float]:
    """region 첨부물의 중심이 이미지에서 놓이는 곳. 런타임과 같은 식: world = m·(x, y) + bone."""
    m00, m01, m10, m11 = bone["m"]
    x, y = region["x"], region["y"]
    return (origin[0] + m00 * x + m01 * y + bone["x"], origin[1] + m10 * x + m11 * y + bone["y"])


_XFORM = ("x", "y", "rotation", "scaleX", "scaleY", "width", "height")


def aliased_attachments(skel: dict, shown: dict[str, str]) -> list[dict]:
    """보이는 첨부물 중, 같은 슬롯의 다른 첨부물과 아틀라스 조각(path)이 같은데 변환이 다른 것.

    pixi-spine 은 스프라이트를 조각 이름으로 캐시해서 이런 첨부물은 먼저 만든 쪽 변환으로 그려진다.
    shown: {슬롯 이름: 첨부물 이름}
    """
    out = []
    for skin, slots in skel.get("skins", {}).items():
        for slot, att_name in shown.items():
            atts = slots.get(slot, {})
            a = atts.get(att_name)
            if not a or a.get("type", "region") != "region":
                continue
            path = a.get("path", att_name)
            for other, b in atts.items():
                if other == att_name or b.get("type", "region") != "region" or b.get("path", other) != path:
                    continue
                if any(abs(float(a.get(k, d)) - float(b.get(k, d))) > 1e-6
                       for k, d in zip(_XFORM, (0, 0, 0, 1, 1, 0, 0))):
                    out.append({"skin": skin, "slot": slot, "attachment": att_name, "path": path, "other": other})
    return out
