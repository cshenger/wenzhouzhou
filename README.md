<p align="center">
  <img src="images/logo.png" alt="文绉绉 Logo" width="140">
</p>

<h1 align="center">文绉绉 · 口语润色成文雅表达</h1>

<p align="center">
  用任意输入法正常打字，选中句子按一下热键，自动把大白话改写成有古文韵味的表达。<br>
  本地 Ollama 小模型 + 本地成语向量库，不注入输入法、不改系统、不上传你的文本。
</p>

<p align="center">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6">
  <img alt="Python" src="https://img.shields.io/badge/python-3.10--3.12-3776AB">
</p>

---

## 演示视频

https://github.com/user-attachments/assets/98182491-c86f-469e-8e8d-ba8e03b2e4c1

在微信输入框里打一句「2026年就要过了，大家继续努力」，全选后按 `Alt + Shift + Z`，约 2 秒后原位替换为「岁将逝，再接再厉，毋或懈怠。」，托盘同步气泡提示替换用时与命中的成语。

> 视频中的群标题、成员昵称与对方头像已做打码处理。播放器没有加载出来时，可[直接打开视频](https://github.com/user-attachments/assets/98182491-c86f-469e-8e8d-ba8e03b2e4c1)，或下载仓库内的 [`images/demo.mp4`](images/demo.mp4)。

## 效果示例

| 原句（大白话） | 文绉绉润色后 |
| --- | --- |
| 他做事特别认真，一点都不马虎。 | 彼行事一丝不苟，未尝有丝毫苟且之态。 |
| 这个方案我觉得不太行，需要再改改。 | 此方案美中不足，姑且存之以待修订。 |
| 你怎么这么不要脸？ | 汝何以厚颜无耻至此？ |

> 润色结果由本地 2B 小模型生成，存在一定随机性；可多次尝试或换用更强的 Ollama 模型。

## 特性

- **任意输入法可用**：不装 PIME、不写 TSF，不会出现输入法切换崩溃、只出字母等问题；QQ 拼音 / 微软拼音 / 搜狗等照常使用。
- **两种润色方式**
  - `Alt + Shift + Z`：润色**选中的文字**，完成后自动原位替换（期间切换窗口/光标移动则只放剪贴板，绝不乱打字）。
  - `Alt + Shift + X`：润色**剪贴板文本**，结果写回剪贴板，`Ctrl + V` 粘贴。
- **开箱即用**：`install.bat` 一键准备本地环境，自动检查/拉取本地嵌入模型并构建成语向量索引，无需申请 API Key。
- **全链路本地**：默认生成与 Embedding 都走本地 [Ollama](https://ollama.com/)（`openbmb/minicpm5-2b` + `quentinz/bge-large-zh-v1.5`），文本与向量均不离开本机；也可在设置页切换 OpenAI 兼容大模型或 SiliconFlow 在线嵌入。
- **可配置**：Ollama 模型/地址、OpenAI 兼容模型、端口、热键、超时等均可改；内置网页设置页，改完即时生效。
- **成语接龙小游戏**：托盘右键菜单打开独立小窗口，纯本地成语词典对局，不调用大模型、不联网。
- **轻量独立**：托盘工具是单文件 Python 脚本（纯标准库 + ctypes），不依赖 PIME/TSF，日志不记录你的输入内容。

## 工作原理

```mermaid
flowchart LR
    A[任意输入法打字] --> B[选中句子]
    B -->|Alt+Shift+Z| C[托盘工具 wzz_tool]
    C -->|Ctrl+C 取选区| D[本地 RAG 服务 :8765]
    D --> E[Ollama 归一化 / 选词 / 改写]
    D --> F[本地 Ollama Embedding + Chroma 成语库]
    E --> D
    F --> D
    D --> C
    C -->|校验窗口与光标未变后 Ctrl+V 原位替换| A
```

- `wzz_rag`：FastAPI 服务。先让模型把原句归一化成「交际意图」，用 Embedding 从本地成语向量库召回候选，再由 Ollama 选词并改写成文雅句子，最后做硬校验（成语必须来自词表且原样出现、语气/人称一致等）。
- `wzz_tool`：Windows 托盘工具。注册全局热键、管理剪贴板、校验前台窗口与光标、保活 RAG 服务（默认启动时检查一次，之后每 30 分钟检查一次；按热键时若服务未启动会气泡提示你手动启动）。

## 环境要求

- **Windows 10 / 11**（托盘工具为 Windows 专用；RAG 服务本身可跨平台运行）
- **Python 3.10 ~ 3.12**（安装时勾选 `Add python.exe to PATH`）
- **[Ollama](https://ollama.com/download)** + 生成模型（默认 `openbmb/minicpm5-2b`，约 1.6GB）+ 本地嵌入模型（默认 `quentinz/bge-large-zh-v1.5`，f16 约 651MB）
- **无需 API Key**（默认全本地）。仅当主动在设置页或 `.env` 切换为 `EMBED_PROVIDER=siliconflow` 时才需申请 [SiliconFlow API Key](https://cloud.siliconflow.cn/)。

## 快速开始（推荐）

1. 安装 [Python 3.10~3.12](https://www.python.org/downloads/) 与 [Ollama](https://ollama.com/download)。
2. 下载 / 克隆本项目：
   ```powershell
   git clone https://github.com/cshenger/wenzhouzhou.git
   cd wenzhouzhou
   ```
3. **双击 `install.bat`**（或在 PowerShell 执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`）。
   安装脚本会自动：
   - 在 `wzz_rag/.venv` 创建虚拟环境并安装依赖；
   - 生成 `wzz_rag/.env`，默认写入 `EMBED_PROVIDER=ollama`（无需 SiliconFlow Key）；
   - 检查 Ollama，询问是否 `ollama pull` 默认生成模型（可改模型名）与本地嵌入模型 `quentinz/bge-large-zh-v1.5`（约 651MB）；
   - 若已有与本地嵌入模型匹配的索引则跳过，否则优先下载 Release v1.1.0 预构建索引（本地 Ollama `quentinz/bge-large-zh-v1.5` 嵌入，46336 条，约 541MB），下载失败才自动执行 `scripts/build_index.py` 本地建索引（CPU 上约 25~45 分钟，可 Ctrl+C 后加 `--resume` 续做）；显式设 `EMBED_PROVIDER=siliconflow` 时需自行用在线嵌入建索引；
   - 安装托盘工具、写入开机自启并启动。
4. 安装完成后托盘出现图标（Win11 可能在「^」折叠区）。用任意输入法打一句话并选中，按 **`Alt + Shift + Z`** 试试。

> 首次启动 RAG 需要加载模型与索引，约 10 秒；之后每次润色约 2~6 秒（取决于硬件与模型）。

## 使用说明

### 热键

| 热键 | 作用 |
| --- | --- |
| `Alt + Shift + Z` | 润色**选中文字**，约 5 秒后原位替换（等待期间请勿切换窗口或点击别处） |
| `Alt + Shift + X` | 润色**剪贴板文本**，结果写回剪贴板，`Ctrl + V` 粘贴 |

- 若等待期间切换了前台窗口 / 光标位置变化：不会发送按键，只把结果放进剪贴板并气泡提示，原文不动。
- 原剪贴板文本会在替换后恢复（设置项 `restore_clipboard`）。
- 若热键被其他软件占用，`tool_status.json` 会记录冲突并提示；换个组合即可。

### 修改热键 / 工具配置

编辑 `%LOCALAPPDATA%\wzz_tool\settings.json`（首次运行自动生成），保存后在托盘右键菜单点 **「重新加载配置 / 热键」**：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `hotkey_rewrite` | `Alt+Shift+Z` | 润色选中文字热键 |
| `hotkey_clipboard` | `Alt+Shift+X` | 润色剪贴板热键 |
| `rewrite_timeout_ms` | `12000` | 请求 `/rewrite` 的超时（毫秒） |
| `max_chars` | `500` | 单次润色最大字数 |
| `server_port` | `0` | `0` = 自动读取 RAG 设置里的端口，否则 `8765` |
| `rag_check_interval_min` | `30` | 定时检查 / 拉起 RAG 服务的间隔（分钟，最小 1） |
| `restore_clipboard` | `true` | 替换后是否恢复原剪贴板 |
| `notify` | `true` | 是否显示原生通知（应用名「文绉绉」+ 高清 Logo，带系统提示音） |

热键格式：`修饰键+...+主键`；修饰键支持 `Ctrl` / `Shift` / `Alt` / `Win`（至少一个），主键支持 `A-Z`、`0-9`、`F1-F24`、`Space`。示例：`Ctrl+Alt+Q`、`Alt+Shift+F2`。

### 托盘菜单

- 润色剪贴板文本（`Alt+Shift+X`）
- **成语接龙小游戏…** → 弹出独立小窗口，与本地词典玩成语接龙
- 重新加载配置 / 热键
- 打开工具设置文件（`settings.json`）
- **打开 RAG 设置页（模型 / Key）** → `http://127.0.0.1:8765/settings`
- **检查 / 拉起本地 RAG 服务**（按热键时若服务未启动，会提示你从这里启动）
- 退出

### 成语接龙小游戏

右键托盘图标选 **「成语接龙小游戏…」** 即可打开独立小窗口（无需 Ollama、不联网，纯本地成语词典）。窗口采用浅翡翠配色并内嵌品牌 Logo，成语、拼音、释义与对局记录字号均做了放大：

- AI 先出一个成语，你接末字**同字或同音**（声调不限）的成语，回车或点「接龙」；
- 接错会提示原因并允许继续；点「认输 / 看提示」可查看最后一轮 AI 成语能接的 4 个成语；
- 「重新开始」开新局，关闭窗口不影响托盘工具。

> 早期 PIME 方案中通过输入 `cyjl` / `gg` 触发接龙；现在统一从托盘菜单进入，网页接口 `POST /game` 仍保留。

### 设置页（模型 / 检索 / 热键 / 端口）

浏览器打开 `http://127.0.0.1:8765/settings`（或托盘右键「打开 RAG 设置页」）。页面采用与成语接龙一致的浅翡翠主题并内嵌品牌 Logo（`images/logo.png`，通过 `/logo.png` 提供，兼容源码与安装目录）：

- 生成模型（支持个性化深度配置）：
  - **常用预设一键填**：Ollama 本地、DeepSeek、Kimi、通义千问、智谱、硅基流动、OpenAI、OpenRouter、本地 LM Studio。
  - **Ollama 大/小模型自由选**：支持本机或局域网 Ollama 地址；点「拉取模型列表」即可下拉选择本机已安装模型（不限 2B 小模型，7B/14B/32B 等均可）；可调 `num_ctx`、`keep_alive`（大模型可设 `5m`/`0` 及时释放显存，`-1` 常驻）、超时、思考模式开关与思考额外 token 预算、JSON 格式开关、随机种子。
  - **在线 API**：Base URL、Key、模型名（同样支持拉取远端模型列表下拉选）、超时、`reasoning_effort` 推理强度。
  - **通用参数**：采样温度 `temperature` 与各阶段最大输出 token 均可在高级面板调整。
- Embedding / 检索：默认本地 Ollama（`EMBED_PROVIDER=ollama`，模型 `quentinz/bge-large-zh-v1.5` / 1024 维，无需 Key，URL 留空自动跟随上方 Ollama Base URL），也可切换 SiliconFlow API；检索参数 `top_k`（单路召回条数）与 `max_candidates`（送入选词候选上限）可直接在页面调整（修改这两项无需重建索引）
- 测试连接：分别测试生成模型与 Embedding 连通性
- 服务端口、健康状态
- 设置保存在 `%LOCALAPPDATA%\wzz_rag\settings.json`（优先级最高，Key 仅存本机、界面只显示脱敏值）

> 改了 Embedding 模型或维度后需要自行重建索引，否则查询向量与索引不匹配。普通使用保持默认即可。

### 改配置文件（可选）

也可以直接编辑 `wzz_rag/config.yaml` 或 `wzz_rag/.env`（优先级：用户设置 > 进程环境变量 > `.env` > `config.yaml` > 默认值）。最少只需要：

```dotenv
# wzz_rag/.env（默认本地 Ollama 嵌入，无需 SiliconFlow Key）
EMBED_PROVIDER=ollama
OLLAMA_EMBED_MODEL=quentinz/bge-large-zh-v1.5
OLLAMA_MODEL=openbmb/minicpm5-2b
```

常见可调项（完整列表见 `wzz_rag/README.md`）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama 服务地址 |
| `OLLAMA_MODEL` | `openbmb/minicpm5-2b` | 生成模型名（需先 `ollama pull`） |
| `EMBED_PROVIDER` | `ollama` | Embedding 提供方（`ollama` 本地 / `siliconflow` 在线） |
| `OLLAMA_EMBED_MODEL` | `quentinz/bge-large-zh-v1.5` | 本地嵌入模型（必须与已建索引一致） |
| `SILICONFLOW_API_KEY` | — | 仅 `EMBED_PROVIDER=siliconflow` 时必填 |
| `SILICONFLOW_EMBED_MODEL` | `BAAI/bge-large-zh-v1.5` | SiliconFlow 嵌入模型（需与索引一致） |
| `EMBED_DIMENSION` | `1024` | 必须与索引维度一致 |
| `TOP_K` / `MAX_CANDIDATES` | `10` / `15` | 召回数量与候选上限 |
| `LLM_PROVIDER` | `ollama` | `ollama` 或 `openai`（OpenAI 兼容接口） |
| `SERVER_PORT` | `8765` | 服务端口 |

## 预构建索引与自行重建

- **默认本地嵌入预构建索引**：当前默认 `EMBED_PROVIDER=ollama` + `quentinz/bge-large-zh-v1.5`，Release v1.1.0 附带的 `chroma_db.zip` 已用该模型生成 46336 条向量，`install.bat` 会优先下载解压（省去本地建索引的 25~45 分钟）；下载失败时才自动调用 `wzz_rag/scripts/build_index.py` 本地构建。若显式切到 `EMBED_PROVIDER=siliconflow` 或自定义嵌入模型，必须自行重建索引，不要混用预构建索引。
- **想自己重新量化 / 换 Embedding 模型**：
  1. 克隆原始成语数据仓库 [chinese-xinhua](https://github.com/pwxcoo/chinese-xinhua) 到 `wenzhouzhou/chinese-xinhua`，以及扩展词库 [chinese-idiom](https://github.com/Li1Fan/chinese-idiom) 到 `wenzhouzhou/chinese-idiom`（或修改 `wzz_rag/.env` 的 `IDIOM_DATA_PATH` / `WORD_DATA_PATH`）；
  2. 在 `wzz_rag` 目录执行清洗合并（以 chinese-xinhua 30895 条为基底，剔除异形词/参见条/非四字/叠词等噪声、并对超长释义精简改写后吸纳 15441 条，共 46336 条）并重建索引：
     ```powershell
     .\.venv\Scripts\python.exe scripts/merge_idiom_data.py
     .\.venv\Scripts\python.exe scripts/build_index.py
     ```
  3. 若换了 Embedding 模型/维度，在设置页「Embedding / 检索」同步修改模型与维度（本地 Ollama 改 `OLLAMA_EMBED_MODEL` / `ollama_embed_model`，SiliconFlow 改 `SILICONFLOW_EMBED_MODEL`）后保存；索引元数据会自动更新并消除「索引需重建」标记。

## 常见问题

| 现象 | 处理 |
| --- | --- |
| 按热键提示「本地 RAG 服务未启动」 | 托盘右键「检查 / 拉起本地 RAG 服务」，或双击根目录 `start.bat`；若仍失败查看 `%LOCALAPPDATA%\wzz_tool\tool.log`、`rag_server.err.log` |
| 服务起来了但润色报 502 / 提示 Embedding 错误 | 本地嵌入默认走 Ollama：确认 Ollama 已启动、`quentinz/bge-large-zh-v1.5` 已拉取且向量索引已用本地模型建过；在 `http://127.0.0.1:8765/settings` 点「测试 Embedding 连接」检查；若切到 SiliconFlow 则检查 Key |
| `/health` 显示 `degraded`，提示未找到模型 | 执行 `ollama pull <你的模型>`，或在设置页把模型名改成 `ollama list` 里已有的模型 |
| 想换更好的模型 | 在设置页修改 Ollama 模型名（或 `.env` 的 `OLLAMA_MODEL`），先 `ollama pull`；模型越强越慢，2B 约 2~6 秒 |
| 热键没反应 / 与别的软件冲突 | 改 `%LOCALAPPDATA%\wzz_tool\settings.json` 里的热键并右键托盘「重新加载配置 / 热键」；冲突信息见 `tool_status.json` |
| 托盘图标找不到 | Win11 默认可能收在任务栏右下角「^」里，可拖出来固定；若重启资源管理器后图标丢失，托盘会自动重新注册，重跑 `start.bat` 也会主动通知托盘补回图标 |
| 润色时切换了窗口，结果没替换 | 设计如此：为避免乱打字，只把结果放剪贴板并提示，粘贴即可 |
| 安装依赖失败 | 确认 Python 版本 3.10~3.12；可手动执行 `wzz_rag\.venv\Scripts\python.exe -m pip install -r wzz_rag\requirements.txt` |
| 预构建索引下载失败 / 本地建索引太慢 | `install.bat` 在下载失败后会自动本地建索引；也可手动运行 `wzz_rag/.venv/Scripts/python.exe wzz_rag/scripts/download_index.py --url <镜像地址>`，或用 `build_index.py --resume` 断点续做 |
| 想彻底卸载 | 双击 `uninstall.bat`（默认保留源码/虚拟环境/索引；加 `-RemoveEnv -RemoveIndex` 可一并删除） |

更多 RAG 服务细节（接口、参数、评测、设计说明）见 [`wzz_rag/README.md`](wzz_rag/README.md)，托盘工具细节见 [`wzz_tool/README.md`](wzz_tool/README.md)。

## 目录结构

```text
wenzhouzhou/
├── install.bat / install.ps1        # 一键安装（创建 venv、拉取本地模型、建向量索引、配置、装托盘）
├── start.bat / start.ps1            # 启动托盘与本地 RAG 服务
├── uninstall.bat / uninstall.ps1    # 卸载托盘 / 自启 / 停止服务
├── images/logo.png / demo.mp4       # 品牌 Logo 与演示视频
├── wzz_rag/                         # 本地 RAG 改写服务（FastAPI）
│   ├── app/                         # 配置、Embedding、Ollama、Chroma、Pipeline、校验、设置页
│   ├── scripts/                     # merge_idiom_data.py / download_index.py / build_index.py / ask.py / evaluate.py ...
│   ├── tests/                       # 单元测试（全部 Mock，不依赖外网与 Ollama）
│   ├── data/idiom_chain.json.gz     # 成语接龙自包含词库
│   ├── index/word_set.json          # 合法词表（46336 条，随仓库提供）
│   ├── config.yaml / .env.example
│   └── README.md
└── wzz_tool/                        # 独立托盘润色工具（Windows）
    ├── wzz_tool.py                  # 单文件实现：热键、剪贴板、选区替换、RAG 保活、WinRT Toast 通知、接龙窗口
    ├── install.ps1 / uninstall.ps1  # 托盘安装 / 卸载
    ├── tests/                       # 端到端测试
    └── README.md
```

## 开发与测试

```powershell
cd wzz_rag
.\.venv\Scripts\python.exe -m pytest        # 全部使用 Mock，不需要外网 / Ollama
.\.venv\Scripts\python.exe scripts/ask.py "他做事特别认真，一点都不马虎。"
```

托盘工具自检：

```powershell
wzz_rag\.venv\Scripts\python.exe wzz_tool\wzz_tool.py --selftest
```

## 已知限制

- 托盘工具仅支持 Windows；只处理纯文本选区，单次上限 500 字。
- 部分应用（如某些 Electron 应用）不提供光标位置，此时只校验前台窗口是否切换。
- 原剪贴板如果不是文本（如图片），替换完成后无法恢复，会被清空。
- 默认生成与查询 Embedding 均走本地 Ollama，断网也能润色（首次安装拉取模型与构建索引时需联网/本地数据）；仅手动切换到在线大模型或 SiliconFlow 嵌入时才需要外网。
- 2B 小模型能力有限，复杂句子可能改写失败并回退为「不用成语的文雅改写」，或保留原句。

## 致谢

- 成语原始数据：[chinese-xinhua](https://github.com/pwxcoo/chinese-xinhua)（基底）、[chinese-idiom](https://github.com/Li1Fan/chinese-idiom)（扩展清洗）
- 本地推理：[Ollama](https://ollama.com/)、[MiniCPM](https://github.com/OpenBMB/MiniCPM)
- 向量检索：[ChromaDB](https://www.trychroma.com/)，嵌入模型 [BGE (`bge-large-zh-v1.5`)](https://huggingface.co/BAAI/bge-large-zh-v1.5)（本地 Ollama 运行；可选 SiliconFlow 在线接口）

## 许可证

[MIT](LICENSE)
