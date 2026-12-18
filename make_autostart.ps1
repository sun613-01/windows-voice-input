# 开机自启动: 把启动快捷方式放进当前用户的 Startup 文件夹
# 用法:
#   powershell -ExecutionPolicy Bypass -File make_autostart.ps1
#   powershell -ExecutionPolicy Bypass -File make_autostart.ps1 -InstallDir C:\path\to\voice-input -PythonExe C:\path\to\venv\Scripts\pythonw.exe
param(
    [string]$InstallDir = '',
    [string]$PythonExe = '',
    [switch]$Remove
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
if (-not $InstallDir) { $InstallDir = $PSScriptRoot }
if (-not $PythonExe) { $PythonExe = Join-Path $InstallDir 'venv\Scripts\pythonw.exe' }

$startup = [Environment]::GetFolderPath('Startup')
$link = Join-Path $startup '语音输入.lnk'

if ($Remove) {
    if (Test-Path $link) {
        Remove-Item $link -Force
        Write-Output "已删除自启动项: $link"
    } else {
        Write-Output "自启动项不存在: $link"
    }
    exit 0
}

if (-not (Test-Path $PythonExe)) {
    Write-Error "找不到 pythonw.exe: $PythonExe  (用 -PythonExe 指定)"
    exit 1
}

$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($link)
$sc.TargetPath = $PythonExe
$sc.Arguments = '"' + (Join-Path $InstallDir 'voice_input.py') + '"'
$sc.WorkingDirectory = $InstallDir
$sc.Description = '语音输入开机自启动'
$sc.Save()
Write-Output ("已创建: " + $link)
