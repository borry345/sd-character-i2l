<#
Install everything docs/INSTALL.md describes, step by step. Steps already done are skipped, so it is safe
to run again (also to check an existing install).

  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
  & tools\install.ps1                      # venv in <repo>\env, CUDA wheel picked from the driver
  & tools\install.ps1 -DryRun              # only print what would run
  & tools\install.ps1 -EnvType conda       # conda env instead of venv (needs anaconda/miniconda)
  & tools\install.ps1 -Root D:\i2l -Models # env/hf_cache/see-through in D:\i2l (set I2L_ROOT=D:\i2l), pre-download models
  & tools\install.ps1 -Dev                 # + pytest and playwright for tests\ (uses installed Edge/Chrome)
  & tools\install.ps1 -Shortcut            # + desktop shortcut for the work page (docs/WEBUI_SERVER.md)

Options
  -Root      folder for env\, hf_cache\, see-through\ (default: the repo). Not the repo -> set I2L_ROOT to it.
  -EnvType   venv (tested) | conda
  -Python    python 3.12 to build the venv from (default: py -3.12, python3.12, %LOCALAPPDATA%\Programs\Python\Python312)
  -InstallPython  install Python 3.12 with winget when none is found
  -Cuda      auto | cu128 | cu126 | cpu   (auto: driver CUDA >= 12.8 -> cu128, >= 12.6 -> cu126)
  -Models    download the models now (about 15GB) instead of on first use
  -SkipSam2  leave out SAM2 (only text_layers.py needs it)
  -Dev       pytest + playwright
  -Shortcut  desktop shortcut that starts the work page; -JobMode detached (default) | attached
  -DryRun    print the commands, change nothing
#>
param(
  [string]$Root = '',
  [ValidateSet('venv', 'conda')][string]$EnvType = 'venv',
  [string]$Python = '',
  [switch]$InstallPython,
  [ValidateSet('auto', 'cu128', 'cu126', 'cpu')][string]$Cuda = 'auto',
  [switch]$Models,
  [switch]$SkipSam2,
  [switch]$Dev,
  [switch]$Shortcut,
  [ValidateSet('detached', 'attached')][string]$JobMode = 'detached',
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$Repo = Split-Path $PSScriptRoot -Parent
if (-not $Root) { $Root = $Repo }
$Root = [IO.Path]::GetFullPath($Root)
if (-not $DryRun -and -not (Test-Path $Root)) { New-Item -ItemType Directory -Force $Root | Out-Null }
$SeeThroughCommit = 'e4cb250dc69defe6f982168dab684aa461552b5b'
$Sam2Commit = 'c2ec8e14a185632b0a5d8b161928ceb50197eddc'
$TorchVer = '2.8.0'; $TvVer = '0.23.0'; $TaVer = '2.8.0'
$script:Failed = $false

function Say($t) { Write-Host "[install] $t" }
function Step($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }
function Warn($t) { Write-Host "[install] 주의: $t" -ForegroundColor Yellow }
function Run([string]$exe, [string[]]$argv, [string]$cwd = $Root) {
  $line = "$exe " + (($argv | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' ')
  if ($DryRun) { Write-Host "  (dry-run) [$cwd] $line"; return }
  Write-Host "  > $line"
  Push-Location $cwd
  # PowerShell 5.1 + 'Stop' turns any stderr line of a native program (git progress) into an error
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & $exe @argv 2>&1 | ForEach-Object { "$_" }; $rc = $LASTEXITCODE } finally { $ErrorActionPreference = $old; Pop-Location }
  if ($rc -ne 0) { throw "실패 (종료 코드 $rc): $line" }
}
function PyOk([string]$py, [string]$code) {
  if (-not $py -or -not (Test-Path $py)) { return $false }
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  & $py -c $code *> $null; $ok = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = $old
  return $ok
}

# ---------------------------------------------------------------- 0. checks
Step '0. 확인'
Say "저장소: $Repo"
Say "설치 위치(Root): $Root"
if ($Root -match '[^\x00-\x7F]') { Warn '경로에 영문이 아닌 글자가 있어요. CUDA·빌드 도구가 깨지기 쉬워요 (docs/INSTALL.md 0단계).' }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'git이 없어요. https://git-scm.com 에서 설치하세요.' }
$drive = Get-PSDrive -Name ($Root.Substring(0, 1)) -ErrorAction SilentlyContinue
if ($drive) {
  $free = [math]::Round($drive.Free / 1GB, 1); Say "디스크 여유: $free GB"
  if ($free -lt 25) { Warn '디스크 여유가 25GB보다 적어요 (환경 약 8.4GB + 모델 약 15GB).' }
}
$gpuName = ''; $vram = 0; $drvCuda = 0.0
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
  $q = (nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits | Select-Object -First 1)
  if ($q) { $gpuName, $vram = $q.Split(',') | ForEach-Object { $_.Trim() }; $vram = [int]$vram }
  # 'CUDA Version: 13.1' (older drivers) or 'CUDA UMD Version: 13.3' (driver 610+)
  $m = [regex]::Match((nvidia-smi | Out-String), 'CUDA (?:UMD )?Version:\s*([\d.]+)')
  if ($m.Success) { $drvCuda = [double]$m.Groups[1].Value }
  Say "GPU: $gpuName ($vram MiB), 드라이버 CUDA $drvCuda"
  if ($vram -lt 8000) { Warn "GPU 메모리가 8GB보다 적어요. See-through가 겨우 돌거나 실패할 수 있어요 (6GB에서 시험: 한 장 약 23분, 최대 5.9GB)." }
} else { Warn 'nvidia-smi가 없어요. NVIDIA GPU가 없으면 See-through(4bit 양자화)는 돌아가지 않아요.' }
if ($Cuda -eq 'auto') {
  if ($drvCuda -ge 12.8) { $Cuda = 'cu128' } elseif ($drvCuda -ge 12.6) { $Cuda = 'cu126' } else { $Cuda = 'cpu' }
  if ($Cuda -eq 'cpu') { Warn 'CUDA 12.6 이상 드라이버가 없어서 CPU용 torch를 넣어요. 생성(See-through)·SDXL 도구는 못 써요.' }
}
Say "torch 종류: $Cuda"

