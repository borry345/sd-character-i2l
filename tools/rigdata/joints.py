"""2단계 라벨로 세트마다 몸 관절을 찾고, 정규화해서 공통 뼈대(기본 인형 틀)를 만든다.

관절 = 그 부위 슬롯들이 붙은 뼈 중 가장 얕은(뿌리에 가까운) 뼈의 시작점.
  head = face, hip = torso(가장 큰 슬롯), shoulder = arm_upper, elbow = arm_lower, wrist = hand,
  leg = leg_upper(다리 뿌리), knee = leg_lower, ground = 스켈레톤 원점(발밑)
정규화: x = (x - hip.x) / H, y = (ground.y - y) / H, H = ground.y - head.y (발밑에서 머리 기준점까지 높이 = 1)

검사 (세트마다):
  chain : 어깨 뼈 → 팔꿈치 뼈 → 손목 뼈, 다리 뿌리 뼈 → 무릎 뼈가 조상 → 자손 순서인가 (같은 뼈면 실패)
  near  : 관절이 그 부위 그림에서 MAX_GAP(H 의 비율) 안에 있는가

사용법:
  python tools/rigdata/joints.py [--pose setup|wait0]
출력: <I2L_RIGDATA>/gfl/_joints/<자세>/joints.json, template.json, sets/<세트>.png, template.png
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import distance_transform_edt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import env_path, set_dirs  # noqa: E402
from slot_map import bone_depths  # noqa: E402

FONT = "C:/Windows/Fonts/malgun.ttf"
MAX_GAP = 0.08
JOINTS = {  # 관절 → (라벨, 고르는 법)
    "head": ("face", "shallow"), "hip": ("torso", "largest"),
    "shoulder_l": ("arm_upper_l", "shallow"), "shoulder_r": ("arm_upper_r", "shallow"),
    "elbow_l": ("arm_lower_l", "shallow"), "elbow_r": ("arm_lower_r", "shallow"),
    "wrist_l": ("hand_l", "shallow"), "wrist_r": ("hand_r", "shallow"),
    "leg_l": ("leg_upper_l", "shallow"), "leg_r": ("leg_upper_r", "shallow"),
    "knee_l": ("leg_lower_l", "shallow"), "knee_r": ("leg_lower_r", "shallow"),
}
KO = {"head": "머리 기준점", "hip": "엉덩이", "shoulder": "어깨", "elbow": "팔꿈치", "wrist": "손목", "leg": "다리 뿌리",
      "knee": "무릎", "ground": "발밑"}
EDGES = [("hip", "head"), ("head", "shoulder_l"), ("head", "shoulder_r"), ("shoulder_l", "elbow_l"),
         ("elbow_l", "wrist_l"), ("shoulder_r", "elbow_r"), ("elbow_r", "wrist_r"), ("hip", "leg_l"),
         ("hip", "leg_r"), ("leg_l", "knee_l"), ("leg_r", "knee_r")]
CHAINS = [("shoulder_l", "elbow_l", "wrist_l"), ("shoulder_r", "elbow_r", "wrist_r"),
          ("leg_l", "knee_l"), ("leg_r", "knee_r")]


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def ancestors(bone: str, parent: dict[str, str | None]) -> list[str]:
    out, p = [], parent[bone]
    while p is not None:
        out.append(p)
        p = parent[p]
    return out


def linked(up: str, down: str, parent: dict[str, str | None]) -> bool:
    """사슬로 이어졌는가: up 이 down 의 조상이거나, down 이 IK 목표 뼈(이름에 ik 가 든 조상) 아래에 있음.
    Arknights 일부 세트는 손 뼈가 하박 아래가 아니라 F_L_Arm_IK 같은 IK 목표 아래에 있어요. 이때 손 위치는
    IK 로 하박 끝에 맞춰지므로 사슬로 인정하고, 관절-부위 거리 검사(near)는 그대로 해요."""
    anc = ancestors(down, parent)
    return up in anc or any(re.search(r"(^|_)ik(_|\d|$)", b.lower()) for b in [down] + anc)


def pick_bone(slots: list[dict], how: str, depth: dict[str, int]) -> dict:
    if how == "largest":
        return max(slots, key=lambda s: s["label_pixels"])
    return min(slots, key=lambda s: (depth[s["bone"]], -s["label_pixels"]))


def choose_chains(slots: list[dict], labels: dict[str, str], depth: dict[str, int],
                  parent: dict[str, str | None]) -> dict[str, dict]:
    """팔·다리 사슬마다, 슬롯 조합 중 뼈가 조상 → 자손으로 이어지는 것을 고른다 (여럿이면 뼈가 얕은 쪽).
    이어지는 조합이 없으면 비워 두고(가장 얕은 뼈로 대신) 검사에서 실패로 남는다."""
    import itertools
    out = {}
    for ch in CHAINS:
        cands = [[s for s in slots if labels[s["name"]] == JOINTS[j][0]] for j in ch]
        if not all(cands):
            continue
        best = None
        for combo in itertools.product(*cands):
            if all(linked(a["bone"], b["bone"], parent) for a, b in zip(combo, combo[1:])):
                key = tuple(depth[c["bone"]] for c in combo) + tuple(-c["label_pixels"] for c in combo)
                if best is None or key < best[0]:
                    best = (key, combo)
        if best:
            out.update(dict(zip(ch, best[1])))
    return out


def normalize(joints: dict[str, list[float]]) -> dict[str, list[float]]:
    g, n, h = joints["ground"], joints["head"], joints["hip"]
    H = g[1] - n[1]
    return {k: [(v[0] - h[0]) / H, (g[1] - v[1]) / H] for k, v in joints.items()}


def set_joints(pdir: Path, labels: dict[str, str]) -> dict:
    info = json.loads((pdir / "info.json").read_text(encoding="utf-8"))
    bones = {b["name"]: b for b in info["bones"]}
    parent = {b["name"]: b["parent"] for b in info["bones"]}
    depth = bone_depths(info["bones"])
    slots = [s for s in info["slots"] if s["file"] and s["name"] in labels]
    joints, src, near = {"ground": list(info["origin"])}, {}, {}
    chosen = choose_chains(slots, labels, depth, parent)
    for j, (lab, how) in JOINTS.items():
        cand = [s for s in slots if labels[s["name"]] == lab]
        if not cand:
            continue
        s = chosen.get(j) or pick_bone(cand, how, depth)
        joints[j] = list(bones[s["bone"]]["img"])
        src[j] = {"slot": s["name"], "bone": s["bone"], "depth": depth[s["bone"]]}
        mask = np.zeros((info["height"], info["width"]), bool)
        for c in cand:
            mask |= np.asarray(Image.open(pdir / c["file"]).convert("RGBA"))[..., 3] > 64
        dist = distance_transform_edt(~mask)
        x, y = int(round(joints[j][0])), int(round(joints[j][1]))
        inside = 0 <= y < mask.shape[0] and 0 <= x < mask.shape[1]
        near[j] = float(dist[y, x]) if inside else float("inf")
    checks = {}
    for ch in CHAINS:
        if not all(j in src for j in ch):
            checks["chain:" + ch[0]] = {"ok": False, "why": "관절 없음"}
            continue
        ok = all(linked(src[a]["bone"], src[b]["bone"], parent) for a, b in zip(ch, ch[1:]))
        checks["chain:" + ch[0]] = {"ok": ok, "bones": [src[j]["bone"] for j in ch]}
    H = joints["ground"][1] - joints["head"][1] if "head" in joints else None
    for j, d in near.items():
        checks["near:" + j] = {"ok": H is not None and d <= MAX_GAP * H, "gap_px": round(d, 1),
                               "gap_ratio": round(d / H, 3) if H else None}
    return {"joints": joints, "source": src, "checks": checks, "H": H,
            "ok": all(c["ok"] for c in checks.values()) and len(src) == len(JOINTS)}


def draw_set(pdir: Path, r: dict, title: str) -> Image.Image:
    full = np.asarray(Image.open(pdir / "full.png").convert("RGBA")).astype(float)
    a = full[..., 3:4] / 255
    base = Image.fromarray(((full[..., :3] * 0.45 + 255 * 0.55) * a + 255 * (1 - a)).astype(np.uint8))
    sc = 3
    base = base.resize((base.width * sc, base.height * sc), Image.LANCZOS)
    d = ImageDraw.Draw(base)
    J = r["joints"]
    for p, q in EDGES:
        if p in J and q in J:
            d.line([(J[p][0] * sc, J[p][1] * sc), (J[q][0] * sc, J[q][1] * sc)], fill=(40, 90, 220), width=3)
    for k, v in J.items():
        bad = any(not c["ok"] for n, c in r["checks"].items() if n.endswith(k) or (n.startswith("chain") and k in c.get("bones", [])))
        col = (0, 160, 0) if k == "ground" else (220, 30, 30) if not bad else (255, 140, 0)
        x, y = v[0] * sc, v[1] * sc
        d.ellipse([x - 5, y - 5, x + 5, y + 5], fill=col, outline="white")
        side = k.split("_")[-1] if "_" in k else ""
        d.text((x + 6, y - 8), KO[k.split("_")[0]] + (" " + side if side else ""), fill=(0, 0, 0), font=font(13))
    out = Image.new("RGB", (base.width, base.height + 44), "white")
    out.paste(base, (0, 44))
    dd = ImageDraw.Draw(out)
    dd.text((6, 2), title, fill="black", font=font(16))
    bad = [n for n, c in r["checks"].items() if not c["ok"]]
    dd.text((6, 24), "검사 통과" if not bad else "실패: " + ", ".join(bad), fill=(0, 120, 0) if not bad else (200, 0, 0),
            font=font(12))
    return out


def draw_template(norm: dict[str, dict], tmpl: dict, miku: dict | None) -> Image.Image:
    W, Hh, S = 760, 820, 560  # 캔버스, 높이 1 = S px
    ox, oy = W // 2, Hh - 60
    img = Image.new("RGB", (W, Hh), "white")
    d = ImageDraw.Draw(img)

    def P(v):
        return ox + v[0] * S, oy - v[1] * S

    d.line([(20, oy), (W - 20, oy)], fill=(200, 200, 200))
    for k, n in norm.items():
        for j, v in n.items():
            x, y = P(v)
            d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(150, 170, 230))
    for p, q in EDGES:
        d.line([P(tmpl[p]), P(tmpl[q])], fill=(30, 60, 200), width=4)
    for j, v in tmpl.items():
        x, y = P(v)
        d.ellipse([x - 5, y - 5, x + 5, y + 5], fill=(30, 60, 200))
    if miku:
        for p, q in [("hip", "head"), ("hip", "shoulder_l"), ("hip", "shoulder_r"), ("shoulder_l", "elbow_l"),
                     ("shoulder_r", "elbow_r"), ("hip", "leg_l"), ("hip", "leg_r"), ("leg_l", "knee_l"),
                     ("leg_r", "knee_r")]:
            if p in miku and q in miku:
                d.line([P(miku[p]), P(miku[q])], fill=(230, 120, 0), width=3)
        for j, v in miku.items():
            x, y = P(v)
            d.rectangle([x - 4, y - 4, x + 4, y + 4], fill=(230, 120, 0))
    d.text((10, 8), f"공통 뼈대 (파랑 = {len(norm)}세트 중앙값, 연파랑 점 = 세트별)", fill="black", font=font(16))
    d.text((10, 30), "주황 = 미쿠 테스트 뼈 (좌우 반전해 같은 방향으로)  ·  발밑 = 0, 머리 기준점 높이 = 1, x 기준 = 엉덩이",
           fill=(90, 90, 90), font=font(13))
    return img


def miku_normalized(repo: Path) -> dict | None:
    """미쿠 v2 테스트 뼈를 같은 정규화로. 미쿠는 왼쪽을 보니 좌우 반전(x → -x, l ↔ r). 발밑 = 합성 그림의 가장 아래 줄."""
    rp = repo / "examples" / "miku" / "final_v2" / "rig.json"
    cp = repo / "examples" / "miku" / "final_v2" / "composite.png"
    if not rp.is_file() or not cp.is_file():
        return None
    b = json.loads(rp.read_text(encoding="utf-8"))["bones"]
    a = np.asarray(Image.open(cp).convert("RGBA"))[..., 3]
    ground_y = float(np.nonzero(a.max(axis=1) > 64)[0].max())
    names = {"hip": "body", "head": "head", "shoulder_l": "upperarm_l", "shoulder_r": "upperarm_r",
             "elbow_l": "forearm_l", "elbow_r": "forearm_r", "leg_l": "thigh_l", "leg_r": "thigh_r",
             "knee_l": "shin_l", "knee_r": "shin_r"}
    J = {k: b[v]["pivot"] for k, v in names.items()}
    J["ground"] = [J["hip"][0], ground_y]
    n = normalize(J)
    flip = {}
    for k, v in n.items():
        k2 = k[:-1] + ("r" if k.endswith("_l") else "l") if k[-2:] in ("_l", "_r") else k
        flip[k2] = [-v[0], v[1]]
    return flip


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--pose", default="setup")
    args = ap.parse_args()
    root = env_path("I2L_RIGDATA", args.out) / "gfl"
    mapping = json.loads((root / "_map" / "mapping.json").read_text(encoding="utf-8"))["sets"]
    dirs = {json.loads((p / "extract.json").read_text(encoding="utf-8"))["set"]: p
            for p in set_dirs(root)}
    odir = root / "_joints" / args.pose
    (odir / "sets").mkdir(parents=True, exist_ok=True)
    res, norm = {}, {}
    for name, m in mapping.items():
        labels = {k: v["label"] for k, v in m.items()}
        r = set_joints(dirs[name] / args.pose, labels)
        res[name] = r
        if "head" in r["joints"] and "hip" in r["joints"]:
            norm[name] = normalize(r["joints"])
        draw_set(dirs[name] / args.pose, r, f"{name} [{'기본 자세' if args.pose == 'setup' else 'wait 0초'}]") \
            .save(odir / "sets" / f"{dirs[name].name}.png")
        bad = [n for n, c in r["checks"].items() if not c["ok"]]
        print(f"{name:<20} {'통과' if r['ok'] else '실패'}  H={r['H'] if r['H'] is None else round(r['H'])}px" + (f"  {bad}" if bad else ""))
    keys = sorted({k for n in norm.values() for k in n})
    tmpl = {k: [float(np.median([n[k][i] for n in norm.values() if k in n])) for i in (0, 1)] for k in keys}
    spread = {k: [float(np.std([n[k][i] for n in norm.values() if k in n])) for i in (0, 1)] for k in keys}
    miku = miku_normalized(Path(__file__).resolve().parents[2])
    draw_template(norm, tmpl, miku).save(odir / "template.png")
    (odir / "joints.json").write_text(json.dumps({"pose": args.pose, "sets": res, "normalized": norm},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    (odir / "template.json").write_text(json.dumps(
        {"pose": args.pose, "normalization": "x = (x - hip.x)/H, y = (ground.y - y)/H, H = ground.y - head.y",
         "joints": tmpl, "std": spread, "edges": EDGES, "sets": len(norm), "miku_flipped": miku},
        ensure_ascii=False, indent=1), encoding="utf-8")
    ok = sum(r["ok"] for r in res.values())
    print(f"검사 통과 {ok}/{len(res)} → {odir}")
    return 0 if ok == len(res) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
