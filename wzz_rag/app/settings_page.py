"""设置页面：单页本地 HTML（原生 CSS/JS，零外部依赖，由 GET /settings 返回）。"""
from __future__ import annotations

SETTINGS_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>文绉绉 · 设置</title>
<style>
  :root { --primary:#2b6cb0; --bg:#f5f7fa; --card:#fff; --border:#e2e8f0; --text:#1a202c; --muted:#718096; }
  * { box-sizing: border-box; }
  body { margin:0; font-family:"Microsoft YaHei UI","Microsoft YaHei",system-ui,sans-serif; background:var(--bg); color:var(--text); line-height:1.55; }
  header { background:#1a365d; color:#fff; padding:18px 28px; display:flex; align-items:baseline; gap:14px; }
  header h1 { margin:0; font-size:20px; }
  header span { font-size:13px; opacity:.85; }
  main { max-width:920px; margin:22px auto 0; padding:0 16px 130px; }
  .card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:20px 22px; margin-bottom:18px; box-shadow:0 1px 3px rgba(0,0,0,.04); }
  .card h2 { margin:0 0 14px; font-size:16px; color:#2d3748; border-left:4px solid var(--primary); padding-left:10px; }
  .grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px 20px; }
  label.field { display:flex; flex-direction:column; gap:4px; font-size:13px; color:#4a5568; }
  label.field.full { grid-column:1 / -1; }
  input[type=text], input[type=password], input[type=number], select { padding:8px 10px; border:1px solid #cbd5e0; border-radius:6px; font-size:14px; font-family:inherit; background:#fff; width:100%; }
  input:focus, select:focus { outline:none; border-color:var(--primary); box-shadow:0 0 0 3px rgba(43,108,176,.12); }
  .row { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
  .check { display:flex; align-items:center; gap:8px; font-size:14px; cursor:pointer; }
  .btn { border:none; border-radius:6px; padding:9px 16px; font-size:14px; cursor:pointer; background:var(--primary); color:#fff; }
  .btn:hover { opacity:.92; }
  .btn.secondary { background:#edf2f7; color:#2d3748; border:1px solid #cbd5e0; }
  .btn.warn { background:#c05621; }
  .btn.small { padding:5px 10px; font-size:12px; }
  .btn:disabled { opacity:.55; cursor:wait; }
  .hint { font-size:12px; color:var(--muted); margin-top:4px; }
  .notice { padding:12px 14px; border-radius:8px; font-size:13px; margin-bottom:14px; }
  .notice.info { background:#ebf8ff; border:1px solid #90cdf4; color:#2b6cb0; }
  .notice.privacy { background:#fffaf0; border:1px solid #fbd38d; color:#9c4221; margin-top:10px; }
  .notice.danger { background:#fff5f5; border:1px solid #feb2b2; color:#c53030; display:none; font-weight:600; margin-top:10px; }
  .notice.ok { background:#f0fff4; border:1px solid #9ae6b4; color:#276749; }
  #wizard { border:2px solid #4299e1; }
  .hidden { display:none !important; }
  .badge { display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:600; }
  .badge.ok { background:#c6f6d5; color:#22543d; }
  .badge.bad { background:#fed7d7; color:#822727; }
  .badge.muted { background:#edf2f7; color:#4a5568; }
  .status-line { font-size:13px; margin-top:8px; word-break:break-word; }
  .key-wrap { display:flex; gap:6px; align-items:center; }
  .bar { position:sticky; bottom:0; background:rgba(245,247,250,.96); backdrop-filter:blur(4px); border-top:1px solid var(--border); padding:14px 16px; display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
  #toast { font-size:14px; font-weight:600; }
  #healthBox { font-size:13px; color:#4a5568; background:#f8fafc; border:1px solid var(--border); border-radius:8px; padding:10px 12px; margin-bottom:12px; white-space:pre-wrap; }
  code { background:#edf2f7; padding:1px 5px; border-radius:4px; font-size:12px; }
  @media (max-width:640px){ .grid{grid-template-columns:1fr;} }
</style>
</head>
<body>
<header>
  <h1>文绉绉 · 设置</h1>
  <span>本地服务 127.0.0.1 · Key 仅保存在本机 · 保存后立即生效，无需重启服务</span>
</header>
<main>
  <div id="wizard" class="card hidden">
    <h2>首次安装初始化向导</h2>
    <div class="notice info">只需三步即可开始使用：<br>
      ① 确认生成模型（默认本地 Ollama + <code>openbmb/minicpm5-2b</code>，无需 Key）；<br>
      ② 在下方第 2 组填入 <b>SiliconFlow API Key</b>（用于成语向量检索，必填）；<br>
      ③ 点击「测试连接」确认两项均通过后，点击底部「保存设置」。完成后本引导将自动收起。</div>
    <div id="wizardProgress" class="status-line">正在读取配置…</div>
  </div>

  <div id="topNotice" class="notice hidden"></div>

  <div class="card">
    <h2>1. 生成模型（大模型 API / Key）</h2>
    <div class="grid">
      <label class="field">提供方
        <select id="llm_provider">
          <option value="ollama">Ollama（本地，默认，无需 Key）</option>
          <option value="openai">OpenAI 兼容 API（远程）</option>
        </select>
      </label>
      <div></div>
      <div id="ollamaGroup" class="grid" style="grid-column:1 / -1;">
        <label class="field">Ollama Base URL<input type="text" id="ollama_base_url"></label>
        <label class="field">Ollama 模型名<input type="text" id="ollama_model"></label>
        <label class="field">keep_alive（模型驻留时长）<input type="text" id="ollama_keep_alive"></label>
        <label class="field">Ollama 超时（秒）<input type="number" id="ollama_timeout" min="5" max="300" step="1"></label>
      </div>
      <div id="openaiGroup" class="grid hidden" style="grid-column:1 / -1;">
        <label class="field">API Base URL（如 https://api.siliconflow.cn/v1）<input type="text" id="openai_base_url" placeholder="https://..."></label>
        <label class="field">模型名<input type="text" id="openai_model" placeholder="如 deepseek-chat"></label>
        <label class="field full">API Key（留空表示保持已存 Key 不变）
          <div class="key-wrap">
            <input type="password" id="openai_api_key" autocomplete="new-password" placeholder="输入 API Key">
            <button type="button" class="btn small secondary" data-toggle-pw="openai_api_key">显示</button>
          </div>
        </label>
        <label class="field">OpenAI 兼容超时（秒）<input type="number" id="openai_timeout" min="5" max="300" step="1"></label>
      </div>
    </div>
    <div id="privacyNotice" class="notice privacy">隐私提示：选择远程 API 后，待改写的中文文本将发送到你填写的服务地址；本地 Ollama 不会外传文本。</div>
  </div>

  <div class="card">
    <h2>2. Embedding / 检索</h2>
    <div class="grid">
      <label class="field full">SiliconFlow API Key（必填，用于成语向量检索；留空表示保持已存 Key 不变）
        <div class="key-wrap">
          <input type="password" id="siliconflow_api_key" autocomplete="new-password" placeholder="输入 SiliconFlow API Key">
          <button type="button" class="btn small secondary" data-toggle-pw="siliconflow_api_key">显示</button>
        </div>
      </label>
      <label class="field">Embedding URL<input type="text" id="siliconflow_embed_url"></label>
      <label class="field">Embedding 模型名<input type="text" id="siliconflow_embed_model"></label>
      <label class="field">向量维度<input type="number" id="embed_dimension" min="64" max="8192" step="1"></label>
      <label class="field">Embedding 超时（秒）<input type="number" id="embed_timeout" min="3" max="60" step="1"></label>
    </div>
    <div class="hint">默认已附带预构建成语向量索引（无需重新量化）；仅当你修改了 Embedding 模型或维度时，才需要运行 <code>scripts/build_index.py</code> 重建索引。<br>URL 安全限制：仅允许 https:// 或本机 http://localhost、http://127.0.0.1，防止明文 Key 经局域网 HTTP 外泄。</div>
    <div id="embedWarn" class="notice danger">警告：你修改了 Embedding 模型或维度！保存后必须重新执行 <code>build_index.py</code> 建索引，否则检索结果不可用。</div>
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

function toast(msg, ok = true) {
  const el = $("toast");
  el.textContent = msg;
  el.style.color = ok ? "#276749" : "#c53030";
  setTimeout(() => { if (el.textContent === msg) el.textContent = ""; }, 8000);
}

function showTop(msg, kind = "info") {
  const el = $("topNotice");
  el.className = "notice " + kind;
  el.innerHTML = msg;
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function setBadge(elId, ok, text) {
  const el = $(elId);
  el.innerHTML = '<span class="badge ' + (ok ? 'ok' : 'bad') + '">' + (ok ? '正常' : '失败') + '</span> ' + esc(text);
}

function syncProviderUI() {
  const p = $("llm_provider").value;
  $("ollamaGroup").classList.toggle("hidden", p !== "ollama");
  $("openaiGroup").classList.toggle("hidden", p !== "openai");
  $("privacyNotice").style.display = "block";
}

function checkEmbedDiff() {
  if (!initialCfg) return;
  const changed = ($("siliconflow_embed_model").value.trim() !== initialCfg.siliconflow_embed_model) ||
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
  $("openai_base_url").value = c.openai_base_url || "";
  $("openai_model").value = c.openai_model || "";
  $("openai_timeout").value = c.openai_timeout;
  $("openai_api_key").value = "";
  $("openai_api_key").placeholder = c.has_openai_api_key ? ("已配置（" + c.openai_api_key_masked + "），留空不修改") : "输入 API Key";

  $("siliconflow_api_key").value = "";
  $("siliconflow_api_key").placeholder = c.has_api_key ? ("已配置（" + c.api_key_masked + "），留空不修改") : "必填：输入 SiliconFlow API Key";
  $("siliconflow_embed_url").value = c.siliconflow_embed_url;
  $("siliconflow_embed_model").value = c.siliconflow_embed_model;
  $("embed_dimension").value = c.embed_dimension;
  $("embed_timeout").value = c.embed_timeout || 10;

  $("translate_enabled").checked = !!c.translate_enabled;
  $("allow_selected_text_replace").checked = !!c.allow_selected_text_replace;
  $("hotkey_toggle").value = c.hotkey_toggle;
  $("hotkey_game").value = c.hotkey_game;
  $("hotkey_settings").value = c.hotkey_settings;
  $("rewrite_timeout_ms").value = c.rewrite_timeout_ms;
  $("loading_style").value = c.loading_style;
  $("server_port").value = c.server_port;

  syncProviderUI();
  checkEmbedDiff();
  checkHotkeys();
  updateWizard(c);
}

function updateWizard(c) {
  const params = new URLSearchParams(location.search);
  const forceWizard = params.get("wizard") === "1";
  const showWizard = !wizardDismissed && (forceWizard || !c.configured);
  $("wizard").classList.toggle("hidden", !showWizard);
  const state = c.configured ? '<span class="badge ok">已配置 Key</span>' : '<span class="badge bad">未配置 Key</span>';
  $("wizardProgress").innerHTML = "当前 Embedding Key 状态：" + state +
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

function collectPayload(forVerify = false) {
  const payload = {
    llm_provider: $("llm_provider").value,
    ollama_base_url: $("ollama_base_url").value.trim(),
    ollama_model: $("ollama_model").value.trim(),
    ollama_keep_alive: $("ollama_keep_alive").value.trim(),
    ollama_timeout: Number($("ollama_timeout").value),
    openai_base_url: $("openai_base_url").value.trim(),
    openai_model: $("openai_model").value.trim(),
    openai_timeout: Number($("openai_timeout").value),
    siliconflow_embed_url: $("siliconflow_embed_url").value.trim(),
    siliconflow_embed_model: $("siliconflow_embed_model").value.trim(),
    embed_dimension: Number($("embed_dimension").value),
    embed_timeout: Number($("embed_timeout").value),
    translate_enabled: $("translate_enabled").checked,
    allow_selected_text_replace: $("allow_selected_text_replace").checked,
    hotkey_toggle: $("hotkey_toggle").value.trim(),
    hotkey_game: $("hotkey_game").value.trim(),
    hotkey_settings: $("hotkey_settings").value.trim(),
    rewrite_timeout_ms: Number($("rewrite_timeout_ms").value),
    loading_style: $("loading_style").value.trim(),
    server_port: Number($("server_port").value),
  };
  const sfKey = $("siliconflow_api_key").value.trim();
  const oaKey = $("openai_api_key").value.trim();
  if (sfKey) payload.siliconflow_api_key = sfKey;
  if (oaKey) payload.openai_api_key = oaKey;
  return payload;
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
      showTop("配置已保存，但改写流水线暂未就绪：" + esc(body.detail || "") + "（请检查 Key 与词表索引）", "info");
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
  try {
    const payload = collectPayload(true);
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
    if (target === "all" && body.llm_ok && body.embed_ok) {
      toast("两项连接测试全部通过！");
      if ($("siliconflow_api_key").value.trim() || (initialCfg && initialCfg.has_api_key)) {
        showTop("连接测试全部通过！请点击底部「保存设置」完成初始化并启用配置。", "ok");
      }
    } else {
      toast("测试完成（查看详细结果）", !!(body.llm_ok && body.embed_ok));
    }
  } catch (e) {
    toast("测试失败：" + e.message, false);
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
