$ErrorActionPreference = 'Stop'
$root = if ($env:POJIA_HOME) { $env:POJIA_HOME } else { 'D:\PoJiaAI' }
$rollbackRoot = Join-Path $root 'desktop-app\rollback'
$desktop = [Environment]::GetFolderPath('Desktop')
$shortcutPath = Join-Path $desktop '破甲 AI.lnk'
$previous = Get-ChildItem -LiteralPath $rollbackRoot -Filter 'desktop-shortcut-*.lnk' -File -ErrorAction SilentlyContinue |
  Sort-Object Name -Descending | Select-Object -First 1
if (-not $previous) { throw '没有找到已备份的旧桌面快捷方式。' }
Copy-Item -LiteralPath $previous.FullName -Destination $shortcutPath -Force
Write-Output "已从备份恢复快捷方式：$($previous.Name)"
