# 文绉绉 · 一键安装脚本（Windows 10/11，无需管理员权限）
#
# 做的事情：
#   1. 找到 Python 3.10~3.12，在 wzz_rag/.venv 创建虚拟环境并安装依赖
#   2. 生成 wzz_rag/.env，默认使用本地 Ollama 嵌入（无需 SiliconFlow Key）
#   3. 检查 Ollama，必要时引导拉取生成模型（默认 openbmb/minicpm5-2b）与本地嵌入模型（quentinz/bge-large-zh-v1.5）
#   4. 准备成语向量索引：优先下载 Release 预构建索引（本地 Ollama 嵌入，46336 条）；
#      下载失败或模型不匹配时回退 scripts/build_index.py 本地建索引
#   5. 安装并启动独立托盘工具 wzz_tool（开机自启 + 全局热键）
#
# 用法：
#   双击 install.bat，或在项目根目录执行：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
#
# 可选参数：
#   -Model <name>    指定 Ollama 模型（写入 .env 的 OLLAMA_MODEL）
#   -NoPrompt        不进行交互提问（使用默认值 / 环境变量）
#   -SkipIndex       跳过向量索引准备（本地建索引或预构建索引下载）
#   -SkipTool        跳过安装托盘工具
#   -NoStart         安装完成后不自动启动托盘（仅 -SkipTool 时生效）
param(
    [string]$Model = "",
    [switch]$NoPrompt,
    [switch]$SkipIndex,
    [switch]$SkipTool,
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$rag = Join-Path $root "wzz_rag"
$tool = Join-Path $root "wzz_tool"
$venvDir = Join-Path $rag ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"

function Write-Step($text) {
    Write-Host ""
    Write-Host "==> $text" -ForegroundColor Cyan
}

function Find-SystemPython {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $pyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($ver in @("-3.12", "-3.11", "-3.10", "-3")) {
            try {
                $out = & $pyLauncher.Source $ver -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $out) { return ($out | Select-Object -First 1).Trim() }
            } catch { }
        }
    }
    return $null
}

Write-Host "文绉绉 · 安装程序"
Write-Host "项目目录：$root"

# ---------------------------------------------------------------- 1. Python 环境
Write-Step "1/5 准备 Python 虚拟环境"

if (-not (Test-Path (Join-Path $rag "requirements.txt"))) {
    Write-Host "ERROR: 找不到 $rag\requirements.txt，请在项目根目录运行本脚本。" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $venvPy)) {
    $sysPy = Find-SystemPython
    if (-not $sysPy) {
        Write-Host "ERROR: 未找到 Python。请先安装 Python 3.10~3.12（安装时勾选 Add python.exe to PATH）：" -ForegroundColor Red
        Write-Host "       https://www.python.org/downloads/"
        exit 1
    }
    $verOk = $false
    try {
        & $sysPy -c "import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,12) else 1)"
        $verOk = ($LASTEXITCODE -eq 0)
    } catch { }
    if (-not $verOk) {
        $verText = (& $sysPy --version 2>&1 | Out-String).Trim()
        Write-Host "WARN: 当前 Python 为 $verText，推荐使用 3.10~3.12；版本不匹配可能导致依赖安装失败。" -ForegroundColor Yellow
        if (-not $NoPrompt) {
            $ans = Read-Host "是否继续安装？[y/N]"
            if ($ans -notmatch '^[yY]') { exit 1 }
        }
    }
    Write-Host "使用 Python：$sysPy"
    & $sysPy -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
        Write-Host "ERROR: 创建虚拟环境失败：$venvDir" -ForegroundColor Red
        exit 1
    }
} else {
    Write-Host "已存在虚拟环境：$venvDir"
}

Write-Host "安装 Python 依赖（首次安装约 1~3 分钟，请耐心等待）..."
& $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $rag "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: 依赖安装失败。可尝试手动执行：" -ForegroundColor Red
    Write-Host "       `"$venvPy`" -m pip install -r `"$rag\requirements.txt`""
    exit 1
}

