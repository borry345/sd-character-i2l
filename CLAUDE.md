# sd-character-i2l: Claude 작업 안내

캐릭터 그림 한 장을 **리깅할 수 있게 나눈 레이어**(PSD + PNG)로 만드는 도구 모음이에요.
레이어 나누기 1~9단계의 뼈·자세는 나눔 확인용 테스트예요. 그렇게 적으세요.
게임 에셋(Spine)으로 **마스크 모델과 관절 모델**을 학습하는 일은 **2026-12-05 에 중단했어요**(사용자 결정). 데이터·모델·결과 정리는 `docs/rigging_plan/REPORT.md`, 자세한 기록은 같은 폴더(INTENT, PLAN, HANDOFF, PIPELINE, MODELS, DATA)에 있어요. 사용자가 다시 시작하자고 하기 전에는 새 학습을 하지 마세요. 다시 시작하면 MODELS.md 의 실험 기록 표에 한 줄씩 추가하세요. 메시·가중치·내보내기는 Stretchy Studio에 맡겨요.
- 추출한 에셋과 거기서 만든 데이터는 **저장소 밖**에 두세요. 위치는 환경 변수 `I2L_RIGDATA`(만든 데이터)와 `I2L_ASSETS`(받은 에셋)로 정해요. `result/`·`webui_projects/`에도 넣지 마세요.
- 게임 에셋으로 이미지 생성 모델(See-through 등)은 학습하지 않아요.

## 폴더
- `sources/` : 작업할 그림을 사용자가 넣는 곳. 이 안의 파일은 커밋하지 않아요.
- `result/` : 결과물을 저장하는 곳. 그림마다 `result/<그림 이름>/` 아래에 두세요. 커밋하지 않아요.
- `tools/` : 도구 (설명은 `docs/TOOLS.md`). 설치는 `tools/install.ps1`(`install.sh`)
- `webui/` : 1~9단계 작업 페이지 (8·9단계는 `webui/rig.py`) (`tools\webui.ps1`, 사용 안내는 `docs/WEBUI_GUIDE.md`, 기능 표는 `docs/WEBUI.md`, 서버·작업 방식·중단 확인은 `docs/WEBUI_SERVER.md`). 페이지의 결과는 `result/`가 아니라 `webui_projects/<그림 이름>/`에 저장해요(커밋하지 않음). `tests/` : 페이지 시험
- `docs/WORKFLOW.md` : 단계별 작업 흐름. **작업 전에 꼭 읽으세요.** `docs/TROUBLESHOOTING.md`: 막혔을 때.
- `examples/miku/` : 끝까지 해 본 예시 (입력, 중간 결과, 최종 레이어)

## 실행 환경
- 도구는 `env/`(파이썬), `hf_cache/`(모델), `see-through/`(코드)가 필요해요.
  저장소 폴더에 없으면 환경 변수 `I2L_ROOT`가 그 셋이 있는 폴더를 가리켜야 해요.
  이 PC의 위치는 `CLAUDE.local.md`에 있어요(있을 때만). 없으면 사용자에게 묻거나 `docs/INSTALL.md`대로 설치하세요.
- 파이썬: `$I2L_ROOT\env\Scripts\python.exe` (venv) 또는 `env\python.exe` (conda)
- PowerShell에서 .ps1이 막히면: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`
- GPU 한 장으로 돌려요. See-through 한 번에 몇 분 걸리니 백그라운드로 돌리세요.

## 시작 명령
```powershell
$env:I2L_ROOT = '<env·hf_cache·see-through가 있는 폴더>'
& tools\run_seethrough.ps1 -Src char.png -Extra @('--no_group_offload','--tblr_split','--seed','0')
```
- `-Src`에 파일 이름만 쓰면 `sources/`에서 찾고, `-OutDir`를 빼면 `result/<그림 이름>/`에 저장해요.
- 여러 seed를 돌릴 땐 seed마다 `-OutDir result\<이름>\seed<N>`처럼 나누세요.

## 일하는 방식
- **자동 파이프라인이 아니에요.** `docs/WORKFLOW.md`에서 ✋ 표시가 있는 단계는 사람이 골라요.
  - 예: seed 고르기, 자를 선 긋기(관절·손목·트윈테일), 앞뒤 순서, 표정·손 모양 고르기
  - 그 단계에서는 확인 이미지를 만들어 보여 주고, 사용자가 정할 때까지 멈추세요. 대신 정하지 마세요.
- 단계마다 **확인 이미지**를 만들어 결과를 보고 판단하세요. 이미지 안의 글자는 한국어로 쓰세요(PIL은 `C:/Windows/Fonts/malgun.ttf`).
- 사용자에게는 한국어로 답하세요.
- 중간 파일은 `result/<그림 이름>/` 아래에 단계별 폴더로 두세요. `sources/`의 원본은 고치지 마세요.

## 검증 정책
- **객관적 반려 원칙**: 재현 가능한 실패 증거 없이 주관적이거나 비현실적인 조건을 근거로 반려하지 않아요. 반려할 때는 재현 명령어와 실패 로그를 꼭 붙여요.
- **결정론적 통과 기준**: 빌드·테스트 같은 객관적인 검증 결과를 통과 기준으로 삼아요. 재현 가능한 실패 증거가 없으면 그 반려 사유는 기각해요. 빌드와 필수 테스트가 통과하면 검증 PASS.
- **버전 및 테스트 무결성**: 검증 대상 Commit Hash를 고정하고, 바뀌면 다시 검증해요. 테스트를 지우거나 약하게 하거나 건너뛰어서 통과시키면 안 돼요.
- **수정 범위 제한**: 태스크 범위를 벗어난 수정, 불필요한 리팩터링·방어 코드 추가는 하지 않아요.
- **반복 반려 차단**: 같은 태스크가 2번 반려되면 원인 분석을 꼭 해요. 3번 반려되면 자동 수정을 멈춰요(서킷 브레이커).
- **시각적 검증 의무화**: UI를 바꾸면 여러 화면 크기와 확대·축소 환경에서 스크린샷을 찍고 실제 렌더링 결과를 확인해요. 코드상 정상이라는 이유만으로 UI 검증을 통과시키지 않아요.
  - 이 저장소에서는 `env\Scripts\python.exe tests\e2e_webui.py --shots <폴더>`가 탭마다 z67·z100·z150·z200·narrow 스크린샷을 남겨요. 바뀐 화면은 그 스크린샷을 직접 열어 봐요.

## 저장소 관리
- `sources/`, `result/`, `env/`, `hf_cache/`, `see-through/`는 커밋하지 않아요(.gitignore).
- 커밋·푸시는 사용자가 요청할 때만 하세요. 개인 경로나 이메일을 문서·코드에 넣지 마세요.
