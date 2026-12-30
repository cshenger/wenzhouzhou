# 口语 → 文雅表达 RAG 改写服务（v2.0）

用户输入现代口语中文，系统从本地成语向量库检索候选，由本地 **MiniCPM5-2B（Ollama）** 选出最贴合的表达并改写成文雅说法，返回改写句、所用成语（可选）和理由。

- **生成模型**：Ollama + `openbmb/minicpm5-2b`（完全本地）
- **Embedding**：默认本地 Ollama `quentinz/bge-large-zh-v1.5`（1024 维，完全本地，无需 API Key；可切回 SiliconFlow）
- **向量库**：ChromaDB 本地持久化（cosine）
- **编排**：纯 Python 函数，无 LangChain / LlamaIndex
- **硬约束**：成语/词语必须来自本地已建索引的词表，模型不得编造；候选都不合适时允许不使用成语直接文雅改写

## 核心流程

```text
用户输入原句
  ↓
[0] 前置判断：输入不含汉字（纯英文/数字/符号/表情，如 cls）→ 不调用模型与检索，原文直接返回
  ↓
[1] 归一化 query（Ollama, think=false）→ 客观描述交际意图的短句（≤16字）
    · 转述他人言行的叙事/报道句（说/称/举报… + 然后/结果/被…，如「某人说某药酒虚假宣传，然后被警方逮捕」）
      跳过 LLM 归一化，直接以原句作为 query（避免 2B 把「说」篡改成「散布虚假信息」并丢掉品牌名）
    · 归一化输出是「抱歉，我无法确定…」这类拒答话术 → 判定看不懂，原文直接返回
  ↓
[2] 双路召回（本地 Ollama Embedding + Chroma）
    query_a = 原句；query_b = 归一化句（叙事句时二者相同，只做单路召回）
    各自 embed → Chroma.query(n_results=TOP_K)
    按 word 去重取最高分 → 按相似度降序（异形词/生僻变体降权 0.03）
    → 丢弃明显低于 top1 的尾部（分差 > CANDIDATE_SCORE_GAP=0.10，至少留 2 条）
    → 合并近形异体词（同位置只差一字，优先保留带例句的词条）
    → 过滤异形词/生僻变体（候选里还有 ≥2 条常用词时）
    → 截断到 MAX_CANDIDATES（默认 15）
  ↓
[3] 选词（Ollama，输入 原句 + 交际意图 + 候选，只输出 {"pick": 编号}；0 = 候选都不合适）
  ↓
[4] 改写（Ollama，给定成语，要求逐字原样写进改写句；文白相间偏文言、有古文韵味）
  ↓
[5] 校验：JSON 可解析；rewritten 非空（自动去掉 Markdown 星号）；rewritten 必须原样包含指定成语；语气一致（疑问句不改陈述、陈述句不改信息型疑问，允许何不/何愁类反问；请求句不限句式）；人称一致（他/她叙述不能改成 我/吾/余）；长度不过度扩写
  ↓
[6] 失败回退：校验失败 → 带中文纠错提示重试 1 次 → 仍失败走「不用成语的文雅改写」
  ↓
[7] 返回响应 + 记录日志
```

> 为什么拆成「选词 → 改写」两步：2B 小模型在一次调用里同时做「选成语 + 造句 + 输出 JSON」容易顾此失彼（选错词、宣称用了成语却没写进句子）。拆开后每次只做一件简单的事：选词输出只有 `{"pick": n}` 几个 token，稳定且快；改写阶段成语已经定死，只要求把它原样写进句子，硬校验也能精准纠错。

降级与错误边界：

| 场景 | 行为 |
| --- | --- |
| 归一化调用失败 | 记录告警，退回用原句做单路召回，不阻塞主流程 |
| Embedding 调用失败 | **不静默降级**，返回 HTTP 502 + 明确错误信息 |
| 选词输出无法解析 / 编号越界 | 带中文纠错提示重试 1 次；仍失败进入回退改写（`fallback=true`） |
| 选词返回 `0`（候选都不合适） | 直接走「不用成语的文雅改写」，`fallback=false`（正常路径，不是异常回退） |
| 改写输出 JSON 损坏 / 没把成语原样写进句子 / 疑问句被改成陈述句 / 陈述句被改成疑问句 | 带纠错提示重试 1 次；仍失败进入回退改写（`fallback=true`） |
| 输入不含汉字（纯英文/数字/符号/表情，如 `cls`） | 前置直接原文返回（`rewritten=input`、`used_idiom=false`、`candidates=[]`），不调用 Ollama / Embedding / Chroma |
| 归一化输出是拒答话术（「抱歉，我无法确定您提到的…」「无法理解…」） | 判定看不懂输入，不再选词/改写，原文直接返回（`reason=无法理解原句，原文返回。`） |
| 原句是询问/请求类交际句 | 选词 Prompt 要求选 `0`；且当召回 top1 < `NON_EVALUATIVE_IDIOM_MIN_SCORE(0.65)`（没有高置信度成语）时**直接跳过选词**走无成语回退，避免 2B 被「问」字面骗选 寻消问息/指日可待；top1 ≥ 0.65 的反问/质问句（如「你怎么这么不要脸？」→ 厚颜无耻 0.70）仍正常用成语 |
| 原句是转述他人言行的叙事/报道句（`is_reported_narrative`） | 跳过 LLM 归一化（`normalized_query` 原样返回原句）；top1 < 0.65 时跳过选词，走「事实转述改写」专用 Prompt（只换说法不改事实、专有名词原样保留、不替说话人下「造谣/散布」等定性）；top1 ≥ 0.65 仍正常选词 |
| 选词或改写阶段 Ollama 调用报错 | 记录告警，进入回退改写 |
| 候选为空 | 跳过选词，直接回退改写（`fallback=true`） |
| 回退改写输出仍不合法 | 两次尝试后：纯文本则清洗采用，否则保留原句（不抛 500） |
| Ollama 完全不可用 | 回退阶段抛出 `LLMError` → HTTP 503（不是 500） |
| 索引/词表未构建 | 服务仍可启动，`/health` 返回 `degraded`，`/rewrite` 返回 503 并提示先建索引 |