# ---------------------------------------------------------------- 2. .env 配置
Write-Step "2/5 配置 .env"

$envFile = Join-Path $rag ".env"
$envExample = Join-Path $rag ".env.example"
if (-not (Test-Path $envFile)) {
    Copy-Item $envExample $envFile -Force
    Write-Host "已从 .env.example 生成 .env"
}

function Get-EnvValue([string]$path, [string]$key) {
    if (-not (Test-Path $path)) { return "" }
    foreach ($line in Get-Content $path -Encoding UTF8) {
        if ($line -match "^\s*$([regex]::Escape($key))\s*=\s*(.*)$") {
            return $Matches[1].Trim()
        }
    }
    return ""
}

function Set-EnvValue([string]$path, [string]$key, [string]$value) {
    $lines = @()
    if (Test-Path $path) { $lines = @(Get-Content $path -Encoding UTF8) }
    $found = $false
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($line in $lines) {
        if ($line -match "^\s*$([regex]::Escape($key))\s*=") {
            if (-not $found) {
                $out.Add("$key=$value")
                $found = $true
            }
        } else {
            $out.Add($line)
        }
    }
    if (-not $found) { $out.Add("$key=$value") }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($path, $out, $utf8NoBom)
}

$embedProvider = Get-EnvValue $envFile "EMBED_PROVIDER"
if (-not $embedProvider) {
    $embedProvider = "ollama"
    Set-EnvValue $envFile "EMBED_PROVIDER" $embedProvider
}
$embedProvider = $embedProvider.ToLowerInvariant()

if ($embedProvider -eq "siliconflow") {
    Write-Host "当前 EMBED_PROVIDER=siliconflow，使用在线 SiliconFlow 嵌入。"
    $sfKey = Get-EnvValue $envFile "SILICONFLOW_API_KEY"
    $sfKeyLooksPlaceholder = (-not $sfKey) -or ($sfKey -like "sk-xxx*")
    if ($sfKeyLooksPlaceholder) {
        if (-not $NoPrompt) {
            Write-Host "SiliconFlow API Key 用于把输入句子转向量（检索成语用），在 https://cloud.siliconflow.cn/ 免费申请。" -ForegroundColor Yellow
            $inputKey = Read-Host "请输入 SILICONFLOW_API_KEY（直接回车跳过，稍后可在设置页填写）"
            if ($inputKey -and $inputKey.Trim()) {
                Set-EnvValue $envFile "SILICONFLOW_API_KEY" $inputKey.Trim()
                $sfKey = $inputKey.Trim()
            }
        }
        if ((-not $sfKey) -or ($sfKey -like "sk-xxx*")) {
            Write-Host "WARN: 尚未配置 SILICONFLOW_API_KEY。安装完成后请打开设置页 http://127.0.0.1:8765/settings 填写。" -ForegroundColor Yellow
        }
    } else {
        Write-Host "已检测到 SILICONFLOW_API_KEY（保持不变）"
    }
} else {
    $embedProvider = "ollama"
    Set-EnvValue $envFile "EMBED_PROVIDER" "ollama"
    Write-Host "使用本地 Ollama 进行向量嵌入（无需 SiliconFlow API Key，数据不出本机）。"
}

$defaultModel = "openbmb/minicpm5-2b"
$cfgText = ""
$cfgPath = Join-Path $rag "config.yaml"
if (Test-Path $cfgPath) { $cfgText = Get-Content $cfgPath -Raw -Encoding UTF8 }
if ($cfgText -match "ollama_model:\s*([^\s#]+)") { $defaultModel = $Matches[1].Trim() }

