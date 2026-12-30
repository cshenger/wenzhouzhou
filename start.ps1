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
# 进程存活不代表托盘图标仍在（例如 explorer.exe 重启后旧进程未重新注册图标）。
# 找到托盘隐藏窗口后投递系统 TaskbarCreated 消息，让托盘在自身进程内重新添加图标（NIM_ADD 失败再 NIM_MODIFY）。
Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class WzzTrayNative {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)] public static extern int GetClassNameW(IntPtr hWnd, StringBuilder sb, int maxCount);
    [DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)] public static extern uint RegisterWindowMessageW(string name);

    public static IntPtr FindTrayWindow() {
        IntPtr found = IntPtr.Zero;
        EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
            StringBuilder sb = new StringBuilder(256);
            GetClassNameW(hWnd, sb, 256);
            if (sb.ToString() == "WzzToolTrayWnd") { found = hWnd; return false; }
            return true;
        }, IntPtr.Zero);
        return found;
    }
}
'@ -ErrorAction SilentlyContinue

function Request-TrayIconRefresh {
    try {
        $hwnd = [WzzTrayNative]::FindTrayWindow()
        if ($hwnd -eq [IntPtr]::Zero) { return $false }
        $msg = [WzzTrayNative]::RegisterWindowMessageW("TaskbarCreated")
        return [WzzTrayNative]::PostMessageW($hwnd, $msg, [IntPtr]::Zero, [IntPtr]::Zero)
    } catch { return $false }
}

$toolRunning = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*wzz_tool.py*" -and $_.CommandLine -notlike "*--game*" })
if (Test-Path $toolScript) {
    if (Request-TrayIconRefresh) {
        Write-Host "托盘工具已在运行，已请求刷新托盘图标"
    } else {
        if ($toolRunning.Count -gt 0) {
            # 有进程但找不到窗口，说明实例异常，清理后重新启动
            $toolRunning | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
            Start-Sleep -Seconds 1
        }
        if (Test-Path $venvPyw) {
            # 同步仓库最新托盘脚本，避免已安装副本缺少托盘自修复逻辑
            $repoToolScript = Join-Path $root "wzz_tool\wzz_tool.py"
            if (Test-Path $repoToolScript) { Copy-Item $repoToolScript $toolScript -Force }
            Start-Process -FilePath $venvPyw -ArgumentList ('"' + $toolScript + '"') -WorkingDirectory $toolDir -WindowStyle Hidden
            Write-Host "已启动托盘工具"
        }
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 500
            if (Request-TrayIconRefresh) { break }
        }
    }
    Write-Host "提示：Win11 可能将图标收在任务栏右下角「^」折叠区，可展开后拖出固定；也可在 设置 > 个性化 > 任务栏 > 其他系统托盘图标 中打开。"
} else {
    Write-Host "未安装托盘工具（$toolScript 不存在），本次仅启动 RAG 服务；如需托盘图标和全局热键请先运行 install.bat。" -ForegroundColor Yellow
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