# ---------------------------------------------------------------- 1. python env
Step "1. 파이썬 환경 ($EnvType)"
$EnvDir = Join-Path $Root 'env'
$PY = @("$EnvDir\Scripts\python.exe", "$EnvDir\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($PY -and (PyOk $PY 'import sys; assert sys.version_info[:2]==(3,12)')) {
  Say "있음: $PY (건너뜀)"
} elseif ($PY) {
  throw "$EnvDir 의 파이썬이 3.12가 아니에요. 폴더를 지우거나 다른 -Root를 쓰세요."
} elseif ($EnvType -eq 'venv') {
  if (-not $Python) {
    $cands = @()
    if (Get-Command py -ErrorAction SilentlyContinue) { $p = (& py -3.12 -c 'import sys; print(sys.executable)' 2>$null); if ($LASTEXITCODE -eq 0) { $cands += $p } }
    $cands += @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", 'C:\Program Files\Python312\python.exe')
    $c = Get-Command python3.12 -ErrorAction SilentlyContinue; if ($c) { $cands += $c.Source }
    $Python = $cands | Where-Object { $_ -and (PyOk $_ 'import sys; assert sys.version_info[:2]==(3,12)') } | Select-Object -First 1
  }
  if (-not $Python) {
    if ($InstallPython) {
      Run 'winget' @('install', '-e', '--id', 'Python.Python.3.12', '--scope', 'user', '--accept-package-agreements', '--accept-source-agreements', '--silent')
      $Python = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    } elseif ($DryRun) { $Python = '<python3.12>'; Warn 'Python 3.12가 없어요 (-InstallPython으로 winget 설치 가능).' }
    else { throw 'Python 3.12를 찾지 못했어요. -Python <경로>를 주거나 -InstallPython (winget)을 쓰세요.' }
  }
  Say "Python: $Python"
  Run $Python @('-m', 'venv', $EnvDir)
  $PY = "$EnvDir\Scripts\python.exe"
  Run $PY @('-m', 'pip', 'install', '--upgrade', 'pip')
} else {
  $conda = @("$env:USERPROFILE\anaconda3", "$env:USERPROFILE\miniconda3", "$env:ProgramData\anaconda3", "$env:ProgramData\miniconda3") | Where-Object { Test-Path "$_\Scripts\conda.exe" } | Select-Object -First 1
  if (-not $conda) { throw 'conda를 찾지 못했어요 (anaconda3/miniconda3).' }
  # without these on PATH conda says "SSL module is not available" (docs/INSTALL.md)
  $env:PATH = "$conda;$conda\Library\mingw-w64\bin;$conda\Library\usr\bin;$conda\Library\bin;$conda\Scripts;$env:PATH"
  Run "$conda\Scripts\conda.exe" @('create', '-p', $EnvDir, 'python=3.12', '-y')
  $PY = "$EnvDir\python.exe"
}
if ($DryRun -and -not (Test-Path $PY)) { $PY = "$EnvDir\Scripts\python.exe" }

