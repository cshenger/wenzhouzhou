# 文绉绉润色工具卸载脚本（停止托盘进程、删除开机自启与本地目录）
$ErrorActionPreference = "SilentlyContinue"
$dst = Join-Path $env:LOCALAPPDATA "wzz_tool"

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*wzz_tool.py*" } |
    ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host "已停止进程 pid=$($_.ProcessId)"
    }
Start-Sleep -Milliseconds 500

Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "WzzTool" -ErrorAction SilentlyContinue
Write-Host "已移除开机自启项 WzzTool（HKCU Run）"

$startup = [Environment]::GetFolderPath("Startup")
foreach ($name in @("WzzTool.lnk", "WzzTool.vbs")) {
    $p = Join-Path $startup $name
    if (Test-Path $p) {
        Remove-Item -Path $p -Force -ErrorAction SilentlyContinue
        Write-Host "已移除启动文件夹项 $p"
    }
}

$toastLnk = Join-Path ([Environment]::GetFolderPath("Programs")) "文绉绉.lnk"
if (Test-Path $toastLnk) {
    Remove-Item -Path $toastLnk -Force -ErrorAction SilentlyContinue
    Write-Host "已移除通知快捷方式 $toastLnk"
}

if (Test-Path $dst) {
    Remove-Item -Path $dst -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "已删除目录 $dst"
}
Write-Host "卸载完成（wzz_rag 项目与 Ollama 不受影响）。"
