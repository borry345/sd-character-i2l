# 게임 에셋으로 리깅 모델 학습: 최종 정리 (Report)

> **상태: 모델 학습 중단 (2026-12-05, [사용자] 결정).**
> 이 문서 하나로 "무엇을 학습했고, 어떤 데이터를 썼고, 결과가 어땠는지"를 볼 수 있게 정리했어요.
> 더 자세한 기록: 흐름 [PIPELINE.md](PIPELINE.md) · 모든 실험 숫자 [MODELS.md](MODELS.md) · 데이터 형식 [DATA.md](DATA.md) · 단계별 문제와 고친 과정 [PLAN.md](PLAN.md) · 지킬 조건 [INTENT.md](INTENT.md)

표시: **[사용자]** = 사용자가 정함, **[Claude]** = Claude 가 정함.

---

## 1. 한 줄 요약
게임(소녀전선·Arknights) chibi Spine 에셋에서 **자세별 그림 + 부위 라벨 + 관절 좌표**를 자동으로 뽑아 약 4만 5천 장의 학습 데이터를 만들고, **부위 분할 + 관절 모델**과 **이름 없는 레이어 분할(SAM2)** 을 학습했어요.
관절은 처음부터 잘 맞았고(팔다리 관절 90% 가 캐릭터 크기 5% 안), 부위 분할은 우리 캐릭터(미쿠·테토)에서 큰 묶음 mIoU 0.70 → **0.78~0.84** 까지 올랐어요.
하지만 **몸 앞에 겹친 뒤쪽 팔**과 **손**은 끝까지 잘 못 잡았어요. 게임 chibi 는 먼 팔을 몸 뒤에 그리기 때문에, 그런 예가 학습 데이터에 거의 없어서예요.

## 2. 목표
- 그림 한 장 → ① 픽셀마다 부위 이름(라벨 23개) ② 관절 12개 ③ (이름 없는) 레이어 덩어리.
- 목적: 레이어 나누기 1~9단계의 손작업(자를 선 긋기, 관절 찍기)을 줄이기.
- [사용자] 게임 에셋은 좌표·라벨 학습에만 쓰고, 그림 생성 모델(See-through 등)은 학습하지 않아요.
- [사용자] 먼저 **숙소 서 있기 자세**(소녀전선 dorm `wait`, Arknights `Relax`)로 학습. 우리 캐릭터 자세와 가장 비슷해서예요.

## 3. 학습 데이터

### 3.1 원본 에셋
| 에셋 | 위치 (환경 변수) | 형식 | 렌더러 |
|---|---|---|---|
| 소녀전선 chibi | `get-game-asset-gfl` (`I2L_ASSETS`) | Spine 2.1 | pixi.js (에셋 폴더의 원본 렌더러) |
| Arknights 기반시설 chibi | `get-game-asset-ak` (`I2L_AK_ASSETS`) | Spine 3.8 | spine-ts WebGL |

- [Claude] 렌더러를 새로 만들지 않고, 에셋 폴더가 원본 렌더를 만들 때 쓴 런타임을 헤드리스 Chrome 에서 그대로 썼어요 → 원본 렌더 프레임과 **픽셀 단위로 비교**할 수 있어요.

### 3.2 만드는 과정 (코드: `tools/rigdata/`)
| 단계 | 코드 | 하는 일 |
|---|---|---|
| 1. 추출 | `gfl_extract.py`·`.js`, `ak_extract.py`·`.js` | 자세별 전체 그림(`full.png`), 슬롯 번호 지도(`labels.png`), 뼈 좌표(`info.json`) |
| 2. 검사 | `gfl_check.py` | 원본 렌더와 일치(채널 차이 ≤ 2), 슬롯 합성 PSNR ≥ 40dB, 라벨 빈 곳 ≤ 0.5%, 뼈 좌표. **실패한 세트는 뺌**(기준을 낮추지 않음) |
| 3. 라벨 | `slot_map.py` + `slot_rules.json` / `slot_rules_ak.json` | 슬롯 이름 → 라벨 23개. 좌우는 그림 위치로, 팔다리 마디는 뼈 계층으로, 트윈테일은 모양으로, Arknights 머리는 그리는 순서로 |
| 4. 관절 | `joints.py` | 라벨이 붙은 슬롯의 뼈 → 관절 12개(머리·엉덩이·어깨·팔꿈치·손목·다리 뿌리·무릎). 뼈 사슬 검사 |
| 5. 데이터셋 | `build_dataset.py`, `merge_index.py` | 세트 거르기, **캐릭터 단위** 학습/검증 나누기(같은 캐릭터의 스킨이 양쪽에 섞이지 않게), 빈 그림 빼기 |
| 증강 | `pose_aug.py` | 팔 뼈를 돌려 A 포즈(팔 벌림 10~60°)로 다시 그림. 라벨·관절도 같이 나옴 |