$modelToUse = Get-EnvValue $envFile "OLLAMA_MODEL"
if (-not $modelToUse) { $modelToUse = $defaultModel }
if ($Model) {
    $modelToUse = $Model
    Set-EnvValue $envFile "OLLAMA_MODEL" $modelToUse
    Write-Host "已指定 Ollama 模型：$modelToUse"
} elseif (-not $NoPrompt) {
    $inputModel = Read-Host "Ollama 生成模型名（直接回车使用默认：$defaultModel）"
    if ($inputModel -and $inputModel.Trim()) {
        $modelToUse = $inputModel.Trim()
        Set-EnvValue $envFile "OLLAMA_MODEL" $modelToUse
        Write-Host "已写入 OLLAMA_MODEL=$modelToUse"
    }
}
Write-Host "当前 Ollama 模型：$modelToUse"

# ---------------------------------------------------------------- 3. Ollama
Write-Step "3/5 检查 Ollama 与本地模型"

$ollamaBase = Get-EnvValue $envFile "OLLAMA_BASE_URL"
if (-not $ollamaBase) { $ollamaBase = "http://localhost:11434" }

function Test-OllamaModelExists([string]$name) {
    try {
        $tags = Invoke-RestMethod ("$ollamaBase/api/tags") -TimeoutSec 3
    } catch {
        return @{ Reachable = $false; Exists = $false }
    }
    $wanted = $name
    if ($wanted -notmatch ":") { $wanted = "${wanted}:latest" }
    foreach ($m in @($tags.models)) {
        $n = [string]$m.name
        if ($n -eq $name -or $n -eq $wanted) {
            return @{ Reachable = $true; Exists = $true }
        }
    }
    return @{ Reachable = $true; Exists = $false }
}

function Ensure-OllamaModel([string]$name, [string]$sizeDesc) {
    $st = Test-OllamaModelExists $name
    if (-not $st.Reachable) {
        Write-Host "WARN: 无法连接 Ollama（$ollamaBase）。请先安装/启动 Ollama：https://ollama.com/download" -ForegroundColor Yellow
        Write-Host "      启动后执行：ollama pull $name"
        return
    }
    if ($st.Exists) {
        Write-Host "模型已存在：$name"
        return
    }
    $ollamaCmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if (-not $ollamaCmd) {
        Write-Host "WARN: 未检测到模型 $name，且找不到 ollama 命令。请安装 Ollama 后执行：ollama pull $name" -ForegroundColor Yellow
        return
    }
    Write-Host "未检测到模型 $name（$sizeDesc）。" -ForegroundColor Yellow
    $doPull = $true
    if (-not $NoPrompt) {
        $ans = Read-Host "是否现在执行 ollama pull $name ？[Y/n]"
        if ($ans -match '^[nN]') { $doPull = $false }
    }
    if ($doPull) {
        Write-Host "正在拉取模型 $name（耗时取决于网速）..."
        & $ollamaCmd.Source pull $name
        if ($LASTEXITCODE -ne 0) {
            Write-Host "WARN: 模型拉取失败，可稍后手动执行：ollama pull $name" -ForegroundColor Yellow
        }
    } else {
        Write-Host "已跳过模型拉取；使用前请手动执行：ollama pull $name"
    }
}

Ensure-OllamaModel $modelToUse "约 1.6GB"

$embedModelName = "quentinz/bge-large-zh-v1.5"
if ($embedProvider -eq "ollama") {
    $embedModelName = Get-EnvValue $envFile "OLLAMA_EMBED_MODEL"
    if (-not $embedModelName) {
        $embedModelName = "quentinz/bge-large-zh-v1.5"
        Set-EnvValue $envFile "OLLAMA_EMBED_MODEL" $embedModelName
    }
    Ensure-OllamaModel $embedModelName "本地嵌入模型 f16，约 651MB"
}

# ---------------------------------------------------------------- 4. 向量索引
Write-Step "4/5 准备成语向量索引"

$chromaDir = Join-Path $rag "chroma_db"
$wordSet = Join-Path $rag "index\word_set.json"

