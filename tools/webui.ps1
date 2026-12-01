# 작업 페이지(docs/WEBUI.md) 서버를 켜고 브라우저로 열어요. 설명: docs/WEBUI_SERVER.md
#   & tools\webui.ps1                       # detached(기본): 이 창을 닫아도 돌던 작업은 끝까지 가요
#   & tools\webui.ps1 -JobMode attached     # attached: 이 창을 닫으면 돌던 작업도 멈춰요
#   & tools\webui.ps1 -Port 7861 -NoOpen
#   & tools\webui.ps1 -StopJobs             # 서버 없이 도는 작업(detached)을 멈춰요
# 이미 켜져 있으면 새로 켜지 않고 브라우저만 열어요 (바로가기를 두 번 눌러도 괜찮아요).
param(
  [int]$Port = 7860,
  [switch]$NoOpen,
  [ValidateSet('detached', 'attached')][string]$JobMode = 'detached',
  [switch]$StopJobs
)
$here = Split-Path $PSScriptRoot -Parent
$root = if ($env:I2L_ROOT) { $env:I2L_ROOT } else { $here }
$py = @("$root\env\Scripts\python.exe", "$root\env\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { throw "python not found in $root\env (tools\install.ps1)" }
$url = "http://127.0.0.1:$Port/"
if ($StopJobs) { & $py "$here\webui\jobstore.py" stop; exit }
try {
  $null = Invoke-WebRequest -UseBasicParsing "${url}api/env" -TimeoutSec 2
  Write-Host "이미 켜져 있어요: $url"
  if (-not $NoOpen) { Start-Process $url }
  exit
} catch { }
$Host.UI.RawUI.WindowTitle = "sd-character-i2l 작업 페이지 ($JobMode) - $url"
$argv = @("$here\webui\server.py", '--port', "$Port", '--job-mode', $JobMode)
if (-not $NoOpen) { $argv += '--open' }
& $py @argv
