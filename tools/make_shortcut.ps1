<#
작업 페이지를 더블클릭으로 켜는 바로가기를 만들어요. 설명: docs/WEBUI_SERVER.md

  & tools\make_shortcut.ps1                          # 바탕화면, detached
  & tools\make_shortcut.ps1 -JobMode attached        # 창을 닫으면 작업도 멈추는 방식
  & tools\make_shortcut.ps1 -Where Both -Port 7861   # 바탕화면 + 시작 메뉴
  & tools\make_shortcut.ps1 -Where Project           # 프로젝트 폴더(저장소 맨 위)에
  & tools\make_shortcut.ps1 -Remove                  # 지우기 (-Where와 같이: 그 위치의 바로가기)

바로가기를 누르면 최소화된 PowerShell 창에서 서버가 켜지고 브라우저가 열려요.
이미 켜져 있으면 브라우저만 열어요. 서버를 끄려면 작업 표시줄의 그 창을 닫으세요.
#>
param(
  [ValidateSet('Desktop', 'StartMenu', 'Both', 'Project')][string]$Where = 'Desktop',
  [ValidateSet('detached', 'attached')][string]$JobMode = 'detached',
  [int]$Port = 7860,
  [string]$Name = 'sd-character-i2l 작업 페이지',
  [switch]$Remove
)
$repo = Split-Path $PSScriptRoot -Parent
$dirs = @()
if ($Where -in 'Desktop', 'Both') { $dirs += [Environment]::GetFolderPath('Desktop') }
if ($Where -in 'StartMenu', 'Both') { $dirs += Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs' }
if ($Where -eq 'Project') { $dirs += $repo }   # the .lnk holds this PC's path: *.lnk is in .gitignore
$shell = New-Object -ComObject WScript.Shell
foreach ($d in $dirs) {
  $lnk = Join-Path $d "$Name.lnk"
  if ($Remove) {
    if (Test-Path $lnk) { Remove-Item $lnk; Write-Host "지움: $lnk" } else { Write-Host "없음: $lnk" }
    continue
  }
  $s = $shell.CreateShortcut($lnk)
  $s.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
  # -File is fine here: only plain values (the -Extra array problem in INSTALL.md does not apply)
  $s.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$repo\tools\webui.ps1`" -JobMode $JobMode -Port $Port"
  $s.WorkingDirectory = $repo
  $s.WindowStyle = 7   # minimized
  $s.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
  $s.Description = "sd-character-i2l 작업 페이지 (작업 방식 $JobMode, 포트 $Port)"
  $s.Save()
  Write-Host "만듦: $lnk  (작업 방식 $JobMode, http://127.0.0.1:$Port/)"
}