# 合并词库由第三方原始数据清洗生成，不随仓库发布；本地缺失时自动准备
$mergedData = Join-Path $root "chinese-idiom\data\idiom_merged.json"
$baseData = Join-Path $root "chinese-xinhua\data\idiom.json"
$extraData = Join-Path $root "chinese-idiom\data\idiom.json"
if (-not (Test-Path $mergedData)) {
    if ((Test-Path $baseData) -and (Test-Path $extraData)) {
        Write-Host "正在清洗合并扩展成语词库（基底 chinese-xinhua + 清洗后的 chinese-idiom 新增）..."
        & $venvPy (Join-Path $rag "scripts\merge_idiom_data.py")
    } else {
        Write-Host "WARN: 未找到合并词库 $mergedData" -ForegroundColor Yellow
        Write-Host "      请先克隆 chinese-xinhua 与 chinese-idiom 到项目同级目录，再执行：" -ForegroundColor Yellow
        Write-Host "      `"$venvPy`" `"$rag\scripts\merge_idiom_data.py`"" -ForegroundColor Yellow
    }
}

if ($embedProvider -eq "ollama") {
    $indexReady = $false
    if ((Test-Path (Join-Path $chromaDir "chroma.sqlite3")) -and (Test-Path $wordSet)) {
        try {
            $ws = Get-Content $wordSet -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($ws.embedding_model -eq $embedModelName -and -not $ws.partial -and $ws.count -gt 0) {
                $indexReady = $true
            }
        } catch { }
    }
    if ($indexReady) {
        Write-Host "已存在与本地嵌入模型 $embedModelName 匹配的完整索引，跳过建索引。"
    } elseif ($SkipIndex) {
        Write-Host "已跳过本地索引构建；使用前请执行：" -ForegroundColor Yellow
        Write-Host "      `"$venvPy`" `"$rag\scripts\build_index.py`""
    } else {
        Write-Host "尝试下载预构建向量索引（本地 Ollama 嵌入，46336 条，约 541MB），省去本地建索引的 25~45 分钟..."
        & $venvPy (Join-Path $rag "scripts\download_index.py")
        $wsAfter = $null
        if (Test-Path $wordSet) {
            try { $wsAfter = Get-Content $wordSet -Raw -Encoding UTF8 | ConvertFrom-Json } catch { }
        }
        $downloadedOk = (Test-Path (Join-Path $chromaDir "chroma.sqlite3")) -and
                        $wsAfter -and ($wsAfter.embedding_model -eq $embedModelName) -and
                        (-not $wsAfter.partial) -and ($wsAfter.count -gt 0)
        if ($downloadedOk) {
            Write-Host "预构建索引已就绪（$($wsAfter.count) 条，嵌入模型 $embedModelName）。"
        } else {
            Write-Host "未获得匹配的预构建索引，改用本地 Ollama 模型 $embedModelName 构建（约 4.6 万条，CPU 上可能需 25~45 分钟）。" -ForegroundColor Yellow
            Write-Host "可随时 Ctrl+C 中断，之后加 --resume 断点续做。"
            & $venvPy (Join-Path $rag "scripts\build_index.py")
            if ($LASTEXITCODE -ne 0) {
                Write-Host "WARN: 本地向量索引未完整构建完成。可稍后重新执行：" -ForegroundColor Yellow
                Write-Host "      `"$venvPy`" `"$rag\scripts\build_index.py`"（或加 --resume 续做）"
            }
        }
    }
} else {
    $sfEmbedModel = Get-EnvValue $envFile "SILICONFLOW_EMBED_MODEL"
    if (-not $sfEmbedModel) { $sfEmbedModel = "BAAI/bge-large-zh-v1.5" }
    $sfIndexReady = $false
    if ((Test-Path (Join-Path $chromaDir "chroma.sqlite3")) -and (Test-Path $wordSet)) {
        try {
            $ws = Get-Content $wordSet -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($ws.embedding_model -eq $sfEmbedModel -and -not $ws.partial -and $ws.count -gt 0) {
                $sfIndexReady = $true
            }
        } catch { }
    }
    if ($sfIndexReady) {
        Write-Host "已存在与 SiliconFlow 嵌入模型 $sfEmbedModel 匹配的完整索引，跳过建索引。"
    } elseif ($SkipIndex) {
        Write-Host "已跳过索引构建；使用前请执行：`"$venvPy`" `"$rag\scripts\build_index.py`""
    } else {
        Write-Host "预构建索引仅适用于本地 Ollama 嵌入；当前为 SiliconFlow，改用本地构建 46336 条索引（在线约 10~15 分钟）..." -ForegroundColor Yellow
        & $venvPy (Join-Path $rag "scripts\build_index.py")
        if ($LASTEXITCODE -ne 0) {
            Write-Host "WARN: 向量索引未完整构建完成。可稍后重试：" -ForegroundColor Yellow
            Write-Host "      `"$venvPy`" `"$rag\scripts\build_index.py`"（或加 --resume 续做）"
        }
    }
}