# ---------------------------------------------------------------- 2. torch
Step "2. PyTorch $TorchVer ($Cuda)"
$want = if ($Cuda -eq 'cpu') { "$TorchVer+cpu" } else { "$TorchVer+$Cuda" }
if (PyOk $PY "import torch; assert torch.__version__=='$want'") { Say "있음: torch $want (건너뜀)" }
else {
  Run $PY @('-m', 'pip', 'install', "torch==$TorchVer+$Cuda", "torchvision==$TvVer+$Cuda", "torchaudio==$TaVer+$Cuda", '--index-url', "https://download.pytorch.org/whl/$Cuda")
}
if (-not $DryRun -and $Cuda -ne 'cpu') {
  if (PyOk $PY 'import torch; assert torch.cuda.is_available()') { Say ('CUDA 확인: ' + (& $PY -c 'import torch; print(torch.cuda.get_device_name(0))')) }
  else { Warn 'torch.cuda.is_available()가 False예요. 드라이버를 확인하세요.' }
}

# ---------------------------------------------------------------- 3. See-through
Step "3. See-through ($($SeeThroughCommit.Substring(0, 7)))"
$ST = Join-Path $Root 'see-through'
$marker = Join-Path $ST '.i2l_installed'
if (-not (Test-Path $marker) -and (Test-Path "$ST\.git") -and -not $DryRun) {  # installed by hand (docs/INSTALL.md)
  $head = (git -C $ST rev-parse HEAD 2>$null)
  if ($head -eq $SeeThroughCommit -and (Test-Path (Join-Path $ST 'assets')) -and (PyOk $PY 'import diffusers, bitsandbytes, psd_tools')) {
    Set-Content -Path $marker -Value $SeeThroughCommit -Encoding ascii
  }
}
if ((Test-Path $marker) -and ((Get-Content $marker -Raw).Trim() -eq $SeeThroughCommit) -and (PyOk $PY 'import diffusers, bitsandbytes, psd_tools')) {
  Say '있음 (건너뜀)'
} else {
  if (-not (Test-Path "$ST\.git")) { Run 'git' @('clone', 'https://github.com/mitmul/see-through', $ST) }
  Run 'git' @('checkout', $SeeThroughCommit) $ST
  if (-not (Test-Path "$ST\assets")) {
    if ($DryRun) { Write-Host "  (dry-run) mklink /J assets common\assets" } else { cmd /c mklink /J "$ST\assets" "$ST\common\assets" | Out-Null }
  }
  # must run inside see-through (its requirements use relative -e paths)
  Run $PY @('-m', 'pip', 'install', '-r', 'requirements.txt', '-r', 'requirements-inference-bnb.txt') $ST
  if (-not $DryRun) { Set-Content -Path $marker -Value $SeeThroughCommit -Encoding ascii }
}