## 目录结构

```text
wzz_rag/
├── app/
│   ├── main.py            # FastAPI：POST /rewrite、POST /game（成语接龙）、GET /health
│   ├── idiom_chain.py     # 成语接龙引擎（本地词库+拼音索引、多会话状态，不调用大模型）
│   ├── config.py          # 配置加载（默认值 < config.yaml < .env < 环境变量）+ 日志
│   ├── schemas.py         # pydantic 请求/响应/内部模型
│   ├── embedding.py       # EmbeddingClient（默认本地 Ollama /api/embed，兼容 SiliconFlow）
│   ├── vector_store.py    # Chroma 封装（PersistentClient，cosine，where 预留）
│   ├── llm.py             # Ollama 客户端（/api/chat，think/format 兼容处理）
│   ├── prompts.py         # 归一化 / 选词（只输出编号）/ 指定成语改写 / 回退改写 / 事实转述改写 五套 Prompt
│   ├── documents.py       # idiom.json / word.json 加载、字段探测、document 拼接
│   ├── validator.py       # parse_llm_json / parse_pick 容错解析 + 词表校验 + 成语硬校验
│   └── pipeline.py        # 核心编排
├── scripts/
│   ├── download_index.py  # 下载 Release v1.1.0 预构建索引（本地 Ollama 嵌入，46336 条）
│   ├── build_chain_data.py # 一次性导出成语接龙自包含词库（data/idiom_chain.json.gz）
│   ├── build_index.py     # 自行重建 Chroma 索引 + 导出 index/word_set.json
│   ├── merge_idiom_data.py # 清洗扩展成语库并与基底词库合并（增量更新前的数据准备）
│   ├── ask.py             # 命令行测试客户端（避免 PowerShell 中文乱码）
│   ├── diagnose_recall.py # 召回诊断：单独评估 Embedding+Chroma 的候选质量（不走 LLM）
│   └── evaluate.py        # 评测脚本（命中率、用词率、回退率、延迟分位数）
├── tests/
│   ├── eval_set.jsonl     # 自建评测集（35 条，含 10 条文雅度主观偏弱样本）
│   └── test_*.py          # 单元测试（全部用 Mock / Fake，不依赖外网与 Ollama）
├── chroma_db/             # Chroma 持久化目录（已 gitignore；本地嵌入默认由 build_index.py 本地构建）
├── data/
│   └── idiom_chain.json.gz # 成语接龙自包含词库（45742 条，随项目提交）
├── index/word_set.json    # 合法词表（随仓库提交；重建索引时会重新生成）
├── reports/               # 评测报告输出目录（已 gitignore）
├── config.yaml            # 非敏感默认配置
├── .env.example           # 环境变量模板（真实 .env 不提交）
├── requirements.txt
└── README.md
```

> 建索引的原始数据默认从 `../chinese-idiom/data/idiom_merged.json` 读取（路径相对 `wzz_rag/` 解析，可在 `.env` 中修改）：由 `scripts/merge_idiom_data.py` 以 `chinese-xinhua` 30895 条为基底，清洗 `chinese-idiom` 扩展库后新增 15441 条四字成语（含生僻字成语与 89 条超长释义精简改写），合计 46336 条；第三方原始数据不随仓库发布。成语接龙不读取该目录，使用项目内 `data/idiom_chain.json.gz`。
> 注：`word.json` 实际是单字字典（16000+ 单字，释义极长），对成语改写增益有限，因此 `USE_WORD_DATA=false` 默认不索引；需要时可设 `USE_WORD_DATA=true` 或建索引时加 `--include-words`。

## 快速开始

> 最省事的方式：直接双击项目根目录的 `install.bat`，会自动创建虚拟环境、安装依赖、检查/拉取本地 Ollama 生成与嵌入模型、用本地模型构建索引并安装托盘工具（无需 SiliconFlow Key）。下面是手动分步说明。
>
> **命令约定（重要）**：以下命令都假设当前目录是 `wzz_rag/`（先 `cd wzz_rag`），并且**不要求先激活虚拟环境**——直接把 `.venv` 里解释器的路径写出来，复制即可运行。
>
> | 终端 | venv 里的 Python 前缀 |
> | --- | --- |
> | Windows PowerShell / CMD | `.\.venv\Scripts\python.exe` |
> | Windows Git Bash | `.venv/Scripts/python.exe` |
> | macOS / Linux | `.venv/bin/python` |
>
> 如果你已经激活了虚拟环境（见第 1 步末尾），把前缀换成 `python` 即可，两者完全等价。下文统一按 **Windows PowerShell** 书写，其他终端按上表替换前缀。

### 1. 安装依赖（Python 3.10+，推荐 3.10~3.12）

