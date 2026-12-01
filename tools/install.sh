#!/usr/bin/env bash
# Linux / WSL2 version of tools/install.ps1 (same steps; steps already done are skipped).
#
#   bash tools/install.sh                 # venv in <repo>/env, CUDA wheel picked from the driver
#   bash tools/install.sh --dry-run       # only print what would run
#   bash tools/install.sh --root /data/i2l --models --dev
#
# Options: --root DIR  --python PY  --env venv|conda  --cuda auto|cu128|cu126|cpu  --models  --skip-sam2  --dev  --dry-run
# Not tested on a real Linux GPU box yet (written from docs/INSTALL.md; tested: dry-run and syntax).
# Note: tools/run_seethrough.ps1 needs PowerShell 7 (pwsh) on Linux; the web page calls pwsh there.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$REPO"; PYTHON=""; ENVTYPE="venv"; CUDA="auto"; MODELS=0; SKIP_SAM2=0; DEV=0; DRY=0
ST_COMMIT="e4cb250dc69defe6f982168dab684aa461552b5b"
SAM2_COMMIT="c2ec8e14a185632b0a5d8b161928ceb50197eddc"
TORCH="2.8.0"; TV="0.23.0"; TA="2.8.0"

while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="$2"; shift 2;;
    --python) PYTHON="$2"; shift 2;;
    --env) ENVTYPE="$2"; shift 2;;
    --cuda) CUDA="$2"; shift 2;;
    --models) MODELS=1; shift;;
    --skip-sam2) SKIP_SAM2=1; shift;;
    --dev) DEV=1; shift;;
    --dry-run) DRY=1; shift;;
    -h|--help) sed -n '2,11p' "$0"; exit 0;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
done
case "$CUDA" in auto|cu128|cu126|cpu) ;; *) echo "--cuda: auto|cu128|cu126|cpu" >&2; exit 2;; esac
case "$ENVTYPE" in venv|conda) ;; *) echo "--env: venv|conda" >&2; exit 2;; esac
mkdir -p "$ROOT" 2>/dev/null || true
ROOT="$(cd "$ROOT" 2>/dev/null && pwd || echo "$ROOT")"

say() { echo "[install] $*"; }
step() { echo; echo "== $*"; }
warn() { echo "[install] 주의: $*" >&2; }
run() {  # run [--cwd DIR] cmd...
  local cwd="$ROOT"
  if [ "$1" = "--cwd" ]; then cwd="$2"; shift 2; fi
  if [ $DRY = 1 ]; then echo "  (dry-run) [$cwd] $*"; return 0; fi
  echo "  > $*"
  (cd "$cwd" && "$@")
}
pyok() { [ -x "$1" ] && "$1" -c "$2" >/dev/null 2>&1; }

step "0. 확인"
say "저장소: $REPO"
say "설치 위치(Root): $ROOT"
if printf '%s' "$ROOT" | LC_ALL=C grep -q '[^ -~]'; then warn "경로에 영문이 아닌 글자가 있어요 (docs/INSTALL.md 0단계)."; fi
command -v git >/dev/null || { echo "git이 없어요" >&2; exit 1; }
FREE=$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2{printf "%d", $4/1048576}')
[ -n "${FREE:-}" ] && say "디스크 여유: ${FREE} GB" && [ "$FREE" -lt 25 ] && warn "디스크 여유가 25GB보다 적어요."
DRV=0
if command -v nvidia-smi >/dev/null; then
  Q=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits | head -1)
  # 'CUDA Version: 13.1' (older drivers) or 'CUDA UMD Version: 13.3' (driver 610+)
  DRV=$(nvidia-smi | sed -n 's/.*CUDA \(UMD \)\{0,1\}Version: *\([0-9.]*\).*/\2/p' | head -1)
  say "GPU: $Q, 드라이버 CUDA $DRV"
  VRAM=$(echo "$Q" | awk -F, '{gsub(/ /,"",$2); print $2}')
  [ "${VRAM:-0}" -lt 8000 ] && warn "GPU 메모리가 8GB보다 적어요. See-through가 겨우 돌거나 실패할 수 있어요."
else
  warn "nvidia-smi가 없어요. NVIDIA GPU 없이는 See-through(4bit 양자화)가 돌아가지 않아요."
fi
ver_ge() { awk -v a="$1" -v b="$2" 'BEGIN{exit !(a+0 >= b+0)}'; }
if [ "$CUDA" = auto ]; then
  if ver_ge "${DRV:-0}" 12.8; then CUDA=cu128; elif ver_ge "${DRV:-0}" 12.6; then CUDA=cu126; else CUDA=cpu; fi
  [ "$CUDA" = cpu ] && warn "CUDA 12.6 이상 드라이버가 없어서 CPU용 torch를 넣어요."
fi
say "torch 종류: $CUDA"

step "1. 파이썬 환경 ($ENVTYPE)"
ENVDIR="$ROOT/env"; PY="$ENVDIR/bin/python"
if pyok "$PY" 'import sys; assert sys.version_info[:2]==(3,12)'; then
  say "있음: $PY (건너뜀)"
