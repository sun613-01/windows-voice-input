# 生成桌面『语音输入-启动』『语音输入-关闭』快捷方式
# 用法:
#   powershell -ExecutionPolicy Bypass -File make_shortcuts.ps1
#   powershell -ExecutionPolicy Bypass -File make_shortcuts.ps1 -InstallDir C:\path\to\voice-input -PythonExe C:\path\to\venv\Scripts\pythonw.exe
param(
    [string]$InstallDir = '',
    [string]$PythonExe = ''
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
if (-not $InstallDir) { $InstallDir = $PSScriptRoot }
if (-not $PythonExe) { $PythonExe = Join-Path $InstallDir 'venv\Scripts\pythonw.exe' }

if (-not (Test-Path $PythonExe)) {
    Write-Error "找不到 pythonw.exe: $PythonExe  (用 -PythonExe 指定)"
    exit 1
}

$desktop = [Environment]::GetFolderPath('Desktop')
$ws = New-Object -ComObject WScript.Shell

$start = $ws.CreateShortcut((Join-Path $desktop '语音输入-启动.lnk'))
$start.TargetPath = $PythonExe
$start.Arguments = '"' + (Join-Path $InstallDir 'voice_input.py') + '"'
$start.WorkingDirectory = $InstallDir
$start.Description = '语音输入: 长按右方向键1秒转写, 松开上屏'
$start.Save()

$stop = $ws.CreateShortcut((Join-Path $desktop '语音输入-关闭.lnk'))
$stop.TargetPath = 'C:\Windows\System32\wscript.exe'
$stop.Arguments = '"' + (Join-Path $InstallDir 'stop_voice_input.vbs') + '"'
$stop.WorkingDirectory = $InstallDir
$stop.Description = '停止语音输入后台进程'
$stop.Save()

$fk = $ws.CreateShortcut((Join-Path $desktop '筛选键-关闭.lnk'))
$fk.TargetPath = $PythonExe
$fk.Arguments = '"' + (Join-Path $InstallDir 'disable_filter_keys.py') + '"'
$fk.WorkingDirectory = $InstallDir
$fk.Description = '一键关闭 Windows 筛选键'
$fk.Save()

Get-ChildItem $desktop -Filter '语音输入-*.lnk' | Select-Object Name, FullName | Format-Table -AutoSize