```powershell
cd wzz_rag
python -m venv .venv                      # 首次使用执行一次；已经存在 .venv 目录可跳过
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 更习惯「先激活、再敲短命令」也可以（激活后提示符前会出现 `(.venv)`）：
>
> ```powershell
> .\.venv\Scripts\Activate.ps1            # Windows PowerShell；若报「禁止运行脚本」，先执行 Set-ExecutionPolicy -Scope Process Bypass
> # Windows CMD:      .venv\Scripts\activate.bat
> # Windows Git Bash: source .venv/Scripts/activate
> # macOS / Linux:    source .venv/bin/activate
> ```
>
> 激活后本节所有命令都可以省略 `.\.venv\Scripts\python.exe` 前缀，直接写 `python xxx.py`。**不激活、直接写前缀同样可以**，两种方式任选其一，不要混着敲（比如既没激活又只写 `python`，就会用到系统全局 Python，可能缺依赖）。

### 2. 配置

```powershell
cp .env.example .env
# 默认 EMBED_PROVIDER=ollama 无需任何 Key；仅切回 SiliconFlow 时才需填 SILICONFLOW_API_KEY
```

### 3. 拉取并启动 Ollama 模型

> 以下 `ollama` 命令是系统级工具，与 Python 虚拟环境无关，**不需要加 venv 前缀**。

```powershell
ollama pull openbmb/minicpm5-2b               # 生成模型（默认 Q4_K_M，约 1.6GB）
ollama pull quentinz/bge-large-zh-v1.5        # 本地嵌入模型（f16，651MB）
ollama serve                                 # 通常安装后已作为后台服务运行
ollama list                                  # 确认模型存在
```

### 4. 准备索引

**默认使用本地 Ollama Embedding（`quentinz/bge-large-zh-v1.5`）**：Release v1.1.0 附带的 `chroma_db.zip` 即由该模型生成，包含清洗合并后的 46336 条成语向量，下载解压后即可直接使用，省去本地建索引的 25~45 分钟：

```powershell
.\.venv\Scripts\python.exe scripts/download_index.py
```

若切换为 SiliconFlow 嵌入或自定义模型，向量空间不同，**必须**执行下方 `scripts/build_index.py` 重建索引，不要混用预构建索引。

<details open>
<summary>本地建索引命令（build_index.py）</summary>

需要成语原始数据（默认读取项目同级 `chinese-idiom/data/idiom_merged.json`；可用 `scripts/merge_idiom_data.py` 从 `chinese-xinhua` + `chinese-idiom` 生成，或在 `.env` 里改 `IDIOM_DATA_PATH`），然后：

```powershell
# 可选：从扩展库清洗并合并出 46336 条词库（基底 chinese-xinhua 30895 + 清洗新增 15441）
.\.venv\Scripts\python.exe scripts/merge_idiom_data.py --dry-run   # 先看清洗统计
.\.venv\Scripts\python.exe scripts/merge_idiom_data.py             # 生成 idiom_merged.json

# 先用 5 条验证 Embedding 连通性（会覆盖 word_set.json 为这 5 条）
.\.venv\Scripts\python.exe scripts/build_index.py --limit 5

# 全量构建（46336 条成语，默认先清空旧集合再写入）
.\.venv\Scripts\python.exe scripts/build_index.py

# 断点续做：跳过已入库条目，只处理剩余部分（中断或超时失败后接着跑）
.\.venv\Scripts\python.exe scripts/build_index.py --resume

# 只解析数据、不调用任何外部接口
.\.venv\Scripts\python.exe scripts/build_index.py --dry-run
```

构建完成后会生成 `chroma_db/` 与 `index/word_set.json`，并打印条目数、跳过数、耗时。

**可中断 + 断点续做**：脚本采用「逐批 embed → 立即落盘 Chroma」的流式写入，每 10 批打印一次 INFO 进度（含预计剩余时间）。因此：

- 随时可以按 `Ctrl+C` 中断，已完成的批次已经落盘，不会白白重来；
- 若某批远程 Embedding 重试耗尽而失败，同样会保留已写入的进度并明确报错退出；
- 中断或失败后，词表 `word_set.json` 也会按当前实际入库内容同步更新（带 `"partial": true` 标记）；
- 下次执行 `.\.venv\Scripts\python.exe scripts/build_index.py --resume` 即可从断点继续，跳过已入库条目。全部完成后 `partial` 会变回 `false`。

> 网络偶发抖动时会看到 `Embedding 第 1 次尝试失败（超时），0.5s 后重试` 的 WARNING，这是自动重试在生效，通常重试后即恢复；若想放宽超时，可在 `.env` 调大 `EMBED_TIMEOUT`（默认 10s）。
> 修改了 Embedding 模型或维度后，必须重新运行 `build_index.py`，否则查询向量与索引不匹配。

</details>

### 5. 启动服务

> 必须在 `wzz_rag/` 目录下启动（相对路径配置以该目录为基准）。`uvicorn` 已经装在 `.venv` 里，直接用 `python -m uvicorn` 最稳妥：

```powershell
# 方式 A：开发/调试（改代码自动重载）
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 方式 B：直接跑 venv 里的 uvicorn 可执行文件（等价，不带 --reload 时用）
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

启动成功后终端会打印 `Uvicorn running on http://0.0.0.0:8000`，保持这个窗口不要关，另开一个终端调用接口即可。macOS/Linux 把前缀换成 `.venv/bin/python`（激活后直接 `python -m uvicorn ...`）。

### 6. 调用示例

最简单的验证方式是用项目自带的客户端（已自动处理中文编码）：

```powershell
.\.venv\Scripts\python.exe scripts/ask.py "他做事特别认真，一点都不马虎。"
```

或者用 `curl.exe`（Windows PowerShell 里请写 `curl.exe`，不要用 PowerShell 自带的 `curl` 别名，中文编码问题见下一节）：

```bash
curl.exe -X POST http://localhost:8000/rewrite \
  -H "Content-Type: application/json; charset=utf-8" \
  -d "{\"text\": \"他做事特别认真，一点都不马虎。\"}"
```

响应示例：

