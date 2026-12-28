/* QQBOT 控制台模块：views/chat（ES module，无构建） */
import { api, empty, esc, skeleton, toast, ts, who, $ } from "../core.js?v=20261227k";

export async function viewChat() {
  $("#main").innerHTML = `<div class="topbar"><h1>对话</h1></div>${skeleton(4)}`;
  const j = await api("/panel/api/llm");
  if (!j.ok) { $("#main").innerHTML = empty("读取失败", j.error); return; }
  const d = j.data;
  const usage = d.usage || { calls: 0, tokens: 0 };
  $("#main").innerHTML = `
    <div class="topbar"><h1>对话</h1>
      <span class="badge ${d.enabled ? "ok" : "warn"}">${d.enabled ? "已启用" : "未启用"}</span>
      <span class="badge info">${esc(d.model || "-")}</span>
      <span class="sp"></span>
      <span class="meta">今日 ${usage.calls} 次 · ${usage.tokens} tokens</span>
    </div>

    <div class="panel"><div class="panel-h">模型接入<span class="sp"></span>
      <span class="hint">OpenAI 兼容接口，填 base_url + api_key + model 即可</span></div>
      <div class="panel-b">
        <div class="row" style="align-items:flex-end;margin-bottom:12px">
          <label class="field grow" style="margin:0"><span>base_url</span>
            <input id="llmBase" value="${esc(d.base_url)}" placeholder="https://api.deepseek.com/v1"></label>
          <label class="field grow" style="margin:0"><span>api_key（留空表示不修改）</span>
            <input id="llmKey" type="password" placeholder="${esc(d.api_key || "sk-...")}"></label>
          <label class="field" style="margin:0;width:200px"><span>model</span>
            <input id="llmModel" value="${esc(d.model)}" placeholder="deepseek-chat"></label>
        </div>
        <div class="row" style="align-items:flex-end;margin-bottom:12px">
          <label class="field" style="margin:0;width:150px"><span>触发方式</span>
            <select id="llmTrigger">
              <option value="at" ${d.trigger === "at" ? "selected" : ""}>仅 @ 机器人</option>
              <option value="all" ${d.trigger === "all" ? "selected" : ""}>所有消息（慎用）</option>
            </select></label>
          <label class="field grow" style="margin:0"><span>额外触发词（逗号分隔，可空）</span>
            <input id="llmKeys" value="${esc((d.keywords || []).join(","))}" placeholder="机器人,小助手"></label>
          <label class="field" style="margin:0;width:110px"><span>冷却（秒）</span>
            <input id="llmCool" value="${d.cooldown}"></label>
          <label class="field" style="margin:0;width:120px"><span>每日上限</span>
            <input id="llmDaily" value="${d.daily_limit}"></label>
          <label class="field grow" style="margin:0;min-width:200px"><span>兜底回复（模型限流/故障时，留空不回复）</span>
            <input id="llmFallback" value="${esc(d.fallback_reply || "")}" placeholder="（AI 有点忙，稍后再问我一次吧）"></label>
        </div>
        <label class="field"><span>系统提示词</span>
          <textarea id="llmSystem">${esc(d.system)}</textarea></label>
        <div class="row" style="align-items:flex-end;margin-bottom:12px">
          <label class="field" style="margin:0;width:120px"><span>max_tokens</span>
            <input id="llmMax" value="${d.max_tokens}"></label>
          <label class="field" style="margin:0;width:120px"><span>temperature</span>
            <input id="llmTemp" value="${d.temperature}"></label>
          <label class="field" style="margin:0;width:150px"><span>上下文轮数</span>
            <input id="llmCtx" value="${d.context_turns}"></label>
          <label style="display:flex;gap:8px;align-items:center;font-size:13px;margin-bottom:4px">
            <input type="checkbox" id="llmOn" style="width:auto" ${d.enabled ? "checked" : ""}> 启用对话</label>
          <label style="display:flex;gap:8px;align-items:center;font-size:12.5px;margin-bottom:4px;color:var(--sub)">
            <input type="checkbox" id="llmTools" style="width:auto" ${d.tools_enabled ? "checked" : ""}> 管理员自然语言群管（禁言/解禁/撤回/警告）</label>
          <span class="sp" style="flex:1"></span>
          <button class="btn pri" onclick="saveLLM()">保存配置</button>
        </div>
        <div class="hint" style="color:var(--muted);font-size:12px">
          回复走被动消息（带原 msg_id），平台限制：5 分钟内、每条消息最多回 5 次。超出窗口失败属正常。</div>
      </div>
    </div>

    <div class="panel" id="genCard"><div class="panel-h">文生图<span class="sp"></span>
      <span class="hint">与对话模型是两套接口，可共存</span></div>
      <div class="panel-b">
        <div class="row" style="align-items:flex-end;margin-bottom:12px">
          <label class="field grow" style="margin:0"><span>base_url（留空继承对话）</span>
            <input id="gBase" placeholder="${esc(d.base_url || "https://api.openai.com/v1")}"></label>
          <label class="field grow" style="margin:0"><span>api_key（留空继承对话）</span>
            <input id="gKey" type="password" placeholder="sk-..."></label>
          <label class="field" style="margin:0;width:190px"><span>model</span>
            <input id="gModel" placeholder="dall-e-3 / flux.1"></label>
        </div>
        <div class="row" style="align-items:flex-end;margin-bottom:12px">
          <label class="field" style="margin:0;width:150px"><span>默认尺寸</span>
            <input id="gSize" value="1024x1024"></label>
          <label class="field grow" style="margin:0"><span>提示词前缀（可空）</span>
            <input id="gPrefix" placeholder="动漫风格，高清"></label>
          <label style="display:flex;gap:8px;align-items:center;font-size:13px;margin-bottom:6px">
            <input type="checkbox" id="gOn" style="width:auto"> 启用文生图</label>
          <button class="btn pri" id="gSaveBtn" onclick="saveImagegen()">保存</button>
        </div>
        <div class="row">
          <input id="gProbe" class="grow" value="一只橘猫坐在窗台上，阳光">
          <button class="btn" onclick="testImagegen()">试画一张</button>
        </div>
        <div class="hint mt8" style="font-size:12px;color:var(--muted)">
          群友说「竖版」「横图」「768x1344」时会临时覆盖默认尺寸；没提就按上面这个值。</div>
        <div class="hint mt8" id="gOut" style="font-size:12.5px;color:var(--muted)"></div>
      </div>
    </div>

    <div class="panel"><div class="panel-h">回复行为<span class="sp"></span>
      <span class="hint">影响规则回复与模型回复</span></div><div class="panel-b">
      <div class="row" style="justify-content:space-between">
        <div><b>回复时 @ 提问者</b>
          <div class="hint" style="color:var(--muted);font-size:12px">
            群聊里 @ 某人只支持 markdown 消息；开启后回复会带上 @，失败自动退回纯文本。</div></div>
        <button class="btn ${d.reply_at_user ? "pri" : ""}" onclick="toggleReplyAt(${d.reply_at_user})">
          ${d.reply_at_user ? "已开启" : "已关闭"}</button>
      </div>
    </div></div>

    <div class="panel"><div class="panel-h">连通性测试</div><div class="panel-b">
      <div class="row">
        <input id="llmProbe" class="grow" value="用一句话介绍你自己">
        <button class="btn" onclick="testLLM()">发送测试</button>
      </div>
      <div class="hint mt8" id="llmOut" style="color:var(--muted);font-size:12.5px"></div>
    </div></div>

    <div class="panel"><div class="panel-h">最近对话<span class="sp"></span>
      <span class="hint">本地留档</span></div>
      <div class="flush" id="chatBox">${skeleton(3)}</div></div>`;
  loadChats();
  loadImagegen();
}

