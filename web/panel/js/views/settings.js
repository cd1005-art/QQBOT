/* QQBOT 控制台模块：views/settings（ES module，无构建） */
import { api, confirmBox, empty, esc, skeleton, toast, $, $$ } from "../core.js?v=20270101a";

export async function viewSettings() {
  $("#main").innerHTML = `<div class="topbar"><h1>设置</h1></div>${skeleton(4)}`;
  const [j, gj, ij] = await Promise.all([api("/panel/api/settings"), api("/panel/api/groups"), api("/panel/api/instances")]);
  if (!j.ok) { $("#main").innerHTML = empty("读取失败", j.error); return; }
  if (!document.querySelector('#main .topbar h1') || document.querySelector('#main .topbar h1').textContent.trim() !== '设置') return;
  const d = j.data;
  const groups = gj.ok ? gj.data : [];
  const instances = ij.ok ? (ij.data || []) : [];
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

    <div class="panel"><div class="panel-h">多机器人实例<span class="sp"></span>
      <span class="hint">来自 config.toml（只读）</span></div><div class="panel-b">
      ${instances.length ? `<div class="flush"><table><thead><tr><th>实例</th><th>AppID</th><th>Webhook 路径</th><th>面板监听</th><th>数据库</th><th>状态</th></tr></thead><tbody>
        ${instances.map(it => `<tr>
          <td><b>${esc(it.name)}</b><div class="mono" style="font-size:11px;color:var(--muted)">${esc(it.key)}</div></td>
          <td class="mono">${esc(it.app_id || "-")}</td>
          <td class="mono">${esc(it.webhook_path)}</td>
          <td class="mono">${esc(it.panel)}</td>
          <td class="mono" style="font-size:11px">${esc(it.db)}</td>
          <td>${it.current ? '<span class="badge ok">当前实例</span>' : '<span class="badge">其他实例</span>'}
            ${it.dry_run ? ' <span class="badge warn">dry_run</span>' : ""}</td></tr>`).join("")}
      </tbody></table></div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">多实例在 config.toml 用 <span class="mono">[[bots]]</span> 配置，每个实例有独立 webhook 路径、数据库与面板端口；本页只读展示，增删改需编辑 config.toml 后重启。</div>`
      : '<div class="hint" style="color:var(--muted);font-size:12px">未读取到实例配置（当前为单实例运行）</div>'}
    </div></div>

    <div class="panel"><div class="panel-h">数据维护<span class="sp"></span>
      <span class="hint">数据库 ${fmtBytes((d.db_size || {}).total_bytes || 0)} · 消息 ${((d.db_size || {}).counts || {}).messages ?? 0} · 事件 ${((d.db_size || {}).counts || {}).events ?? 0}</span></div>
      <div class="panel-b">
        <div class="row" style="justify-content:space-between">
          <div><b style="font-size:13px">数据库备份</b>
            <div class="hint" style="color:var(--muted);font-size:12px">SQLite 在线备份生成一致性快照（含全部表，约 ${fmtBytes((d.db_size || {}).total_bytes || 0)}），下载后请妥善保管。</div></div>
          <a class="btn" href="/panel/api/backup">下载备份</a>
        </div>
        <div style="border-top:1px solid var(--line);margin-top:12px;padding-top:12px">
          <div class="row" style="align-items:flex-end">
            <label class="field" style="margin:0;width:240px"><span>自动清理：保留最近 N 天（0=关闭）</span>
              <input id="retDays" type="number" min="0" max="3650" value="${Number(d.retention_days ?? 0)}"></label>
            <button class="btn" onclick="saveRetention()">保存</button>
            <span class="hint" style="color:var(--muted);font-size:12px">开启后调度器每日最多清理一次，写入审计 auto-cleanup</span>
          </div>
          <div class="row mt12" style="align-items:flex-end">
            <label class="field" style="margin:0;width:240px"><span>手动清理：删除 N 天前的数据</span>
              <input id="cleanDays" type="number" min="1" max="3650" value="30"></label>
            <button class="btn" onclick="cleanupPreview()">预览</button>
            <button class="btn bad" onclick="cleanupExecute()">执行清理</button>
            <span class="hint" id="cleanHint" style="color:var(--muted);font-size:12px"></span>
          </div>
          <div class="hint mt8" style="color:var(--muted);font-size:12px">
            清理范围：消息、原始事件、审计、处置记录、对话历史；群 / 成员 / 规则 / 定时 / 群策略 / 禁言到期表不受影响。</div>
        </div>
      </div>
    </div>

    <div class="panel"><div class="panel-h">运行信息</div><div class="panel-b">
      <table><tbody>
        <tr><td style="color:var(--muted);width:150px">版本</td><td class="mono">QQBOT v${esc(d.version || "-")}</td></tr>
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

export function fmtBytes(n) {
  const v = Number(n || 0);
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
  if (v < 1024 * 1024 * 1024) return `${(v / 1024 / 1024).toFixed(2)} MB`;
  return `${(v / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export async function saveRetention() {
  const days = parseInt($("#retDays")?.value ?? "0", 10);
  if (Number.isNaN(days) || days < 0 || days > 3650) return toast("保留天数取值 0~3650", "bad");
  const j = await api("/panel/api/settings/retention", { method: "POST", body: JSON.stringify({ days }) });
  if (j.ok) toast(days ? `已开启自动清理：保留最近 ${days} 天` : "已关闭自动清理", "ok");
  else toast("保存失败：" + j.error, "bad");
}

export async function cleanupPreview() {
  const days = parseInt($("#cleanDays")?.value || "30", 10);
  if (!days || days < 1 || days > 3650) return toast("清理天数取值 1~3650", "bad");
  const j = await api("/panel/api/maintenance/cleanup", { method: "POST", body: JSON.stringify({ days, execute: false }) });
  if (!j.ok) return toast("预览失败：" + j.error, "bad");
  const p = (j.data || {}).preview || {};
  const txt = `将删除：消息 ${p.messages ?? 0} · 事件 ${p.events ?? 0} · 审计 ${p.audit ?? 0} · 处置 ${p.disposals ?? 0} · 对话 ${p.chats ?? 0}`;
  if ($("#cleanHint")) $("#cleanHint").textContent = txt;
  toast(txt, "ok");
}

export async function cleanupExecute() {
  const days = parseInt($("#cleanDays")?.value || "30", 10);
  if (!days || days < 1 || days > 3650) return toast("清理天数取值 1~3650", "bad");
  const pj = await api("/panel/api/maintenance/cleanup", { method: "POST", body: JSON.stringify({ days, execute: false }) });
  const pv = pj.ok ? (pj.data.preview || {}) : {};
  const ok = await confirmBox("确认清理历史数据",
    `将永久删除 ${days} 天前的：消息 ${pv.messages ?? "?"} 条、事件 ${pv.events ?? "?"} 条、审计 ${pv.audit ?? "?"} 条、处置 ${pv.disposals ?? "?"} 条、对话 ${pv.chats ?? "?"} 条。此操作不可恢复。`, true);
  if (!ok) return;
  const j = await api("/panel/api/maintenance/cleanup", { method: "POST", body: JSON.stringify({ days, execute: true }) });
  if (j.ok) { toast("清理完成", "ok"); viewSettings(); }
  else toast("清理失败：" + j.error, "bad");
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