# ---------------------------------------------------------------- 4. SAM2
Step '4. SAM2 (text_layers.py)'
if ($SkipSam2) { Say '-SkipSam2: 건너뜀' }
elseif (PyOk $PY 'import sam2') { Say '있음 (건너뜀)' }
else {
  Run $PY @('-m', 'pip', 'install', 'hydra-core>=1.3.2', 'iopath>=0.1.10')
  $env:SAM2_BUILD_CUDA = '0'   # no CUDA extension build, keep the installed torch
  Run $PY @('-m', 'pip', 'install', '--no-deps', '--no-build-isolation', "git+https://github.com/facebookresearch/segment-anything-2@$Sam2Commit")
}

# ---------------------------------------------------------------- 5. dev tools
Step '5. 테스트 도구 (-Dev)'
if (-not $Dev) { Say '건너뜀 (-Dev로 pytest, playwright 설치)' }
elseif (PyOk $PY 'import pytest, playwright') { Say '있음 (건너뜀)' }
else { Run $PY @('-m', 'pip', 'install', 'pytest', 'playwright') }

# ---------------------------------------------------------------- 6. models
Step '6. 모델'
$hf = Join-Path $Root 'hf_cache'
if (-not $Models) { Say "건너뜀: 처음 실행할 때 $hf 로 자동으로 받아요 (-Models로 지금 받기)" }
else {
  $env:HF_HOME = $hf
  $code = @"
from huggingface_hub import snapshot_download as s
s('24yearsold/seethroughv0.0.2_layerdiff3d_nf4'); s('24yearsold/seethroughv0.0.1_marigold_nf4')
s('frankjoshua/juggernautXL_version6Rundiffusion', allow_patterns=['*.json', '*.txt'])
s('diffusers/stable-diffusion-xl-1.0-inpainting-0.1', allow_patterns=['model_index.json', '*/config.json', 'scheduler/*', 'tokenizer*/*', '*.fp16.safetensors'])
s('IDEA-Research/grounding-dino-base'); s('facebook/sam2.1-hiera-large')
print('models ok')
"@
  Run $PY @('-c', $code)
  Say 'LaMa(0.2GB)는 text_layers.py를 처음 실행할 때 hf_cache\torch로 받아요.'
}

# ---------------------------------------------------------------- 7. self test
Step '7. 설치 확인'
if ($DryRun) { Write-Host "  (dry-run) $PY tools\selftest_psd_report.py <temp>" }
else {
  $out = Join-Path $env:TEMP 'i2l_selftest'
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  $log = & $PY (Join-Path $Repo 'tools\selftest_psd_report.py') $out 2>&1 | Out-String
  $ErrorActionPreference = $old
  if ($log -match 'SELFTEST OK') { Say 'PSD 자체 테스트: SELFTEST OK' } else { Write-Host $log; throw 'PSD 자체 테스트 실패' }
  if (-not (PyOk $PY 'import cv2, numpy, PIL, psd_tools, scipy')) { throw '웹 페이지·도구에 필요한 패키지를 불러오지 못했어요' }
  Say '웹 페이지 패키지 확인: OK (추가 설치 없음, 표준 라이브러리 서버)'
}
Step '8. 바로가기 (-Shortcut)'
if (-not $Shortcut) { Say '건너뜀 (-Shortcut으로 바탕화면 바로가기, 나중에 tools\make_shortcut.ps1로도 가능)' }
elseif ($DryRun) { Write-Host "  (dry-run) tools\make_shortcut.ps1 -JobMode $JobMode" }
else { & (Join-Path $Repo 'tools\make_shortcut.ps1') -JobMode $JobMode }

Write-Host ""
if ($Root -ne $Repo) { Say "저장소 밖에 설치했어요. 도구를 쓰기 전에: `$env:I2L_ROOT = '$Root'" }
Say "끝. 웹 페이지: & tools\webui.ps1   /  See-through 시험: docs/INSTALL.md 8단계"
