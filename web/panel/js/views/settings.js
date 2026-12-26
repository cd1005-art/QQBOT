/* QQBOT 控制台模块：views/settings（ES module，无构建） */
import { api, confirmBox, empty, esc, skeleton, toast, $, $$ } from "../core.js?v=20261226h";

export async function viewSettings() {
  $("#main").innerHTML = `<div class="topbar"><h1>设置</h1></div>${skeleton(4)}`;
  const [j, gj] = await Promise.all([api("/panel/api/settings"), api("/panel/api/groups")]);
  if (!j.ok) { $("#main").innerHTML = empty("读取失败", j.error); return; }
  const d = j.data;
  const groups = gj.ok ? gj.data : [];
  $("#main").innerHTML = `
    <div class="topbar"><h1>设置</h1><span class="sp"></span>
      <span class="badge ${d.dry_run ? "warn" : "ok"}">dry_run ${d.dry_run ? "开启" : "关闭"}</span></div>

    <div class="panel"><div class="panel-h">机器人凭证</div><div class="panel-b">
      <div class="row" style="gap:24px">
        <div><div class="k" style="color:var(--muted);font-size:12px">AppID</div><div class="mono">${esc(d.app_id || "-")}</div></div>
        <div><div class="k" style="color:var(--muted);font-size:12px">AppSecret</div><div class="mono">${esc(d.app_secret || "-")}</div></div>
        <div><div class="k" style="color:var(--muted);font-size:12px">环境</div><div>${d.sandbox ? "沙箱" : "正式"}</div></div>
      </div>
      <div class="hint mt12" style="color:var(--muted);font-size:12px">凭证以 config.toml 为准，修改请直接编辑文件后重启服务。</div>
    </div></div>

    <div class="panel"><div class="panel-h">安全</div><div class="panel-b">
      <div class="row" style="justify-content:space-between;margin-bottom:12px">
        <div><b>写操作硬锁</b><div class="hint" style="color:var(--muted);font-size:12px">
          开启后所有群管理操作只预览不执行；关闭会立即生效并记入审计。</div></div>
        <button class="btn ${d.dry_run ? "pri" : "bad"}" onclick="toggleDry(${d.dry_run})">${d.dry_run ? "解除锁定" : "重新锁定"}</button>
      </div>
      <div style="border-top:1px solid var(--line);padding-top:14px">
        <div class="row" style="justify-content:space-between;margin-bottom:8px">
          <b>群白名单</b>
          <span class="hint" style="color:var(--muted);font-size:12px">
            不勾选 = 不限制；勾选后只允许在这些群执行写操作</span>
        </div>
        <div class="row" id="wgList" style="gap:14px;margin-bottom:10px"></div>
        <button class="btn pri" id="wgBtn" onclick="saveWhitelist()">保存白名单</button>
      </div>
    </div></div>

    <div class="panel"><div class="panel-h">开源项目</div><div class="panel-b">
      <div class="row" style="justify-content:space-between;align-items:center">
        <div>
          <b style="font-size:13px">${esc(d.repo || "-")}</b>
          <div class="hint" style="color:var(--muted);font-size:12px">
            ${d.is_author
              ? "弹窗提示：关闭 · 尊敬的作者您好，祝您身体健康，全家幸福安康"
              : (d.starred === true
                  ? "弹窗提示：关闭 · 感谢您的支持"
                  : `弹窗提示：${d.soft_prompt ? "开启" : "关闭"} · 间隔：${d.soft_interval_hours ? d.soft_interval_hours + " 小时" : "仅一次"}`)}</div>
        </div>
        <a class="btn" style="text-decoration:none" target="_blank" rel="noopener"
           href="https://github.com/${esc(d.repo || "cd1005-art/QQBOT")}">打开仓库</a>
      </div>
    </div></div>

    <div class="panel"><div class="panel-h">修改面板密码</div><div class="panel-b">
      <div class="row" style="align-items:flex-end">
        <label class="field grow" style="margin:0"><span>原密码</span><input id="pwOld" type="password"></label>
        <label class="field grow" style="margin:0"><span>新密码（≥6 位）</span><input id="pwNew" type="password"></label>
        <button class="btn pri" onclick="changePw()">保存</button>
      </div>
    </div></div>

    <div class="panel"><div class="panel-h">插件<span class="sp"></span>
      <span class="hint" id="plugHint"></span></div><div class="panel-b" id="plugBox">加载中…</div></div>

    <div class="panel"><div class="panel-h">运行信息</div><div class="panel-b">
      <table><tbody>
        <tr><td style="color:var(--muted);width:150px">Webhook 监听</td><td class="mono">${esc(d.listen)}</td></tr>
        <tr><td style="color:var(--muted)">面板监听</td><td class="mono">${esc(d.panel)}</td></tr>
        <tr><td style="color:var(--muted)">数据库</td><td class="mono">${esc(d.db)}</td></tr>
        <tr><td style="color:var(--muted)">配置文件</td><td class="mono">${esc(d.config)}</td></tr>
        <tr><td style="color:var(--muted)">@全体模板</td><td class="mono">${esc(d.at_all_template)}</td></tr>
      </tbody></table>
    </div></div>`;
  renderWhitelist(groups, d.allowed_groups || []);
  loadPlugins();
}

