# 语音输入工具一键安装 (Windows 10/11)
# 用法:
#   powershell -ExecutionPolicy Bypass -File install.ps1
#   powershell -ExecutionPolicy Bypass -File install.ps1 -InstallDir C:\Tools\voice-input -Autostart
param(
    [string]$InstallDir = '',
    [string]$PythonExe = '',
    [switch]$SkipModels,
    [switch]$SkipShortcuts,
    [switch]$Autostart
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

$ScriptDir = $PSScriptRoot
if (-not $InstallDir) { $InstallDir = $ScriptDir }
if (-not (Test-Path $InstallDir)) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}
$InstallDir = (Resolve-Path $InstallDir).Path
$ScriptDir = (Resolve-Path $ScriptDir).Path

$asrModel = 'sherpa-onnx-paraformer-zh-small-2024-03-09'
$punctModel = 'sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8'
$asrUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$asrModel.tar.bz2"
$punctUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/$punctModel.tar.bz2"

function Step([string]$m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Invoke-Native([string]$what, [scriptblock]$action) {
    & $action
    if ($LASTEXITCODE -ne 0) { throw "$what 失败 (exit $LASTEXITCODE)" }
}

Step "安装目录: $InstallDir"

# ---------- 0. 复制程序文件(安装到别的目录时) ----------
if ($InstallDir -ne $ScriptDir) {
    Step '复制程序文件到安装目录 ...'
    $files = @(
        'voice_input.py', 'audio_enhance.py', 'hotwords.py', 'numconv.py', 'punct.py',
        'disable_filter_keys.py', 'requirements.txt', 'selftest.wav', 'install.ps1',
        'make_shortcuts.ps1', 'make_autostart.ps1', 'stop_voice_input.ps1', 'stop_voice_input.vbs',
        'README.md', 'README.zh-CN.md', 'LICENSE'
    )
    foreach ($f in $files) {
        $src = Join-Path $ScriptDir $f
        if (Test-Path $src) { Copy-Item $src (Join-Path $InstallDir $f) -Force }
    }
    foreach ($d in @('tests', 'tools', 'docs')) {
        $src = Join-Path $ScriptDir $d
        if (Test-Path $src) { Copy-Item $src (Join-Path $InstallDir $d) -Recurse -Force }
    }
}

# ---------- 1. Python ----------
if (-not $PythonExe) {
    $candidate = Join-Path $InstallDir 'venv\Scripts\python.exe'
    if (Test-Path $candidate) {
        $PythonExe = $candidate
    } else {
        $found = Get-Command python, py -ErrorAction SilentlyContinue | Where-Object { $_.Source -notmatch 'WindowsApps\\python.exe$' } | Select-Object -First 1
        if (-not $found) { throw '找不到 Python。请先装 Python 3.9+ (勾选 Add to PATH), 或用 -PythonExe 指定。' }
        $PythonExe = $found.Source
    }
}
Step "Python: $PythonExe"

$venvPython = Join-Path $InstallDir 'venv\Scripts\python.exe'
if (-not (Test-Path $venvPython)) {
    Step '创建 venv ...'
    Invoke-Native '创建 venv' { & $PythonExe -m venv (Join-Path $InstallDir 'venv') }
    if (-not (Test-Path $venvPython)) { throw "venv 创建失败: $venvPython" }
} else {
    Step 'venv 已存在, 跳过创建'
}

# ---------- 2. 依赖 ----------
Step '安装依赖 (requirements.txt) ...'
Invoke-Native '升级 pip' { & $venvPython -m pip install --upgrade pip --quiet }
Invoke-Native '安装依赖' { & $venvPython -m pip install -r (Join-Path $InstallDir 'requirements.txt') }

# ---------- 3. 模型 ----------
$modelsDir = Join-Path $InstallDir 'models'
if (-not $SkipModels) {
    if (-not (Test-Path $modelsDir)) { New-Item -ItemType Directory -Path $modelsDir -Force | Out-Null }
    foreach ($item in @(
        @{ name = $asrModel; url = $asrUrl; check = 'model.int8.onnx' },
        @{ name = $punctModel; url = $punctUrl; check = 'model.int8.onnx' }
    )) {
        $target = Join-Path $modelsDir $item.name
        $marker = Join-Path $target $item.check
        if (Test-Path $marker) {
            Step "模型已存在, 跳过: $($item.name)"
            continue
        }
        Step "下载模型: $($item.name)"
        $archive = Join-Path $env:TEMP "$($item.name).tar.bz2"
        Invoke-WebRequest -Uri $item.url -OutFile $archive -UseBasicParsing
        Invoke-Native "解压模型 $($item.name)" { & tar.exe -xf $archive -C $modelsDir }
        Remove-Item $archive -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path $marker)) { throw "模型解压后缺少文件: $marker" }
    }
} else {
    Step '按要求跳过模型下载'
}

# ---------- 4. 快捷方式 ----------
$pythonw = Join-Path $InstallDir 'venv\Scripts\pythonw.exe'
if (-not $SkipShortcuts) {
    Step '生成桌面快捷方式 (语音输入-启动 / 语音输入-关闭 / 筛选键-关闭) ...'
    Invoke-Native '生成快捷方式' {
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $InstallDir 'make_shortcuts.ps1') -InstallDir $InstallDir -PythonExe $pythonw
    }
}

# ---------- 5. 自启 ----------
if ($Autostart) {
    Step '设置开机自启 ...'
    Invoke-Native '设置开机自启' {
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $InstallDir 'make_autostart.ps1') -InstallDir $InstallDir -PythonExe $pythonw
    }
}

Write-Host ''
Write-Host '安装完成。' -ForegroundColor Green
Write-Host "自检: `"$venvPython`" `"$InstallDir\voice_input.py`" --selftest `"$InstallDir\selftest.wav`""
Write-Host '启动: 双击桌面『语音输入-启动』  停止: 双击桌面『语音输入-关闭』  关闭筛选键: 双击桌面『筛选键-关闭』'