export async function loadImagegen() {
  const j = await api("/panel/api/imagegen");
  if (!j.ok) return;
  const g = j.data;
  $("#gOn").checked = !!g.enabled;
  $("#gBase").value = g.base_url || "";
  $("#gKey").value = "";
  $("#gKey").placeholder = g.api_key || "留空继承对话配置";
  $("#gModel").value = g.model || "";
  $("#gSize").value = g.size || "1024x1024";
  $("#gPrefix").value = g.prefix || "";
  $("#gOut").textContent = g.effective_base
    ? `当前生效地址：${g.effective_base}` : "尚未配置 base_url";
}

export async function saveImagegen() {
  const btn = $("#gSaveBtn");
  if (btn) { btn.disabled = true; btn.textContent = "保存中…"; }
  try {
    const j = await api("/panel/api/imagegen", { method: "POST", body: JSON.stringify({
      enabled: $("#gOn").checked, base_url: $("#gBase").value.trim(),
      api_key: $("#gKey").value.trim(), model: $("#gModel").value.trim(),
      size: $("#gSize").value.trim(), prefix: $("#gPrefix").value.trim() }) });
    if (j.ok) { toast("文生图配置已保存", "ok"); loadImagegen(); }
    else toast(j.error || "保存失败", "bad");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "保存"; }
  }
}