```json
{
  "input": "他做事特别认真，一点都不马虎。",
  "normalized_query": "做事认真细致",
  "rewritten": "他做事一丝不苟，从不敷衍了事。",
  "idiom": "一丝不苟",
  "used_idiom": true,
  "reason": "原句强调做事认真不马虎，与“一丝不苟”语义高度贴合。",
  "candidates": [
    {"word": "一丝不苟", "score": 0.8731, "source": "idiom", "pinyin": "yī sī bù gǒu", "explanation": "形容做事十分认真、细致，一点儿也不马虎。"}
  ],
  "fallback": false,
  "embedding_fallback": false,
  "elapsed_ms": 3120.5
}
```

```powershell
curl.exe http://localhost:8000/health
```

请求体字段兼容 `text` / `query` / `input` 三种写法。接口文档见 `http://localhost:8000/docs`（浏览器打开，可直接在页面里试 `POST /rewrite`，不会有编码问题）。

### Windows PowerShell 中文乱码注意（重要）

Windows PowerShell 5.1 的 `Invoke-RestMethod` / `Invoke-WebRequest` 对**没带 `charset=utf-8`** 的 `application/json` 默认按 **Latin-1** 处理：

- **发请求**：中文会被编码成 `?`（服务端 `input` 收到 `???????`），模型自然看不懂；
- **看响应**：UTF-8 中文被按 Latin-1 解码成 `ä¸ç¥æäº` 这类 mojibake。

**推荐做法（任选其一）**：

```powershell
# 方式 1：用项目自带的测试客户端（推荐，交互输入中文，输出正常）
.\.venv\Scripts\python.exe scripts/ask.py
#   启动后在「请输入原句 >」提示符后直接输入中文回车即可；也可直接传一句话：
.\.venv\Scripts\python.exe scripts/ask.py "他做事特别认真，一点都不马虎。"

# 方式 2：用真正的 curl.exe（加 .exe，不要用 PowerShell 的 curl 别名）
curl.exe -X POST http://127.0.0.1:8000/rewrite -H "Content-Type: application/json; charset=utf-8" -d '{\"text\":\"他做事特别认真\"}'

# 方式 3：坚持用 Invoke-RestMethod，则手动指定 UTF-8 字节
$body = [System.Text.Encoding]::UTF8.GetBytes('{"text":"他做事特别认真，一点都不马虎。"}')
Invoke-RestMethod -Uri http://127.0.0.1:8000/rewrite -Method Post -ContentType "application/json; charset=utf-8" -Body $body
```

也可以先 `chcp 65001` 把控制台切到 UTF-8 再运行命令。

## 成语接龙（输入 `cyjl` 开局）

接龙引擎基于项目内自包含的 `data/idiom_chain.json.gz`（45742 条成语及其拼音，约 2.0 MB）做**纯内存图索引**，**不依赖外部成语数据目录**，也不调用 Ollama / Embedding / Chroma，单步耗时 **1ms 以内**，也不会编造词库外的成语。词库文件首次使用时才懒加载（约 1.2s），且即使改写管线未就绪也能玩。

如需更新接龙词库，执行 `.\.venv\Scripts\python.exe scripts/build_chain_data.py`（从 `IDIOM_DATA_PATH` 一次性导出；该脚本只用于离线生成，服务运行时不会访问外部词库）。

### 规则

1. 输入 **`cyjl`** 开局，AI 先出一个常用四字成语（对局中再输 `cyjl` 视为重新开局）。
2. 用户输入要接的成语：**首字与上一轮 AI 成语末字「同字」或「同音（拼音字母相同、声调不限）」即可**（如「克勤克俭」末字俭 jiǎn，可接「见多识广」jiàn 或「兼而有之」jiān）。需为词库收录的完整成语，且本局未出过。
3. 用户**接不上**（不在词库 / 首字接不上 / 重复使用）时，提示具体原因并要求继续输入，对局不会中断。
4. 用户接上后 **AI 自动接下一个**；若词库里已没有能接的新成语，**AI 认输并结束游戏**。
5. 用户输入 **`gg`**（大小写不限）表示认输/不想玩了：提示游戏结束，并给出**最后一轮 AI 出的成语**可以接的 **4 个成语**。结束后下一次输入自动恢复普通文雅改写。

### 玩法（`ask.py` 或任意 HTTP 客户端）

`ask.py` 无需任何额外参数：服务端按 `session_id`（默认 `"default"`）记住对局状态，单条命令连敲或交互模式连续输入都可以：

```powershell
.\.venv\Scripts\python.exe scripts/ask.py cyjl          # 开局，AI 给出第一个成语
.\.venv\Scripts\python.exe scripts\ask.py "一心一意"     # 把其中的成语换成你接的词
.\.venv\Scripts\python.exe scripts/ask.py gg            # 认输/结束，列出最后一轮 AI 成语可接的 4 个成语
# 或直接进交互模式：输入 cyjl → 成语 → … → gg，gg 后恢复正常改写，输入 q 退出脚本
.\.venv\Scripts\python.exe scripts/ask.py
```

也可以调用结构化接口 **`POST /game`**（适合接前端或输入法候选窗）：

```bash
curl.exe -X POST http://127.0.0.1:8000/game -H "Content-Type: application/json; charset=utf-8" -d "{\"text\":\"cyjl\",\"session_id\":\"u1\"}"
```

`/game` 返回 `active`（是否还在游戏中）、`event`（`start / restart / ai_move / user_wrong / ai_give_up / gg / idle`）、`message`（可直接展示的完整提示）、`ai_idiom`、`last_ai_idiom`、`expected_char`、`expected_pinyin`、`suggestions`（`gg` 时的 4 个成语）等字段。多个用户同时玩时用不同的 `session_id` 隔离对局（30 分钟无操作自动清理闲置会话）。