if (-not (Test-Path $wordSet)) {
    Write-Host "WARN: 缺少词表 $wordSet（如丢失可运行 scripts\build_index.py 重建）" -ForegroundColor Yellow
}

# ---------------------------------------------------------------- 5. 托盘工具
Write-Step "5/5 安装独立托盘工具"

if ($SkipTool) {
    Write-Host "已跳过托盘工具安装"
} else {
    $toolInstall = Join-Path $tool "install.ps1"
    if (-not (Test-Path $toolInstall)) {
        Write-Host "WARN: 找不到 $toolInstall，跳过托盘安装" -ForegroundColor Yellow
    } else {
        if ($NoStart) {
            & $toolInstall -NoStart
        } else {
            & $toolInstall
        }
    }
}

# ---------------------------------------------------------------- 验证
Write-Step "检查服务状态"

$port = 8765
$userRagSettings = Join-Path $env:LOCALAPPDATA "wzz_rag\settings.json"
if (Test-Path $userRagSettings) {
    try {
        $j = Get-Content $userRagSettings -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($j.server_port -and [int]$j.server_port -ge 1024) { $port = [int]$j.server_port }
    } catch { }
}

$healthy = $false
for ($i = 0; $i -lt 25; $i++) {
    try {
        $h = Invoke-RestMethod ("http://127.0.0.1:$port/health") -TimeoutSec 2
        if ($h.status) { $healthy = $true; break }
    } catch { }
    Start-Sleep -Seconds 2
}

Write-Host ""
if ($healthy) {
    $h = Invoke-RestMethod ("http://127.0.0.1:$port/health") -TimeoutSec 3
    Write-Host "本地 RAG 服务已就绪：http://127.0.0.1:$port/health（status=$($h.status)，索引=$($h.indexed_count) 条）" -ForegroundColor Green
} else {
    Write-Host "本地 RAG 服务尚未就绪（可能仍在启动、Ollama 未运行，或向量索引尚未构建完成）。" -ForegroundColor Yellow
    Write-Host "  1) 双击项目根目录的 start.bat 重新启动"
    Write-Host "  2) 打开设置页检查配置：http://127.0.0.1:$port/settings"
    Write-Host "  3) 查看日志：%LOCALAPPDATA%\wzz_tool\tool.log、rag_server.err.log"
}

Write-Host ""
Write-Host "安装完成！使用方式：" -ForegroundColor Green
Write-Host "  1. 用任意输入法正常打字，选中句子"
Write-Host "  2. 按 Alt+Shift+Z：自动润色并原位替换（默认热键，可改）"
Write-Host "  3. 按 Alt+Shift+X：润色剪贴板文本并写回剪贴板，Ctrl+V 粘贴"
Write-Host "  4. 托盘图标右键：成语接龙小游戏、检查/拉起 RAG、打开设置页（模型 / 检索 / 热键）、修改热键配置"
Write-Host "  设置页：http://127.0.0.1:$port/settings"
Write-Host "  热键配置：%LOCALAPPDATA%\wzz_tool\settings.json（改完右键托盘「重新加载配置 / 热键」）"