export async function loadPlugins() {
  const box = $("#plugBox");
  if (!box) return;
  const j = await api("/panel/api/plugins");
  if (!j.ok) { box.innerHTML = `<span class="badge warn">${esc(j.error || "读取失败")}</span>`; return; }
  const d = j.data || {};
  const list = d.plugins || [];
  const hint = $("#plugHint");
  if (hint) hint.textContent = d.enabled ? `已启用 · ${esc(d.dir)}` : "未启用（[plugins] enabled = false）";
  if (!list.length) {
    box.innerHTML = `<div class="hint" style="color:var(--muted);font-size:12px">
      未加载插件。启用方法：在 config.toml 设置 <span class="mono">[plugins] enabled = true</span>，
      把插件 .py 放入 <span class="mono">${esc(d.dir || "plugins")}</span> 目录后重启服务。
      ${(d.errors || []).length ? `<div class="mt8 badge warn">加载失败：${esc(d.errors.join("；"))}</div>` : ""}</div>`;
    return;
  }
  box.innerHTML = `<table><thead><tr><th style="width:140px">插件</th><th style="width:70px">版本</th>
    <th>说明</th><th style="width:170px">订阅事件</th><th style="width:150px">权限</th></tr></thead><tbody>
    ${list.map(p => `<tr><td><b>${esc(p.name)}</b><div class="mono" style="font-size:11px;color:var(--muted)">${esc(p.file)}</div></td>
      <td class="mono">${esc(p.version || "-")}</td>
      <td style="color:var(--sub);font-size:12px">${esc(p.description || "-")}</td>
      <td style="font-size:12px">${(p.events || []).map(e => `<span class="badge info">${esc(e)}</span>`).join(" ") || "-"}</td>
      <td>${(p.permissions || []).map(e => `<span class="badge">${esc(e)}</span>`).join(" ") || '<span class="badge">只读</span>'}</td></tr>`).join("")}
  </tbody></table>
  ${(d.errors || []).length ? `<div class="mt8 badge warn">加载失败：${esc(d.errors.join("；"))}</div>` : ""}`;
}

export async function toggleDry(current) {
  const enable = !current;
  const ok = await confirmBox(enable ? "重新锁定写操作" : "解除写操作锁定",
    enable ? "开启后所有群管理操作只预览不执行。" : "关闭后面板和 CLI 的写操作会真实发往 QQ 平台，包括禁言、撤回、发消息。", !enable);
  if (!ok) return;
  const j = await api("/panel/api/settings/dry-run", { method: "POST", body: JSON.stringify({ enable }) });
  if (j.ok) { toast(`dry_run 已${enable ? "开启" : "关闭"}`, "ok"); viewSettings(); }
  else toast(j.error || "操作失败", "bad");
}

export function renderWhitelist(groups, picked) {
  const el = $("#wgList");
  if (!el) return;
  if (!groups.length) { el.innerHTML = '<span class="hint" style="color:var(--muted);font-size:12px">库里还没有群，先让群里有人发言</span>'; return; }
  el.innerHTML = groups.map(g => `
    <label style="display:flex;gap:6px;align-items:center;font-size:12.5px" title="${esc(g.group_openid)}">
      <input type="checkbox" class="wg" value="${esc(g.group_openid)}" style="width:auto"
             ${picked.includes(g.group_openid) ? "checked" : ""}>
      ${esc(g.title || g.group_openid.slice(0, 10) + "…")}</label>`).join("");
}

export async function saveWhitelist() {
  const btn = $("#wgBtn");
  const groups = $$(".wg:checked").map(x => x.value);
  if (btn) { btn.disabled = true; btn.textContent = "保存中…"; }
  try {
    const j = await api("/panel/api/settings/allowed-groups", { method: "POST",
      body: JSON.stringify({ groups }) });
    if (j.ok) toast(groups.length ? `白名单已保存（${groups.length} 个群）` : "已清空，当前不限制群", "ok");
    else toast(j.error || "保存失败", "bad");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "保存白名单"; }
  }
}

export async function changePw() {
  const old = $("#pwOld").value, nw = $("#pwNew").value;
  if (!old || !nw) return toast("请填写完整", "bad");
  const j = await api("/panel/api/settings/password", { method: "POST", body: JSON.stringify({ old, new: nw }) });
  if (j.ok) { toast("密码已更新", "ok"); $("#pwOld").value = $("#pwNew").value = ""; }
  else toast(j.error || "修改失败", "bad");
}

/* ---------------- 规则 ---------------- */
