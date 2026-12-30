# 文绉绉润色工具安装脚本
# 无需管理员权限：只写入用户目录 %LOCALAPPDATA%\wzz_tool 与 HKCU 开机启动项。
param([switch]$NoStart)

$ErrorActionPreference = "Stop"
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
$dst = Join-Path $env:LOCALAPPDATA "wzz_tool"
New-Item -ItemType Directory -Path $dst -Force | Out-Null

Copy-Item (Join-Path $src "wzz_tool.py") (Join-Path $dst "wzz_tool.py") -Force
foreach ($extra in @("README.md")) {
    $f = Join-Path $src $extra
    if (Test-Path $f) { Copy-Item $f (Join-Path $dst $extra) -Force }
}
$iconCandidates = @(
    (Join-Path $src "icon.ico"),
    (Join-Path $src "..\images\logo.ico"),
    (Join-Path $src "..\wzz_input_method\wzz_ime\icon.ico")
)
foreach ($icon in $iconCandidates) {
    if ($icon -and (Test-Path $icon)) {
        Copy-Item $icon (Join-Path $dst "icon.ico") -Force
        break
    }
}
# 成语接龙窗口内嵌 Logo（PNG 透明底）
$logoCandidates = @(
    (Join-Path $src "logo.png"),
    (Join-Path $src "..\images\logo.png")
)
foreach ($logo in $logoCandidates) {
    if ($logo -and (Test-Path $logo)) {
        Copy-Item $logo (Join-Path $dst "logo.png") -Force
        break
    }
}

# 查找 wzz_rag 目录
$ragCandidates = @()
if ($env:WZZ_RAG_DIR) { $ragCandidates += $env:WZZ_RAG_DIR }
$ragCandidates += (Join-Path $src "..\wzz_rag")
$rag = $null
foreach ($c in $ragCandidates) {
    if ($c -and (Test-Path (Join-Path $c ".venv\Scripts\python.exe")) -and (Test-Path (Join-Path $c "app\main.py"))) {
        $rag = (Resolve-Path $c).Path
        break
    }
}
if ($rag) {
    # 无 BOM UTF-8，避免读取路径时多出 \ufeff
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText((Join-Path $dst "rag_root.txt"), $rag, $utf8NoBom)
    Write-Host "wzz_rag = $rag"
} else {
    Write-Host "WARN: 未找到 wzz_rag，RAG 服务需要手动启动"
}

# 查找 pythonw.exe（优先 wzz_rag 虚拟环境）
$pyw = $null
if ($rag) {
    $p = Join-Path $rag ".venv\Scripts\pythonw.exe"
    if (Test-Path $p) { $pyw = $p }
}
if (-not $pyw) {
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { $pyw = $cmd.Source }
}
if (-not $pyw) {
    Write-Host "ERROR: 找不到 pythonw.exe，无法安装"
    exit 1
}
Write-Host "pythonw = $pyw"

# 停止正在运行的旧实例
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*wzz_tool.py*" } |
    ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host "已停止旧实例 pid=$($_.ProcessId)"
    }
Start-Sleep -Milliseconds 500

# 开机自启：HKCU Run + 启动文件夹快捷方式（双保险；某些环境 Run 项不可用或被杀软拦截）
$script = Join-Path $dst "wzz_tool.py"
$runValue = '"' + $pyw + '" "' + $script + '"'
$runOk = $false
try {
    $runKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Software\Microsoft\Windows\CurrentVersion\Run", $true)
    $runKey.SetValue("WzzTool", $runValue, [Microsoft.Win32.RegistryValueKind]::String)
    $runKey.Close()
    $verify = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Software\Microsoft\Windows\CurrentVersion\Run").GetValue("WzzTool")
    if ($verify) { $runOk = $true }
    Write-Host "autostart Run = $verify"
} catch {
    Write-Host "WARN: 写入 HKCU Run 失败：$($_.Exception.Message)"
}

$startup = [Environment]::GetFolderPath("Startup")
$lnkPath = Join-Path $startup "WzzTool.lnk"
$lnkOk = $false
try {
    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut($lnkPath)
    $lnk.TargetPath = $pyw
    $lnk.Arguments = '"' + $script + '"'
    $lnk.WorkingDirectory = $dst
    $lnk.WindowStyle = 7
    $lnk.Description = "文绉绉润色工具"
    $lnk.Save()
    $lnkOk = Test-Path $lnkPath
} catch {
    $lnkOk = $false
}
if ($lnkOk) {
    Write-Host "autostart Startup = $lnkPath"
} else {
    # 回退：启动文件夹放一个隐藏窗口的 VBS 启动器
    $vbsPath = Join-Path $startup "WzzTool.vbs"
    $vbs = 'Set sh = CreateObject("WScript.Shell")' + "`r`n" +
           'sh.Run """' + $pyw + '"" ""' + $script + '""", 0, False' + "`r`n"
    [System.IO.File]::WriteAllText($vbsPath, $vbs, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "autostart Startup(vbs) = $vbsPath"
}

if (-not $NoStart) {
    Start-Process -FilePath $pyw -ArgumentList ('"' + $script + '"') -WorkingDirectory $dst -WindowStyle Hidden
    Start-Sleep -Seconds 2
    $status = Join-Path $dst "tool_status.json"
    if (Test-Path $status) {
        Write-Host "tool_status.json:"
        Get-Content $status -Encoding UTF8
    } else {
        Write-Host "WARN: tool_status.json 尚未生成，请查看 $dst\tool.log"
    }
}

Write-Host ""
Write-Host "安装完成。"
Write-Host "  润色选中文字：先选中句子，再按 Alt+Shift+Z（约 5 秒后原位替换）"
Write-Host "  润色剪贴板文本：按 Alt+Shift+X（结果写回剪贴板，Ctrl+V 粘贴）"
Write-Host "  成语接龙小游戏：右键托盘图标选「成语接龙小游戏…」"
Write-Host "  配置与日志目录：$dst"
