"""슬롯 이름 → 우리 라벨 대응표 (규칙: slot_rules.json, 세트별 수정: slot_overrides.json).

사용법:
  python tools/rigdata/slot_map.py
입력: <I2L_RIGDATA>/gfl/<세트>__normal/wait0/info.json, 뺄 세트는 <I2L_RIGDATA>/gfl/exclude.json
출력: <I2L_RIGDATA>/gfl/_map/
  mapping.json    세트 → 슬롯 → {label, how(rule|override|none), pixels}
  summary.md      라벨별 슬롯 수, 못 붙인 슬롯, 좌우 검사
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rigcommon import env_path  # noqa: E402

HERE = Path(__file__).resolve().parent
SIDE = {"l": "r", "r": "l", "left": "r", "right": "l", "z": "r", "y": "l", "f": "l", "b": "r"}  # GFL(캐릭터 기준) → 우리(그림 기준)


def compile_rules(rules: list) -> list:
    return [(re.compile(p), t) for p, t in rules]


def map_slot(name: str, rules: list, hand_sides: set[str]) -> str | None:
    """규칙으로 라벨 하나. 못 붙이면 끝의 's'+숫자를 떼고 한 번 더. hand_sides: 손 슬롯이 따로 있는 쪽(우리 기준 l/r)."""
    for cand in name_variants(name.lower()):
        lab = _map(cand, rules, hand_sides)
        if lab is not None:
            return lab
    return None


def name_variants(low: str) -> list[str]:
    """찾아볼 이름 차례: 그대로 → '-'·'_' 지우기 → 끝 's'+숫자 떼기 → 앞 글자 하나(a·b·c·h·q) 떼기."""
    out = [low]
    nodash = re.sub(r"[-_]", "", low)
    for v in (nodash, re.sub(r"s\d*$", "", low), re.sub(r"s\d*$", "", nodash)):
        if v and v not in out:
            out.append(v)
    for v in list(out):
        if len(v) >= 4 and v[0] in "abchq":
            out.append(v[1:])
    return out


def _map(low: str, rules: list, hand_sides: set[str]) -> str | None:
    for rx, tmpl in rules:
        m = rx.fullmatch(low)
        if not m:
            continue
        g = {k: v for k, v in m.groupdict().items() if v is not None}
        raw = g.get("s") or g.get("s2") or g.get("w") or g.get("z") or g.get("fb")
        side = SIDE.get(raw) if raw else None
        n = g.get("n") or g.get("n2")
        seg = None
        if "ud" in g:
            seg = "upper" if g["ud"] == "up" else "lower"
        elif n is not None:
            k = int(n)
            if tmpl.startswith("arm"):
                seg = "upper" if k <= 1 else "lower" if k == 2 else ("lower" if side in hand_sides else "hand")
            else:
                seg = "upper" if k <= 1 else "lower"
        if ("{side}" in tmpl and side is None) or ("{seg}" in tmpl and seg is None):
            return None
        label = tmpl.replace("{side}", side or "").replace("{seg}", seg or "")
        return label.replace("arm_hand_", "hand_")
    return None


SIDE_GROUPS = {"arm": ["arm_upper", "arm_lower", "hand"], "leg": ["leg_upper", "leg_lower"], "eye": ["eye"]}


def weighted_x(names: list[str], pos: dict[str, tuple[float, int]]) -> float | None:
    n = sum(pos[k][1] for k in names)
    return sum(pos[k][0] * pos[k][1] for k in names) / n if n else None


def resolve_sides(labels: dict[str, str], pos: dict[str, tuple[float, int]]) -> tuple[dict[str, str], list[str]]:
    """좌우를 그림 위치로 정한다. 묶음(팔 전체, 다리 전체, 눈)마다 _l 쪽 평균 x 가 _r 쪽보다 크면 그 묶음의 l/r 을 바꾼다.

    labels: 슬롯 → 라벨(이름으로 정한 것), pos: 슬롯 → (평균 x, 픽셀 수). 바꾼 묶음 이름 목록도 돌려준다.
    """
    out, swapped = dict(labels), []
    for g, bases in SIDE_GROUPS.items():
        ls = [k for k, v in labels.items() if v in {b + "_l" for b in bases}]
        rs = [k for k, v in labels.items() if v in {b + "_r" for b in bases}]
        xl, xr = weighted_x(ls, pos), weighted_x(rs, pos)
        if xl is None or xr is None or xl <= xr:
            continue
        swapped.append(g)
        for k in ls:
            out[k] = labels[k][:-1] + "r"
        for k in rs:
            out[k] = labels[k][:-1] + "l"
    return out, swapped


def split_hand_chains(labels: dict[str, str], depth: dict[str, int]) -> tuple[dict[str, str], list[str]]:
    """팔 슬롯 없이 hand_<쪽> 만 3개 이상인 쪽을 뼈 깊이로 상완/하박/손으로 나눈다.

    labels: 슬롯 → 라벨, depth: 슬롯 → 붙은 뼈의 깊이(뿌리 = 0). 나눈 쪽 목록도 돌려준다.
    """
    out, done = dict(labels), []
    for side in "lr":
        hands = [k for k, v in labels.items() if v == f"hand_{side}"]
        arms = [k for k, v in labels.items() if v in (f"arm_upper_{side}", f"arm_lower_{side}")]
        if arms or len(hands) < 3:
            continue
        lo, hi = min(depth[k] for k in hands), max(depth[k] for k in hands)
        if lo == hi:
            continue
        for k in hands:
            out[k] = f"arm_upper_{side}" if depth[k] == lo else f"hand_{side}" if depth[k] == hi else f"arm_lower_{side}"
        done.append(f"hand_{side}")
    return out, done


def fix_chain_order(labels: dict[str, str], depth: dict[str, int]) -> tuple[dict[str, str], list[str]]:
    """같은 쪽 팔·다리에서 위 마디(upper) 슬롯의 뼈가 아래 마디(lower)보다 깊으면 두 라벨을 바꾼다 (번호가 반대인 세트).

    labels: 슬롯 → 라벨, depth: 슬롯 → 붙은 뼈의 깊이. 바꾼 곳 목록도 돌려준다.
    """
    out, done = dict(labels), []
    for limb in ("arm", "leg"):
        for side in "lr":
            up, lo = f"{limb}_upper_{side}", f"{limb}_lower_{side}"
            us = [k for k, v in labels.items() if v == up]
            ls = [k for k, v in labels.items() if v == lo]
            if us and ls and min(depth[k] for k in us) > min(depth[k] for k in ls):
                for k in us:
                    out[k] = lo
                for k in ls:
                    out[k] = up
                done.append(f"{limb}_{side}")
    return out, done


def bone_depths(bones: list[dict]) -> dict[str, int]:
    parent = {b["name"]: b["parent"] for b in bones}
    out = {}
    for n in parent:
        d, p = 0, parent[n]
        while p is not None:
            d, p = d + 1, parent[p]
        out[n] = d
    return out


def hand_sides_of(names: list[str], rules: list) -> set[str]:
    out = set()
    for n in names:
        lab = map_slot(n, rules, set())
        if lab and lab.startswith("hand_") and not re.search(r"arm", n.lower()):
            out.add(lab[-1])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--pose", default="wait0")
    args = ap.parse_args()
    root = env_path("I2L_RIGDATA", args.out) / "gfl"
    cfg = json.loads((HERE / "slot_rules.json").read_text(encoding="utf-8"))
    rules = compile_rules(cfg["rules"])
    over_p = HERE / "slot_overrides.json"
    overrides = json.loads(over_p.read_text(encoding="utf-8")) if over_p.is_file() else {}
    ex_p = root / "exclude.json"
    exclude = json.loads(ex_p.read_text(encoding="utf-8")) if ex_p.is_file() else {}

    mapping, unmatched, side_issues, swaps, chains, orders = {}, [], [], [], [], []
    per_label = Counter()
    for sdir in sorted(p for p in root.iterdir() if p.name.endswith("__normal")):
        name = json.loads((sdir / "extract.json").read_text(encoding="utf-8"))["set"]
        if name in exclude:
            continue
        pose = args.pose if (sdir / args.pose / "info.json").is_file() else "setup"  # wait 애니메이션이 없는 세트
        info = json.loads((sdir / pose / "info.json").read_text(encoding="utf-8"))
        slots = [s for s in info["slots"] if s["file"]]
        hs = hand_sides_of([s["name"] for s in slots], rules)
        ov = overrides.get(name, {})
        m, pos = {}, {}
        for s in slots:
            if s["name"] in ov:
                lab, how = ov[s["name"]], "override"
            else:
                lab = map_slot(s["name"], rules, hs)
                how = "rule" if lab else "none"
            if lab and lab not in cfg["labels"]:
                raise SystemExit(f"{name}/{s['name']}: 모르는 라벨 {lab}")
            m[s["name"]] = {"label": lab or "?", "how": how, "pixels": s["label_pixels"]}
            a = np.asarray(Image.open(sdir / pose / s["file"]).convert("RGBA"))[..., 3]
            xs = np.nonzero(a > 128)[1]
            pos[s["name"]] = (float(xs.mean()), int(len(xs))) if len(xs) else (0.0, 0)
        rule_labels = {k: v["label"] for k, v in m.items() if v["how"] == "rule"}
        fixed, swapped = resolve_sides(rule_labels, pos)
        for k, lab in fixed.items():
            if lab != m[k]["label"]:
                m[k].update(label=lab, how="rule+position")
        swaps += [f"{name} / {g}" for g in swapped]
        bd = bone_depths(info["bones"])
        slot_depth = {s["name"]: bd[s["bone"]] for s in slots}
        cur = {k: v["label"] for k, v in m.items() if v["how"] != "override"}
        split, sides = split_hand_chains(cur, slot_depth)
        split, flipped = fix_chain_order(split, slot_depth)
        for k, lab in split.items():
            if lab != m[k]["label"]:
                m[k].update(label=lab, how=m[k]["how"] + "+bone_depth")
        orders += [f"{name} / {x}" for x in flipped]
        for k in m:
            m[k]["bone_depth"] = slot_depth[k]
        chains += [f"{name} / {x}" for x in sides]
        for k, v in m.items():
            per_label[v["label"]] += 1
            if v["label"] == "?":
                unmatched.append(f"{name} / {k}")
        mapping[name] = m
        # 좌우 검사 (정한 뒤): 같은 부위의 l 이 r 보다 그림 왼쪽에 있어야 함
        for g, labs in SIDE_GROUPS.items():
            xl = weighted_x([k for k, v in m.items() if v["label"] in {b + "_l" for b in labs}], pos)
            xr = weighted_x([k for k, v in m.items() if v["label"] in {b + "_r" for b in labs}], pos)
            if xl is not None and xr is not None and xl > xr:
                side_issues.append(f"{name} / {g}: l 중심 {xl:.0f}px > r 중심 {xr:.0f}px")

    odir = root / "_map"
    odir.mkdir(exist_ok=True)
    (odir / "mapping.json").write_text(json.dumps({"labels": cfg["labels"], "excluded": exclude, "sets": mapping},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# 슬롯 대응표 요약 ({len(mapping)}세트, 제외 {len(exclude)}세트)", "",
             "| 라벨 | 이름 | 슬롯 수 |", "|---|---|---|"]
    for k, v in cfg["labels"].items():
        lines.append(f"| {k} | {v} | {per_label.get(k, 0)} |")
    lines.append(f"| ? | 못 붙임 | {per_label.get('?', 0)} |")
    lines += ["", f"## 못 붙인 슬롯 ({len(unmatched)}개)", ""] + [f"- {u}" for u in unmatched]
    lines += ["", f"## 위치로 좌우를 바꾼 곳 ({len(swaps)}건: 이름의 L/R 이 그림 기준과 반대)", ""] + [f"- {x}" for x in swaps]
    lines += ["", f"## 뼈 깊이로 팔을 나눈 곳 ({len(chains)}건: hand 번호로만 된 팔)", ""] + [f"- {x}" for x in chains]
    lines += ["", f"## 뼈 계층으로 위·아래 마디를 바꾼 곳 ({len(orders)}건: 번호가 반대)", ""] + [f"- {x}" for x in orders]
    lines += ["", f"## 좌우 검사 (l 이 r 보다 오른쪽, {len(side_issues)}건)", ""] + [f"- {s}" for s in side_issues]
    (odir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    total = sum(per_label.values())
    print(f"{len(mapping)}세트, 슬롯 {total}개, 붙임 {total - per_label.get('?', 0)}개, 못 붙임 {per_label.get('?', 0)}개, "
          f"위치로 좌우 바꿈 {len(swaps)}건, 뼈 깊이로 팔 나눔 {len(chains)}건, 위·아래 바꿈 {len(orders)}건, 좌우 검사 {len(side_issues)}건 → {odir}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
