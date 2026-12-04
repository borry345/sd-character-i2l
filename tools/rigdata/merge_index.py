"""여러 데이터 폴더의 학습 목록(index*.json)을 하나로 합치기 (예: Arknights Relax + 소녀전선 dorm wait).

그림 경로(dir)를 절대 경로로 바꿔서 한 목록에 넣어요 (train_rigmodel.py 는 root / dir 로 읽는데, dir 이 절대 경로면 그대로 써요).
학습/검증 구분은 원래 목록을 따라요 (게임이 다르면 캐릭터가 겹치지 않음). 클래스와 관절 이름이 다르면 멈춰요.

사용법:
  python tools/rigdata/merge_index.py --out <I2L_RIGDATA>/gfl/_dataset/index_ak_dorm.json \\
      <rig-data-ak>/gfl/_dataset/index_relax.json <rig-data-dorm>/gfl/_dataset/index_wait_tail.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def merge(paths: list[Path]) -> dict:
    out = None
    for p in paths:
        idx = json.loads(p.read_text(encoding="utf-8"))
        root = p.parent.parent  # <데이터>/gfl
        if out is None:
            out = {"classes": idx["classes"], "joints": idx["joints"], "samples": [], "rejected": {},
                   "rules": {"merged_from": []}}
        if idx["classes"] != out["classes"] or idx["joints"] != out["joints"]:
            raise SystemExit(f"{p}: 클래스·관절 이름이 첫 목록과 달라요")
        for s in idx["samples"]:
            s = dict(s)
            s["dir"] = str((root / s["dir"]).resolve()).replace("\\", "/")
            s["source"] = str(p)
            out["samples"].append(s)
        out["rejected"].update({f"{p.parent.parent.parent.name}:{k}": v for k, v in idx["rejected"].items()})
        out["rules"]["merged_from"].append({"index": str(p), "rules": idx.get("rules"),
                                            "samples": len(idx["samples"])})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("indexes", nargs="+", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    m = merge(args.indexes)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    tr = sum(1 for s in m["samples"] if s["split"] == "train")
    print(f"자세 {len(m['samples'])}개 (학습 {tr}, 검증 {len(m['samples']) - tr}) → {args.out}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
