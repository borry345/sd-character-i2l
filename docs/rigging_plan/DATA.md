# 데이터와 학습 정리 (Data)

게임 에셋으로 마스크·관절 모델을 학습할 때 **무엇을 어떻게 만들었고, 어디에 있고, 어떤 값으로 학습했는지** 한곳에 모은 문서예요.
계획과 단계별 기록은 [PLAN.md](PLAN.md), 이어받는 방법은 [HANDOFF.md](HANDOFF.md), 지킬 조건은 [INTENT.md](INTENT.md)에 있어요.

- 경로는 환경 변수 기준으로 적어요. 이 PC의 실제 값은 `CLAUDE.local.md`에 있어요.
  - `<I2L_ASSETS>`: 받은 에셋 폴더 (get-game-asset-gfl). 원본과 원본 렌더(`data/rendered`)가 있어요.
  - `<I2L_RIGDATA>`: 에셋에서 만든 데이터와 모델. **저장소 밖, 커밋·공개하지 않아요.**
- 표시: 👤 = 사용자가 정함, 🤖 = Claude 가 정함("검증 정책을 지키며 알아서 진행" 이후). 🤖 는 다시 보고 바꿀 수 있는 결정이에요.

---

## 1. 전체 흐름

```
<I2L_ASSETS>/data/raw (Spine 2.1 원본)
  │ gfl_extract.py  ── 원본 렌더러(pixi.js + Spine 2.1)를 헤드리스 Chrome 에서 그대로 사용
  ▼
<I2L_RIGDATA>/gfl/<세트>__normal/   자세마다 전체 그림·슬롯 번호 지도·뼈 위치
  │ gfl_check.py    ── 모든 자세를 원본 렌더 프레임과 픽셀 비교 + 합성·라벨·뼈 검사
  │ slot_map.py     ── 슬롯 이름 → 우리 라벨 23개
  │ joints.py       ── 라벨이 붙은 슬롯의 뼈 → 관절 12개
  │ build_dataset.py ── 세트 거르기 + 학습/검증 나누기 → index.json
  ▼
train_rigmodel.py → <I2L_RIGDATA>/models/<이름>/  →  eval_rigmodel.py (소녀전선 검증 + 우리 캐릭터 정답)
```

## 2. 단계별 과정과 결정

### 2.1 추출 (`gfl_extract.py`, `gfl_extract.js`)
- 소녀전선 chibi, Spine 2.1.17 (세트 708개 중 렌더까지 끝난 것).
- 🤖 렌더러를 새로 만들지 않고, 에셋 폴더가 `rendered` 를 만들 때 쓴 런타임을 그대로 써요 → 원본 렌더와 픽셀 단위로 비교할 수 있어요.
- 🤖 **normal 버전만** 썼어요. (dorm 버전은 아직 안 씀. 총이 몸을 덜 가리고 wait·sit·lying·pick·move 동작이 우리 동작 목록과 겹친다는 사용자 지적 → 다음 작업)
- 👤 뺀 세트: Hydra(기계), Destroyer(깨진 세트) → `<I2L_RIGDATA>/gfl/exclude.json`
- 🤖 세트마다 자세 14개: 기본 자세(`setup`), wait 0초(`wait0`), 애니메이션 12장(`frames/`). 애니메이션은 이름순으로 돌아가며, 프레임 번호는 세트 이름으로 seed 를 정한 무작위(30fps 격자 = 원본 렌더 프레임과 같은 시간).
- 🤖 자세마다 Spine 인스턴스를 새로 만들어요(원본 렌더러의 스프라이트 캐시 문제 회피). 그 대신 생기는 "이전 스프라이트가 남는" 문제는 지금 첨부물이 아닌 스프라이트·메시를 숨겨서 고쳤어요(Jill, 회귀 시험 `tests/test_gfl_regression.py`).

### 2.2 검사 (`gfl_check.py`)
| 검사 | 기준 | 대상 |
|---|---|---|
| 렌더 일치 | 원본 렌더 프레임과 채널 차이 ≤ 2. 다르면 원본 렌더러 순서로 다시 그린 것이 같아야 통과 | 모든 자세 |
| 슬롯 합성 | 슬롯별 그림을 쌓으면 전체 그림과 PSNR ≥ 40dB | 기본 자세, wait0 |
| 라벨 덮음 | 알파 ≥ 128 인데 라벨 없는 픽셀 ≤ 0.5% | 모든 자세 |
| 뼈 좌표 | region 첨부물 중심(뼈 변환)이 그 슬롯 그림 범위 안 | 기본 자세, wait0 |