## 配置项

全部通过 `.env`（或 `config.yaml` / 进程环境变量）注入，优先级：默认值 < `config.yaml` < `.env` < 环境变量。相对路径一律相对 `wzz_rag/` 解析。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `IDIOM_DATA_PATH` | `../chinese-idiom/data/idiom_merged.json` | 建索引用成语数据（清洗合并 46336 条；接龙不使用） |
| `WORD_DATA_PATH` | `../chinese-xinhua/data/word.json` | 词语数据（可选） |
| `USE_WORD_DATA` | `false` | 是否同时索引 word.json |
| `IDIOM_CHAIN_DATA_PATH` | `./data/idiom_chain.json.gz` | 成语接龙自包含词库（项目内） |
| `EMBED_PROVIDER` | `ollama` | Embedding 提供方：`ollama`（本地）或 `siliconflow` |
| `OLLAMA_EMBED_MODEL` | `quentinz/bge-large-zh-v1.5` | 本地 Ollama 嵌入模型 |
| `OLLAMA_EMBED_URL` | 空（自动用 `OLLAMA_BASE_URL` + `/api/embed`） | 本地嵌入接口地址（可选覆盖） |
| `SILICONFLOW_API_KEY` | — | 仅 `EMBED_PROVIDER=siliconflow` 时必填 |
| `SILICONFLOW_EMBED_URL` | `https://api.siliconflow.cn/v1/embeddings` | SiliconFlow 嵌入接口 |
| `SILICONFLOW_EMBED_MODEL` | `BAAI/bge-large-zh-v1.5` | SiliconFlow 嵌入模型 |
| `EMBED_DIMENSION` | `1024` | 向量维度（校验用） |
| `EMBED_BATCH_SIZE` | `32` | 批大小（上限 32） |
| `EMBED_TIMEOUT` | `10` | 单次请求超时（秒） |
| `EMBED_MAX_RETRIES` | `2` | 网络错误/429/5xx 重试次数（指数退避） |
| `EMBED_BACKOFF_BASE` | `0.5` | 退避基数（秒） |
| `EMBED_MAX_INPUT_CHARS` | `480` | 嵌入输入字符上限（头部截断，保成语+释义核心） |
| `CHROMA_PERSIST_DIR` | `./chroma_db` | Chroma 持久化目录 |
| `CHROMA_COLLECTION` | `idiom_rewrite` | 集合名 |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama 地址 |
| `OLLAMA_MODEL` | `openbmb/minicpm5-2b` | 生成模型 |
| `OLLAMA_TIMEOUT` | `60` | 生成超时（秒） |
| `OLLAMA_NUM_CTX` | `4096` | 上下文长度 |
| `OLLAMA_THINK_REWRITE` | `false` | 选词 / 成语改写是否开启 think |
| `OLLAMA_THINK_NORMALIZE` | `false` | 归一化是否开启 think |
| `OLLAMA_FORMAT_JSON` | `true` | 是否给 Ollama 传 `format=json`（旧版本会自动降级） |
| `OLLAMA_MAX_TOKENS_NORMALIZE` | `64` | 归一化 `num_predict` |
| `OLLAMA_MAX_TOKENS_SELECT` | `48` | 选词（只输出编号）`num_predict` |
| `OLLAMA_MAX_TOKENS_REWRITE` | `160` | 指定成语改写 `num_predict`（正常输出约 25~35 token；限制上限防长尾） |
| `OLLAMA_MAX_TOKENS_FALLBACK` | `128` | 回退 `num_predict` |
| `OLLAMA_KEEP_ALIVE` | `30m` | 模型驻留时长（`-1` 常驻，`0` 用完即卸；大模型显存紧张可设 `5m`） |
| `OLLAMA_THINKING_BUDGET` | `1024` | 开启 think 时额外叠加的 `num_predict` 思考预算（防思考耗尽额度导致正文为空） |
| `OLLAMA_SEED` | `42` | Ollama 随机种子（`-1` 表示不固定种子） |
| `LLM_TEMPERATURE` | `0.0` | 采样温度（Ollama 与 OpenAI 兼容接口共用，0~2） |
| `LLM_PROVIDER` | `ollama` | 生成模型提供方：`ollama` 或 `openai` |
| `OPENAI_BASE_URL` / `OPENAI_MODEL` | 空 | OpenAI 兼容 API 地址与模型名 |
| `OPENAI_TIMEOUT` | `60` | OpenAI 兼容接口超时（秒） |
| `OPENAI_REASONING_EFFORT` | 空 | 可选推理强度 `low`/`medium`/`high`（不支持时遇 400 自动去掉重试） |

> 生成模型、Embedding 提供方/模型/维度/超时、`top_k`、`max_candidates` 等常用参数可在设置页 `GET /settings` 图形化修改并热更新（全部字段亦可通过 `PUT /config`、`.env` 或 `config.yaml` 修改）。设置页支持平台预设、`POST /config/models` 拉取 Ollama / OpenAI 兼容服务的模型列表下拉选择；Ollama 地址额外允许局域网内网 HTTP（如 `http://192.168.x.x:11434`，Ollama 请求不携带 API Key），OpenAI 远程地址仍强制 `https://`（或本机回环 HTTP）。
| `TOP_K` | `10` | 每路召回数量 |
| `MAX_CANDIDATES` | `15` | 合并后送入 prompt 的候选上限 |
| `WORD_SET_PATH` | `./index/word_set.json` | 合法词表 |
| `LOG_LEVEL` | `INFO` | 日志级别 |

## 测试与评测

