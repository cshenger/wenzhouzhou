# 文绉绉润色工具（wzz_tool）

不依赖 PIME / TSF 的独立托盘工具：用任意输入法正常打字，选中句子按一次热键，自动调用本地 RAG 服务润色并原位替换。不会注入输入法，不会影响系统稳定性。

## 怎么用

1. 用任意输入法把句子打出来（例如：`他做事特别认真，一点都不马虎。`）
2. **选中**这句话
3. 按 **`Alt + Shift + Z`**（转换）
4. 约 5 秒后原文自动被润色结果原位覆盖（期间请勿切换窗口或点击别处），原剪贴板内容会恢复

第二个热键：**`Alt + Shift + X`**（写入粘贴）润色当前剪贴板里的文本，并把结果写回剪贴板，按 `Ctrl+V` 粘贴即可。

> 等待期间如果切换了前台窗口、或检测到光标/选区位置变化，工具**不会**盲目发送按键，而是把润色结果放进剪贴板并气泡提示，原文保持不动。

### 成语接龙小游戏

右键托盘图标选 **「成语接龙小游戏…」**，会弹出独立小窗口，直接与本地 RAG 的 `/game` 接口对局（纯本地成语词典，**不需要** Ollama 或联网）：

- 开局 AI 先出一个成语，输入能接上末字（同字或同音、声调不限）的成语，回车或点「接龙」；
- 接错会提示原因并可以继续尝试；「认输 / 看提示」会给出最后一轮 AI 成语可接的 4 个成语；
- 「重新开始」随时开新局，同一时间只保留一个游戏窗口；
- 界面为浅翡翠配色并内嵌品牌 Logo（`images/logo.png`，安装时会复制到 `%LOCALAPPDATA%\wzz_tool\logo.png`）。

## 安装 / 卸载

> 推荐直接使用项目根目录的 `install.bat`（会先创建 `wzz_rag/.venv`、下载或构建预构建索引，再安装本托盘工具）。

- 安装（无需管理员权限，写入 `%LOCALAPPDATA%\wzz_tool` 和 HKCU 开机自启）：双击 `install.bat`，或执行
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
  ```
- 卸载：双击 `uninstall.bat`，或执行 `uninstall.ps1`（会停止托盘、移除启动文件夹自启与开始菜单通知快捷方式 `文绉绉.lnk`、删除 `%LOCALAPPDATA%\wzz_tool`；不影响 `wzz_rag` 与 Ollama）
- 只安装不启动：`install.ps1 -NoStart`

安装后托盘出现图标（若 Win11 折叠在「^」里，可拖出来）。左键点图标显示热键提示，右键菜单包含：

- 润色剪贴板文本（Alt+Shift+X）
- 成语接龙小游戏…
- 重新加载配置 / 热键
- 打开工具设置文件（settings.json）
- 打开 RAG 设置页（模型 / Key）
- 检查 / 拉起本地 RAG 服务
- 退出

## 配置

`%LOCALAPPDATA%\wzz_tool\settings.json`（首次运行自动生成，改完后右键菜单「重新加载配置 / 热键」即时生效）：

| 字段                   | 默认            | 说明                                                                            |
| -------------------- | ------------- | ----------------------------------------------------------------------------- |
| `hotkey_rewrite`     | `Alt+Shift+Z` | 润色选中文字的热键                                                                     |
| `hotkey_clipboard`   | `Alt+Shift+X` | 润色剪贴板文本的热键                                                                    |
| `rewrite_timeout_ms` | `12000`       | 等待 `/rewrite` 的超时（毫秒）                                                         |
| `max_chars`          | `500`         | 单次润色最大字数（RAG 接口上限 500 字，超出不发送）                                                |
| `server_port`        | `0`           | `0` 表示自动：优先读 `%LOCALAPPDATA%\wzz_rag\settings.json` 的 `server_port`，否则 `8765` |
| `rag_check_interval_min` | `30`      | 定时检查 / 拉起 RAG 服务的间隔（分钟，1~1440）                                                |
| `restore_clipboard`  | `true`        | 替换完成后是否恢复原剪贴板文本                                                               |
| `notify`             | `true`        | 是否显示普通通知（默认开启）；设为 `false` 仅关闭普通提示，启动失败、报错、断联等关键通知始终显示                        |

热键格式：`修饰键+...+主键`，修饰键支持 `Ctrl` / `Shift` / `Alt` / `Win`（至少一个），主键支持 `A-Z`、`0-9`、`F1-F24`、`Space`。若热键被其它软件占用，`tool_status.json` 会记录 `hotkey_conflicts` 并气泡提示。

## 工作方式

- 热键触发后，后台线程等待 `Ctrl/Alt` 松开 → 记录前台窗口、光标快照与原剪贴板 → 自动发 `Ctrl+C` 复制选区（用剪贴板序列号判断复制是否真的发生，避免误用旧剪贴板内容）
- 请求 `POST http://127.0.0.1:8765/rewrite`（`session_id=wzz_tool`，不参与成语接龙会话）
- 结果返回后校验：前台窗口未切换、窗口仍存在、光标/选区位置未变化 → 写入结果到剪贴板 → 自动 `Ctrl+V` 覆盖选区 → 恢复原剪贴板
- 任一步失败都不修改原文；日志只记录长度、耗时与结果状态，不记录文本内容
- 托盘启动后检查一次 `/health`，之后默认每 30 分钟检查一次；RAG 服务未运行时用 `wzz_rag/.venv` 后台拉起 uvicorn（日志在 `rag_server.log`）
- 按热键时若检测到 RAG 服务未启动，只通知提示你从托盘菜单「检查 / 拉起本地 RAG 服务」或根目录 `start.bat` 启动，不会自动等待

## 通知样式

使用 Windows 原生 Toast 通知（**进程内直接调用 WinRT COM，不启动 PowerShell 等外部子进程**，避免触发本机安全软件拦截）：

- 应用名显示为 **「文绉绉」**（由开始菜单带 `AppUserModelID=WenZhouZhou.RewriteTool` 的 `文绉绉.lnk` 决定，首次发通知时自动创建，卸载时自动移除）；
- 通知图标使用 256×256 高清 `logo.png`，不再是模糊的 32×32 小图标；
- 同一次润色的「正在润色…」与「已替换…」会覆盖同一条横幅，不会连弹刷屏；
- 若系统不支持 WinRT，自动回退到传统托盘气泡，核心润色链路不受影响；`notify: false` 仅关闭普通提示（如润色进度、操作成功等），**启动失败、服务断联、异常报错等关键通知无法关闭，始终显示**。

## 目录

- 运行目录：`%LOCALAPPDATA%\wzz_tool\`（`wzz_tool.py`、`settings.json`、`tool_status.json`、`tool.log`、`rag_server.log`、`rag_root.txt`、`icon.ico`、`logo.png`）
- 源码目录：项目根目录下的 `wzz_tool/`
- 日志：`%LOCALAPPDATA%\wzz_tool\tool.log`

## 限制

- 只处理纯文本选区；选中内容超过 500 字会提示并拒绝（RAG 接口限制）
- 部分应用（如某些 Electron 应用）不提供光标位置，此时只校验前台窗口是否切换
- 原剪贴板如果不是文本（例如图片），替换完成后无法恢复，会被清空
- 润色耗时取决于本地模型与硬件，通常 3–8 秒；超时会保留原文
