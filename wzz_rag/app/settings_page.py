"""设置页面：单页本地 HTML（原生 CSS/JS，零外部依赖，由 GET /settings 返回）。"""
from __future__ import annotations

SETTINGS_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>文绉绉 · 设置</title>
<link rel="icon" type="image/png" href="/logo.png">
<style>
  /* 与成语接龙窗口一致的翡翠色系，并加深文字保证小字号对比度 */
  :root {
    --bg:#F0F9F4; --card:#FCFFFD; --border:#B5E3CE;
    --header-bg:#CFF0DF; --header-fg:#124B38;
    --text:#1D342B; --label:#285140; --muted:#3E6655;
    --primary:#1F8465; --primary-hover:#176B51;
    --subtle-bg:#E6F5ED; --input-border:#A3D6BE;
  }
  * { box-sizing: border-box; }
  body { margin:0; font-family:"Microsoft YaHei UI","Microsoft YaHei",system-ui,sans-serif; background:var(--bg); color:var(--text); line-height:1.6; }
  header { background:var(--header-bg); color:var(--header-fg); padding:16px 28px; border-bottom:1px solid var(--border); display:flex; align-items:center; gap:14px; }
  header .brand-logo { width:52px; height:52px; object-fit:contain; flex-shrink:0; filter:drop-shadow(0 1px 2px rgba(18,75,56,.12)); }
  header h1 { margin:0; font-size:22px; letter-spacing:.5px; color:var(--header-fg); }
  header .subtitle { font-size:13px; color:#285D48; margin-top:2px; }
  main { max-width:960px; margin:22px auto 0; padding:0 16px 130px; }
  .card { background:var(--card); border:1px solid var(--border); border-radius:12px; padding:20px 22px; margin-bottom:18px; box-shadow:0 2px 8px rgba(31,132,101,.06); }
  .card h2 { margin:0 0 14px; font-size:16px; color:var(--header-fg); border-left:4px solid var(--primary); padding-left:10px; }
  .grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 20px; }
  label.field { display:flex; flex-direction:column; gap:4px; font-size:13px; font-weight:500; color:var(--label); }
  label.field.full { grid-column:1 / -1; }
  input[type=text], input[type=password], input[type=number], select { padding:8px 10px; border:1px solid var(--input-border); border-radius:6px; font-size:14px; font-family:inherit; background:#FFFFFF; color:var(--text); width:100%; font-weight:400; }
  input:focus, select:focus { outline:none; border-color:var(--primary); box-shadow:0 0 0 3px rgba(31,132,101,.16); }
  input[type=checkbox] { accent-color:var(--primary); }
  .row { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
  .check { display:flex; align-items:center; gap:8px; font-size:14px; cursor:pointer; color:var(--text); }
  .btn { border:1px solid transparent; border-radius:6px; padding:9px 16px; font-size:14px; font-weight:600; cursor:pointer; background:var(--primary); color:#FFFFFF; }
  .btn:hover { background:var(--primary-hover); }
  .btn.secondary { background:var(--subtle-bg); color:var(--header-fg); border-color:#97CFB4; }
  .btn.secondary:hover { background:#D4EFE2; }
  .btn.warn { background:#B83A2B; color:#FFFFFF; }
  .btn.warn:hover { background:#9E2E22; }
  .btn.small { padding:7px 12px; font-size:13px; white-space:nowrap; }
  .btn:disabled { opacity:.6; cursor:wait; }
  .hint { font-size:12px; color:var(--muted); margin-top:4px; line-height:1.65; }
  .notice { padding:12px 14px; border-radius:8px; font-size:13px; margin-bottom:14px; }
  .notice.info { background:var(--subtle-bg); border:1px solid #97CFB4; color:var(--header-fg); }
  .notice.privacy { background:#FFF8EB; border:1px solid #E9C47B; color:#7C3A0E; margin-top:10px; }
  .notice.danger { background:#FEF2F2; border:1px solid #F5A9A9; color:#B42318; display:none; font-weight:600; margin-top:10px; }
  #topNotice.danger { display:block; }
  .notice.ok { background:#E3F7EC; border:1px solid #8BD4AE; color:#14532D; }
  #wizard { border:2px solid var(--primary); }
  .hidden { display:none !important; }
  .badge { display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:600; }
  .badge.ok { background:#CFF0DF; color:#124B38; }
  .badge.bad { background:#FEE2E2; color:#991B1B; }
  .badge.muted { background:var(--subtle-bg); color:var(--label); }
  .status-line { font-size:13px; margin-top:8px; word-break:break-word; color:var(--text); }
  .key-wrap { display:flex; gap:6px; align-items:center; }
  .bar { position:sticky; bottom:0; background:rgba(240,249,244,.97); backdrop-filter:blur(4px); border-top:1px solid var(--border); padding:14px 16px; display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
  #toast { font-size:14px; font-weight:600; }
  #healthBox { font-size:13px; color:var(--text); background:#F3FBF7; border:1px solid var(--border); border-radius:8px; padding:10px 12px; margin-bottom:12px; white-space:pre-wrap; }
  code { background:var(--subtle-bg); color:var(--header-fg); padding:1px 5px; border-radius:4px; font-size:12px; }
  details.adv { grid-column:1 / -1; border:1px solid var(--border); border-radius:8px; background:#F3FBF7; padding:10px 14px; }
  details.adv summary { cursor:pointer; font-size:14px; font-weight:600; color:var(--header-fg); outline:none; }
  details.adv .adv-body { margin-top:12px; display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 20px; }
  .preset-box { background:#EAF7F0; border:1px solid var(--border); border-radius:8px; padding:12px 14px; margin-bottom:14px; }
  .sub-title { font-size:13px; font-weight:600; color:var(--header-fg); margin:4px 0 0; }
  @media (max-width:640px){ .grid, details.adv .adv-body { grid-template-columns:1fr; } header { padding:14px 16px; } }
</style>
</head>
<body>
<header>
  <img src="/logo.png" class="brand-logo" alt="文绉绉 Logo" onerror="this.style.display='none'">
  <div>
    <h1>文绉绉 · 设置</h1>
    <div class="subtitle">本地服务 127.0.0.1 · 默认使用本地 Ollama（无需 API Key）· 保存后立即生效</div>
  </div>
</header>
<main>
  <div id="wizard" class="card hidden">
    <h2>首次安装初始化向导</h2>
    <div class="notice info">只需三步即可开始使用：<br>
      ① 确认生成模型（默认本地 Ollama，也可选已安装的大模型或切换在线 API）；<br>
      ② Embedding 默认使用本地 Ollama（无需 API Key），也可切换到 <b>SiliconFlow API Key</b>；<br>
      ③ 点击「测试连接」确认两项均通过后，点击底部「保存设置」。完成后本引导将自动收起。</div>
    <div id="wizardProgress" class="status-line">正在读取配置…</div>
  </div>

  <div id="topNotice" class="notice hidden"></div>

  <div class="card">
    <h2>1. 生成模型（本地 Ollama 任意规模模型 / 在线大模型 API）</h2>

    <div class="preset-box">
      <div class="row" style="align-items:flex-end;">
        <label class="field" style="flex:1; min-width:260px;">常用配置预设（仅填入表单，确认后需点底部「保存设置」才生效）
          <select id="modelPreset">
            <option value="">手动配置 / 保持当前选择</option>
            <option value="ollama_local">本地 Ollama（使用本机已安装模型）</option>
            <option value="deepseek">DeepSeek 官方 API（deepseek-chat）</option>
            <option value="moonshot">月之暗面 Kimi（moonshot-v1-8k）</option>
            <option value="dashscope">阿里通义千问 DashScope（qwen-plus）</option>
            <option value="zhipu">智谱 BigModel（glm-4-flash）</option>
            <option value="siliconflow_llm">硅基流动 SiliconFlow（在线开源大模型）</option>
            <option value="openai">OpenAI 官方（gpt-4o-mini）</option>
            <option value="openrouter">OpenRouter 聚合平台</option>
            <option value="lmstudio">本地 LM Studio（OpenAI 兼容）</option>
          </select>
        </label>
      </div>
      <div class="hint" id="presetHint">电脑配置较好时可在 Ollama 模型名下拉选择 7B / 14B / 32B 等更大模型；切换不同服务商直接选预设。</div>
    </div>

    <div class="grid">
      <label class="field full">提供方
        <select id="llm_provider">
          <option value="ollama">Ollama（本地 / 局域网自建服务，无需 API Key）</option>
          <option value="openai">OpenAI 兼容 API（DeepSeek / Kimi / 通义 / OpenAI / vLLM 等）</option>
        </select>
      </label>

      <div id="ollamaGroup" class="grid" style="grid-column:1 / -1;">
        <label class="field full">Ollama Base URL（支持本机或局域网内网地址）
          <input type="text" id="ollama_base_url" placeholder="http://localhost:11434">
          <span class="hint">本机默认 http://localhost:11434；也可用另一台电脑的 Ollama，如 http://192.168.1.100:11434（需对方设置 OLLAMA_HOST=0.0.0.0）。</span>
        </label>
        <label class="field full">Ollama 模型名（可手动输入，也可点右侧按钮拉取本机已装模型后下拉选择）
          <div class="key-wrap">
            <input type="text" id="ollama_model" list="ollamaModelDatalist" placeholder="如 openbmb/minicpm5-2b、qwen3.5:4b、qwen3:14b" style="flex:1">
            <datalist id="ollamaModelDatalist"></datalist>
            <button type="button" class="btn small secondary" id="btnFetchOllamaModels">拉取模型列表</button>
          </div>
        </label>
        <label class="field">keep_alive（模型驻留显存/内存时长）
          <input type="text" id="ollama_keep_alive" list="keepAliveDatalist" placeholder="30m">
          <datalist id="keepAliveDatalist">
            <option value="-1">常驻不卸载（内存/显存充足时最快）</option>
            <option value="30m">30 分钟无请求后卸载</option>
            <option value="10m">10 分钟无请求后卸载</option>
            <option value="5m">5 分钟无请求后卸载（大模型推荐）</option>
            <option value="0">每次用完立即卸载（最省显存，下次加载慢）</option>
          </datalist>
          <span class="hint">本地大模型占显存高：选 <code>5m</code> 或 <code>0</code> 避免长时间占着显卡影响游戏/其它软件；小模型可填 <code>-1</code> 常驻。</span>
        </label>
        <label class="field">Ollama 超时（秒，大模型冷启动较慢可调大）<input type="number" id="ollama_timeout" min="5" max="300" step="1"></label>
        <label class="field full">上下文窗口 num_ctx（token 数）<input type="number" id="ollama_num_ctx" min="512" max="131072" step="1024"></label>
        <div class="hint" style="grid-column:1 / -1; margin-top:-6px;">选词候选约需 2000~3500 token，建议 4096 或 8192。调大 num_ctx 会增加显存占用；14B/32B 等大模型显存紧张时不建议盲目拉到 32K。</div>

        <details class="adv">
          <summary>Ollama 高级参数（思考模式 / JSON 格式 / 随机种子 / 思考预算）</summary>
          <div class="adv-body">
            <label class="check"><input type="checkbox" id="ollama_think_normalize"> 归一化阶段开启思考（think_normalize）</label>
            <label class="check"><input type="checkbox" id="ollama_think_rewrite"> 选词与改写阶段开启思考（think_rewrite）</label>
            <label class="check"><input type="checkbox" id="ollama_format_json"> 强制 JSON 输出格式（推荐开启）</label>
            <label class="field">随机种子 seed（-1 表示随机，不固定）
              <input type="number" id="ollama_seed" min="-1" max="2147483647" step="1">
            </label>
            <label class="field full">思考额外 token 预算（ollama_thinking_budget）
              <input type="number" id="ollama_thinking_budget" min="0" max="32768" step="128">
              <span class="hint">开启思考后，模型会先输出思维链再给答案，思考过程本身消耗 token。此预算会叠加在各阶段最大输出 token 之上（默认 1024），防止思考完没额度输出正文。思考模型（如 qwen3.5、deepseek-r1 蒸馏版）建议按需勾选上面思考开关；非思考模型保持关闭速度更快。</span>
            </label>
          </div>
        </details>
      </div>

      <div id="openaiGroup" class="grid hidden" style="grid-column:1 / -1;">
        <label class="field full">API Base URL（填到 /v1 即可，也兼容完整 /chat/completions 地址）
          <input type="text" id="openai_base_url" placeholder="https://api.deepseek.com/v1">
        </label>
        <label class="field full">模型名（可手动输入，也可点右侧拉取该服务商可用模型）
          <div class="key-wrap">
            <input type="text" id="openai_model" list="openaiModelDatalist" placeholder="如 deepseek-chat、qwen-plus、glm-4-flash" style="flex:1">
            <datalist id="openaiModelDatalist"></datalist>
            <button type="button" class="btn small secondary" id="btnFetchOpenaiModels">拉取模型列表</button>
          </div>
        </label>
        <label class="field full">API Key（留空表示保持已存 Key 不变；本地无鉴权服务如 vLLM 可填任意非空占位）
          <div class="key-wrap">
            <input type="password" id="openai_api_key" autocomplete="new-password" placeholder="输入 API Key">
            <button type="button" class="btn small secondary" data-toggle-pw="openai_api_key">显示</button>
          </div>
        </label>
        <label class="field">OpenAI 兼容超时（秒）<input type="number" id="openai_timeout" min="5" max="300" step="1"></label>
        <label class="field">推理强度 reasoning_effort（可选）
          <select id="openai_reasoning_effort">
            <option value="">默认（不发送该参数）</option>
            <option value="low">low（低，更快）</option>
            <option value="medium">medium（中）</option>
            <option value="high">high（高，更慢但更深入）</option>
          </select>
          <span class="hint">仅部分推理模型支持；若服务端不支持会自动去掉该参数重试。OpenAI 地址仅允许 https:// 或本机 http。</span>
        </label>
      </div>

      <details class="adv">
        <summary>通用采样与输出长度参数（Ollama 与在线 API 通用，一般保持默认即可）</summary>
        <div class="adv-body">
          <label class="field">采样温度 temperature（0~2，默认 0 最稳）
            <input type="number" id="llm_temperature" min="0" max="2" step="0.1">
            <span class="hint">调大（如 0.3~0.7）措辞更活泼，但成语选择与人称稳定性可能下降。</span>
          </label>
          <div></div>
          <label class="field">归一化最大输出 token<input type="number" id="ollama_max_tokens_normalize" min="16" max="8192" step="16"></label>
          <label class="field">选词最大输出 token<input type="number" id="ollama_max_tokens_select" min="16" max="8192" step="16"></label>
          <label class="field">成语改写最大输出 token<input type="number" id="ollama_max_tokens_rewrite" min="32" max="32768" step="16"></label>
          <label class="field">回退改写最大输出 token<input type="number" id="ollama_max_tokens_fallback" min="32" max="32768" step="32"></label>
          <div class="hint" style="grid-column:1 / -1;">说明：若使用线上推理模型（如 DeepSeek-R1）且思考过程计入 max_tokens，导致返回空内容或改写被截断，可适当调大改写/选词 token 上限，或选择支持关闭思考的模型。</div>
        </div>
      </details>
    </div>
    <div class="status-line" id="modelListMsg"></div>
    <div class="row" style="margin-top:10px;">
      <button type="button" class="btn secondary" id="btnQuickVerifyLlm">测试当前生成模型连接</button>
      <span class="hint">测试使用上方当前填写的参数（无需先保存），确认通过后再点底部「保存设置」。</span>
    </div>
    <div id="privacyNotice" class="notice privacy">隐私提示：选择远程 API 后，待改写的中文文本将发送到你填写的服务地址。</div>
  </div>

  <div class="card">
    <h2>2. Embedding / 检索</h2>
    <div class="grid">
      <label class="field full">Embedding 提供方
        <select id="embed_provider">
          <option value="ollama">本地 Ollama（默认，无需 API Key）</option>
          <option value="siliconflow">硅基流动 SiliconFlow（在线 API，需要 Key）</option>
        </select>
      </label>
      <label class="field ollama-embed-only">本地 Embedding 模型名（Ollama）<input type="text" id="ollama_embed_model"></label>
      <label class="field ollama-embed-only">本地 Embedding URL（可留空，自动跟随上方 Ollama Base URL）<input type="text" id="ollama_embed_url" placeholder="留空 = Ollama Base URL + /api/embed"></label>
      <label class="field full sf-embed-only">SiliconFlow API Key（选择 SiliconFlow 时必填；留空表示保持已存 Key 不变）
        <div class="key-wrap">
          <input type="password" id="siliconflow_api_key" autocomplete="new-password" placeholder="输入 SiliconFlow API Key">
          <button type="button" class="btn small secondary" data-toggle-pw="siliconflow_api_key">显示</button>
        </div>
      </label>
      <label class="field sf-embed-only">SiliconFlow Embedding URL<input type="text" id="siliconflow_embed_url"></label>
      <label class="field sf-embed-only">SiliconFlow Embedding 模型名<input type="text" id="siliconflow_embed_model"></label>
      <label class="field">向量维度<input type="number" id="embed_dimension" min="64" max="8192" step="1"></label>
      <label class="field">Embedding 超时（秒）<input type="number" id="embed_timeout" min="3" max="60" step="1"></label>
      <label class="field">单路向量召回条数（top_k，1~100）<input type="number" id="top_k" min="1" max="100" step="1"></label>
      <label class="field">送入大模型选词候选上限（max_candidates，1~50）<input type="number" id="max_candidates" min="1" max="50" step="1"></label>
      <div class="hint" style="grid-column:1 / -1; margin-top:-4px;">调小 <code>max_candidates</code>（如 8）可缩短提示词、加快本地小模型选词；<code>top_k</code> 是每路向量查询取回的候选数，实际送模型前还会去重与截断。修改这两项无需重建向量索引。</div>
    </div>
    <div class="hint">本地 Ollama 默认使用 <code>quentinz/bge-large-zh-v1.5</code>（请先 <code>ollama pull</code>）。本地嵌入模型与预构建索引（SiliconFlow 向量）不通用，切换提供方/模型后必须运行 <code>.venv/Scripts/python.exe scripts/build_index.py</code> 重建索引。<br>URL 安全限制：SiliconFlow 仅允许 https:// 或本机 http://localhost；本地 Ollama 地址不带 Key，允许局域网地址。</div>
    <div id="embedWarn" class="notice danger">警告：Embedding 提供方、模型或维度有变更！保存后必须重新执行 <code>build_index.py</code> 建索引，否则检索结果不可用。</div>
  </div>

  <div class="card">
    <h2>3. 输入法行为（旧版 PIME 兼容项，托盘工具不使用）</h2>
    <div class="grid">
      <label class="check"><input type="checkbox" id="translate_enabled"> 「文绉绉翻译」总开关（默认开启）</label>
      <label class="check"><input type="checkbox" id="allow_selected_text_replace"> 允许「已上屏选中文本替换」（默认关）</label>
      <label class="field">翻译开关热键<input type="text" id="hotkey_toggle"></label>
      <label class="field">成语接龙热键<input type="text" id="hotkey_game"></label>
      <label class="field">设置页热键<input type="text" id="hotkey_settings"></label>
      <label class="field">翻译超时（毫秒，3000~15000）<input type="number" id="rewrite_timeout_ms" min="3000" max="15000" step="100"></label>
      <label class="field">loading 样式（默认「文绉绉 ⠋」）<input type="text" id="loading_style"></label>
    </div>
    <div id="hotkeyWarn" class="notice danger" style="margin-top:12px;"></div>
    <div class="hint">说明：以下为早期 PIME 输入法模块的兼容配置。当前推荐的独立托盘润色工具热键请在 <code>%LOCALAPPDATA%\wzz_tool\settings.json</code> 中修改（见项目根目录 README）。</div>
  </div>

  <div class="card">
    <h2>4. 服务与维护</h2>
    <div class="grid">
      <label class="field">服务端口（需重启 RAG 服务与托盘后生效）<input type="number" id="server_port" min="1024" max="65535" step="1"></label>
      <div></div>
    </div>
    <div style="margin:12px 0 6px; font-weight:600; font-size:13px;">索引与服务健康状态 <button type="button" class="btn small secondary" id="btnRefreshHealth">刷新状态</button></div>
    <div id="healthBox">加载中…</div>
    <div class="row">
      <button type="button" class="btn secondary" id="btnVerifyLlm">测试生成模型连接</button>
      <button type="button" class="btn secondary" id="btnVerifyEmbed">测试 Embedding 连接</button>
      <button type="button" class="btn secondary" id="btnVerifyAll">测试连接（全部）</button>
    </div>
    <div id="verifyLlm" class="status-line"></div>
    <div id="verifyEmbed" class="status-line"></div>
  </div>
</main>

<div class="bar">
  <button type="button" class="btn" id="btnSave">保存设置（立即生效）</button>
  <button type="button" class="btn warn" id="btnReset">恢复默认设置</button>
  <button type="button" class="btn secondary" id="btnCloseWizard">完成向导并收起</button>
  <span id="toast"></span>
</div>

<script>
let initialCfg = null;
let wizardDismissed = false;

const $ = (id) => document.getElementById(id);

const PRESETS = {
  ollama_local: {provider: "ollama", ollama_base_url: "http://localhost:11434",
    hint: "已切到本地 Ollama。点「拉取模型列表」可看到你本机已安装的所有模型（含 7B/14B/32B 等大模型），直接下拉选择即可。"},
  deepseek: {provider: "openai", openai_base_url: "https://api.deepseek.com/v1", openai_model: "deepseek-chat",
    hint: "填入 DeepSeek 官方 API Key 后点「拉取模型列表」或「测试当前生成模型连接」，确认通过后保存。DeepSeek-Reasoner 属推理模型，建议保持下方思考类附加参数谨慎使用并适当调大改写 token。"},
  moonshot: {provider: "openai", openai_base_url: "https://api.moonshot.cn/v1", openai_model: "moonshot-v1-8k",
    hint: "已填入月之暗面 Kimi 地址，填入 API Key 后可点「拉取模型列表」选择其它 Kimi 模型。"},
  dashscope: {provider: "openai", openai_base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", openai_model: "qwen-plus",
    hint: "已填入阿里云百炼（通义千问）OpenAI 兼容地址，填入 API Key 后可拉取列表选择 qwen-max / qwen-turbo 等。"},
  zhipu: {provider: "openai", openai_base_url: "https://open.bigmodel.cn/api/paas/v4", openai_model: "glm-4-flash",
    hint: "已填入智谱 BigModel 地址，填入 API Key 后可选择其它 GLM 模型。"},
  siliconflow_llm: {provider: "openai", openai_base_url: "https://api.siliconflow.cn/v1", openai_model: "Qwen/Qwen2.5-7B-Instruct",
    hint: "已填入硅基流动在线大模型地址（可复用下方 SiliconFlow 的 Key 填入上方 API Key，或换其它 Key）。模型名可点「拉取模型列表」选择，如 DeepSeek-V3 等。"},
  openai: {provider: "openai", openai_base_url: "https://api.openai.com/v1", openai_model: "gpt-4o-mini",
    hint: "已填入 OpenAI 官方地址，填入 API Key 后可点「拉取模型列表」选择模型。"},
  openrouter: {provider: "openai", openai_base_url: "https://openrouter.ai/api/v1", openai_model: "",
    hint: "已填入 OpenRouter 地址。先填 API Key，再点「拉取模型列表」从数百个在线模型中挑选（模型 ID 形如 anthropic/claude-... 或 deepseek/...）。"},
  lmstudio: {provider: "openai", openai_base_url: "http://localhost:1234/v1", openai_model: "",
    hint: "已填入本地 LM Studio 默认地址（仅限本机 http://localhost / 127.0.0.1）。请先在 LM Studio 里启动 Local Server，再点「拉取模型列表」。"},
};

function toast(msg, ok = true) {
  const el = $("toast");
  el.textContent = msg;
  el.style.color = ok ? "#14532D" : "#B42318";
  setTimeout(() => { if (el.textContent === msg) el.textContent = ""; }, 8000);
}

function showTop(msg, kind = "info") {
  const el = $("topNotice");
  el.className = "notice " + kind;
  el.innerHTML = msg;
  el.classList.remove("hidden");
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function setBadge(elId, ok, text) {
  const el = $(elId);
  el.innerHTML = '<span class="badge ' + (ok ? 'ok' : 'bad') + '">' + (ok ? '正常' : '失败') + '</span> ' + esc(text);
}

function setModelMsg(msg, ok = true) {
  const el = $("modelListMsg");
  el.innerHTML = (ok ? '<span class="badge ok">提示</span> ' : '<span class="badge bad">注意</span> ') + esc(msg);
  el.style.color = ok ? "#14532D" : "#B42318";
}

function syncProviderUI() {
  const p = $("llm_provider").value;
  $("ollamaGroup").classList.toggle("hidden", p !== "ollama");
  $("openaiGroup").classList.toggle("hidden", p !== "openai");
  $("privacyNotice").textContent = p === "ollama"
    ? "隐私提示：Ollama 模式不需要 API Key。若地址填的是 127.0.0.1/localhost，文本完全留在本机；若填局域网或 https 远程地址，文本会发送到你指定的那台 Ollama 服务。"
    : "隐私提示：选择远程 OpenAI 兼容 API 后，待改写的中文文本将发送到你填写的服务地址，并消耗对应平台的额度/计费；本地 vLLM/LM Studio 仅本机回环通信不外传。";
}

function applyPreset(key) {
  const p = PRESETS[key];
  if (!p) return;
  $("llm_provider").value = p.provider;
  if (p.ollama_base_url !== undefined) $("ollama_base_url").value = p.ollama_base_url;
  if (p.openai_base_url !== undefined) $("openai_base_url").value = p.openai_base_url;
  if (p.openai_model !== undefined) $("openai_model").value = p.openai_model;
  syncProviderUI();
  if (p.hint) setModelMsg(p.hint, true);
}

function syncEmbedProviderUI() {
  const p = $("embed_provider").value;
  document.querySelectorAll(".ollama-embed-only").forEach(el => el.classList.toggle("hidden", p !== "ollama"));
  document.querySelectorAll(".sf-embed-only").forEach(el => el.classList.toggle("hidden", p !== "siliconflow"));
}

function checkEmbedDiff() {
  if (!initialCfg) return;
  const p = $("embed_provider").value;
  const modelChanged = p === "ollama"
    ? ($("ollama_embed_model").value.trim() !== initialCfg.ollama_embed_model)
    : ($("siliconflow_embed_model").value.trim() !== initialCfg.siliconflow_embed_model);
  const changed = (p !== initialCfg.embed_provider) || modelChanged ||
                  (Number($("embed_dimension").value) !== Number(initialCfg.embed_dimension));
  $("embedWarn").style.display = changed ? "block" : "none";
}

function checkHotkeys() {
  const fields = ["hotkey_toggle", "hotkey_game", "hotkey_settings"];
  const vals = fields.map(f => $(f).value.trim().toUpperCase());
  const warn = $("hotkeyWarn");
  const msgs = [];
  const re = /^(CTRL|ALT|SHIFT|WIN)(\+(CTRL|ALT|SHIFT|WIN))*\+[A-Z0-9]{1,2}$/;
  vals.forEach((v, i) => {
    if (!v || !re.test(v.replace(/\s+/g, ""))) msgs.push(fields[i] + " 格式应为如 Ctrl+Shift+W 的修饰键+字母/数字");
  });
  for (let i = 0; i < vals.length; i++) {
    for (let j = i + 1; j < vals.length; j++) {
      if (vals[i] && vals[i] === vals[j]) msgs.push("热键重复冲突：" + fields[i] + " 与 " + fields[j] + " 均为 " + vals[i]);
    }
  }
  const conflicts = initialCfg && initialCfg.hotkey_conflicts;
  if (Array.isArray(conflicts) && conflicts.length) {
    conflicts.forEach(c => msgs.push("系统热键注册失败（可能被其它软件占用）：" + c));
  }
  warn.style.display = msgs.length ? "block" : "none";
  warn.textContent = msgs.join("；");
}

function fillForm(c) {
  initialCfg = c;
  $("llm_provider").value = c.llm_provider;
  $("ollama_base_url").value = c.ollama_base_url;
  $("ollama_model").value = c.ollama_model;
  $("ollama_keep_alive").value = c.ollama_keep_alive;
  $("ollama_timeout").value = c.ollama_timeout;
  $("ollama_num_ctx").value = c.ollama_num_ctx;
  $("ollama_think_normalize").checked = !!c.ollama_think_normalize;
  $("ollama_think_rewrite").checked = !!c.ollama_think_rewrite;
  $("ollama_format_json").checked = c.ollama_format_json !== false;
  $("ollama_thinking_budget").value = c.ollama_thinking_budget;
  $("ollama_seed").value = c.ollama_seed;
  $("llm_temperature").value = c.llm_temperature;
  $("ollama_max_tokens_normalize").value = c.ollama_max_tokens_normalize;
  $("ollama_max_tokens_select").value = c.ollama_max_tokens_select;
  $("ollama_max_tokens_rewrite").value = c.ollama_max_tokens_rewrite;
  $("ollama_max_tokens_fallback").value = c.ollama_max_tokens_fallback;

  $("openai_base_url").value = c.openai_base_url || "";
  $("openai_model").value = c.openai_model || "";
  $("openai_timeout").value = c.openai_timeout;
  $("openai_reasoning_effort").value = c.openai_reasoning_effort || "";
  $("openai_api_key").value = "";
  $("openai_api_key").placeholder = c.has_openai_api_key ? ("已配置（" + c.openai_api_key_masked + "），留空不修改") : "输入 API Key";

  $("embed_provider").value = c.embed_provider || "ollama";
  $("ollama_embed_model").value = c.ollama_embed_model || "quentinz/bge-large-zh-v1.5";
  $("ollama_embed_url").value = c.ollama_embed_url || "";
  $("siliconflow_api_key").value = "";
  $("siliconflow_api_key").placeholder = c.has_api_key ? ("已配置（" + c.api_key_masked + "），留空不修改") : "选择 SiliconFlow 时必填";
  $("siliconflow_embed_url").value = c.siliconflow_embed_url;
  $("siliconflow_embed_model").value = c.siliconflow_embed_model;
  $("embed_dimension").value = c.embed_dimension;
  $("embed_timeout").value = c.embed_timeout || 10;
  $("top_k").value = c.top_k || 10;
  $("max_candidates").value = c.max_candidates || 15;

  $("translate_enabled").checked = !!c.translate_enabled;
  $("allow_selected_text_replace").checked = !!c.allow_selected_text_replace;
  $("hotkey_toggle").value = c.hotkey_toggle;
  $("hotkey_game").value = c.hotkey_game;
  $("hotkey_settings").value = c.hotkey_settings;
  $("rewrite_timeout_ms").value = c.rewrite_timeout_ms;
  $("loading_style").value = c.loading_style;
  $("server_port").value = c.server_port;

  $("modelPreset").value = "";
  syncProviderUI();
  syncEmbedProviderUI();
  checkEmbedDiff();
  checkHotkeys();
  updateWizard(c);
}

function updateWizard(c) {
  const params = new URLSearchParams(location.search);
  const forceWizard = params.get("wizard") === "1";
  const showWizard = !wizardDismissed && (forceWizard || !c.configured);
  $("wizard").classList.toggle("hidden", !showWizard);
  const state = c.configured
    ? '<span class="badge ok">' + (c.embed_provider === "ollama" ? "本地 Ollama Embedding 就绪" : "已配置 Key") + '</span>'
    : '<span class="badge bad">未配置 Key</span>';
  $("wizardProgress").innerHTML = "当前 Embedding 状态：" + state +
    (c.index_rebuild_required ? ' &nbsp;<span class="badge bad">索引需重建</span>' : '');
}

async function loadConfig() {
  const resp = await fetch("/config", {cache: "no-store"});
  if (!resp.ok) throw new Error("读取配置失败 HTTP " + resp.status);
  const c = await resp.json();
  fillForm(c);
  await refreshHealth();
}

async function refreshHealth() {
  try {
    const r = await fetch("/health", {cache: "no-store"});
    const h = await r.json();
    const idxOk = (h.indexed_count || 0) > 0;
    $("healthBox").innerHTML =
      "状态：" + (h.status === "ok" ? '<span class="badge ok">ok</span>' : '<span class="badge bad">degraded</span>') +
      "　索引：" + (idxOk ? '<span class="badge ok">就绪</span>' : '<span class="badge bad">未就绪</span>') +
      "（已索引 " + esc(h.indexed_count) + " 条，词表 " + esc(h.word_set_size) + " 条）\n" +
      "当前生成模型：" + esc(h.model) + "（提供方 " + esc(h.llm_provider || "ollama") + "）\n" +
      "Embedding 模型：" + esc(h.embedding_model) + "\n" +
      (h.index_rebuild_required ? "⚠ 索引需重建标记已置位：请执行 scripts/build_index.py 后点击「刷新状态」确认。\n" : "") +
      (h.detail ? "备注：" + esc(h.detail) : "");
    if (initialCfg) {
      initialCfg.index_rebuild_required = !!h.index_rebuild_required;
    }
  } catch (e) {
    $("healthBox").textContent = "无法读取 /health：" + e;
  }
}

function numField(id) {
  const raw = $(id).value.trim();
  return raw === "" ? null : Number(raw);
}

function collectPayload(forVerify = false) {
  const payload = {
    llm_provider: $("llm_provider").value,
    ollama_base_url: $("ollama_base_url").value.trim(),
    ollama_model: $("ollama_model").value.trim(),
    ollama_keep_alive: $("ollama_keep_alive").value.trim(),
    ollama_timeout: numField("ollama_timeout"),
    ollama_num_ctx: numField("ollama_num_ctx"),
    ollama_think_normalize: $("ollama_think_normalize").checked,
    ollama_think_rewrite: $("ollama_think_rewrite").checked,
    ollama_format_json: $("ollama_format_json").checked,
    ollama_thinking_budget: numField("ollama_thinking_budget"),
    ollama_seed: numField("ollama_seed"),
    llm_temperature: numField("llm_temperature"),
    ollama_max_tokens_normalize: numField("ollama_max_tokens_normalize"),
    ollama_max_tokens_select: numField("ollama_max_tokens_select"),
    ollama_max_tokens_rewrite: numField("ollama_max_tokens_rewrite"),
    ollama_max_tokens_fallback: numField("ollama_max_tokens_fallback"),
    openai_base_url: $("openai_base_url").value.trim(),
    openai_model: $("openai_model").value.trim(),
    openai_timeout: numField("openai_timeout"),
    openai_reasoning_effort: $("openai_reasoning_effort").value,
    embed_provider: $("embed_provider").value,
    ollama_embed_url: $("ollama_embed_url").value.trim(),
    ollama_embed_model: $("ollama_embed_model").value.trim(),
    siliconflow_embed_url: $("siliconflow_embed_url").value.trim(),
    siliconflow_embed_model: $("siliconflow_embed_model").value.trim(),
    embed_dimension: numField("embed_dimension"),
    embed_timeout: numField("embed_timeout"),
    top_k: numField("top_k"),
    max_candidates: numField("max_candidates"),
    translate_enabled: $("translate_enabled").checked,
    allow_selected_text_replace: $("allow_selected_text_replace").checked,
    hotkey_toggle: $("hotkey_toggle").value.trim(),
    hotkey_game: $("hotkey_game").value.trim(),
    hotkey_settings: $("hotkey_settings").value.trim(),
    rewrite_timeout_ms: numField("rewrite_timeout_ms"),
    loading_style: $("loading_style").value.trim(),
    server_port: numField("server_port"),
  };
  // 数字框留空表示不修改该项，避免 Number("")=0 触发范围报错
  Object.keys(payload).forEach(k => { if (payload[k] === null) delete payload[k]; });
  const sfKey = $("siliconflow_api_key").value.trim();
  const oaKey = $("openai_api_key").value.trim();
  if (sfKey) payload.siliconflow_api_key = sfKey;
  if (oaKey) payload.openai_api_key = oaKey;
  return payload;
}

async function fetchModels(provider) {
  const btn = provider === "ollama" ? $("btnFetchOllamaModels") : $("btnFetchOpenaiModels");
  btn.disabled = true;
  const oldText = btn.textContent;
  btn.textContent = "拉取中…";
  setModelMsg("正在从服务端拉取模型列表…", true);
  try {
    const body = {
      llm_provider: provider,
      ollama_base_url: $("ollama_base_url").value.trim(),
      openai_base_url: $("openai_base_url").value.trim(),
    };
    const oaKey = $("openai_api_key").value.trim();
    if (oaKey) body.openai_api_key = oaKey;
    const r = await fetch("/config/models", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body),
    });
    const res = await r.json();
    if (!r.ok) throw new Error(res.detail || "拉取失败");
    if (res.ok && Array.isArray(res.models) && res.models.length) {
      const dlId = provider === "ollama" ? "ollamaModelDatalist" : "openaiModelDatalist";
      $(dlId).innerHTML = res.models.map(m => '<option value="' + esc(m) + '"></option>').join("");
      const modelInput = $(provider === "ollama" ? "ollama_model" : "openai_model");
      modelInput.focus();
      try { modelInput.showPicker && modelInput.showPicker(); } catch (_) {}
    }
    setModelMsg(res.message || (res.ok ? "拉取完成" : "拉取失败"), !!res.ok);
    toast(res.ok ? "模型列表拉取成功" : "模型列表拉取未成功", !!res.ok);
  } catch (e) {
    setModelMsg("拉取模型列表失败：" + e.message, false);
    toast("拉取模型列表失败：" + e.message, false);
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
}

async function doSave() {
  checkHotkeys();
  const btn = $("btnSave");
  btn.disabled = true;
  try {
    const payload = collectPayload(false);
    const r = await fetch("/config", {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    const body = await r.json();
    if (!r.ok) throw new Error(body.detail || JSON.stringify(body));
    toast("已保存并热更新生效");
    if (body.pipeline_ready === false) {
      showTop("配置已保存，但改写流水线暂未就绪：" + esc(body.detail || "") + "（请检查 Key、模型名与词表索引）", "info");
    } else {
      showTop("设置已保存并立即生效，无需重启服务。", "ok");
    }
    await loadConfig();
  } catch (e) {
    toast("保存失败：" + e.message, false);
    showTop("保存失败：" + esc(e.message), "danger");
  } finally {
    btn.disabled = false;
  }
}

async function doVerify(target) {
  const btnMap = {llm: "btnVerifyLlm", embed: "btnVerifyEmbed", all: "btnVerifyAll"};
  const btn = $(btnMap[target]);
  btn.disabled = true;
  if (target !== "embed") $("verifyLlm").textContent = "正在测试生成模型连接…";
  if (target !== "llm") $("verifyEmbed").textContent = "正在测试 Embedding 连接…";
  if (target !== "embed") setModelMsg("正在测试当前填写的生成模型连接（真实对话测试可能需要十几秒）…", true);
  try {
    const payload = collectPayload(true);
    // 测试单项时剔除另一项无关字段，避免 Embedding 空字段或 OpenAI 未填模型误伤 Ollama 测试
    if (target === "llm") {
      ["embed_provider", "ollama_embed_model", "ollama_embed_url", "siliconflow_embed_url", "siliconflow_embed_model", "embed_dimension", "embed_timeout"].forEach(k => delete payload[k]);
      if (payload.llm_provider === "ollama") {
        delete payload.openai_base_url;
        delete payload.openai_model;
      } else {
        delete payload.ollama_base_url;
        delete payload.ollama_model;
      }
    } else if (target === "embed") {
      ["llm_provider", "ollama_model", "openai_base_url", "openai_model"].forEach(k => delete payload[k]);
    }
    payload.target = target;
    const r = await fetch("/config/verify", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    const body = await r.json();
    if (!r.ok) throw new Error(body.detail || "测试请求失败");
    if (target !== "embed") setBadge("verifyLlm", body.llm_ok, body.llm_message);
    if (target !== "llm") setBadge("verifyEmbed", body.embed_ok, body.embed_message);
    if (target !== "embed") setModelMsg(body.llm_message || "测试完成", !!body.llm_ok);
    if (target === "all" && body.llm_ok && body.embed_ok) {
      toast("两项连接测试全部通过！");
      if ($("embed_provider").value === "ollama" || $("siliconflow_api_key").value.trim() || (initialCfg && initialCfg.has_api_key)) {
        showTop("连接测试全部通过！请点击底部「保存设置」完成初始化并启用配置。", "ok");
      }
    } else {
      toast("测试完成（查看详细结果）", target === "llm" ? !!body.llm_ok : !!(body.llm_ok && body.embed_ok));
    }
  } catch (e) {
    toast("测试失败：" + e.message, false);
    if (target !== "embed") setModelMsg("测试失败：" + e.message, false);
  } finally {
    btn.disabled = false;
  }
}

async function doReset() {
  if (!confirm("确定恢复默认设置？将清除本机用户设置文件中的覆盖项（回退到项目 .env / 默认值，通常是本地 Ollama + openbmb/minicpm5-2b），不会修改项目 .env 文件。")) return;
  try {
    const r = await fetch("/config", {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({reset_defaults: true}),
    });
    const body = await r.json();
    if (!r.ok) throw new Error(body.detail || "恢复默认失败");
    toast("已恢复默认设置");
    showTop("已恢复默认设置（回退至 .env 与代码默认值）。", "info");
    await loadConfig();
  } catch (e) {
    toast("恢复默认失败：" + e.message, false);
  }
}

$("llm_provider").addEventListener("change", syncProviderUI);
$("modelPreset").addEventListener("change", (e) => applyPreset(e.target.value));
$("btnFetchOllamaModels").addEventListener("click", () => fetchModels("ollama"));
$("btnFetchOpenaiModels").addEventListener("click", () => fetchModels("openai"));
$("btnQuickVerifyLlm").addEventListener("click", () => doVerify("llm"));
$("embed_provider").addEventListener("change", () => { syncEmbedProviderUI(); checkEmbedDiff(); });
$("ollama_embed_model").addEventListener("input", checkEmbedDiff);
$("siliconflow_embed_model").addEventListener("input", checkEmbedDiff);
$("embed_dimension").addEventListener("input", checkEmbedDiff);
["hotkey_toggle","hotkey_game","hotkey_settings"].forEach(id => $(id).addEventListener("input", checkHotkeys));
document.querySelectorAll("[data-toggle-pw]").forEach(btn => {
  btn.addEventListener("click", () => {
    const inp = $(btn.getAttribute("data-toggle-pw"));
    if (inp.type === "password") { inp.type = "text"; btn.textContent = "隐藏"; }
    else { inp.type = "password"; btn.textContent = "显示"; }
  });
});
$("btnSave").addEventListener("click", doSave);
$("btnReset").addEventListener("click", doReset);
$("btnVerifyLlm").addEventListener("click", () => doVerify("llm"));
$("btnVerifyEmbed").addEventListener("click", () => doVerify("embed"));
$("btnVerifyAll").addEventListener("click", () => doVerify("all"));
$("btnRefreshHealth").addEventListener("click", refreshHealth);
$("btnCloseWizard").addEventListener("click", () => { wizardDismissed = true; $("wizard").classList.add("hidden"); });

loadConfig().catch(e => {
  showTop("加载配置失败：" + esc(e.message) + "，请确认本服务运行在 127.0.0.1。", "danger");
  $("healthBox").textContent = "加载失败：" + e.message;
});
</script>
</body>
</html>
"""
