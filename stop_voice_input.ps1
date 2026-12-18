# 停止语音输入工具: 结束运行 voice_input.py 的进程(venv 转发器父进程 + 真实解释器子进程)
# 退出码: 0=已停止  1=本来就没在运行  2=停止失败
$ErrorActionPreference = 'SilentlyContinue'
$log = Join-Path $PSScriptRoot 'voice_input.log'
$me = $PID

function Say([string]$m) {
    Write-Output $m
    [IO.File]::AppendAllText($log, "[stop] $m`r`n", (New-Object Text.UTF8Encoding $false))
}

$targets = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match 'voice_input\.py' -and $_.ProcessId -ne $me })
if ($targets.Count -eq 0) {
    Say '语音输入本来就没在运行'
    exit 1
}

# 先杀父进程再杀子进程: venv 的 pythonw.exe 是转发器, 子进程被杀而父进程还在时,
# 父进程会带着孤儿解释器继续占着麦克风和键盘钩子, 表现为"点了关闭但还在录音"
$ids = @($targets | ForEach-Object { $_.ProcessId })
$parentIds = @($targets | Where-Object { $ids -contains $_.ParentProcessId } | ForEach-Object { $_.ProcessId })
$childIds = @($targets | Where-Object { $parentIds -notcontains $_.ProcessId } | ForEach-Object { $_.ProcessId })
foreach ($p in ($parentIds + $childIds)) {
    & taskkill.exe /PID $p /T /F 2>&1 | Out-Null
}

Start-Sleep -Milliseconds 400
$left = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match 'voice_input\.py' -and $_.ProcessId -ne $me })
if ($left.Count -gt 0) {
    Say ("停止失败, 还有 $($left.Count) 个进程没退: " + (($left | ForEach-Object { $_.ProcessId }) -join ','))
    exit 2
}

Say "语音输入已停止 (结束 $($targets.Count) 个进程)"
exit 0