```powershell
# 单元测试：全部使用 MockTransport / Fake，不需要外网、不需要 Ollama
.\.venv\Scripts\python.exe -m pytest

# 端到端评测（需要先建好索引 + Ollama 已拉取模型）
.\.venv\Scripts\python.exe scripts/evaluate.py
.\.venv\Scripts\python.exe scripts/evaluate.py --limit 10 --output reports/eval_demo.json

# 召回诊断：只看 Embedding + Chroma 的候选质量，判断问题在召回还是小模型选词
.\.venv\Scripts\python.exe scripts/diagnose_recall.py --show-misses 10
.\.venv\Scripts\python.exe scripts/diagnose_recall.py --normalize          # 启用 Ollama 归一化做双路召回（需 Ollama 在跑）
.\.venv\Scripts\python.exe scripts/diagnose_recall.py --query "我从来没见过像你这么弱智的"
```

> 以上命令都在 `wzz_rag/` 目录下执行；macOS/Linux 把前缀换成 `.venv/bin/python`，已激活 venv 时可直接用 `python` / `pytest`。

`evaluate.py` 输出指标：成功率、使用成语比例、回退比例、成语命中率（支持 `acceptable_idioms` 多答案）、平均/P50/P95 延迟，以及按类别的统计；逐条结果写入 `reports/eval_*.json`。

评测集 `tests/eval_set.jsonl` 共 35 条，分为四类：

- `成语贴合`（12 条）：有明确对应成语，判命中率
- `不宜用成语`（6 条）：期望不用成语（`used_idiom=false`），考察是否会硬套成语
- `文雅度主观偏弱`（10 条）：不判命中，用于观察改写质量方差
- `边界长句`（5 条）：长句、网络口语、礼貌请求、已偏书面句、多意图句

## 设计说明与注意事项

- **候选文本**：用于 embedding 的 `document = {word}：{explanation}`（释义最多保留 160 字）。**出处（文言引文）和例句不参与 embedding**——实测拼进去会严重稀释语义向量（12 条成语贴合池内重排 Hit@5 从 10/12 掉到 3/12、平均排名从 3.08 掉到 8.17），且去掉「出处：无。例句：无」后短释义词条相似度虚高，反而把「一丝不苟」这类长文档常用成语挤出前 10。出处/例句仍清洗后保存在 metadata（`word / pinyin / explanation / derivation / example / source`）里备用：出处/例句为「无」时置空；例句里的 `～` 占位符替换成成语本身（如「服其～」→「服其厚颜无耻」）。选词 prompt 只展示 成语+释义，不带例句（候选带例句会多 ~140 字 ≈ 0.7s CPU prefill，对「挑编号」帮助很小）。**改动 document 构造后需要重新全量建索引才会生效。**
- **异形词/生僻变体处理**：释义以「同XXX”。」「亦作XXX”。」结尾或以「犹XXX」开头（排除「犹豫…」）的词条属于异形词/生僻变体（约 15%，如 见所不见 同见所未见、时运不齐 亦作时运不济、心悦神怡 犹心旷神怡）。召回排序时对其分数减 `VARIANT_SCORE_PENALTY=0.03`（原始 `score` 仍如实返回）；合并近形异体词（等长且同位置只差一个字，如 言而无信/言而不信、心旷神怡/心旷神飞）后，如果候选里还有 ≥2 条常用词，则把这些变体从候选表里过滤掉，避免 2B 选到 言信行果/心悦神怡 这类变体后改写阶段用不出来。近形异体词合并时优先保留带例句的词条（词典里常用词条多带例句，变体常为「无」），其次保留排序分高的。
- **尾部低分候选过滤**：双路召回合并后，若候选分数低于 `top1 - CANDIDATE_SCORE_GAP(0.10)` 则丢弃（至少保留前 2 条）。实测原句召回的尾部常是 0.44 左右的字面噪声（如「傻头傻脑」），与归一化召回的 0.63+ 主候选差 0.2，不丢弃会诱导 2B 选错；分差阈值从 0.06 提到 0.10 后，0.55 以下的字面噪声基本进不了候选表。
- **选词 Prompt 带交际意图**：选词阶段的 user prompt 除原句外还会附上归一化得到的「交际意图」短句（如 `交际意图：称赞风景优美令人心旷神怡`），并新增两条规则：生僻冷门/异形变体不要选、只是沾边会生硬就选 0；原句只是平实介绍客观情况（年龄、职业、住址、行程）没有评价或强烈情绪时也选 0。
- **归一化 Prompt 的褒贬方向**：评测中 2B 常把「他说话不算数」归一成「贬低对方忘恩负义」、「他这个人挺实在的」归一成「贬低对方圆滑世故」，方向一反就召回完全相反的成语。归一化 Prompt 已明确要求先判断称赞/批评/陈述/询问/请求/安慰鼓励，褒贬方向绝对不能弄反，并给了 10 个 few-shot（称赞实在→称赞为人实在真诚、说话不算数→批评说话不算数不守信用、别着急慢慢来→安慰鼓励不必着急、这事我不清楚你问别人→陈述自己不清楚并建议对方另问他人等）。
- **语气校验（双向）**：校验原句与改写句的语气是否一致。`question_form_lost`（疑问句被改成陈述句）用严格口径 `has_question_form`（以问号结尾，或以「吗/呢/么」收尾，且排除「什么/这么/那么/多么/怎么/要么」这类以「么」结尾的陈述词）；`question_form_added`（陈述句被改成疑问句）只拦 `is_info_question`（问号结尾且含 吗/呢/何时/如何/多少/什么 等**问信息**的词，如「你最近运气如何？」）。**允许文言反问修辞**（「何不携手同游？」「何愁不成？」不算改成疑问句）；**请求句不限句式**（「借你的充电器…吗？」既可改写成疑问也可写成「烦请借君充电器一用」）。召回门控仍用较宽的 `is_question_like`（疑问词正则去掉裸「什么/怎么/如何/哪」）。
- **古文感风格 Prompt（文白相间偏文言）**：`REWRITE_IDIOM_SYSTEM_PROMPT` 与 `FALLBACK_SYSTEM_PROMPT` 要求用文言虚词与句式（之/其/乃/亦/皆/甚/犹/方/遂/耳/焉/乎/哉/矣，「……者……也」「敢问……」「何以……」），少用现代口语连接词，并给 6~8 个文言 few-shot。为避免古文改写把意思改坏，配套三条硬校验：
  - `rewritten_too_long`：长度超过 `max(int(原句长度×1.6)+10, 原句长度+16)` 判失败重试，防短句被扩成一大段（如 16 字的毕业感叹被扩成近百字「人生如梦…」）；
  - `person_mismatch`：原句是第三人称（有 他/她、无 我/吾/余）而改写以 我/吾/余 开头主语，判人称错误重试（2B 爱把「他」写成「吾」）；
  - 自动清洗 `*` 和反引号：2B 偶尔输出 Markdown 加粗 `**成语**`，直接剥掉，不触发重试。
  - Prompt 还要求否定含义不变（「顾不上吃饭」不能写成「不停吃饭」）、现代事物不硬译成意思不同的古词（毕业→卒业/学成，不写「成行」）。
