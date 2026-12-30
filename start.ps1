# 文绉绉 · 启动脚本：确保托盘工具与本地 RAG 服务在运行
$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$rag = Join-Path $root "wzz_rag"
$venvPy = Join-Path $rag ".venv\Scripts\python.exe"
$venvPyw = Join-Path $rag ".venv\Scripts\pythonw.exe"
$toolDir = Join-Path $env:LOCALAPPDATA "wzz_tool"
$toolScript = Join-Path $toolDir "wzz_tool.py"

function Test-Health([int]$port) {
    try {
        $h = Invoke-RestMethod ("http://127.0.0.1:$port/health") -TimeoutSec 2
        return [bool]$h.status
    } catch { return $false }
}

$port = 8765
$userSettings = Join-Path $env:LOCALAPPDATA "wzz_rag\settings.json"
if (Test-Path $userSettings) {
    try {
        $j = Get-Content $userSettings -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($j.server_port -and [int]$j.server_port -ge 1024) { $port = [int]$j.server_port }
    } catch { }
}

if (-not (Test-Path $venvPy)) {
    Write-Host "未找到虚拟环境，请先双击项目根目录的 install.bat 完成安装。" -ForegroundColor Red
    exit 1
}

# 1) 启动托盘工具（托盘会在启动后自动拉起 RAG）
$toolRunning = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*wzz_tool.py*" }
if (-not $toolRunning -and (Test-Path $toolScript) -and (Test-Path $venvPyw)) {
    Start-Process -FilePath $venvPyw -ArgumentList ('"' + $toolScript + '"') -WorkingDirectory $toolDir -WindowStyle Hidden
    Write-Host "已启动托盘工具"
}

# 2) 等待托盘把 RAG 拉起来
for ($i = 0; $i -lt 12; $i++) {
    if (Test-Health $port) { break }
    Start-Sleep -Seconds 1
}

# 3) 托盘没拉起（或未安装托盘）时，直接启动 RAG
if (-not (Test-Health $port)) {
    $logDir = Join-Path $env:LOCALAPPDATA "wzz_rag"
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $outLog = Join-Path $logDir "rag_server.log"
    $errLog = Join-Path $logDir "rag_server.err.log"
    Start-Process -FilePath $venvPy -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port',"$port" -WorkingDirectory $rag -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog
    Write-Host "已启动本地 RAG 服务，等待就绪..."
    for ($i = 0; $i -lt 20; $i++) {
        if (Test-Health $port) { break }
        Start-Sleep -Seconds 1
    }
}

if (Test-Health $port) {
    Write-Host "本地 RAG 服务运行中：http://127.0.0.1:$port/health" -ForegroundColor Green
    Write-Host "选中文字后按 Alt+Shift+Z 即可润色；设置页：http://127.0.0.1:$port/settings"
} else {
    Write-Host "RAG 服务未能就绪，请查看日志：%LOCALAPPDATA%\wzz_rag\rag_server.err.log" -ForegroundColor Yellow
    exit 1
}
