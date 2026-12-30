# 文绉绉 · 卸载脚本
# 默认只卸载托盘工具 / 开机自启并停止本地服务，不删除源码、虚拟环境和预构建索引。
# 需要清理虚拟环境或索引时显式传 -RemoveEnv / -RemoveIndex。
param(
    [switch]$RemoveEnv,
    [switch]$RemoveIndex
)

$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$rag = Join-Path $root "wzz_rag"

Write-Host "文绉绉 · 卸载程序"

# 1) 卸载托盘工具（停止进程、移除开机自启、删除 %LOCALAPPDATA%\wzz_tool）
$toolUninstall = Join-Path $root "wzz_tool\uninstall.ps1"
if (Test-Path $toolUninstall) {
    & $toolUninstall
} else {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like "*wzz_tool.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
}

# 2) 停止本地 RAG 服务（uvicorn）
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*uvicorn*app.main:app*" } |
    ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force
        Write-Host "已停止 RAG 服务 pid=$($_.ProcessId)"
    }

# 3) 可选清理
if ($RemoveEnv) {
    $venv = Join-Path $rag ".venv"
    if (Test-Path $venv) {
        Remove-Item -LiteralPath $venv -Recurse -Force
        Write-Host "已删除虚拟环境：$venv"
    }
}
if ($RemoveIndex) {
    $chroma = Join-Path $rag "chroma_db"
    if (Test-Path $chroma) {
        Remove-Item -LiteralPath $chroma -Recurse -Force
        Write-Host "已删除预构建索引：$chroma"
    }
}

Write-Host ""
Write-Host "卸载完成。"
Write-Host "  源码目录保留在：$root"
Write-Host "  用户配置保留在：%LOCALAPPDATA%\wzz_rag、%LOCALAPPDATA%\wzz_tool（若已删除托盘工具则后者已清理）"
Write-Host "  如需彻底清理，可手动删除上述目录。Ollama 及其模型不受影响。"