- **固定随机种子**：Ollama 请求的 `options` 里固定 `seed=42`（`OllamaClient(seed=...)` 可调），减少 2B 模型同一请求多次调用结果漂移（实测同一输入归一化/选词偶发不同结果）。
- **改写 Prompt 强调逐字照抄**：指定成语改写的 user prompt 写成「必须原样使用的成语：X（释义）… rewritten 中必须逐字出现「X」」，system prompt 明确「不能改字、不能换成近义成语、不能省略（给定“筋疲力竭”不能写成“筋疲力尽”）」「不得改动原句中的数字/年龄/时间等事实信息」「同一个成语在句中只出现一次」。实测改写阶段把给定成语写进句子的成功率大幅提升（回退比例从 21% 降到 3%）。
- **阶段耗时日志**：`rewrite done ... stage_ms[norm=.. recall=.. select=.. rewrite=..]`，用于定位慢在哪一步。
- **Chroma 距离**：cosine 空间下 `score = 1 - distance`，在 `vector_store.py` 中统一换算。`query(..., where=...)` 已预留元数据过滤，例如 `where={"source": "idiom"}`。
- **词表校验**：`word_set.json` 由 `build_index.py` 导出，只包含本次实际入库的词；校验是硬门槛。若模型选了词表内但不在本次候选里的词，记 `warn` 日志但不判失败（与需求第 7 节校验规则一致）。
- **小模型 JSON 容错**：`parse_llm_json` 依次尝试直接解析（先去 ```json 代码块）→ 扫描平衡 `{...}` 块（正确处理字符串内花括号/转义）→ 首尾花括号截取。
- **Ollama 兼容**：请求带 `"think"` 与 `"format":"json"`；若旧版本返回 400，自动去掉这两个字段重试一次。
- **API Key 安全**：`Settings` 关闭了 `repr`，日志只打印脱敏摘要；Embedding 异常信息不包含请求头；`.env` 已被 gitignore。
- **性能**：单次 `/rewrite` 由 3 次 Ollama 调用（归一化 → 选词 → 改写）+ 1 次批量 embedding + 2 次 Chroma 查询组成。实测 CPU 推理（Ryzen 8845H，无 GPU 卸载）avg ≈ 5.0s；开启核显 Vulkan 后（见下）avg ≈ 2.2s、p95 ≈ 3.2s。如果超时，优先调低 `MAX_CANDIDATES` / `TOP_K`，或缩短 `OLLAMA_MAX_TOKENS_REWRITE`。
- **速度优化清单**：
  - **开启核显/GPU 卸载（收益最大）**：Ollama 默认会丢弃核显（日志 `dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1`）。设置环境变量 `OLLAMA_IGPU_ENABLE=1`（并清掉 `OLLAMA_GPU_LAYERS=0`）后重启 Ollama，Radeon 780M 走 Vulkan：decode 从 ~16 token/s 提到 ~40 token/s，评测 avg 5.0s → 2.2s，结果不变。首次加载模型约 9s，之后由 keep_alive 驻留。
  - **两路 embedding 合并批量请求**：原句与归一化句一次 `embed_batch` 编码，省一次 Embedding HTTP 往返（本地 Ollama 与 SiliconFlow 通用）。
  - **选词候选不带例句**：见上，省 ~0.7s CPU prefill。
  - **keep_alive=30m**：避免间隔 >5 分钟后模型被卸载导致的 ~1.7s 冷启动。
  - **改写 num_predict 512→160 / 回退 256→128**：限制异常长输出的尾部延迟（正常 25~35 token）。
  - **利用 Ollama 前缀缓存**：各阶段 system prompt 固定不变，Ollama 会缓存前缀（日志 `cached n_tokens`），实际每次只需 prefill 变动的用户消息（选词 ~220 token、改写 ~100 token）。注意缓存按完整 prompt 前缀匹配且只保留最近 3 条，重试/回退会带来额外 prompt 变体，偶发整段 prefill（~3.4s CPU）。
  - **中英混杂乱码校验** `latin_noise`：原句不含英文而改写句混入英文单词（如「竟 nearly 误了课程」）判失败重试，避免直接返回乱码。
- **已知未做的提速手段**：去掉改写输出的 `reason` 字段可再省 ~0.5s（约 8~12 token decode），但理由字段会变成固定文案；合并选词+改写为一次调用能省一整次 prefill，但 2B 顾此失彼会掉命中率。

## 常见问题

| 现象 | 处理 |
| --- | --- |
| `/health` 显示 `degraded`，detail 提示词表不存在 | 运行 `.\.venv\Scripts\python.exe scripts/build_index.py` 建索引 |
| `/rewrite` 返回 503 提示无法连接 Ollama | 确认 `ollama serve` 在运行、`OLLAMA_BASE_URL` 正确 |
| Ollama 提示 model not found | 执行 `ollama pull openbmb/minicpm5-2b`，或把 `OLLAMA_MODEL` 改成 `ollama list` 中已有的模型 |
| `/rewrite` 返回 502 | 本地嵌入：Ollama 未运行、嵌入模型未拉取或索引未用当前本地模型构建（在设置页测试 Embedding 连接）；SiliconFlow 嵌入：Key 无效/额度问题/网络不通。查看服务端错误详情 |
| 建索引很慢 | 默认可先运行 `scripts/download_index.py` 下载预构建索引；若需自行重建，46336 条在线（SiliconFlow）约 10~15 分钟、本地 Ollama CPU 约 25~45 分钟，可用 `--resume` 续做或先 `--limit 5` 验证链路 |
| 建索引时偶发 `Embedding 第 1 次尝试失败（超时）` | 远程抖动，自动重试通常能恢复；频繁出现可在 `.env` 调大 `EMBED_TIMEOUT` |
| 建索引中途中断或某批失败 | 已完成批次已落盘，运行 `.\.venv\Scripts\python.exe scripts/build_index.py --resume` 续做 |
| 提示 `No module named xxx` / `python` 不是内部或外部命令 | 没激活 venv 又直接敲了 `python`；改用 `.\.venv\Scripts\python.exe` 前缀，或先执行 `.\.venv\Scripts\Activate.ps1` 激活 |
| PowerShell 执行 `Activate.ps1` 报「禁止运行脚本」 | 先执行 `Set-ExecutionPolicy -Scope Process Bypass`（仅当前窗口生效），或干脆不激活、直接用 `.\.venv\Scripts\python.exe` 前缀 |

---

## 运行时配置与设置页

配套的独立托盘润色工具 `wzz_tool` 通过以下接口读取/修改运行时配置（默认绑定 `127.0.0.1:8765`）：

| 接口 | 说明 |
| --- | --- |
| `GET /config` | 返回当前运行时配置，所有 Key 脱敏（`has_api_key`、`api_key_masked` 等），另含 `configured`、`settings_version`、`index_ready`、`index_rebuild_required`、输入法行为配置（`translate_enabled`、热键、`rewrite_timeout_ms` 等） |
| `PUT /config` | 增量保存配置：字段类型/范围/URL 安全校验后原子写入 `%LOCALAPPDATA%\wzz_rag\settings.json`（临时文件 + `os.replace`，ACL 限制当前用户），Key 框留空保留已存 Key；自动热更新运行时（重建 LLM/Embedding 客户端与 Pipeline，无需重启服务）；传 `{"reset_defaults": true}` 恢复默认 Ollama + `openbmb/minicpm5-2b`（保留 Key） |
| `POST /config/verify` | 测试生成模型与 Embedding 连通性；支持 `{"target": "llm"|"embed"|"all"}` 与未保存的临时表单字段，返回 `{llm_ok, llm_message, embed_ok, embed_message}`，不回显 Key |
| `GET /settings` | 单页本地 HTML 设置页（翡翠色主题与品牌 Logo、四组配置 + 首次初始化向导 + 测试连接 + 热键冲突提示 + 恢复默认）；`GET /logo.png`、`GET /favicon.ico` 提供 Logo 图标 |

补充说明：

- **配置优先级**：用户设置文件（`%LOCALAPPDATA%\wzz_rag\settings.json`） > 进程环境变量 > `wzz_rag/.env` > `config.yaml` > 代码默认值。可用环境变量 `WZZ_USER_CONFIG_DIR` 覆盖配置目录（测试与便携场景）。
- **生成模型提供方**：新增 `llm_provider`（`ollama` / `openai`）与 `openai_base_url`、`openai_api_key`、`openai_model`、`openai_timeout`。`openai` 使用 `app/llm.py` 中新增的 `OpenAIClient`（兼容 `/chat/completions`，遇 400 自动去掉 `response_format` 重试，API Key 不进日志与异常信息）。`pipeline.health()` 会按当前提供方检查对应模型可用性。
- **URL 安全校验**：`ollama_base_url`、`ollama_embed_url`（本地 Ollama，不携带 Key）允许 `https://`、本机及局域网内网 HTTP 地址；携带 Key 的 `openai_base_url`、`siliconflow_embed_url` 仅允许 `https://` 或本机回环 HTTP（`http://localhost` / `http://127.0.0.1`），防止明文 Key 经局域网 HTTP 外泄。
- **索引需重建检测**：直接对比 `index/word_set.json` 中记录的 `embedding_model` / `dimension` 与当前配置是否一致。执行 `scripts/build_index.py` 重建索引后标记自动消除。
- **`/health` 扩展字段**：新增 `llm_provider`、`configured`、`settings_version`、`index_ready`、`index_rebuild_required`。
- 对应单元测试：`tests/test_runtime_config.py`（全 Mock，不访问外网与 Ollama）。独立托盘工具见同级目录 `../wzz_tool/`，一键安装脚本见项目根目录 `install.bat`。