- 라벨 23개: [사용자] 옆머리 따로, 트윈테일 따로, 몸통+치마 합침, 무기 따로. 애매한 슬롯(동물 꼬리 등)은 비워 두고 학습에서 무시.
- [사용자] dorm 은 폴더 이름이 아니라 **애니메이션 구성으로** 골랐어요(중화기 부대 대원 `2B14 A` 등 포함).

### 3.3 데이터 규모
| 데이터 | 폴더 (저장소 밖) | 검사 (실패) | 학습에 쓴 세트 | 학습 그림 | 특징 |
|---|---|---|---|---|---|
| 소녀전선 normal (전투) | `rig-data-v2` | 9,432 (8) | 481 | 6,733 | 3/4 각도, 총이 팔을 가림 |
| 소녀전선 normal **무기 뺌** | `rig-data-nw` | 9,432 (5) | 476 | 6,663 | 무기 슬롯을 숨기고 다시 그림. 원본 비교는 숨기기 전 그림으로 |
| 소녀전선 dorm wait | `rig-data-dorm` | 25,032 (1) | 459 | 3,672 | 총 없음, 3/4 각도라 뒤쪽 팔이 거의 안 보임 |
| 소녀전선 dorm 모든 동작 | `rig-data-dorm` | (같음) | 459 | 18,360 | wait·sit·lying·pick·move |
| dorm **팔 벌린 자세** | `rig-data-dorm` (`aug/`) | 자세마다 라벨 덮음·각도 | 459 | 1,836 | 세트마다 4장, 좌우 각각 10~60° |
| Arknights Relax | `rig-data-ak` | 40,952 (39) | 499 | 3,992 | **거의 정면**, 두 팔이 다 보임 |
| Arknights 모든 동작 | `rig-data-ak` | (같음) | 499 | 19,958 | Relax·Sit·Sleep·Move·Interact (빈 그림 2장 뺌) |

- 학습 그림에서 팔이 차지하는 비율(그림 왼쪽 팔 : 오른쪽 팔): normal 1.8 : 1, dorm wait **4.3 : 1**, Arknights 2.9 : 1. 두 팔이 다 보이는 그림: 81% / 43% / 68%. → **뒤쪽 팔(그림 오른쪽)이 데이터에 적은 것**이 이 프로젝트 내내 약점의 원인이었어요.

## 4. 모델

### A. 이름 있는 분할 + 관절 (`rigmodel.py`, `train_rigmodel.py`)
| 항목 | 값 |
|---|---|
| 구조 | ConvNeXt-Tiny(timm `convnext_tiny.in12k_ft_in1k`) + FPN → 24클래스 분할 + 관절 히트맵 12개 |
| 입력 | 384px, 캐릭터 둘레로 잘라 맞춤 |
| 학습 | 배치 12, 20에포크(all3 만 6), AdamW 최대 0.0004 OneCycle, 관절 손실 × 200, AMP, 좌우 반전 등 증강 |
| 시간 | RTX 4050 6GB 에서 seed 하나 약 1~3시간 |

### B. 이름 없는 분할 (`layer_seg.py`)
| 항목 | 값 |
|---|---|
| 구조 | SAM2.1 small, 인코더 고정, 마스크 디코더만 학습 |
| 정답 | 슬롯 하나의 보이는 영역 (점 하나 → 마스크) |
| 학습 | 2에포크, 그림당 슬롯 12개, 학습률 1e-4 |