export async function testImagegen() {
  const out = $("#gOut");
  out.textContent = "生成中，最多等 60 秒…";
  const j = await api("/panel/api/imagegen/test", { method: "POST",
    body: JSON.stringify({ prompt: $("#gProbe").value, size: $("#gSize").value.trim() }) });
  if (j.ok) {
    const d = j.data;
    out.innerHTML = `<span class="badge ok">成功</span> ${esc(d.model || "")}
      · ${d.kind === "url" ? "返回图片地址" : "返回二进制"}${d.bytes ? " " + Math.round(d.bytes/1024) + " KB" : ""}
      ${d.url ? `<br><span class="mono" style="font-size:11.5px;word-break:break-all">${esc(d.url)}</span>` : ""}`;
  } else {
    out.innerHTML = `<span class="badge bad">失败</span> ${esc(j.error)}`;
  }
}

export async function saveLLM() {
  const body = {
    enabled: $("#llmOn").checked,
    base_url: $("#llmBase").value.trim(),
    api_key: $("#llmKey").value.trim(),
    model: $("#llmModel").value.trim(),
    trigger: $("#llmTrigger").value,
    keywords: $("#llmKeys").value,
    system: $("#llmSystem").value,
    max_tokens: parseInt($("#llmMax").value || "300", 10),
    temperature: parseFloat($("#llmTemp").value || "0.7"),
    context_turns: parseInt($("#llmCtx").value || "6", 10),
    cooldown: parseInt($("#llmCool").value || "3", 10),
    daily_limit: parseInt($("#llmDaily").value || "200", 10),
    fallback_reply: ($("#llmFallback") || {}).value || "",
    tools_enabled: !!($("#llmTools") || {}).checked,
  };
  const j = await api("/panel/api/llm", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("对话配置已保存", "ok"); viewChat(); }
  else toast(j.error || "保存失败", "bad");
}

export async function testLLM() {
  const out = $("#llmOut");
  out.innerHTML = "请求中…";
  const j = await api("/panel/api/llm/test", { method: "POST",
    body: JSON.stringify({ prompt: $("#llmProbe").value }) });
  if (j.ok) {
    out.innerHTML = `<div class="panel" style="margin:8px 0 0"><div class="panel-b">
      <div style="white-space:pre-wrap">${esc(j.data.answer)}</div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        ${esc(j.data.model)} · ${j.data.tokens} tokens</div></div></div>`;
  } else {
    out.innerHTML = `<span class="badge bad">失败</span> ${esc(j.error)}`;
  }
}

export async function loadChats() {
  const j = await api("/panel/api/chat?limit=40");
  const rows = j.ok ? j.data : [];
  if (!rows.length) { $("#chatBox").innerHTML = empty("还没有对话记录", "在群里 @机器人 说句话试试"); return; }
  const KIND = { chat: "对话", imagegen: "生图", search: "找图", rule: "规则" };
  $("#chatBox").innerHTML = `<table><thead><tr><th style="width:92px">时间</th>
    <th style="width:170px">角色 / 成员</th><th>内容</th>
    <th style="width:190px">模型 / 来源</th><th style="width:110px">群</th></tr></thead><tbody>
    ${rows.map(r => `<tr>
      <td style="color:var(--muted)">${ts(r.created_at)}</td>
      <td>${r.role === "user"
        ? `<span class="badge">${r.scene === "c2c" ? "私聊" : "群友"}</span><div style="margin-top:5px">${who(r.member_nickname, r.member_openid, r.scene === "c2c" ? "用户" : "未知")}</div>`
        : `<span class="badge ok">机器人</span>${r.scene === "c2c" ? '<div style="margin-top:5px;color:var(--muted);font-size:11.5px">私聊</div>' : ""}`}</td>
      <td style="white-space:pre-wrap">${esc(r.content)}</td>
      <td style="font-size:12px">
        ${r.model
          ? `<span class="badge ${r.kind === "chat" ? "info" : ""}" style="font-size:11px">${esc(KIND[r.kind] || "对话")}</span>
             <span class="mono" style="color:var(--muted)">${esc(r.model)}</span>`
          : '<span style="color:var(--muted)">—</span>'}
      </td>
      <td style="color:var(--muted);font-size:12px">${esc(r.group_title || (r.group_openid || "").slice(0, 8) + "…")}</td>
    </tr>`).join("")}</tbody></table>`;
}

/* ---------------- 事件 ---------------- */

export async function toggleReplyAt(current) {
  const enable = !current;
  const j = await api("/panel/api/settings/reply-at", { method: "POST", body: JSON.stringify({ enable }) });
  if (j.ok) { toast(`回复${enable ? "已带上 @" : "已改为纯文本"}`, "ok"); viewChat(); }
  else toast(j.error || "操作失败", "bad");
}