elif [ -e "$PY" ]; then
  echo "$ENVDIR 의 파이썬이 3.12가 아니에요" >&2; exit 1
elif [ "$ENVTYPE" = venv ]; then
  if [ -z "$PYTHON" ]; then
    for c in python3.12 python3 python; do
      if command -v "$c" >/dev/null && "$c" -c 'import sys; assert sys.version_info[:2]==(3,12)' 2>/dev/null; then PYTHON="$(command -v "$c")"; break; fi
    done
  fi
  if [ -z "$PYTHON" ]; then
    if [ $DRY = 1 ]; then PYTHON="<python3.12>"; warn "Python 3.12가 없어요 (예: sudo apt install python3.12 python3.12-venv)";
    else echo "Python 3.12를 찾지 못했어요. --python 경로를 주거나 설치하세요 (sudo apt install python3.12 python3.12-venv)" >&2; exit 1; fi
  fi
  say "Python: $PYTHON"
  run "$PYTHON" -m venv "$ENVDIR"
  run "$PY" -m pip install --upgrade pip
else
  command -v conda >/dev/null || { echo "conda가 없어요" >&2; exit 1; }
  run conda create -p "$ENVDIR" python=3.12 -y
fi

step "2. PyTorch $TORCH ($CUDA)"
if pyok "$PY" "import torch; assert torch.__version__=='$TORCH+$CUDA'"; then say "있음 (건너뜀)"
else run "$PY" -m pip install "torch==$TORCH+$CUDA" "torchvision==$TV+$CUDA" "torchaudio==$TA+$CUDA" --index-url "https://download.pytorch.org/whl/$CUDA"; fi

step "3. See-through (${ST_COMMIT:0:7})"
ST="$ROOT/see-through"; MARK="$ST/.i2l_installed"
if [ -f "$MARK" ] && [ "$(cat "$MARK")" = "$ST_COMMIT" ] && pyok "$PY" 'import diffusers, bitsandbytes, psd_tools'; then say "있음 (건너뜀)"
else
  [ -d "$ST/.git" ] || run git clone https://github.com/mitmul/see-through "$ST"
  run --cwd "$ST" git checkout "$ST_COMMIT"
  if [ ! -e "$ST/assets" ]; then run --cwd "$ST" ln -s common/assets assets; fi
  run --cwd "$ST" "$PY" -m pip install -r requirements.txt -r requirements-inference-bnb.txt
  [ $DRY = 1 ] || echo "$ST_COMMIT" > "$MARK"
fi

step "4. SAM2 (text_layers.py)"
if [ $SKIP_SAM2 = 1 ]; then say "--skip-sam2: 건너뜀"
elif pyok "$PY" 'import sam2'; then say "있음 (건너뜀)"
else
  run "$PY" -m pip install "hydra-core>=1.3.2" "iopath>=0.1.10"
  run env SAM2_BUILD_CUDA=0 "$PY" -m pip install --no-deps --no-build-isolation "git+https://github.com/facebookresearch/segment-anything-2@$SAM2_COMMIT"
fi

step "5. 테스트 도구 (--dev)"
if [ $DEV = 0 ]; then say "건너뜀"
elif pyok "$PY" 'import pytest, playwright'; then say "있음 (건너뜀)"
else run "$PY" -m pip install pytest playwright; fi

step "6. 모델"
if [ $MODELS = 0 ]; then say "건너뜀: 처음 실행할 때 $ROOT/hf_cache 로 받아요 (--models로 지금 받기)"
else
  run env HF_HOME="$ROOT/hf_cache" "$PY" -c "
from huggingface_hub import snapshot_download as s
s('24yearsold/seethroughv0.0.2_layerdiff3d_nf4'); s('24yearsold/seethroughv0.0.1_marigold_nf4')
s('frankjoshua/juggernautXL_version6Rundiffusion', allow_patterns=['*.json', '*.txt'])
s('diffusers/stable-diffusion-xl-1.0-inpainting-0.1', allow_patterns=['model_index.json', '*/config.json', 'scheduler/*', 'tokenizer*/*', '*.fp16.safetensors'])
s('IDEA-Research/grounding-dino-base'); s('facebook/sam2.1-hiera-large')
print('models ok')"
fi

step "7. 설치 확인"
if [ $DRY = 1 ]; then echo "  (dry-run) $PY tools/selftest_psd_report.py <temp>"
else
  OUT="${TMPDIR:-/tmp}/i2l_selftest"
  if "$PY" "$REPO/tools/selftest_psd_report.py" "$OUT" 2>&1 | grep -q 'SELFTEST OK'; then say "PSD 자체 테스트: SELFTEST OK"
  else echo "PSD 자체 테스트 실패" >&2; exit 1; fi
fi
command -v pwsh >/dev/null || warn "pwsh(PowerShell 7)가 없어요. 생성(run_seethrough.ps1)에 필요해요: https://learn.microsoft.com/powershell/scripting/install/installing-powershell-on-linux"
[ "$ROOT" != "$REPO" ] && say "저장소 밖에 설치했어요: export I2L_ROOT='$ROOT'"
say "끝. 웹 페이지: bash tools/webui.sh"