선정 이유와 뺀 후보(See-through 미세조정, Layer2D, DWPose 등)는 [MODELS.md 2장](MODELS.md#2-모델-종류와-선정-이유).

## 5. 평가 방법
- **우리 캐릭터 정답**(학습에 안 씀): 미쿠 v2 · 테토 v2 의 손으로 나눈 레이어. 손목·테토 손 정답은 `eval_gt.py`.
- A 모델
  - **세부 mIoU**: 라벨 23개 각각의 IoU 평균
  - **큰 묶음 mIoU**: 머리·얼굴·몸통·팔 l·팔 r·다리 등 9개로 묶어서 IoU 평균. 리깅에 실제로 필요한 단위
  - **팔다리 관절 PCK@0.05**: 어깨·팔꿈치·손목·다리 뿌리·무릎 × 좌우 10개 중 오차가 캐릭터 크기 5% 안인 비율
- B 모델: **재현**(정답 레이어마다 가장 잘 맞는 예측 덩어리 IoU 평균), **정밀**(예측 덩어리마다 가장 잘 맞는 정답 IoU 평균)
- [Claude] seed 2개 이상 + 두 seed 평균(앙상블)으로 비교. seed 만 바꿔도 0.07~0.09 흔들려서예요.
- 게임 검증 세트 점수는 데이터마다 검증 세트가 달라서 모델끼리 비교하지 않아요.

## 6. 결과

### 6.1 A. 이름 있는 분할 + 관절 (앙상블 기준, 모든 seed 숫자는 MODELS.md)
| 모델 | 학습 데이터 | 미쿠 세부 / 큰 묶음 | 테토 세부 / 큰 묶음 | 트윈테일 미쿠 / 테토 | 뒤쪽 팔(큰 묶음 팔 r) 미쿠 / 테토 | 관절 PCK 미쿠 / 테토 |
|---|---|---|---|---|---|---|
| ens_v2 | normal | 0.488 / 0.699 | 0.455 / 0.697 | 0.00 / 0.00 | – | 1.00 / 0.80 |
| ens_dwt | dorm wait (트윈테일 라벨 고침) | 0.473 / 0.712 | 0.450 / 0.732 | 0.46 / 0.54 | 0.12 / 0.14 | 1.00 / 0.90 |
| ens_ak | Arknights Relax | 0.472 / 0.668 | 0.491 / 0.617 | 0.31 / 0.10 | 0.05 / 0.06 | 0.90 / 0.90 |
| **ens_akd** | **Arknights Relax + dorm wait** | **0.563 / 0.780** | 0.596 / 0.779 | 0.55 / **0.82** | 0.22 / 0.23 | 0.90 / 0.90 |
| ens_all3 | + 무기 뺀 normal + 모든 동작 (44,981장) | 0.550 / 0.731 | 0.582 / 0.801 | 0.46 / 0.38 | 0.11 / 0.18 | 0.90 / 0.90 |
| ens_akdaug | akd + 팔 벌린 자세 (9,500장) | 0.538 / 0.756 | **0.611 / 0.841** | **0.60** / 0.77 | 0.19 / **0.37** | 0.90 / 0.90 |

### 6.2 B. 이름 없는 분할 (SAM2)
| 모델 | 학습 데이터 | 미쿠 재현 / 정밀 | 테토 재현 / 정밀 |
|---|---|---|---|
| base_sam_s | (학습 없음) | 0.557 / 0.476 | 0.570 / 0.395 |
| **sam_s** | dorm wait | 0.522 / **0.683** | 0.555 / **0.591** |
| sam_ak | Arknights Relax | 0.542 / 0.557 | 0.443 / 0.370 |
| sam_akd | Arknights + dorm | 0.500 / 0.485 | 0.410 / 0.327 |

### 6.3 마지막 추천 모델 (중단 시점)
| 용도 | 모델 | 위치 |
|---|---|---|
| 관절 + 이름 있는 분할 | **ens_akd** (`akd_s0` + `akd_s1`) | `rig-data-ak/models/akd_s0`, `akd_s1` (`best.pt`) |
| 이름 없는 분할 | **sam_s** | `rig-data-dorm/models/sam_s` |

## 7. 무엇을 배웠나

### 잘 된 것
- **데이터 자동 생성은 믿을 만해요.** 원본 렌더와 픽셀 비교로 추출이 맞는지 확인했고, 검사를 통과한 세트만 썼어요(실패율 0.1% 안팎).
- **관절**: 처음 모델부터 팔다리 관절 90% 안팎이 캐릭터 크기 5% 안. DWPose 가 SD 체형에서 실패하던 문제를 대신할 수 있는 수준이에요.
- **데이터를 합치면 좋아졌어요**: 정면(Arknights) + 3/4 각도(dorm) 를 합친 `ens_akd` 가 각각보다 0.1 가까이 좋고, seed 흔들림도 작아졌어요.
- **트윈테일**: 라벨 규칙을 고친 뒤 0 → 0.5~0.8.
- **팔 벌린 자세 증강**: 몸 밖으로 나온 팔은 확실히 좋아짐(테토 앞쪽 팔 0.74 → 0.95, 뒤쪽 팔 0.23 → 0.37).

### 안 된 것과 이유
| 문제 | 이유 (확인한 것 / 짐작) |
|---|---|
| **몸 앞에 겹친 뒤쪽 팔** (미쿠 뒤쪽 소매가 몸통으로 칠해짐) | 확인: 게임 chibi 는 먼 팔을 **몸 뒤에** 그려요. 미쿠·테토는 먼 소매가 치마·몸통 **앞에** 겹쳐 있어요. 이런 예가 학습 데이터에 없어요. 팔을 벌리는 증강으로도 생기지 않아요 |
| **손** (0.3~0.5) | 짐작: chibi 손은 몇 픽셀짜리 작은 조각이고 총·소매에 가려진 예가 많음 |
| 데이터를 크게 늘린 all3 이 오히려 나빠짐 | 짐작: 서 있기 그림 비중이 1/4 로 줄고 에포크가 20 → 6. 원인은 나눠 보지 않았어요 |
| SAM2 는 데이터를 합치면 나빠짐 | 짐작: dorm 은 큰 조각, Arknights 는 잘게 나뉜 슬롯이라 "어디까지 한 덩어리인지" 기준이 섞임 |
| 평가가 흔들림 | 평가 캐릭터가 미쿠·테토 두 명뿐. 한 seed 결과로 판단하면 틀리기 쉬워요 |

## 8. 다시 시작한다면
1. **그리는 순서 증강**: 팔을 벌릴 때 일부 그림에서 먼 팔 슬롯을 몸통 앞으로 옮겨 그리기 (Spine drawOrder). "몸 앞에 겹친 먼 팔" 예를 직접 만들 수 있어요.
2. **평가 캐릭터 늘리기**: 1~9단계를 끝낸 캐릭터를 정답으로 추가.
3. Arknights 에도 팔 벌린 자세 증강(Spine 3.8 용 `rigBend` 따로 필요).
4. 이름 없는 분할: 데이터별로 나눈 정도 맞추기, Mask2Former 비교.
5. 학습한 관절을 Stretchy Studio `.stretch` 로 넘기는 연결(6단계)은 아직 안 했어요.

## 9. 어디에 무엇이 있나

### 코드 (저장소, 브랜치 `rigging-model`)
| 파일 | 내용 |
|---|---|
| `tools/rigdata/gfl_extract.py`·`.js` | 소녀전선 추출 (`--variant dorm`, `--hide-map` 무기 숨기기, `rigBend` 뼈 돌리기) |
| `tools/rigdata/ak_extract.py`·`.js` | Arknights 추출 |
| `tools/rigdata/gfl_check.py` | 검사 |
| `tools/rigdata/slot_map.py`, `slot_rules*.json`, `slot_overrides.json` | 라벨 |
| `tools/rigdata/joints.py` | 관절 |
| `tools/rigdata/build_dataset.py`, `merge_index.py` | 데이터셋 |
| `tools/rigdata/pose_aug.py` | 팔 벌린 자세 증강 |
| `tools/rigdata/rigmodel.py`, `train_rigmodel.py`, `eval_rigmodel.py` | A 모델 |
| `tools/rigdata/layer_seg.py` | B 모델 (SAM2) |
| `tools/rigdata/eval_gt.py`, `eval_gt.json` | 미쿠·테토 평가 정답 |
| `tests/test_*.py` | 시험 (추출 회귀 시험은 `I2L_ASSETS` 필요) |

### 데이터와 모델 (저장소 밖, 공개하지 않음)
| 폴더 | 내용 | 모델 | 크기 (2026-12-05) |
|---|---|---|---|
| `rig-data` | 옛 추출본 (버그 고치기 전) | v1 | 2.1GB |
| `rig-data-v2` | 소녀전선 normal | v2, v2_seed1, ens_v2 | 2.0GB |
| `rig-data-dorm` | 소녀전선 dorm (+ `aug/` 팔 벌린 자세) | dw·dwt·sam_s 등 | 3.7GB |
| `rig-data-ak` | Arknights + 합친 학습 목록(`_dataset/index_ak_dorm.json`, `index_all3.json`, `index_akd_aug.json`) | ak·akd·all3·akdaug·sam_ak·sam_akd | 14GB |
| `rig-data-nw` | 소녀전선 normal 무기 뺌 | – | 1.9GB |

- 모델 폴더: `<데이터 폴더>/models/<이름>/` — `config.json`(설정), `log.jsonl`(에포크별 기록), `best.pt`·`last.pt`(가중치), `eval/`(점수 `eval.json`, 확인 그림 `miku_v2.png`·`teto_v2.png`).
- 팔 벌린 자세 확인 시트: `rig-data-dorm/gfl/_aug/sheet_0.png` ~ `sheet_3.png`.
- 모두 합쳐 약 24GB. 지울지는 사용자가 정해요.
- 이 PC 의 실제 경로는 `CLAUDE.local.md`.

### 다시 돌리는 명령 (예: 지금 추천 모델)
```bash
# 데이터 폴더를 I2L_RIGDATA 로
I2L_RIGDATA=<rig-data-ak> python tools/rigdata/train_rigmodel.py --epochs 20 --name akd_s0 --seed 0 --index index_ak_dorm.json
I2L_RIGDATA=<rig-data-ak> python tools/rigdata/eval_rigmodel.py --name akd_s0
I2L_RIGDATA=<rig-data-ak> python tools/rigdata/eval_rigmodel.py --name ens_akd --ensemble akd_s0 akd_s1
```
처음부터 데이터를 만드는 순서는 [PIPELINE.md](PIPELINE.md)와 [DATA.md](DATA.md).