- 결과: 9,432개 중 실패 8개(6세트). 원인은 [PLAN.md](PLAN.md#검사에서-찾은-추출기-버그와-다시-추출-rig-data-v2)에 있어요. 🤖 기준은 낮추지 않고 그 세트를 데이터셋에서 뺐어요.

### 2.3 슬롯 이름 → 라벨 (`slot_map.py`, `slot_rules.json`, `slot_overrides.json`)
- 👤 라벨 묶음: 옆머리 따로, 트윈테일(`tail_hair`) 따로, 몸통+치마(`torso`) 합침, 무기(`weapon`) 따로.
- 라벨 23개 + 배경: `headwear, front_hair, side_hair, back_hair, tail_hair, face, eye_l, eye_r, eyes_both, mouth, torso, arm_upper_l/r, arm_lower_l/r, hand_l/r, leg_upper_l/r, leg_lower_l/r, accessory, weapon`. 그림자는 `ignore`(= 배경).
- l/r = **그림 기준**(그림 왼쪽 = `_l`). 저장소 전체 규칙과 같아요.
- 🤖 정하는 순서:
  1. 정규식 규칙(이름을 소문자로, 안 맞으면 `-`·`_` 지우기 → 끝 `s`+숫자 떼기 → 앞 글자 하나(a·b·c·h·q) 떼기)
  2. **좌우는 위치로**: 이름의 L/R 기준이 세트마다 달라서(캐릭터 기준·그림 기준이 섞임), 팔 전체·다리 전체·눈 묶음의 평균 x 로 정해요.
  3. **팔이 `hand` 번호로만 나뉜 세트는 뼈 깊이로** 상완/하박/손.
  4. **위·아래 마디 번호가 반대인 세트는 뼈 계층으로** 바꿔요(부모 = 위 마디).
  5. 세트별 수정(`slot_overrides.json`, 처음 18세트만 사람 눈으로 확인).
- 🤖 애매한 이름(`hair1`, `tail`, `left` 등)은 **일부러 비워요**. 비운 슬롯은 학습에서 무시(255)라 틀린 정답이 되지 않아요.
- 전체 결과: 슬롯 23,020개 중 83% 라벨, 못 붙인 픽셀 15.4%.
- 알려진 문제: 트윈테일은 이름으로 거의 못 찾아요(`plait`, `mawei` 등 일부만) → 다른 세트의 트윈테일은 옆머리·뒷머리로 들어가 있어요.

### 2.4 관절 (`joints.py`)
- 관절 12개 = 그 부위 슬롯이 붙은 뼈의 시작점: `head`(얼굴 슬롯 뼈 = **머리 회전 중심, 얼굴 가운데쯤**), `hip`(몸통 중 가장 큰 슬롯), `shoulder`(상완), `elbow`(하박), `wrist`(손), `leg`(허벅지 = 다리 뿌리), `knee`(종아리).
- 🤖 팔·다리는 뼈가 조상 → 자손으로 이어지는 슬롯 조합을 골라요.
- 🤖 검사: 사슬 순서, 관절이 그 부위 그림에서 (발밑~머리 기준점 높이)의 8% 안(`MAX_GAP`). 548/685세트 통과.
- 미쿠 테스트 뼈의 `head` 는 목(얼굴 아래)이라 뜻이 달라요. 평가에서 참고만 해요.

### 2.5 데이터셋 (`build_dataset.py`)
- 🤖 세트 거르기 (하나라도 걸리면 뺌, 이유는 `index.json` 의 `rejected`):
  - `gfl_check` 실패
  - 관절 검사 실패
  - 못 붙인 픽셀 > 20% (`MAX_UNKNOWN`. 처음 5% → 300세트뿐이라 20% 로. 무시 픽셀은 틀린 정답이 아니라서)
  - 얼굴·눈 라벨 없음 (로봇·가면)
- 🤖 학습/검증: **캐릭터 이름**(세트 이름의 첫 낱말)의 crc32 로 10% 를 검증(`VAL_PCT`). 같은 캐릭터의 다른 옷은 같은 쪽.
- 결과: **481세트, 6,733장** (학습 437세트 6,117장, 검증 44세트 616장).

### 2.6 모델과 학습 (`rigmodel.py`, `train_rigmodel.py`)
- 🤖 모델 하나에 머리 두 개: 부위 분할(24클래스) + 관절 히트맵(12개). 인코더를 같이 써서 데이터를 아끼고 6GB GPU 에 맞아요.

| 항목 | 값 | 코드 |
|---|---|---|
| 인코더 | ConvNeXt-Tiny, 사전학습 `timm/convnext_tiny.in12k_ft_in1k` (공개 가중치, 처음 한 번 받아 `hf_cache/`) | `rigmodel.py:82`, `--backbone` |
| 디코더 | FPN, 채널 128, 출력 1/4 크기 | `rigmodel.py:82` |
| 크기 | 파라미터 약 2,830만 개, 파일 109MB | |
| 입력 | 384×384 (캐릭터 범위 정사각형, 여백 8%) | `rigmodel.py:15`, `crop_box` |
| 히트맵 | 1/4 크기(96×96), 가우시안 σ = 2칸 | `rigmodel.py:16-17` |
| 배치 | 12 | `train_rigmodel.py:114` `--bs` |
| 에포크 | **20** (기본값은 15, 실행할 때 20을 줌) | `:113` `--epochs` |
| 옵티마이저 | AdamW, weight decay 0.0001 | `:140` |
| 학습률 | 최대 0.0004, OneCycle (처음 5% 올림) | `:115` `--lr`, `:142` |
| 손실 | 부위: 교차 엔트로피(255 무시) + 관절: 히트맵 MSE × 200 | `:153`, `:116` `--kp_weight` |
| 정밀도 | 혼합 정밀도(float16) | |
| seed | 0 (v2), 1 (v2_seed1) | `:119` `--seed` |
| 저장 | `best.pt` = 검증 mIoU + PCK@0.05 합이 가장 높은 에포크, `last.pt` | |

- 🤖 증강 (`train_rigmodel.py:49-62`): 좌우 반전 50%(l/r 라벨·관절도 바꿈), 크기 0.85~1.15, 회전 ±12°, 이동 ±20px, 배경(회색 30% / 무작위 색 35% / 흰색 35%), 색조 돌리기 50%, 대비 0.8~1.2, 밝기 ±20.
- RTX 4050 6GB: 한 스텝 0.26초, GPU 3.2GB, 모델 하나 약 1.5시간.
- 실제로 쓴 값은 모델마다 `config.json`, 에포크별 점수는 `log.jsonl` 에 남아요.

### 2.7 평가 (`eval_rigmodel.py`)
- 같은 가중치면 같은 숫자(다시 평가해서 확인함).
- 소녀전선 검증(학습에 안 쓴 44세트): mIoU, PCK@0.05(관절 오차 ≤ 입력 한 변의 5%).
- **우리 캐릭터를 정답으로**: 손으로 나눈 레이어를 앞 → 뒤로 쌓아 "가장 많이 보이는 레이어"를 픽셀의 정답으로.
  - 미쿠 v2 (`examples/miku/final_v2`, 45레이어): 세부 라벨 mIoU, 큰 묶음 mIoU, 관절(`rig.json` 테스트 뼈) 오차.
  - 테토: **지금은 v1(큰 묶음만)으로 평가했어요. v2 가 있는 걸 놓친 실수예요.** → 테토 v2(`webui_projects/teto_chibi_sprite/final_v2`, 팔다리·트윈테일까지 나뉨)로 바꿀 예정.
- 🤖 같은 데이터로 seed 만 바꿔 편차를 쟀어요 → 미쿠·테토 큰 묶음이 0.07~0.09 흔들려요. 비교할 때는 seed 2개 이상으로.
- 앙상블: `--ensemble 모델1 모델2` (확률·히트맵 평균).

## 3. 데이터 폴더 구조 (`<I2L_RIGDATA>`)

```
<I2L_RIGDATA>/
├─ gfl/
│  ├─ exclude.json                    뺀 세트와 이유 (👤)
│  ├─ <세트>__normal/                 세트 하나 (이름의 공백 등은 '_')
│  │  ├─ extract.json                 세트 정보: 원본 파일, 애니메이션 목록, 자세별 원본 비교 결과
│  │  ├─ skeleton.json                원본 뼈대 (바이너리를 JSON 으로)
│  │  ├─ setup/  wait0/               full.png, labels.png, info.json, slots/NNN_<슬롯>.png
│  │  └─ frames/<애니메이션>_<프레임>/  full.png, labels.png, info.json (슬롯별 그림 없음)
│  │                                  (원본과 달랐던 자세는 full_replay.png = 원본 렌더러 순서로 다시 그린 것)
│  ├─ _check/report.json              검사 결과 (세트 → 자세 → 검사별 통과·숫자)
│  ├─ _map/                           mapping.json(세트 → 슬롯 → 라벨·정한 방법), summary.md, labels_gallery.png
│  ├─ _slots/<세트>.png               슬롯 확인 시트 (처음 18세트)
│  ├─ _joints/<자세>/                 joints.json(세트별 관절·검사), template.json(공통 뼈대), template.png, sets/
│  ├─ _dataset/index.json             학습 목록 (아래), aug_check.png(증강 확인 그림)
│  └─ _logs/                          추출·검사·학습 로그
└─ models/<이름>/                     config.json, log.jsonl, best.pt, last.pt, eval/(eval.json, miku_v2.png, …)
```

### 파일 형식
- `full.png`: 그 자세의 전체 그림 (RGBA). 캔버스와 원점은 원본 렌더(`rendered/.../meta.json`)와 같아요(기본 자세만 자기 범위).
- `labels.png`: 16비트, 픽셀마다 **가장 많이 보이는 슬롯 번호 + 1** (0 = 배경). 보이는 양 = 그 슬롯 알파 × 앞 슬롯들이 덮지 않은 비율, 전체 알파 < 0.5 면 배경.
- `info.json`: `width, height, origin`(발밑 원점의 그림 좌표), `draw_order_back_to_front`, `slots[]`(번호·이름·뼈·첨부물·종류·블렌드·`file`·`label_pixels`), `bones[]`(이름·부모·길이·`img` = 그림 좌표·`rotation`·`m` = 2×2 행렬).
- `_dataset/index.json`:
  - `classes`: `["background", "headwear", …, "weapon"]` (24개)
  - `joints`: `["head", "hip", "shoulder_l", "shoulder_r", "elbow_l", "elbow_r", "wrist_l", "wrist_r", "leg_l", "leg_r", "knee_l", "knee_r"]`
  - `samples[]`: `{set, split(train/val), dir, size, lut, joints}`. **학습 라벨 = `lut[labels.png 값]`** (0 = 배경, 255 = 무시). `joints` 는 그 자세의 그림 좌표.
  - `rejected`: 뺀 세트 → 이유, `rules`: `max_unknown`, `val_pct`.

### dorm 데이터 (`<I2L_RIGDATA>` 를 dorm 전용 폴더로)
- 세트 폴더 이름이 `<세트>__dorm`. `extract.json` 에 `variant`(dorm)와 `rendered_variant`(원본 렌더 폴더: dorm, 또는 중화기 대원은 normal)가 있어요.
- 학습 목록은 `_dataset/index_wait.json` (`build_dataset.py --anims wait --name wait`): wait 프레임만, 기본 자세·wait 0초는 뺌.
- 학습은 `--index index_wait.json`, 평가는 모델 config 의 index 를 따라가요. 다른 데이터의 검증으로 채점: `eval_rigmodel.py --val-data <다른 폴더> --val-index <목록> --tag <이름>` → `eval_<이름>/`.

## 4. 다시 만드는 명령

```powershell
# $env:I2L_ASSETS, $env:I2L_RIGDATA 설정 후 (값은 CLAUDE.local.md)
foreach ($i in 0..5) { Start-Process env\Scripts\python.exe "tools\rigdata\gfl_extract.py --all --frames 12 --shard $i/6" }
& env\Scripts\python.exe tools\rigdata\gfl_check.py --no-images      # 종료 코드 0 = 모두 통과
& env\Scripts\python.exe tools\rigdata\slot_map.py
& env\Scripts\python.exe tools\rigdata\joints.py --pose setup
& env\Scripts\python.exe tools\rigdata\build_dataset.py
& env\Scripts\python.exe tools\rigdata\train_rigmodel.py --epochs 20 --name v2 --seed 0
& env\Scripts\python.exe tools\rigdata\eval_rigmodel.py --name v2
& env\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

## 5. 모델 목록 (`<I2L_RIGDATA>/models`)

| 이름 | 데이터 | seed | 소녀전선 검증 mIoU / PCK | 미쿠 v2 큰 묶음 | 테토 v1 큰 묶음 | 미쿠 팔다리 관절 최대 오차 |
|---|---|---|---|---|---|---|
| v1 (옛 추출본 폴더) | 버그 고치기 전 485세트 | 0 | 0.607 / 0.939 | 0.747 | 0.700 | 3.3% |
| v2 | 481세트 | 0 | 0.623 / 0.942 | 0.657 | 0.645 | 3.3% |
| v2_seed1 | 481세트 | 1 | 0.604 / 0.941 | 0.722 | 0.733 | 2.9% |
| ens_v2 | v2 + v2_seed1 평균 | – | 0.622 / 0.945 | 0.699 | 0.697 | 3.3% |

- 관절 오차는 캐릭터 상자 한 변에 대한 비율이에요.
- 테토 점수는 v2 정답으로 바꾸면 다시 적어요.
