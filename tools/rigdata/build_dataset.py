"""추출 결과 + 슬롯 대응표 + 관절 정의 → 학습용 목록 (마스크·관절 모델).

전제: gfl_extract.py --all --frames K, slot_map.py, joints.py --pose setup 을 먼저 돌려요.

세트 거르기 (객관 기준, 하나라도 걸리면 뺌. 이유는 index.json 의 rejected 에):
  - gfl_check.py 검사(렌더 일치·합성·라벨·뼈, 애니메이션 프레임 포함)에서 하나라도 실패 (<out>/gfl/_check/report.json)
  - 관절 12개를 다 못 찾거나 joints.py 검사(뼈 사슬, 관절-부위 거리) 실패
  - 이름을 못 붙인 슬롯이 덮는 픽셀이 MAX_UNKNOWN 보다 많음 (wait0 기준, 없으면 기본 자세)
  - 얼굴과 눈(l·r 또는 두 눈) 라벨이 보이지 않음 (로봇·가면 등 사람 모양이 아닌 세트)
자세 거르기: 캐릭터 픽셀이 MIN_POSE_PIXELS 보다 적은 자세(예: 캐릭터가 순간 사라지는 연출 프레임)는 뺌.
나누기: 캐릭터 이름(세트 이름의 첫 낱말, 예 'M14 costume1' → 'M14')의 crc32 로 VAL_PCT% 를 검증용으로.

출력: <I2L_RIGDATA>/gfl/_dataset/index.json
  classes            [배경, 라벨 23개]   (학습 라벨 0 = 배경, 255 = 무시)
  joints             관절 이름 12개
  samples[]          {set, split, dir(자세 폴더), lut(슬롯 번호+1 → 클래스), joints[[x,y]...]}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zlib
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joints import JOINTS  # noqa: E402
from rigcommon import env_path, set_dirs  # noqa: E402

HERE = Path(__file__).resolve().parent
MAX_UNKNOWN = 0.20  # 못 붙인 슬롯은 학습에서 무시(255)라 틀린 정답이 되지 않음. 너무 많으면 정답이 빈약해서 뺌
VAL_PCT = 10
MIN_POSE_PIXELS = 1  # 라벨 지도에서 배경이 아닌 픽셀이 이보다 적으면 그 자세는 뺌 (빈 그림은 학습 자르기가 안 됨)
JOINT_NAMES = list(JOINTS)


def character(name: str) -> str:
    """같은 캐릭터의 다른 옷·스킨이 학습과 검증에 섞이지 않게 묶는 이름.
    소녀전선: 세트 이름의 첫 낱말 ('M14 costume1' → 'M14'), Arknights: 'build_char_002_amiya_epoque#4' → 'char_002_amiya'."""
    m = re.match(r"(?:build_)?(char_\d+_[a-z0-9]+)", name)
    return m.group(1) if m else name.split(" ")[0]


def split_of(name: str) -> str:
    return "val" if zlib.crc32(character(name).encode("utf-8")) % 100 < VAL_PCT else "train"


def class_list() -> list[str]:
    labels = json.loads((HERE / "slot_rules.json").read_text(encoding="utf-8"))["labels"]
    return ["background"] + [k for k in labels if k != "ignore"]


def empty_pose(pdir: Path) -> bool:
    """자세 폴더의 labels.png 에 캐릭터 픽셀(0이 아닌 값)이 MIN_POSE_PIXELS 보다 적으면 True."""
    lab = np.asarray(Image.open(pdir / "labels.png"))
    return int((lab > 0).sum()) < MIN_POSE_PIXELS


def make_lut(info: dict, slot_labels: dict[str, str], classes: list[str]) -> list[int]:
    """labels.png 값(슬롯 번호 + 1) → 클래스 번호. 0 = 배경, 그림자(ignore) = 배경, 못 붙인 슬롯 = 255."""
    lut = [0] * (len(info["slots"]) + 1)
    for s in info["slots"]:
        lab = slot_labels.get(s["name"], "?")
        lut[s["index"] + 1] = 0 if lab == "ignore" else 255 if lab == "?" else classes.index(lab)
    return lut


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="기본 I2L_RIGDATA")
    ap.add_argument("--anims", nargs="*", help="이 애니메이션의 프레임만 (기본 자세·wait0 은 뺌). 없으면 모든 자세")
    ap.add_argument("--aug", action="store_true", help="pose_aug.py 로 만든 팔 벌린 자세(검사 통과한 것)도 넣기")
    ap.add_argument("--name", default="", help="결과 파일 이름 꼬리: _dataset/index<_name>.json")
    args = ap.parse_args()
    root = env_path("I2L_RIGDATA", args.out) / "gfl"
    mapping = json.loads((root / "_map" / "mapping.json").read_text(encoding="utf-8"))["sets"]
    jres = json.loads((root / "_joints" / "setup" / "joints.json").read_text(encoding="utf-8"))["sets"]
    dirs = {json.loads((p / "extract.json").read_text(encoding="utf-8"))["set"]: p
            for p in set_dirs(root)}
    classes = class_list()
    check = json.loads((root / "_check" / "report.json").read_text(encoding="utf-8"))["sets"]
    samples, rejected, empty = [], {}, []
    for name, m in sorted(mapping.items()):
        labels = {k: v["label"] for k, v in m.items()}
        failed = [p for p, r in check.get(name, {"(검사 없음)": {"ok": False}}).items() if not r["ok"]]
        if failed:
            rejected[name] = f"gfl_check 실패 {failed}"
            continue
        jr = jres.get(name)
        if jr is None or not jr["ok"]:
            bad = [k for k, c in (jr or {}).get("checks", {}).items() if not c["ok"]]
            missing = [j for j in JOINT_NAMES if j not in (jr or {}).get("source", {})]
            rejected[name] = f"관절 검사 실패 {bad} 없음 {missing}"
            continue
        sdir = dirs[name]
        ref = "wait0" if (sdir / "wait0" / "info.json").is_file() else "setup"
        w_info = json.loads((sdir / ref / "info.json").read_text(encoding="utf-8"))
        lab_img = np.asarray(Image.open(sdir / ref / "labels.png")).astype(np.int64)
        lut = np.array(make_lut(w_info, labels, classes))
        fg = lab_img > 0
        unknown = float(((lut[lab_img] == 255) & fg).sum() / max(1, fg.sum()))
        if unknown > MAX_UNKNOWN:
            rejected[name] = f"못 붙인 슬롯 픽셀 {unknown:.1%}"
            continue
        have = {lut[k] for k in np.unique(lab_img)}
        eyes = {classes.index("eye_l"), classes.index("eye_r")} <= have or classes.index("eyes_both") in have
        if classes.index("face") not in have or not eyes:
            rejected[name] = "얼굴·눈 라벨 없음 (사람 모양이 아닐 수 있음)"
            continue
        bones = {j: jr["source"][j]["bone"] for j in JOINT_NAMES}
        ex = json.loads((sdir / "extract.json").read_text(encoding="utf-8"))
        if args.anims:
            pose_dirs = [f["dir"] for f in ex.get("frames", []) if f["anim"] in args.anims]
        else:
            pose_dirs = [p for p in ("setup", "wait0") if (sdir / p / "info.json").is_file()] +                 [f["dir"] for f in ex.get("frames", [])]
        if args.aug and (sdir / "aug" / "aug.json").is_file():
            pose_dirs += [a["dir"] for a in json.loads((sdir / "aug" / "aug.json").read_text(encoding="utf-8"))
                          if a.get("ok")]
        for pd in pose_dirs:
            if empty_pose(sdir / pd):
                empty.append(f"{sdir.name}/{pd}")
                continue
            info = json.loads((sdir / pd / "info.json").read_text(encoding="utf-8"))
            bimg = {b["name"]: b["img"] for b in info["bones"]}
            samples.append({
                "set": name, "split": split_of(name), "dir": f"{sdir.name}/{pd}",
                "size": [info["width"], info["height"]],
                "lut": make_lut(info, labels, classes),
                "joints": [[round(bimg[bones[j]][0], 2), round(bimg[bones[j]][1], 2)] for j in JOINT_NAMES],
            })
    odir = root / "_dataset"
    odir.mkdir(exist_ok=True)
    fname = f"index{'_' + args.name if args.name else ''}.json"
    (odir / fname).write_text(json.dumps(
        {"classes": classes, "joints": JOINT_NAMES, "samples": samples, "rejected": rejected,
         "empty_poses": empty,
         "rules": {"max_unknown": MAX_UNKNOWN, "val_pct": VAL_PCT, "anims": args.anims, "aug": args.aug,
                   "min_pose_pixels": MIN_POSE_PIXELS}}, ensure_ascii=False),
        encoding="utf-8")
    sets = {s["set"]: s["split"] for s in samples}
    ntr = sum(1 for v in sets.values() if v == "train")
    print(f"세트 {len(sets)}개 (학습 {ntr}, 검증 {len(sets) - ntr}), 자세 {len(samples)}개, 뺀 세트 {len(rejected)}개, 뺀 빈 자세 {len(empty)}개 → {odir / fname}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
