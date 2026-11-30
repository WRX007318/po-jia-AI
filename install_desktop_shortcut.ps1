$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$packagedExe = Join-Path $repo 'dist\PoJiaAI\PoJiaAI.exe'
$python = $null
if (-not (Test-Path -LiteralPath $packagedExe)) {
  $python = 'C:\Users\Administrator\AppData\Local\Python\pythoncore-3.15-64\pythonw.exe'
  if (-not (Test-Path -LiteralPath $python)) {
    $python = Join-Path (Split-Path (Get-Command python.exe).Source -Parent) 'pythonw.exe'
  }
  if (-not (Test-Path -LiteralPath $python)) { throw '找不到打包版破甲 AI，也找不到 pythonw.exe。请先构建 EXE 或安装支持 Tk 的 Python。' }
}
$desktop = [Environment]::GetFolderPath('Desktop')
$shortcutPath = Join-Path $desktop '破甲 AI.lnk'
$shell = New-Object -ComObject WScript.Shell

if (Test-Path -LiteralPath $packagedExe) {
  $appDataRoot = if ($env:POJIA_HOME) { $env:POJIA_HOME } else { 'D:\PoJiaAI' }
  $releaseRoot = Join-Path $appDataRoot 'desktop-app\releases'
  $releaseHash = (Get-FileHash -LiteralPath $packagedExe -Algorithm SHA256).Hash.ToLowerInvariant().Substring(0, 12)
  $releaseName = "PA008-$releaseHash"
  $releasePath = Join-Path $releaseRoot $releaseName
  $releaseExe = Join-Path $releasePath 'PoJiaAI.exe'
  if (-not (Test-Path -LiteralPath $releaseExe)) {
    New-Item -ItemType Directory -Path $releasePath -Force | Out-Null
    Copy-Item -Path (Join-Path $repo 'dist\PoJiaAI\*') -Destination $releasePath -Recurse -Force
  }
  if (-not (Test-Path -LiteralPath $releaseExe)) { throw "版本目录缺少桌面 EXE：$releaseExe" }
  $installedHash = (Get-FileHash -LiteralPath $releaseExe -Algorithm SHA256).Hash
  $sourceHash = (Get-FileHash -LiteralPath $packagedExe -Algorithm SHA256).Hash
  if ($installedHash -ne $sourceHash) { throw '版本目录中的桌面 EXE 哈希与构建产物不一致。' }
  $targetPath = $releaseExe
  $arguments = ''
  $workingDirectory = $releasePath
} else {
  $targetPath = $python
  $arguments = "`"$(Join-Path $repo 'launch.pyw')`""
  $workingDirectory = $repo
}

if (Test-Path -LiteralPath $shortcutPath) {
  $appDataRoot = if ($env:POJIA_HOME) { $env:POJIA_HOME } else { 'D:\PoJiaAI' }
  $rollbackRoot = Join-Path $appDataRoot 'desktop-app\rollback'
  New-Item -ItemType Directory -Path $rollbackRoot -Force | Out-Null
  $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
  Copy-Item -LiteralPath $shortcutPath -Destination (Join-Path $rollbackRoot "desktop-shortcut-$stamp.lnk")
}
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $targetPath
$shortcut.Arguments = $arguments
$shortcut.WorkingDirectory = $workingDirectory
$shortcut.Description = '破甲 AI 本地工作台'
$shortcut.Save()
Write-Output "快捷方式已创建：$shortcutPath"
Write-Output "目标程序：$targetPath"
