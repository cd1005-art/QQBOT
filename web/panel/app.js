/* QQBOT 控制台 —— 原生 JS，无构建步骤 */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const state = { editingRule: null, me: null, overview: null, groups: [], group: null, gtab: "overview", timer: null };

/* ---------------- 基础工具 ---------------- */

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function ts(t, withDate = true) {
  if (!t) return "-";
  const d = new Date(t * 1000);
  const p = n => String(n).padStart(2, "0");
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}`;
  return withDate ? `${p(d.getMonth() + 1)}-${p(d.getDate())} ${hm}` : hm;
}
function ago(t) {
  if (!t) return "-";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - t));
  if (s < 60) return `${s}s 前`;
  if (s < 3600) return `${Math.floor(s / 60)}m 前`;
  if (s < 86400) return `${Math.floor(s / 3600)}h 前`;
  return `${Math.floor(s / 86400)}d 前`;
}
function pretty(s) { try { return JSON.stringify(JSON.parse(s), null, 2); } catch (e) { return String(s || ""); } }

async function api(path, opt = {}) {
  const r = await fetch(path, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...opt });
  const txt = await r.text();
  let j; try { j = JSON.parse(txt); } catch (e) { j = { ok: false, error: txt.slice(0, 300) || `HTTP ${r.status}` }; }
  if (r.status === 401) { showLogin(); throw new Error("未登录"); }
  return j;
}

/* ---------------- 浮层组件 ---------------- */

let toastTimer = null;
function toast(msg, kind = "") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = `toast show ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast"; }, 3600);
}

function confirmBox(title, text, danger = false) {
  return new Promise(resolve => {
    const mask = document.createElement("div");
    mask.className = "mask";
    mask.innerHTML = `<div class="modal">
      <h3>${esc(title)}</h3><p>${esc(text)}</p>
      <div class="row"><button class="btn ghost" data-x="0">取消</button>
      <button class="btn ${danger ? "bad" : "pri"}" data-x="1">确认执行</button></div></div>`;
    mask.addEventListener("click", e => {
      const b = e.target.closest("[data-x]");
      if (b) { document.body.removeChild(mask); resolve(b.dataset.x === "1"); }
      else if (e.target === mask) { document.body.removeChild(mask); resolve(false); }
    });
    document.body.appendChild(mask);
  });
}

function drawer(title, html) {
  const mask = document.createElement("div");
  mask.className = "drawer-mask";
  mask.innerHTML = `<div class="drawer"><header><b>${esc(title)}</b><span class="sp" style="flex:1"></span>
    <button class="btn sm" data-close>关闭</button></header><div class="body">${html}</div></div>`;
  mask.addEventListener("click", e => {
    if (e.target === mask || e.target.closest("[data-close]")) document.body.removeChild(mask);
  });
  document.body.appendChild(mask);
}

function skeleton(rows = 5) {
  return `<div class="panel-b">${Array.from({ length: rows }, () => `<div class="skel"></div>`).join("")}</div>`;
}
function empty(title, hint = "") {
  return `<div class="empty"><b>${esc(title)}</b>${esc(hint)}</div>`;
}

/* ---------------- 折线图 ---------------- */

function lineChart(data, opt = {}) {
  const w = 720, h = opt.height || 150, pad = { l: 30, r: 8, t: 10, b: 18 };
  const pts = data && data.length ? data : [];
  if (!pts.length) return empty("暂无数据");
  const max = Math.max(1, ...pts.map(d => d.n));
  const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
  const x = i => pad.l + (pts.length === 1 ? iw / 2 : (i / (pts.length - 1)) * iw);
  const y = v => pad.t + ih - (v / max) * ih;
  const line = pts.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(d.n).toFixed(1)}`).join(" ");
  const area = `${line} L${x(pts.length - 1).toFixed(1)},${(pad.t + ih).toFixed(1)} L${x(0).toFixed(1)},${(pad.t + ih).toFixed(1)} Z`;
  const labels = [0, 1, 2].map(k => {
    const v = Math.round((max / 2) * (2 - k));
    const yy = pad.t + (ih / 2) * k;
    return `<line class="grid" x1="${pad.l}" y1="${yy}" x2="${w - pad.r}" y2="${yy}"/>
            <text x="4" y="${yy + 3}">${v}</text>`;
  }).join("");
  const ticks = pts.map((d, i) => i % 6 === 0
    ? `<text x="${x(i) - 12}" y="${h - 4}">${ts(d.bucket, false)}</text>` : "").join("");
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <defs><linearGradient id="grad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#4f8cff" stop-opacity=".55"/>
      <stop offset="100%" stop-color="#4f8cff" stop-opacity="0"/>
    </linearGradient></defs>
    ${labels}<path class="area" d="${area}"/><path class="line" d="${line}"/>${ticks}</svg>`;
}

/* ---------------- 路由 ---------------- */

const ROUTES = [
  { id: "dashboard", name: "总览", ico: "▦" },
  { id: "groups", name: "群管理", ico: "◉" },
  { id: "approvals", name: "审批策略", ico: "☑" },
  { id: "panels", name: "指令面板", ico: "▤" },
  { id: "rules", name: "规则", ico: "⚑" },
  { id: "schedules", name: "定时", ico: "◷" },
  { id: "chat", name: "对话", ico: "✦" },
  { id: "events", name: "事件", ico: "≡" },
  { id: "audit", name: "审计", ico: "✓" },
  { id: "settings", name: "设置", ico: "⚙" },
];

function navHtml(active) {
  return ROUTES.map(r => `<a href="#/${r.id}" class="${r.id === active ? "on" : ""}">
    <span class="ico">${r.ico}</span>${r.name}${r.soon ? '<span class="soon">P1</span>' : ""}</a>`).join("");
}

async function route() {
  const id = (location.hash.replace(/^#\/?/, "") || "dashboard").split("/")[0];
  $$("#nav a").forEach(a => a.classList.toggle("on", a.getAttribute("href") === `#/${id}`));
  if (state.timer) { clearInterval(state.timer); state.timer = null; }
  const fn = { dashboard: viewDashboard, groups: viewGroups, approvals: viewApprovals,
    panels: viewPanels, rules: viewRules, schedules: viewSchedules, chat: viewChat,
    events: viewEvents, audit: viewAudit, settings: viewSettings }[id];
  await (fn || viewDashboard)();
}

/* ---------------- 总览 ---------------- */

async function viewDashboard() {
  $("#main").innerHTML = `<div class="topbar"><h1>总览</h1></div>${skeleton(6)}`;
  const j = await api("/panel/api/overview");
  if (!j.ok) { $("#main").innerHTML = empty("读取失败", j.error); return; }
  const d = j.data, b = d.bot || {}, st = d.stats || {};
  state.overview = d;

  $("#main").innerHTML = `
    <div class="topbar">
      <h1>总览</h1>
      <span class="badge ${d.sandbox ? "warn" : "info"}">${d.sandbox ? "沙箱环境" : "正式环境"}</span>
      <span class="badge ${d.dry_run ? "warn" : "ok"}">${d.dry_run ? "dry_run 锁定" : "可执行"}</span>
      <span class="sp"></span>
      <span class="meta">${esc(b.name || "未连接")} · ${esc(b.id || "-")}</span>
      <button class="btn sm" onclick="route()">刷新</button>
    </div>

    <div class="cards">
      ${card("群", st.groups, "已采集 openid")}
      ${card("成员索引", st.members, "来自消息事件")}
      ${card("消息", st.messages, "含已撤回")}
      ${card("今日事件", st.today_events, "自然日累计")}
      ${card("操作审计", st.audit, "写操作留痕")}
      ${card("事件总数", st.events, "含未知类型")}
    </div>

    <div class="panel">
      <div class="panel-h">24 小时消息量<span class="sp"></span><span class="hint">按小时聚合</span></div>
      ${lineChart(d.hourly || [])}
    </div>

    <div class="grid2" style="display:grid;grid-template-columns:1.15fr 1fr;gap:16px">
      <div class="panel" style="margin:0">
        <div class="panel-h">实时事件<span class="sp"></span>
          <label class="hint" style="display:flex;gap:6px;align-items:center;cursor:pointer">
            <input type="checkbox" id="autoRef" style="width:auto" onchange="toggleAuto()"> 自动刷新</label>
        </div>
        <div class="flush" id="evStream">${eventTable(d.events || [])}</div>
      </div>
      <div class="panel" style="margin:0">
        <div class="panel-h">事件类型分布</div>
        <div class="flush">${typeTable(d.types || [])}</div>
      </div>
    </div>`;
}

function who(nick, openid, fallback = "未知") {
  const o = openid || "";
  if (!o) return "—";
  const name = (nick || "").trim() || fallback;
  const short = o.length > 6 ? o.slice(-6) : o;
  return `<span title="${esc(o)}" class="who" data-openid="${esc(o)}"
    style="cursor:copy" onclick="copyText(this.dataset.openid)">${esc(name)}
    <span style="color:var(--muted);font-size:11.5px">（${esc(short)}）</span></span>`;
}

function copyText(t) {
  navigator.clipboard?.writeText(t).then(() => toast("已复制 openid", "ok")).catch(() => {});
}

function groupLabel(g) {
  const t = (g.title || "").trim();
  const short = g.group_openid ? g.group_openid.slice(0, 8) + "…" : "";
  return t ? `${t}（${short}）` : short;
}
function groupName(gid) {
  const g = (state.groups || []).find(x => x.group_openid === gid);
  return g && g.title ? `${g.title}（${gid.slice(0, 8)}…）` : gid.slice(0, 10) + "…";
}

function card(k, v, d) {
  return `<div class="card"><div class="k">${esc(k)}</div><div class="v">${v == null ? 0 : v}</div>
    <div class="d">${esc(d || "")}</div></div>`;
}
function eventTable(rows) {
  if (!rows.length) return empty("还没有事件", "确认平台回调地址已保存，并在群里发一条消息");
  return `<table><thead><tr><th style="width:96px">时间</th><th>类型</th><th>群</th></tr></thead><tbody>
    ${rows.map(e => `<tr><td class="meta" style="color:var(--muted)">${ts(e.received_at)}</td>
      <td>${esc(e.event_type)}</td><td class="mono" style="color:var(--muted)">${esc((e.group_openid || "-").slice(0, 10))}…</td></tr>`).join("")}
  </tbody></table>`;
}
function typeTable(rows) {
  if (!rows.length) return empty("暂无数据");
  return `<table><thead><tr><th>类型</th><th style="width:60px">数量</th><th style="width:80px">最近</th></tr></thead><tbody>
    ${rows.map(t => `<tr><td>${esc(t.event_type)}</td><td class="num">${t.n}</td>
      <td style="color:var(--muted)">${ago(t.last_at)}</td></tr>`).join("")}
  </tbody></table>`;
}
function toggleAuto() {
  if (state.timer) { clearInterval(state.timer); state.timer = null; }
  if ($("#autoRef").checked) {
    state.timer = setInterval(async () => {
      const j = await api("/panel/api/overview");
      if (j.ok && $("#evStream")) $("#evStream").innerHTML = eventTable(j.data.events || []);
    }, 12000);
  }
}

/* ---------------- 群管理 ---------------- */

async function viewGroups() {
  $("#main").innerHTML = `<div class="topbar"><h1>群管理</h1></div>${skeleton(5)}`;
  const j = await api("/panel/api/groups");
  state.groups = j.ok ? j.data : [];
  if (!state.groups.length) {
    $("#main").innerHTML = `<div class="topbar"><h1>群管理</h1></div>
      <div class="panel">${empty("还没有群记录", "机器人加入群后，群里任意一条消息即可采集 group_openid")}</div>`;
    return;
  }
  if (!state.group || !state.groups.some(g => g.group_openid === state.group)) state.group = state.groups[0].group_openid;
  $("#main").innerHTML = `
    <div class="topbar"><h1>群管理</h1><span class="sp"></span>
      <select id="gsel" style="width:auto;min-width:280px" onchange="state.group=this.value;state.gtab='overview';loadGroup();if($('#gidHint'))$('#gidHint').textContent=this.value">
        ${state.groups.map(g => `<option value="${g.group_openid}" title="${esc(g.group_openid)}" ${g.group_openid === state.group ? "selected" : ""}>${esc(groupLabel(g))}　成员 ${g.members} · 消息 ${g.messages}</option>`).join("")}
      </select>
      <button class="btn sm" onclick="loadGroup()">刷新</button>
      <span class="meta mono" id="gidHint" style="color:var(--muted);font-size:11.5px"></span>
    </div>
    <div id="gtabs" class="panel" style="margin-bottom:16px">
      <div class="tabs">
        ${GROUP_TABS.map(([k, n]) => `<button data-tab="${k}" class="${state.gtab === k ? "on" : ""}" onclick="state.gtab='${k}';loadGroup()">${n}</button>`).join("")}
      </div>
      <div id="gbody">${skeleton(4)}</div>
    </div>`;
  $("#gidHint").textContent = state.group ? state.group : "";
  loadGroup();
}

const GROUP_TABS = [["overview", "概览"], ["members", "成员"], ["messages", "消息"],
  ["joins", "入群申请"], ["policy", "策略"], ["announces", "公告"], ["blacklist", "黑名单"], ["disposal", "处置"]];

const PERM_LABEL = { remove_member: "移出成员", recall_others_message: "撤回他人消息", at_all_members: "@全体成员" };
const ROLE_LABEL = { member: "普通成员", admin: "管理员", owner: "群主" };
const SCOPE_LABEL = { all: "全部消息", only_mention: "仅 @", mention_and_context: "@ 及上下文" };

async function loadGroup() {
  const g = state.group;
  const hint = document.getElementById("gidHint");
  if (hint) hint.textContent = g || "";
  $("#gtabs .tabs").innerHTML = GROUP_TABS
    .map(([k, n]) => `<button data-tab="${k}" class="${state.gtab === k ? "on" : ""}" onclick="state.gtab='${k}';loadGroup()">${n}</button>`).join("");
  $("#gbody").innerHTML = skeleton(4);
  if (state.gtab === "overview") return groupOverview(g);
  if (state.gtab === "members") return groupMembers(g);
  if (state.gtab === "messages") return groupMessages(g);
  if (state.gtab === "joins") return groupJoins(g);
  if (state.gtab === "policy") return groupPolicy(g);
  if (state.gtab === "announces") return groupAnnounces(g);
  if (state.gtab === "blacklist") return groupBlacklist(g);
  if (state.gtab === "disposal") return groupDisposal(g);
}

async function groupOverview(g) {
  const [j, setting, me] = await Promise.all([
    api(`/panel/api/groups/${g}/stats`),
    api(`/panel/api/groups/${g}/setting`),
    api("/panel/api/me"),
  ]);
  const locked = me.ok ? !!me.data.dry_run : true;
  const d = j.ok ? j.data : {};
  const autoOn = setting.ok ? !!setting.data.auto_rules : true;
  const info = d.info || {};
  const snap = d.snapshot || {};
  const st = (d.state && Object.keys(d.state).length) ? { ...snap, ...d.state } : snap;
  const perms = st.admin_permissions || [];
  $("#gbody").innerHTML = `
    <div class="panel-b">
      <div class="row" style="justify-content:space-between;align-items:flex-start">
        <div>
          <div style="font-size:16px;font-weight:600;margin-bottom:4px">${esc(info.group_name || groupName(g))}</div>
          <div class="meta" style="color:var(--muted);font-size:12.5px">
            群人数 ${info.group_member_num ?? "-"} · 分类 ${esc(info.group_class_text || "-")}
            ${st.member_role ? ` · 机器人角色 <span class="badge ${st.member_role === "admin" ? "ok" : ""}">${ROLE_LABEL[st.member_role] || esc(st.member_role)}</span>` : ""}
            ${st.recv_msg_setting ? ` · 消息范围 <span class="badge info">${SCOPE_LABEL[st.recv_msg_setting] || esc(st.recv_msg_setting)}</span>` : ""}
            ${st.allow_proactive_msg != null ? ` · 主动发言 <span class="badge ${st.allow_proactive_msg ? "ok" : "warn"}">${st.allow_proactive_msg ? "允许" : "关闭"}</span>` : ""}
          </div>
          ${perms.length ? `<div class="row mt8" style="gap:6px;flex-wrap:wrap">
            ${perms.map(p => `<span class="badge ${p.group_authorized ? "ok" : "warn"}" title="权限项 ${esc(p.permission)}">${PERM_LABEL[p.permission] || esc(p.permission)} ${p.group_authorized ? "已授权" : "未授权"}</span>`).join("")}
          </div>` : ""}
          ${st.updated_at ? `<div class="hint mt8" style="color:var(--muted);font-size:11.5px">状态快照更新于 ${ts(st.updated_at)}${Object.keys(d.state || {}).length ? "（实时接口）" : "（事件回调）"}</div>` : ""}
        </div>
        <div class="mono" style="color:var(--muted);font-size:11.5px;max-width:320px;text-align:right">${esc(g)}</div>
      </div>
      ${d.error ? `<div class="mt12 badge warn">${esc(d.error)}</div>` : ""}
      ${info.owner_openid ? `<div class="hint mt8" style="color:var(--muted);font-size:11.5px">群主 openid：<span class="mono">${esc(info.owner_openid)}</span>${info.owner_union_openid ? ` · union：<span class="mono">${esc(info.owner_union_openid)}</span>` : ""}</div>` : ""}
      <div class="mt12 row" style="border-top:1px solid var(--line);padding-top:12px">
        <span style="font-size:12.5px;color:var(--sub)">自动处置规则</span>
        <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-size:12.5px">
          <input type="checkbox" id="autoRules" style="width:auto" onchange="toggleGroupRules(this.checked)">
          对本群生效</label>
        <span class="hint" style="color:var(--muted);font-size:12px" id="autoRulesHint"></span>
      </div>
    </div>
    <div style="border-top:1px solid var(--line)">${lineChart(d.hourly || [], { height: 130 })}</div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <div class="row" style="justify-content:space-between;margin-bottom:8px">
        <b style="font-size:13px">快捷操作</b><span class="hint" style="color:var(--muted);font-size:12px">受 dry_run 与群白名单约束</span>
      </div>
      <div class="row">
        <input id="sendText" class="grow" placeholder="发送到该群的文本消息">
        <button class="btn pri" onclick="act('send',{text:$('#sendText').value}).then(()=>{if(!$('#toast').classList.contains('bad'))$('#sendText').value=''})">发送</button>
        <button class="btn" onclick="act('at-all',{text:$('#sendText').value})">发 @全体</button>
        <button class="btn bad" onclick="act('recall',{})">撤回最近一条</button>
        <button class="btn" onclick="act('mute-all',{enable:true})">全员禁言</button>
        <button class="btn" onclick="act('mute-all',{enable:false})">解除全员</button>
      </div>
    </div>`;
}

async function groupMembers(g) {
  const j = await api(`/panel/api/groups/${g}/members`);
  const rows = j.ok ? j.data : [];
  $("#gbody").innerHTML = `
    <div class="panel-b" style="padding-bottom:0">
      <div class="row"><input id="msearch" class="grow" placeholder="按 openid 或昵称过滤" oninput="filterMembers()">
        <button class="btn" onclick="loadPlatMembers()">从平台拉取成员</button></div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        本地数据来自消息事件，未发言成员不会出现。平台成员列表为白名单能力（11253），未获权限时会给出提示。</div>
      <div id="platbox"></div>
    </div>
    <div class="flush" id="mtab">${membersTable(rows)}</div>`;
  state.members = rows;
  if (state.plat && state.plat.g === g) renderPlatMembers(state.plat.data);
}

function splitList(s) {
  return String(s || "").split(/[\s,，;；]+/).map(x => x.trim()).filter(Boolean);
}

function platTable(d) {
  const rows = (d && d.members) || [];
  const fb = d && d.fallback
    ? `<div class="hint mt8" style="color:var(--muted);font-size:12px">${esc(d.reason || "平台成员接口未开通，已降级为本地活跃成员")}</div>`
    : "";
  if (!rows.length) return `<div class="hint mt8" style="color:var(--muted);font-size:12px">${d && d.fallback ? esc(d.reason || "无活跃成员") : "平台返回 0 个成员"}</div>`;
  if (d && d.fallback) {
    return `<div class="flush mt8" style="border-top:1px solid var(--line)"><table><thead><tr>
        <th style="width:200px">活跃成员</th><th>member_openid</th><th style="width:70px">发言</th>
        <th style="width:110px">最近活跃</th><th style="width:200px">操作</th></tr></thead><tbody>
        ${rows.map(m => `<tr>
          <td>${who(m.nickname, m.member_openid)}</td>
          <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(m.member_openid)}</td>
          <td class="num">${m.recent_msgs ?? m.msg_count ?? 0}</td>
          <td style="color:var(--muted);font-size:12px">${ago(m.last_seen)}</td>
          <td><button class="btn sm" onclick="askMute('${esc(m.member_openid)}')">禁言</button>
              <button class="btn sm bad" onclick="askKick('${esc(m.member_openid)}')">移出</button>
              <button class="btn sm" onclick="act('blacklist-add',{member:'${esc(m.member_openid)}'})">拉黑</button></td></tr>`).join("")}
      </tbody></table></div>`;
  }
  const roleCls = r => r === "owner" ? "info" : r === "admin" ? "ok" : "";
  return `<div class="flush mt8" style="border-top:1px solid var(--line)"><table><thead><tr>
      <th style="width:200px">平台成员</th><th>member_openid</th><th style="width:86px">角色</th>
      <th style="width:150px">入群时间</th><th style="width:230px">操作</th></tr></thead><tbody>
      ${rows.map(m => `<tr>
        <td>${who(m.username, m.member_openid)}${m.bot ? ' <span class="badge info">机器人</span>' : ""}</td>
        <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(m.member_openid)}</td>
        <td><span class="badge ${roleCls(m.member_role)}">${ROLE_LABEL[m.member_role] || esc(m.member_role || "-")}</span></td>
        <td style="color:var(--muted);font-size:12px">${esc(m.joined_at || "-")}</td>
        <td><button class="btn sm" onclick="askMute('${esc(m.member_openid)}')">禁言</button>
            <button class="btn sm bad" onclick="askKick('${esc(m.member_openid)}')">移出</button>
            <button class="btn sm" onclick="act('blacklist-add',{member:'${esc(m.member_openid)}'})">拉黑</button></td></tr>`).join("")}
    </tbody></table></div>
    ${d.next_cursor ? `<div class="hint mt8" style="color:var(--muted);font-size:12px">还有下一页（next_cursor=${esc(d.next_cursor)}）</div>` : ""}`;
}

function renderPlatMembers(d) {
  const box = $("#platbox");
  if (box) box.innerHTML = platTable(d);
}

async function loadPlatMembers() {
  const g = state.group;
  const box = $("#platbox");
  if (box) box.innerHTML = `<div class="hint mt8" style="color:var(--muted);font-size:12px">拉取中…</div>`;
  const j = await api(`/panel/api/groups/${g}/platform-members`);
  if (!box) return;
  if (!j.ok) { box.innerHTML = `<div class="mt8 badge warn">${esc(j.error)}</div>`; return; }
  state.plat = { g, data: j.data || {} };
  renderPlatMembers(state.plat.data);
}

async function groupAnnounces(g) {
  $("#gbody").innerHTML = skeleton(3);
  const j = await api(`/panel/api/groups/${g}/announces?limit=50`);
  if (!j.ok) { $("#gbody").innerHTML = empty("暂时无法读取群公告", j.error); return; }
  const d = j.data || {}, rows = d.announces || [];
  if (!rows.length) {
    $("#gbody").innerHTML = empty("暂无公告", d.next_cursor ? "还有更多公告" : "该群没有已发布的公告或入群须知");
    return;
  }
  $("#gbody").innerHTML = `<div class="flush"><table><thead><tr><th style="width:110px">类型</th><th>内容</th>
    <th style="width:150px">发布人</th><th style="width:150px">发布时间</th><th style="width:70px">已读</th></tr></thead><tbody>
    ${rows.map(a => `<tr>
      <td>${a.type === "instruction" ? '<span class="badge info">入群须知</span>' : '<span class="badge ok">公告</span>'}${a.pinned ? ' <span class="badge warn">置顶</span>' : ""}</td>
      <td style="white-space:pre-wrap">${esc(a.content || "")}${(a.images || []).map(u => ` <a href="${esc(u)}" target="_blank" rel="noopener">[图]</a>`).join("")}</td>
      <td>${esc(a.publisher_name || a.publisher_openid || "-")}</td>
      <td style="color:var(--muted);font-size:12px">${esc(a.publish_time || "-")}</td>
      <td class="num">${a.read_count ?? 0}</td></tr>`).join("")}
  </tbody></table></div>
  ${d.next_cursor ? `<div class="panel-b"><span class="hint" style="color:var(--muted);font-size:12px">还有更多公告（next_cursor=${esc(d.next_cursor)}）</span></div>` : ""}`;
}

async function groupBlacklist(g) {
  $("#gbody").innerHTML = skeleton(3);
  const j = await api(`/panel/api/groups/${g}/blacklist?limit=100`);
  const head = `<div class="panel-b">
      <div class="row"><input id="blInput" class="grow" placeholder="待拉黑的 member_openid（多个用空格/逗号分隔）">
        <button class="btn bad" onclick="act('blacklist-add',{member:($('#blInput')||{}).value||''})">拉黑</button></div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">目标须不在群中才能拉黑；群黑名单接口为白名单能力（11253）。</div>
    </div>`;
  if (!j.ok) { $("#gbody").innerHTML = head + `<div class="panel-b"><div class="badge warn">${esc(j.error)}</div></div>`; return; }
  const d = j.data || {}, users = d.users || [];
  $("#gbody").innerHTML = head + (users.length
    ? `<div class="flush" style="border-top:1px solid var(--line)"><table><thead><tr>
        <th style="width:200px">成员</th><th>member_openid</th><th style="width:170px">拉黑时间</th><th style="width:110px">操作</th></tr></thead><tbody>
        ${users.map(u => `<tr><td>${who(u.username, u.member_openid)}${u.bot ? ' <span class="badge info">机器人</span>' : ""}</td>
          <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(u.member_openid)}</td>
          <td style="color:var(--muted);font-size:12px">${esc(u.banned_at || "-")}</td>
          <td><button class="btn sm" onclick="act('blacklist-del',{member:'${esc(u.member_openid)}'})">移出</button></td></tr>`).join("")}
      </tbody></table></div>${d.next_cursor ? `<div class="panel-b"><span class="hint" style="color:var(--muted);font-size:12px">还有更多（next_cursor=${esc(d.next_cursor)}）</span></div>` : ""}`
    : `<div class="panel-b" style="border-top:1px solid var(--line)">${empty("黑名单为空")}</div>`);
}
function membersTable(rows) {
  if (!rows.length) return empty("暂无成员记录", "等群成员发一条消息");
  return `<table><thead><tr><th style="width:200px">成员</th><th>member_openid</th>
    <th style="width:64px">发言</th><th style="width:110px">首次出现</th>
    <th style="width:90px">最近</th><th style="width:210px">操作</th></tr></thead><tbody>
    ${rows.map(m => `<tr data-k="${esc((m.member_openid + " " + (m.nickname || "")).toLowerCase())}">
      <td>${who(m.nickname, m.member_openid)}</td>
      <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(m.member_openid)}</td>
      <td class="num">${m.msg_count}</td>
      <td style="color:var(--muted);font-size:12px">${m.first_seen ? ts(m.first_seen, false) : "-"}</td>
      <td style="color:var(--muted)">${ago(m.last_seen)}</td>
      <td><button class="btn sm" onclick="askMute('${esc(m.member_openid)}')">禁言</button>
          <button class="btn sm" onclick="act('unmute',{member:'${esc(m.member_openid)}'})">解禁</button>
          <button class="btn sm bad" onclick="askKick('${esc(m.member_openid)}')">移出</button></td></tr>`).join("")}
  </tbody></table>`;
}
function filterMembers() {
  const q = ($("#msearch")?.value || "").trim().toLowerCase();
  $$("#mtab tbody tr").forEach(tr => { tr.style.display = !q || tr.dataset.k.includes(q) ? "" : "none"; });
}
function askMute(member) {
  const min = prompt("禁言时长（分钟，1~43200）：", "10");
  if (min == null) return;
  const n = parseInt(min, 10);
  if (!n || n < 1 || n > 43200) return toast("时长无效", "bad");
  act("mute", { member, minutes: n });
}

function askKick(member) {
  act("kick", { member });
}

/* ---------------- 入群申请（人工审批工作台） ---------------- */

const SRC_LABEL = { self_apply: "主动申请", invited: "被邀请" };
const APPROVAL_KEYWORDS = ["广告", "引流", "兼职", "刷单", "福利", "秒杀", "代开", "VX", "vx", "微信", "QQ号", "http"];

function joinReasonText(r) {
  const v = r.verify_info || {};
  const parts = [];
  if (v.verify_message) parts.push(v.verify_message);
  (v.review_qa_list || []).forEach(q => parts.push(`${q.question}：${q.answer}`));
  return parts.join("；");
}

function joinSuspicious(r) {
  const text = joinReasonText(r);
  const hit = APPROVAL_KEYWORDS.filter(k => (text + " " + (r.username || "")).includes(k));
  if (r.bot) hit.push("机器人账号");
  return hit;
}

function pendingJoinRows() {
  return Array.from(document.querySelectorAll("#joinTable tbody tr:not(.hidden-row)"));
}

function updateJoinSelection() {
  const rows = pendingJoinRows();
  const picked = rows.filter(tr => tr.querySelector(".join-chk")?.checked);
  const btnA = document.getElementById("joinApproveAll");
  const btnD = document.getElementById("joinDeclineAll");
  const hint = document.getElementById("joinSelHint");
  if (hint) hint.textContent = picked.length ? `已选 ${picked.length} / ${rows.length}` : `共 ${rows.length} 条`;
  if (btnA) btnA.disabled = !picked.length;
  if (btnD) btnD.disabled = !picked.length;
  const all = document.getElementById("joinChkAll");
  if (all && rows.length) all.checked = picked.length === rows.length;
}

function selectAllJoins(checked) {
  pendingJoinRows().forEach(tr => { const c = tr.querySelector(".join-chk"); if (c) c.checked = checked; });
  updateJoinSelection();
}

function filterJoins() {
  const kw = ($("#joinSearch")?.value || "").trim().toLowerCase();
  const onlyRisk = $("#joinRiskOnly")?.checked;
  let shown = 0;
  Array.from(document.querySelectorAll("#joinTable tbody tr")).forEach(tr => {
    const text = (tr.dataset.k || "").toLowerCase();
    const risk = tr.dataset.risk === "1";
    const ok = (!kw || text.includes(kw)) && (!onlyRisk || risk);
    tr.classList.toggle("hidden-row", !ok);
    if (ok) shown++;
  });
  if ($("#joinCountHint")) $("#joinCountHint").textContent = `显示 ${shown} 条`;
  updateJoinSelection();
}

async function groupJoins(g, cursor = "", append = false) {
  if (!append) $("#gbody").innerHTML = skeleton(3);
  const j = await api(`/panel/api/joins?group=${encodeURIComponent(g)}&limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
  if (!j.ok) {
    $("#gbody").innerHTML = `<div class="panel-b"><div class="badge warn">${esc(j.error)}</div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">拉取入群申请需要机器人是群管理员。</div></div>`;
    return;
  }
  const d = j.data || {}, rows = d.list || [];
  if (append && rows.length) {
    const tbody = document.querySelector("#joinTable tbody");
    if (tbody) tbody.insertAdjacentHTML("beforeend", joinRowsHtml(rows));
    const more = document.getElementById("joinMoreWrap");
    if (more) more.innerHTML = d.next_cursor
      ? `<button class="btn sm" onclick="groupJoins(state.group,'${esc(d.next_cursor)}',true)">下一页</button>` : "";
    filterJoins();
    return;
  }
  if (!rows.length) {
    $("#gbody").innerHTML = empty("暂无待审入群申请", "有人申请加群且开启了审核时会出现在这里");
    return;
  }
  $("#gbody").innerHTML = `
    <div class="panel-b" style="padding-bottom:0">
      <div class="row">
        <input id="joinSearch" class="grow" placeholder="按昵称 / member_openid / 申请信息过滤" oninput="filterJoins()">
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer">
          <input type="checkbox" id="joinRiskOnly" style="width:auto" onchange="filterJoins()"> 只看可疑</label>
        <span class="hint" id="joinCountHint" style="color:var(--muted);font-size:12px"></span>
        <span class="hint" id="joinSelHint" style="color:var(--muted);font-size:12px"></span>
        <button class="btn sm pri" id="joinApproveAll" disabled onclick="batchApproveJoins('approve')">批量通过</button>
        <button class="btn sm bad" id="joinDeclineAll" disabled onclick="batchApproveJoins('decline')">批量拒绝</button>
      </div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        勾选多条后可批量审批；「只看可疑」按风险提示、机器人账号与常见引流词筛选。被拒绝时可在弹窗里填拒绝理由。</div>
    </div>
    <div class="flush" id="joinTableWrap">
      <table id="joinTable"><thead><tr>
        <th style="width:34px"><input type="checkbox" id="joinChkAll" style="width:auto" onchange="selectAllJoins(this.checked)"></th>
        <th style="width:170px">申请人</th><th>申请信息</th><th style="width:110px">来源</th>
        <th style="width:150px">申请时间</th><th style="width:150px">操作</th></tr></thead>
        <tbody>${joinRowsHtml(rows)}</tbody></table>
      </div>
    <div class="panel-b" id="joinMoreWrap">${d.next_cursor
      ? `<button class="btn sm" onclick="groupJoins(state.group,'${esc(d.next_cursor)}',true)">下一页</button>` : ""}</div>`;
  filterJoins();
}

function joinRowsHtml(rows) {
  return rows.map(r => {
    const text = joinReasonText(r);
    const risk = joinSuspicious(r);
    const key = [r.username, r.member_openid, text, r.risk_tips || ""].join(" ").toLowerCase();
    return `<tr data-k="${esc(key)}" data-risk="${risk.length ? 1 : 0}" data-member="${esc(r.member_openid)}" data-jrid="${esc(r.join_request_id || "")}">
      <td><input type="checkbox" class="join-chk" style="width:auto" onchange="updateJoinSelection()"></td>
      <td>${who(r.username, r.member_openid)}${r.bot ? ' <span class="badge warn">机器人</span>' : ""}</td>
      <td>${text ? esc(text) : '<span style="color:var(--muted)">-</span>'}
        ${r.risk_tips ? `<div class="mt8"><span class="badge warn">${esc(r.risk_tips)}</span></div>` : ""}
        ${risk.length ? `<div class="mt8">${risk.map(k => `<span class="badge warn">${esc(k)}</span>`).join(" ")}</div>` : ""}
        <div class="mono" style="font-size:11px;color:var(--muted)">${esc(r.member_openid)}</div></td>
      <td><span class="badge info">${SRC_LABEL[r.apply_source] || esc(r.apply_source || "-")}</span></td>
      <td style="color:var(--muted);font-size:12px">${esc(r.apply_at || "-")}</td>
      <td><button class="btn sm pri" onclick="approveJoin('${esc(r.member_openid)}','approve','${esc(r.join_request_id || "")}')">通过</button>
          <button class="btn sm bad" onclick="approveJoin('${esc(r.member_openid)}','decline','${esc(r.join_request_id || "")}')">拒绝</button></td></tr>`;
  }).join("");
}

function declineExtras() {
  return new Promise(resolve => {
    const mask = document.createElement("div");
    mask.className = "mask";
    mask.innerHTML = `<div class="modal">
      <h3>拒绝入群申请</h3>
      <p style="color:var(--sub);font-size:13px">可选填写拒绝理由（申请人可见），并决定是否同时拉黑。</p>
      <label class="field" style="margin:0 0 8px"><span>拒绝理由（可选，≤50 字）</span>
        <input id="declineReason" maxlength="50" placeholder="例如：验证信息不符合要求"></label>
      <label style="display:flex;align-items:center;gap:6px;font-size:12.5px">
        <input type="checkbox" id="declineBlack" style="width:auto"> 同时加入群黑名单（需平台开通）</label>
      <div class="row mt12"><button class="btn ghost" data-x="0">取消</button>
      <button class="btn bad" data-x="1">确认拒绝</button></div></div>`;
    mask.addEventListener("click", e => {
      const b = e.target.closest("[data-x]");
      if (b) {
        const out = b.dataset.x === "1"
          ? { reason: ($("#declineReason") || {}).value || "", blacklist: !!($("#declineBlack") || {}).checked }
          : null;
        document.body.removeChild(mask);
        resolve(out);
      } else if (e.target === mask) { document.body.removeChild(mask); resolve(null); }
    });
    document.body.appendChild(mask);
  });
}

async function approveJoin(member, op, joinRequestId) {
  if (!state.group) return toast("请先选择群", "bad");
  const label = op === "approve" ? "通过入群申请" : "拒绝入群申请";
  const payload = { action: "approve", group: state.group, member, op, join_request_id: joinRequestId };
  if (op === "decline") {
    const extras = await declineExtras();
    if (!extras) return;
    if (extras.reason) payload.reject_reason = extras.reason;
    if (extras.blacklist) payload.add_to_blacklist = true;
  } else {
    const ok = await confirmBox(`确认${label}`, `目标群：${state.group}\n成员：${member}`, false);
    if (!ok) return;
  }
  const j = await api("/panel/api/action", { method: "POST", body: JSON.stringify(payload) });
  if (j.ok) { toast(`${label}成功`, "ok"); groupJoins(state.group); }
  else toast(`${label}失败：${j.error}`, "bad");
}

async function batchApproveJoins(op) {
  const picked = pendingJoinRows().filter(tr => tr.querySelector(".join-chk")?.checked);
  if (!picked.length) return toast("请先勾选要处理的申请", "bad");
  const items = picked.map(tr => ({ member: tr.dataset.member, join_request_id: tr.dataset.jrid || "" }));
  const label = op === "approve" ? "通过" : "拒绝";
  let reason = "", blacklist = false;
  if (op === "decline") {
    const extras = await declineExtras();
    if (!extras) return;
    reason = extras.reason; blacklist = extras.blacklist;
  } else {
    const ok = await confirmBox(`批量${label}`, `将处理 ${items.length} 条入群申请，此操作会真实发往 QQ 平台。`, false);
    if (!ok) return;
  }
  let okN = 0, failN = 0, firstErr = "";
  for (const it of items) {
    const payload = { action: "approve", group: state.group, member: it.member,
      op, join_request_id: it.join_request_id };
    if (op === "decline") {
      if (reason) payload.reject_reason = reason;
      if (blacklist) payload.add_to_blacklist = true;
    }
    const j = await api("/panel/api/action", { method: "POST", body: JSON.stringify(payload) });
    if (j.ok) okN++; else { failN++; firstErr = firstErr || j.error; }
  }
  toast(`批量${label}完成：成功 ${okN}，失败 ${failN}${firstErr ? "（" + firstErr + "）" : ""}`, failN ? "bad" : "ok");
  groupJoins(state.group);
}

async function groupMessages(g) {
  const j = await api(`/panel/api/groups/${g}/messages?limit=60`);
  const rows = j.ok ? j.data : [];
  $("#gbody").innerHTML = `
    <div class="panel-b" style="padding-bottom:0">
      <div class="row"><input id="msearch2" class="grow" placeholder="按内容搜索" onkeydown="if(event.key==='Enter')searchMsgs()">
      <button class="btn" onclick="searchMsgs()">搜索</button></div>
    </div>
    <div class="flush" id="msgbox">${messagesTable(rows)}</div>`;
  state.messages = rows;
}
function messagesTable(rows) {
  if (!rows.length) return empty("暂无消息");
  const now = Date.now() / 1000;
  return `<table><thead><tr><th style="width:90px">时间</th><th style="width:160px">成员</th><th>内容</th>
    <th style="width:110px">可撤回</th><th style="width:80px">操作</th></tr></thead><tbody>
    ${rows.map(m => {
      const left = Math.floor(120 - (now - m.created_at));
      const able = !m.recalled && left > 0;
      return `<tr><td style="color:var(--muted)">${ts(m.created_at, false)}</td>
        <td>${who(m.nickname, m.member_openid)}</td>
        <td>${esc(m.content || "")}${m.recalled ? ' <span class="badge">已撤回</span>' : ""}</td>
        <td>${m.recalled ? '<span class="badge">—</span>' : able ? `<span class="badge ok">${left}s</span>` : '<span class="badge warn">已超时</span>'}</td>
        <td>${able ? `<button class="btn sm" onclick="act('recall',{message_id:'${esc(m.message_id)}'})">撤回</button>` : ""}</td></tr>`;
    }).join("")}
  </tbody></table>`;
}
async function searchMsgs() {
  const q = encodeURIComponent(($("#msearch2").value || "").trim());
  const j = await api(`/panel/api/groups/${state.group}/messages?limit=60&q=${q}`);
  $("#msgbox").innerHTML = messagesTable(j.ok ? j.data : []);
}

async function groupDisposal(g) {
  const j = await api("/panel/api/disposals?limit=100");
  const rows = (j.ok ? j.data : []).filter(r => r.group_openid === g);
  $("#gbody").innerHTML = rows.length ? disposalTable(rows) : empty("该群暂无自动处置记录", "命中规则后在这里留痕");
}

function disposalTable(rows) {
  return `<table><thead><tr><th style="width:96px">时间</th><th style="width:70px">规则</th>
    <th>成员</th><th style="width:100px">动作</th><th style="width:70px">结果</th><th>详情</th>
    <th style="width:120px">标记</th></tr></thead><tbody>
    ${rows.map(d => `<tr><td style="color:var(--muted)">${ts(d.created_at)}</td>
      <td class="num">#${d.rule_id ?? "-"}</td>
      <td>${who(d.nickname, d.member_openid)}</td>
      <td>${esc(d.action)}</td>
      <td>${d.mistaken ? '<span class="badge info">误判</span>' : (d.ok ? '<span class="badge ok">成功</span>' : '<span class="badge warn">未执行/失败</span>')}</td>
      <td style="color:var(--muted);font-size:12px">${esc(d.result || "")}${d.reverted ? ' <span class="badge ok">已回滚</span>' : ""}</td>
      <td>${d.mistaken ? "-" : `<button class="btn sm" onclick="revertDisposal(${d.id})">误判/回滚</button>`}</td></tr>`).join("")}
  </tbody></table>`;
}

async function revertDisposal(id) {
  const ok = await confirmBox("标记误判并回滚", "将标记该处置为误判；若动作包含禁言会立即解禁。撤回类动作无法恢复消息。", false);
  if (!ok) return;
  const j = await api("/panel/api/disposals/revert", { method: "POST", body: JSON.stringify({ id }) });
  if (j.ok) { toast("已标记误判并回滚", "ok"); loadGroup(); }
  else toast("回滚失败：" + j.error, "bad");
}

/* ---------------- 群级策略中心 ---------------- */

async function groupPolicy(g) {
  $("#gbody").innerHTML = skeleton(4);
  const j = await api(`/panel/api/groups/${g}/policy`);
  if (!j.ok) { $("#gbody").innerHTML = empty("读取策略失败", j.error); return; }
  const p = j.data || {};
  const opt = (v, list) => list.map(([val, label]) =>
    `<option value="${val}" ${String(v) === String(val) ? "selected" : ""}>${label}</option>`).join("");
  $("#gbody").innerHTML = `
    <div class="panel-b">
      <b style="font-size:13px">刷屏 / 复读检测</b>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px">
          <input type="checkbox" id="pfFloodEn" style="width:auto" ${p.flood_enabled ? "checked" : ""}> 启用</label>
        <label class="field" style="margin:0;width:150px"><span>统计窗口（秒）</span>
          <input id="pfFloodWin" type="number" min="3" max="600" value="${p.flood_window_sec ?? 10}"></label>
        <label class="field" style="margin:0;width:150px"><span>窗口内消息阈值（0 关）</span>
          <input id="pfFloodMax" type="number" min="0" max="100" value="${p.flood_max_msgs ?? 0}"></label>
        <label class="field" style="margin:0;width:150px"><span>连续重复条数（0 关）</span>
          <input id="pfFloodRep" type="number" min="0" max="50" value="${p.flood_repeat ?? 0}"></label>
        <label class="field" style="margin:0;width:150px"><span>禁言时长（分钟）</span>
          <input id="pfFloodMin" type="number" min="1" max="43200" value="${p.flood_mute_minutes ?? 10}"></label>
        <label class="field" style="margin:0;width:150px"><span>处置动作</span>
          <select id="pfFloodAct">${opt(p.flood_action || "mute", [["mute", "禁言"], ["recall_mute", "撤回+禁言"]])}</select></label>
      </div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">图片审核覆盖（-1 跟随全局）</b>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label class="field" style="margin:0;width:200px"><span>启用</span>
          <select id="pfVisionEn">${opt(p.vision_enabled ?? -1, [["-1", "跟随全局"], ["0", "本群关闭"], ["1", "本群开启"]])}</select></label>
        <label class="field" style="margin:0;width:200px"><span>动作（空=跟随全局）</span>
          <select id="pfVisionAct">${opt(p.vision_action || "", [["", "跟随全局"], ["recall", "撤回"], ["mute", "禁言"], ["recall_mute", "撤回+禁言"], ["none", "只提示"]] )}</select></label>
        <label class="field" style="margin:0;width:150px"><span>禁言时长（0=跟随全局）</span>
          <input id="pfVisionMin" type="number" min="0" max="43200" value="${p.vision_minutes ?? 0}"></label>
      </div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">进群欢迎</b>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px">
          <input type="checkbox" id="pfWelEn" style="width:auto" ${p.welcome_enabled ? "checked" : ""}> 启用</label>
        <label class="field grow" style="margin:0;min-width:300px"><span>欢迎文案（{name} 会替换成新成员昵称）</span>
          <input id="pfWelText" maxlength="400" value="${esc(p.welcome_text || "")}" placeholder="欢迎 {name} 加入本群！"></label>
      </div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">机器人不是群主/管理员时主动消息可能受限，发送失败会记审计。</div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">入群审批模式</b>
      <div class="row mt8">
        <label class="field" style="margin:0;width:220px"><span>面板侧审批策略标记</span>
          <select id="pfJoinApp">${opt(p.join_approval || "manual", [["manual", "人工审核"], ["auto", "优先自动/白名单"]])}</select></label>
      </div>
      <div class="row mt12">
        <button class="btn pri" onclick="saveGroupPolicy()">保存策略</button>
        <span class="hint" id="pfHint" style="color:var(--muted);font-size:12px"></span>
      </div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">待自动解禁（${(p.pending_mutes || []).length}）</b>
      ${(p.pending_mutes || []).length ? `<div class="flush mt8"><table><thead><tr>
          <th>成员</th><th>来源</th><th style="width:90px">时长</th><th style="width:150px">到期时间</th></tr></thead><tbody>
          ${p.pending_mutes.map(m => `<tr><td>${who(m.nickname, m.member_openid)}</td>
            <td>${esc(m.source)}</td><td class="num">${m.minutes} 分钟</td>
            <td style="color:var(--muted);font-size:12px">${ts(m.expires_at)}</td></tr>`).join("")}
        </tbody></table></div>` : '<div class="hint mt8" style="color:var(--muted);font-size:12px">当前没有待解禁的成员；禁言（手动 / 规则 / 审核 / 刷屏）都会登记到期时间，到点由调度器自动解禁。</div>'}
    </div>`;
}

async function saveGroupPolicy() {
  const body = {
    group: state.group,
    flood_enabled: $("#pfFloodEn").checked,
    flood_window_sec: Number($("#pfFloodWin").value || 10),
    flood_max_msgs: Number($("#pfFloodMax").value || 0),
    flood_repeat: Number($("#pfFloodRep").value || 0),
    flood_mute_minutes: Number($("#pfFloodMin").value || 10),
    flood_action: $("#pfFloodAct").value,
    vision_enabled: Number($("#pfVisionEn").value),
    vision_action: $("#pfVisionAct").value,
    vision_minutes: Number($("#pfVisionMin").value || 0),
    welcome_enabled: $("#pfWelEn").checked,
    welcome_text: ($("#pfWelText") || {}).value || "",
    join_approval: $("#pfJoinApp").value,
  };
  const j = await api("/panel/api/groups/policy", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("群策略已保存", "ok"); groupPolicy(state.group); }
  else toast("保存失败：" + j.error, "bad");
}

async function toggleGroupRules(enabled) {
  const j = await api("/panel/api/groups/auto-rules", { method: "POST",
    body: JSON.stringify({ group: state.group, enabled }) });
  if (j.ok) toast(`本群自动处置已${enabled ? "开启" : "关闭"}`, "ok");
  else { toast(j.error || "操作失败", "bad"); $("#autoRules").checked = !enabled; }
}

/* ---------------- 对话 ---------------- */

async function viewChat() {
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

async function loadImagegen() {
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

async function saveImagegen() {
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

async function testImagegen() {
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

async function saveLLM() {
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
  };
  const j = await api("/panel/api/llm", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("对话配置已保存", "ok"); viewChat(); }
  else toast(j.error || "保存失败", "bad");
}

async function testLLM() {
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

async function loadChats() {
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

async function viewEvents() {
  $("#main").innerHTML = `
    <div class="topbar"><h1>事件</h1><span class="sp"></span>
      <span class="meta">原始留档 · 重推自动去重</span></div>
    <div class="panel"><div class="panel-b">
      <div class="row">
        <select id="evType" class="grow"><option value="">全部类型</option></select>
        <input id="evLimit" value="80" style="width:90px" title="条数">
        <button class="btn pri" onclick="loadEvents()">查询</button>
      </div>
    </div><div class="flush" id="evBox">${skeleton(4)}</div></div>`;
  const o = await api("/panel/api/overview");
  if (o.ok) {
    $("#evType").innerHTML = `<option value="">全部类型</option>` +
      (o.data.types || []).map(t => `<option value="${esc(t.event_type)}">${esc(t.event_type)}（${t.n}）</option>`).join("");
  }
  loadEvents();
}

async function loadEvents() {
  const t = $("#evType")?.value || "";
  const n = parseInt($("#evLimit")?.value || "80", 10) || 80;
  const j = await api(`/panel/api/events?limit=${n}${t ? `&type=${encodeURIComponent(t)}` : ""}`);
  const rows = j.ok ? j.data : [];
  if (!rows.length) { $("#evBox").innerHTML = empty("没有匹配的事件"); return; }
  $("#evBox").innerHTML = `<table><thead><tr><th style="width:104px">时间</th><th style="width:240px">类型</th>
    <th>群</th><th style="width:70px"></th></tr></thead><tbody>
    ${rows.map((e, i) => `<tr><td style="color:var(--muted)">${ts(e.received_at)}</td><td>${esc(e.event_type)}</td>
      <td class="mono" style="color:var(--muted)">${esc(e.group_openid || "-")}</td>
      <td><button class="btn sm" onclick='showPayload(${i})'>详情</button></td></tr>`).join("")}
  </tbody></table>`;
  state.evRows = rows;
}
function showPayload(i) {
  const e = state.evRows[i];
  drawer(e.event_type, `<div class="meta" style="color:var(--muted);margin-bottom:8px">${ts(e.received_at)} · ${esc(e.group_openid || "-")}</div>
    <pre>${esc(pretty(e.payload))}</pre>`);
}

/* ---------------- 审计 ---------------- */

function auditTable(rows) {
  if (!rows.length) return empty("暂无记录");
  return `<table><thead><tr><th style="width:100px">时间</th><th style="width:110px">动作</th>
    <th>群</th><th>对象</th><th style="width:150px">结果</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td style="color:var(--muted)">${ts(r.ts)}</td><td>${esc(r.action)}</td>
      <td class="mono" style="color:var(--muted)">${esc((r.group_openid || "-").slice(0, 12))}</td>
      <td class="mono" style="color:var(--muted)">${esc((r.target_openid || "-").slice(0, 18))}</td>
      <td>${r.ok ? '<span class="badge ok">成功</span>' : '<span class="badge bad">失败</span>'}
        <span style="color:var(--muted);font-size:12px">${esc(r.result || "")}</span></td></tr>`).join("")}
  </tbody></table>`;
}

async function viewAudit() {
  $("#main").innerHTML = `<div class="topbar"><h1>审计</h1><span class="sp"></span>
    <button class="btn sm" onclick="exportAudit()">导出 CSV</button></div>
    <div class="panel"><div class="flush" id="auBox">${skeleton(5)}</div></div>`;
  const j = await api("/panel/api/audit?limit=200");
  state.audit = j.ok ? j.data : [];
  $("#auBox").innerHTML = auditTable(state.audit);
}
function exportAudit() {
  const rows = state.audit || [];
  if (!rows.length) return toast("没有可导出的记录", "bad");
  const head = "时间,动作,群,对象,结果,详情";
  const body = rows.map(r => [new Date(r.ts * 1000).toLocaleString("zh-CN"), r.action,
    r.group_openid || "", r.target_openid || "", r.ok ? "成功" : "失败", (r.result || "").replace(/,/g, "，")]
    .map(v => `"${String(v).replace(/"/g, '""')}"`).join(",")).join("\n");
  const blob = new Blob(["\ufeff" + head + "\n" + body], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `qqbot-audit-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

/* ---------------- 设置 ---------------- */

async function viewSettings() {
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

async function loadPlugins() {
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

async function toggleDry(current) {
  const enable = !current;
  const ok = await confirmBox(enable ? "重新锁定写操作" : "解除写操作锁定",
    enable ? "开启后所有群管理操作只预览不执行。" : "关闭后面板和 CLI 的写操作会真实发往 QQ 平台，包括禁言、撤回、发消息。", !enable);
  if (!ok) return;
  const j = await api("/panel/api/settings/dry-run", { method: "POST", body: JSON.stringify({ enable }) });
  if (j.ok) { toast(`dry_run 已${enable ? "开启" : "关闭"}`, "ok"); viewSettings(); }
  else toast(j.error || "操作失败", "bad");
}

async function toggleReplyAt(current) {
  const enable = !current;
  const j = await api("/panel/api/settings/reply-at", { method: "POST", body: JSON.stringify({ enable }) });
  if (j.ok) { toast(`回复${enable ? "已带上 @" : "已改为纯文本"}`, "ok"); viewChat(); }
  else toast(j.error || "操作失败", "bad");
}

function renderWhitelist(groups, picked) {
  const el = $("#wgList");
  if (!el) return;
  if (!groups.length) { el.innerHTML = '<span class="hint" style="color:var(--muted);font-size:12px">库里还没有群，先让群里有人发言</span>'; return; }
  el.innerHTML = groups.map(g => `
    <label style="display:flex;gap:6px;align-items:center;font-size:12.5px" title="${esc(g.group_openid)}">
      <input type="checkbox" class="wg" value="${esc(g.group_openid)}" style="width:auto"
             ${picked.includes(g.group_openid) ? "checked" : ""}>
      ${esc(g.title || g.group_openid.slice(0, 10) + "…")}</label>`).join("");
}

async function saveWhitelist() {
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

async function changePw() {
  const old = $("#pwOld").value, nw = $("#pwNew").value;
  if (!old || !nw) return toast("请填写完整", "bad");
  const j = await api("/panel/api/settings/password", { method: "POST", body: JSON.stringify({ old, new: nw }) });
  if (j.ok) { toast("密码已更新", "ok"); $("#pwOld").value = $("#pwNew").value = ""; }
  else toast(j.error || "修改失败", "bad");
}

/* ---------------- 规则 ---------------- */

async function viewRules() {
  $("#main").innerHTML = `<div class="topbar"><h1>规则</h1><span class="sp"></span>
    <span class="meta">命中即处置，处置结果写入「处置记录」</span>
    <button class="btn pri" onclick="toggleRuleForm()">新建规则</button></div>
    <div class="panel" id="visionChatCard"><div class="panel-h">图片识别<span class="sp"></span>
      <span class="hint">让模型看懂图，参与群聊回答</span></div>
      <div class="panel-b" style="border-bottom:1px solid var(--line)">
        <div class="row" style="justify-content:space-between">
          <div>
            <b style="font-size:13px">网络找图</b>
            <div class="hint" style="color:var(--muted);font-size:12px">
              群友说「来张二次元图片」「找张搞笑图」时，从图源找一张发到群里。支持：二次元、动漫、搞笑、沙雕、恐怖、风景、宠物、猫、狗、游戏、汽车、美食、美女。</div>
          </div>
          <label style="display:flex;gap:8px;align-items:center;font-size:13px">
            <input type="checkbox" id="vSearchOn" style="width:auto" onchange="saveVisionLite()"> 启用找图</label>
        </div>
        <div class="mt12" style="border-top:1px solid var(--line);padding-top:10px">
          <div class="hint" style="color:var(--muted);font-size:12px;margin-bottom:6px">
            允许的类别（<b style="color:#f7dca0">必须勾选才生效</b>；一个都不勾 = 全部禁止。美女/恐怖/沙雕易触发平台审核）</div>
          <div class="row" id="vCats" style="gap:12px"></div>
        </div>
        <div class="row" id="sinkRow" style="border-top:1px solid var(--line);margin-top:10px;padding-top:10px"></div>
      </div>
      <div class="panel-b">
        <div class="row" style="justify-content:space-between">
          <div>
            <b style="font-size:13px">对话时理解图片</b>
            <div class="hint" style="color:var(--muted);font-size:12px">
              开启后，@机器人 发图（或图配文字）会把图片一起交给模型；关闭则只按文字回答。</div>
          </div>
          <label style="display:flex;gap:8px;align-items:center;font-size:13px">
            <input type="checkbox" id="vChatOn" style="width:auto" onchange="saveVisionLite()"> 启用识别</label>
        </div>
      </div>
    </div>

    <div class="panel" id="visionCard"><div class="panel-h">图片审核<span class="sp"></span>
      <span class="hint">视觉模型判断违规，命中即处置</span></div>
      <div class="panel-b">
        <div class="row" style="align-items:flex-end;margin-bottom:10px">
          <label style="display:flex;gap:8px;align-items:center;font-size:13px;margin-bottom:6px">
            <input type="checkbox" id="vOn" style="width:auto"> 启用</label>
          <label class="field" style="margin:0;width:190px"><span>模型</span>
            <input id="vModel" placeholder="留空跟随对话模型"></label>
          <label class="field" style="margin:0;width:160px"><span>违规动作</span>
            <select id="vAction">
              <option value="recall_mute">撤回 + 禁言</option>
              <option value="recall">仅撤回</option>
              <option value="mute">仅禁言</option>
              <option value="none">只记录</option>
            </select></label>
          <label class="field" style="margin:0;width:110px"><span>禁言分钟</span>
            <input id="vMinutes" value="10"></label>
          <label class="field grow" style="margin:0"><span>违规提示（留空不发言）</span>
            <input id="vNotice" placeholder="图片违规，已处理"></label>
        </div>
        <label class="field" style="margin-bottom:8px"><span>判定提示词（留空用内置）</span>
          <textarea id="vPrompt" placeholder="留空使用内置提示词：只输出 JSON"></textarea></label>
        <div class="row">
          <button class="btn pri" id="vSaveBtn" onclick="saveVision()">保存审核配置</button>
          <span class="hint" id="vStat" style="color:var(--muted);font-size:12px"></span>
        </div>
      </div>
      <div class="flush" id="vResults"></div>
    </div>
    <div class="panel hide" id="ruleForm"><div class="panel-h" id="ruleFormTitle">新建规则</div><div class="panel-b">
      <div class="row" style="align-items:flex-end">
        <label class="field" style="margin:0;width:220px"><span>名称</span><input id="rName" placeholder="例如：广告词拦截"></label>
        <label class="field" style="margin:0;width:130px"><span>匹配方式</span>
          <select id="rType"><option value="contains">包含</option><option value="regex">正则</option></select></label>
        <label class="field grow" style="margin:0"><span>匹配内容</span><input id="rPattern" placeholder="广告 / 加群 / https?://"></label>
        <label class="field" style="margin:0;width:150px"><span>动作</span>
          <select id="rAction" onchange="syncMinutes()">
            <option value="recall">撤回</option>
            <option value="mute">禁言</option>
            <option value="recall_mute">撤回 + 禁言</option>
            <option value="reply">关键词回复</option>
            <option value="recall_reply">撤回 + 回复</option>
          </select></label>
        <label class="field" style="margin:0;width:110px"><span>禁言分钟</span><input id="rMinutes" value="10" disabled></label>
      </div>
      <label class="field mt12 hide" id="rReplyWrap"><span>回复内容（被动回复，随原消息发出）</span>
        <textarea id="rReply" placeholder="例如：本群禁止发广告，请自重。"></textarea></label>
      <div class="mt12" style="font-size:12px;color:var(--sub);margin-bottom:6px">作用群（不勾选 = 全部群）</div>
      <div id="rGroups" class="row" style="gap:14px"></div>
      <div class="row mt12">
        <input id="rTestText" class="grow" placeholder="测试文本：粘贴一段话验证是否命中">
        <button class="btn" onclick="testRule()">测试命中</button>
        <button class="btn pri" id="ruleSaveBtn" onclick="saveRule()">保存规则</button>
        <button class="btn hide" id="ruleCancelBtn" onclick="cancelRuleEdit()">取消编辑</button>
      </div>
      <div class="hint mt8" id="rTestOut" style="font-size:12px;color:var(--muted)"></div>
    </div></div>
    <div class="panel"><div class="flush" id="ruleBox">${skeleton(4)}</div></div>`;
  const g = await api("/panel/api/groups");
  state.groups = g.ok ? g.data : [];
  $("#rGroups").innerHTML = state.groups.length
    ? state.groups.map(x => `<label style="display:flex;gap:6px;align-items:center;font-size:12.5px">
        <input type="checkbox" class="rg" value="${esc(x.group_openid)}" style="width:auto" title="${esc(x.group_openid)}">
        <span>${esc(groupLabel(x))}</span></label>`).join("")
    : '<span class="hint" style="color:var(--muted);font-size:12px">暂无群</span>';
  loadRules();
  loadVision();
}

async function loadVision() {
  const j = await api("/panel/api/vision");
  if (!j.ok) return;
  const d = j.data;
  $("#vOn").checked = !!d.enabled;
  $("#vChatOn").checked = !!d.chat_enabled;
  $("#vSearchOn").checked = !!d.image_search;
  const RISKY = ["美女", "恐怖", "沙雕"];
  const picked = (d.categories || []);
  $("#vCats").innerHTML = (d.all_categories || []).map(k => `
    <label style="display:flex;gap:5px;align-items:center;font-size:12.5px;color:${RISKY.includes(k) ? "#f7dca0" : "inherit"}">
      <input type="checkbox" class="vcat" value="${esc(k)}" style="width:auto" ${(d.categories || []).includes(k) ? "checked" : ""}>
      ${esc(k)}${RISKY.includes(k) ? " ⚠" : ""}</label>`).join("")
    + (picked.length ? "" : `<span style="font-size:12px;color:#f7dca0">当前没有勾选任何类别，找图不会生效</span>`);
  $("#vModel").value = d.model_custom ? d.model : "";
  $("#vModel").placeholder = d.model_custom ? "" : `留空跟随：${d.model || "-"}`;
  $("#vAction").value = d.action || "recall_mute";
  $("#vMinutes").value = d.minutes || 10;
  $("#vNotice").value = d.notice || "";
  $("#vPrompt").value = d.prompt || "";
  $("#vStat").textContent = `近 200 次操作中：识别 ${(d.usage || {}).checked || 0} 次，拦截 ${(d.usage || {}).blocked || 0} 次`;
  loadVisionResults();
  loadStorage();
}

async function loadStorage() {
  const j = await api("/panel/api/storage");
  if (!j.ok) return;
  const d = j.data;
  const mb = (d.bytes / 1024 / 1024).toFixed(2);
  $("#sinkRow").innerHTML = `
    <div style="flex:1">
      <b style="font-size:12.5px">图片归档</b>
      <span style="font-size:12px;color:var(--muted);margin-left:8px">
        ${d.has_token
          ? `已上传 ${d.count} 张 · ${mb} MB${d.last_at ? " · 最近 " + ago(d.last_at) : ""}`
          : "未配置 token，未启用"}
      </span>
    </div>
    <button class="btn sm ${d.enabled ? "pri" : ""}" onclick="toggleStorage(${d.enabled})">
      ${d.enabled ? "已开启" : "已关闭"}</button>`;
}

async function toggleStorage(current) {
  const j = await api("/panel/api/storage", { method: "POST",
    body: JSON.stringify({ enabled: !current }) });
  if (j.ok) { toast(`图片归档已${!current ? "开启" : "关闭"}`, "ok"); loadStorage(); }
  else toast(j.error || "操作失败", "bad");
}

async function saveVisionLite() {
  const j = await api("/panel/api/vision", { method: "POST",
    body: JSON.stringify({ chat_enabled: $("#vChatOn").checked,
                           image_search: $("#vSearchOn").checked }) });
  if (j.ok) toast("图片能力已更新", "ok");
  else { toast(j.error || "保存失败", "bad"); $("#vChatOn").checked = !$("#vChatOn").checked; }
}

async function saveVision() {
  const btn = $("#vSaveBtn");
  const label = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "保存中…"; }
  const cats = $$(".vcat:checked").map(x => x.value);
  const body = { enabled: $("#vOn").checked, chat_enabled: $("#vChatOn").checked,
    categories: cats,
    model: $("#vModel").value.trim(),
    action: $("#vAction").value, minutes: parseInt($("#vMinutes").value || "10", 10),
    notice: $("#vNotice").value.trim(), prompt: $("#vPrompt").value.trim() };
  try {
    const j = await api("/panel/api/vision", { method: "POST", body: JSON.stringify(body) });
    if (j.ok) { toast("图片审核配置已保存", "ok"); loadVision(); }
    else toast(j.error || "保存失败", "bad");
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = label; }
  }
}

async function loadVisionResults() {
  const j = await api("/panel/api/vision/results?limit=8");
  const rows = (j.ok ? j.data : []).filter(r => (r.action || "").startsWith("vision") || r.action === "vision-ok");
  $("#vResults").innerHTML = rows.length
    ? disposalTable(rows)
    : empty("暂无识别记录", "群里有图片消息时会自动判断");
}

function toggleRuleForm() { $("#ruleForm").classList.toggle("hide"); }
function syncMinutes() {
  const a = $("#rAction").value;
  const needMute = a === "mute" || a === "recall_mute";
  const needReply = a === "reply" || a === "recall_reply";
  $("#rMinutes").disabled = !needMute;
  $("#rReplyWrap").classList.toggle("hide", !needReply);
}
function ruleGroups() { return $$(".rg:checked").map(x => x.value); }

async function testRule() {
  const j = await api("/panel/api/rules/test", { method: "POST", body: JSON.stringify({
    match_type: $("#rType").value, pattern: $("#rPattern").value, text: $("#rTestText").value }) });
  $("#rTestOut").innerHTML = j.ok
    ? (j.data.hit ? '<span class="badge ok">命中</span>' : '<span class="badge">未命中</span>')
    : `<span class="badge bad">${esc(j.error)}</span>`;
}

function cancelRuleEdit() {
  state.editingRule = null;
  $("#ruleFormTitle").textContent = "新建规则";
  $("#ruleSaveBtn").textContent = "保存规则";
  $("#ruleCancelBtn").classList.add("hide");
  $("#ruleForm").classList.add("hide");
  ["rName", "rPattern", "rReply", "rTestText"].forEach(id => { const el = $("#" + id); if (el) el.value = ""; });
}

async function editRule(id) {
  const j = await api("/panel/api/rules");
  const rule = (j.ok ? j.data : []).find(r => r.id === id);
  if (!rule) { toast("规则不存在，刷新试试", "bad"); return; }
  const params = safeJson(rule.params, {});
  const groups = safeJson(rule.groups, []);

  state.editingRule = id;
  $("#ruleForm").classList.remove("hide");
  $("#ruleFormTitle").textContent = `编辑规则 #${id}`;
  $("#ruleSaveBtn").textContent = "保存修改";
  $("#ruleCancelBtn").classList.remove("hide");

  $("#rName").value = rule.name || "";
  $("#rType").value = rule.match_type || "contains";
  $("#rPattern").value = rule.pattern || "";
  $("#rAction").value = rule.action || "recall";
  $("#rMinutes").value = params.minutes || 10;
  $("#rReply").value = params.reply || "";
  syncMinutes();
  $$(".rg").forEach(box => { box.checked = groups.includes(box.value); });
  $("#ruleForm").scrollIntoView({ behavior: "smooth", block: "center" });
}

async function saveRule() {
  const body = { name: $("#rName").value.trim(), match_type: $("#rType").value,
    pattern: $("#rPattern").value.trim(), action: $("#rAction").value,
    minutes: parseInt($("#rMinutes").value || "10", 10),
    reply: $("#rReply").value.trim(), groups: ruleGroups() };
  const editing = state.editingRule;
  if (editing) body.id = editing;
  const j = await api(editing ? "/panel/api/rules/update" : "/panel/api/rules",
    { method: "POST", body: JSON.stringify(body) });
  if (j.ok) {
    toast(editing ? "规则已更新" : "规则已创建", "ok");
    cancelRuleEdit();
    loadRules();
  } else toast(j.error || "保存失败", "bad");
}

const ACTION_TEXT = { recall: "撤回", mute: "禁言", recall_mute: "撤回+禁言",
                      reply: "回复", recall_reply: "撤回+回复" };

async function loadRules() {
  const j = await api("/panel/api/rules");
  const rows = j.ok ? j.data : [];
  if (!rows.length) { $("#ruleBox").innerHTML = empty("还没有规则", "点右上角「新建规则」开始"); return; }
  $("#ruleBox").innerHTML = `<table style="display:inline-table;width:auto"><thead><tr>
    <th style="width:1%;white-space:nowrap">名称</th><th style="width:1%;white-space:nowrap">方式</th>
    <th style="width:1%;white-space:nowrap">匹配</th><th style="width:1%;white-space:nowrap">动作</th>
    <th style="width:1%;white-space:nowrap">作用群</th><th style="width:1%;white-space:nowrap">命中</th>
    <th style="width:1%;white-space:nowrap">最近</th>
    <th style="width:1%;white-space:nowrap">操作</th></tr></thead><tbody>
    ${rows.map(r => {
      const groups = safeJson(r.groups, []);
      const params = safeJson(r.params, {});
      return `<tr>
        <td style="max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(r.name)}">${esc(r.name)}</td>
        <td style="white-space:nowrap">${r.match_type === "regex" ? "正则" : "包含"}</td>
        <td class="mono" style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(r.pattern)}">${esc(r.pattern)}</td>
        <td style="white-space:nowrap">${ACTION_TEXT[r.action] || esc(r.action)}${["mute", "recall_mute"].includes(r.action) ? `<span class="muted" style="font-size:11px"> ${params.minutes || 10}m</span>` : ""}${["reply", "recall_reply"].includes(r.action) ? `<div class="muted" style="font-size:11px;max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">“${esc(params.reply || "")}”</div>` : ""}</td>
        <td style="color:var(--muted);font-size:12px;white-space:nowrap">${groups.length ? groups.length + " 个群" : "全部"}</td>
        <td class="num" style="white-space:nowrap">${r.hits}</td>
        <td style="color:var(--muted);white-space:nowrap">${r.last_hit_at ? ago(r.last_hit_at) : "-"}</td>
        <td style="white-space:nowrap"><button class="btn sm" onclick="editRule(${r.id})">编辑</button>
            <button class="btn sm" onclick="toggleRule(${r.id},${r.enabled ? 0 : 1})">${r.enabled ? "停用" : "启用"}</button>
            <button class="btn sm bad" onclick="delRule(${r.id},'${esc(r.name)}')">删除</button></td>
      </tr>`;
    }).join("")}
  </tbody></table>`;
}
function safeJson(s, d) { try { return JSON.parse(s); } catch (e) { return d; } }

async function toggleRule(id, enabled) {
  const j = await api("/panel/api/rules/toggle", { method: "POST", body: JSON.stringify({ id, enabled: !!enabled }) });
  if (j.ok) { toast("已更新", "ok"); loadRules(); } else toast(j.error || "失败", "bad");
}
async function delRule(id, name) {
  if (!await confirmBox("删除规则", `确认删除「${name}」？历史处置记录保留。`, true)) return;
  const j = await api("/panel/api/rules/delete", { method: "POST", body: JSON.stringify({ id }) });
  if (j.ok) { toast("已删除", "ok"); loadRules(); } else toast(j.error || "失败", "bad");
}

/* ---------------- 定时 ---------------- */

async function viewSchedules() {
  $("#main").innerHTML = `<div class="topbar"><h1>定时任务</h1><span class="sp"></span>
    <span class="meta">cron 五段：分 时 日 月 周</span>
    <button class="btn pri" onclick="toggleSchedForm()">新建任务</button></div>
    <div class="panel hide" id="schedForm"><div class="panel-h">新建任务</div><div class="panel-b">
      <div class="row" style="align-items:flex-end">
        <label class="field grow" style="margin:0"><span>名称</span><input id="sName" placeholder="每日公告"></label>
        <label class="field" style="margin:0;width:180px"><span>cron</span><input id="sCron" value="0 9 * * *"></label>
        <label class="field grow" style="margin:0"><span>发送内容</span><input id="sText" placeholder="今天维护，请提前下线"></label>
      </div>
      <div class="hint mt8" style="font-size:12px;color:var(--muted)">
        示例：<code>0 9 * * *</code> 每天 09:00　<code>*/30 * * * *</code> 每 30 分钟　<code>0 9 * * 1-5</code> 工作日 09:00</div>
      <div class="mt12" style="font-size:12px;color:var(--sub);margin-bottom:6px">目标群（不勾选 = 库内全部群）</div>
      <div id="sGroups" class="row" style="gap:14px"></div>
      <div class="row mt12"><button class="btn pri" onclick="createSchedule()">保存任务</button></div>
    </div></div>
    <div class="panel"><div class="flush" id="schedBox">${skeleton(4)}</div></div>`;
  const g = await api("/panel/api/groups");
  state.groups = g.ok ? g.data : [];
  $("#sGroups").innerHTML = state.groups.length
    ? state.groups.map(x => `<label style="display:flex;gap:6px;align-items:center;font-size:12.5px">
        <input type="checkbox" class="sg" value="${esc(x.group_openid)}" style="width:auto" title="${esc(x.group_openid)}">
        <span>${esc(groupLabel(x))}</span></label>`).join("")
    : '<span class="hint" style="color:var(--muted);font-size:12px">暂无群</span>';
  loadSchedules();
}

function toggleSchedForm() { $("#schedForm").classList.toggle("hide"); }

async function createSchedule() {
  const body = { name: $("#sName").value.trim(), cron: $("#sCron").value.trim(),
    text: $("#sText").value.trim(), groups: $$(".sg:checked").map(x => x.value) };
  const j = await api("/panel/api/schedules", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("任务已创建", "ok"); $("#schedForm").classList.add("hide"); loadSchedules(); }
  else toast(j.error || "创建失败", "bad");
}

async function loadSchedules() {
  const j = await api("/panel/api/schedules");
  const rows = j.ok ? j.data : [];
  if (!rows.length) { $("#schedBox").innerHTML = empty("还没有定时任务"); return; }
  $("#schedBox").innerHTML = `<table><thead><tr><th>名称</th><th style="width:120px">cron</th>
    <th>内容</th><th style="width:90px">目标群</th><th style="width:130px">下次执行</th>
    <th style="width:140px">上次结果</th><th style="width:120px">操作</th></tr></thead><tbody>
    ${rows.map(r => {
      const groups = safeJson(r.groups, []);
      return `<tr>
        <td>${esc(r.name)}</td>
        <td><code class="mono">${esc(r.cron)}</code></td>
        <td style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.text)}</td>
        <td style="color:var(--muted);font-size:12px;white-space:nowrap">${groups.length ? groups.length + " 个群" : "全部"}</td>
        <td style="color:var(--muted)">${r.enabled ? (r.next_run ? ts(r.next_run) : "待排程") : '<span class="badge">已停用</span>'}</td>
        <td style="color:var(--muted);font-size:12px">${esc(r.last_result || "-")}</td>
        <td><button class="btn sm" onclick="toggleSched(${r.id},${r.enabled ? 0 : 1})">${r.enabled ? "停用" : "启用"}</button>
            <button class="btn sm bad" onclick="delSched(${r.id},'${esc(r.name)}')">删除</button></td>
      </tr>`;
    }).join("")}
  </tbody></table>`;
}

async function toggleSched(id, enabled) {
  const j = await api("/panel/api/schedules/toggle", { method: "POST", body: JSON.stringify({ id, enabled: !!enabled }) });
  if (j.ok) { toast("已更新", "ok"); loadSchedules(); } else toast(j.error || "失败", "bad");
}
async function delSched(id, name) {
  if (!await confirmBox("删除任务", `确认删除「${name}」？`, true)) return;
  const j = await api("/panel/api/schedules/delete", { method: "POST", body: JSON.stringify({ id }) });
  if (j.ok) { toast("已删除", "ok"); loadSchedules(); } else toast(j.error || "失败", "bad");
}

/* ---------------- 动作 ---------------- */

async function act(action, params) {
  if (!state.group) return toast("请先选择群", "bad");
  const label = { send: "发送消息", "at-all": "发 @全体", recall: "撤回", mute: "禁言", unmute: "解禁",
    "mute-all": "全员禁言", kick: "移出成员", approve: "审批",
    "blacklist-add": "拉黑", "blacklist-del": "移出黑名单" }[action] || action;
  if (action !== "send" && action !== "unmute") {
    const ok = await confirmBox(`确认${label}`, `目标群：${state.group}\n此操作会真实发往 QQ 平台。`, ["recall", "mute", "mute-all", "kick", "blacklist-add", "blacklist-del"].includes(action));
    if (!ok) return;
  }
  const j = await api("/panel/api/action", { method: "POST", body: JSON.stringify({ action, group: state.group, ...params }) });
  if (j.ok) { toast(`${label} 成功`, "ok"); setTimeout(() => loadGroup(), 600); }
  else toast(`${label} 失败：${j.error}`, "bad");
}

/* ---------------- 指令面板 / 自定义菜单（QQ 原生） ---------------- */

const PANEL_SCOPES = [["group", "群聊"], ["c2c", "单聊"], ["channel", "文字子频道"], ["dm", "频道私信"]];

async function viewPanels(scope = "group") {
  $("#main").innerHTML = `<div class="topbar"><h1>指令面板</h1></div>${skeleton(4)}`;
  const [pj, mj] = await Promise.all([
    api(`/panel/api/panels?scope=${scope}&limit=50`),
    api("/panel/api/menu"),
  ]);
  const panels = pj.ok ? (pj.data.records || pj.data.panels || []) : [];
  const menu = mj.ok ? ((mj.data || {}).menu || {}) : {};
  const menuItems = menu.items || [];
  $("#main").innerHTML = `
    <div class="topbar"><h1>指令面板</h1>
      <span class="badge info">QQ 原生</span><span class="sp"></span>
      <button class="btn sm" onclick="viewPanels(state.panelScope || 'group')">刷新</button></div>
    <div class="panel"><div class="panel-h">指令面板<span class="hint">输入框 / 拉起的指令与链接，最多 20 个面板</span></div>
      <div class="panel-b">
        <div class="row">
          ${PANEL_SCOPES.map(([k, n]) => `<button class="btn sm ${k === scope ? "pri" : ""}" onclick="state.panelScope='${k}';viewPanels('${k}')">${n}</button>`).join("")}
          <span class="sp" style="flex:1"></span>
          <button class="btn pri sm" onclick="panelDrawer()">新建面板</button>
        </div>
        ${pj.ok ? "" : `<div class="mt8 badge warn">${esc(pj.error || "读取失败")}</div>`}
      </div>
      ${panels.length ? `<div class="flush"><table><thead><tr>
          <th style="width:190px">panel_id</th><th style="width:80px">场景</th><th style="width:90px">范围</th>
          <th>元素</th><th style="width:120px">备注</th><th style="width:180px">操作</th></tr></thead><tbody>
          ${panels.map(pl => `<tr>
            <td class="mono" style="font-size:11.5px">${esc(pl.panel_id || "-")}</td>
            <td>${esc(pl.scope || "-")}</td>
            <td><span class="badge ${pl.target_type === "specific" ? "warn" : "info"}">${pl.target_type === "specific" ? "指定" : "全局"}</span></td>
            <td style="font-size:12px;color:var(--sub)">${((pl.panel || {}).items || []).map(it => `<span class="badge">${esc(it.name || "")}</span>`).join(" ") || "-"}</td>
            <td style="color:var(--muted);font-size:12px">${esc((pl.panel || {}).remark || "-")}</td>
            <td><button class="btn sm" onclick="panelDrawer(${panels.indexOf(pl)})">编辑</button>
                <button class="btn sm" onclick="panelTargetDrawer('${esc(pl.panel_id || "")}','${esc(pl.scope || "group")}')">关联对象</button>
                <button class="btn sm bad" onclick="delPanel('${esc(pl.panel_id || "")}')">删除</button></td></tr>`).join("")}
        </tbody></table></div>` : `<div class="panel-b">${empty("该场景暂无指令面板", "点「新建面板」配置输入框 / 拉起的指令与链接")}</div>`}
    </div>
    <div class="panel"><div class="panel-h">单聊自定义菜单<span class="hint">仅单聊场景，对所有用户生效；最多 10 项</span></div>
      <div class="panel-b">
        <div class="row" style="justify-content:space-between">
          <span class="hint" style="color:var(--muted);font-size:12px">当前 ${menuItems.length} 项：${menuItems.map(i => esc(i.name || "")).join(" / ") || "未设置"}</span>
          <div class="row"><button class="btn sm pri" onclick="menuDrawer()">编辑菜单</button></div>
        </div>
      </div>
    </div>`;
  state.panelScope = scope;
  state.panelData = panels;
}

function panelDrawer(idxOrPl = null) {
  let pl = idxOrPl;
  if (typeof idxOrPl === "number") pl = (state.panelData || [])[idxOrPl] || null;
  const items = ((pl || {}).panel || {}).items || [];
  const scope = (pl || {}).scope || state.panelScope || "group";
  const rows = items.map((it, i) => `<tr><td><input class="pd-name" value="${esc(it.name || "")}" placeholder="指令名"></td>
    <td><input class="pd-desc" value="${esc(it.desc || "")}" placeholder="描述"></td>
    <td><select class="pd-type"><option value="command" ${it.type === "command" ? "selected" : ""}>指令</option>
      <option value="link" ${it.type === "link" ? "selected" : ""}>链接</option></select></td>
    <td><input class="pd-link" value="${esc(it.link || "")}" placeholder="https://（仅链接）"></td></tr>`).join("");
  drawer(pl ? "编辑指令面板" : "新建指令面板", `
    <div class="row" style="gap:10px;flex-wrap:wrap">
      <label class="field" style="margin:0;width:150px"><span>场景</span><select id="pdScope">
        ${PANEL_SCOPES.map(([k, n]) => `<option value="${k}" ${k === scope ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="field" style="margin:0;width:150px"><span>作用范围</span><select id="pdTarget">
        <option value="all" ${(pl || {}).target_type !== "specific" ? "selected" : ""}>全局</option>
        <option value="specific" ${(pl || {}).target_type === "specific" ? "selected" : ""}>指定群/用户</option></select></label>
      <label class="field grow" style="margin:0;min-width:220px"><span>备注（可选）</span>
        <input id="pdRemark" value="${esc(((pl || {}).panel || {}).remark || "")}"></label>
    </div>
    <div class="hint mt8" style="color:var(--muted);font-size:12px">元素最多 20 个；type=command 的 name 是点击后填入输入框的指令；link 须以 https:// 开头。</div>
    <table class="mt8" id="pdTable"><thead><tr><th style="width:150px">名称</th><th>描述</th>
      <th style="width:90px">类型</th><th style="width:180px">链接</th></tr></thead><tbody>${rows || ""}</tbody></table>
    <div class="row mt8"><button class="btn sm" onclick="addPanelRow()">添加元素</button></div>
    <div class="row mt12"><button class="btn pri" onclick="savePanel('${esc((pl || {}).panel_id || "")}')">保存</button></div>`);
  if (!rows) addPanelRow();
}

function addPanelRow() {
  const tb = $("#pdTable tbody");
  if (!tb) return;
  if (tb.querySelectorAll("tr").length >= 20) return toast("最多 20 个元素", "bad");
  tb.insertAdjacentHTML("beforeend", `<tr><td><input class="pd-name" placeholder="指令名"></td>
    <td><input class="pd-desc" placeholder="描述"></td>
    <td><select class="pd-type"><option value="command">指令</option><option value="link">链接</option></select></td>
    <td><input class="pd-link" placeholder="https://（仅链接）"></td></tr>`);
}

async function savePanel(panelId) {
  const trs = Array.from(document.querySelectorAll("#pdTable tbody tr"));
  const items = trs.map(tr => {
    const name = (tr.querySelector(".pd-name") || {}).value || "";
    const desc = (tr.querySelector(".pd-desc") || {}).value || "";
    const type = (tr.querySelector(".pd-type") || {}).value || "command";
    const link = (tr.querySelector(".pd-link") || {}).value || "";
    return { name: name.trim(), desc: desc.trim(), type, link: link.trim() };
  }).filter(it => it.name);
  if (!items.length) return toast("至少填写一个元素名称", "bad");
  const body = {
    panel_id: panelId || undefined,
    scope: ($("#pdScope") || {}).value || "group",
    target_type: ($("#pdTarget") || {}).value || "all",
    panel: { items, remark: (($("#pdRemark") || {}).value || "").trim() },
  };
  if (body.target_type === "specific" && body.scope === "group") {
    body.group_openids = [state.group].filter(Boolean);
  }
  const j = await api("/panel/api/panels/save", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) {
    const mask = document.querySelector(".drawer-mask");
    if (mask) document.body.removeChild(mask);
    toast("指令面板已保存", "ok");
    viewPanels(state.panelScope || "group");
  } else toast("保存失败：" + j.error, "bad");
}

async function delPanel(panelId) {
  if (!(await confirmBox("删除指令面板", `确认删除 ${panelId}？`, true))) return;
  const j = await api("/panel/api/panels/delete", { method: "POST", body: JSON.stringify({ panel_id: panelId }) });
  if (j.ok) { toast("已删除", "ok"); viewPanels(state.panelScope || "group"); }
  else toast("删除失败：" + j.error, "bad");
}

function panelTargetDrawer(panelId, scope) {
  const key = scope === "c2c" ? "user_openids" : "group_openids";
  drawer(`关联对象 · ${panelId}`, `
    <p style="color:var(--sub);font-size:13px">仅 specific 模式可用。${scope === "c2c" ? "填用户 openid" : "填群 openid"}，多个用逗号或换行分隔，单次最多 20 个。</p>
    <textarea id="ptList" rows="4" style="width:100%" placeholder="${scope === "c2c" ? "USER_OPENID" : "GROUP_OPENID"}"></textarea>
    <div class="row mt8">
      <button class="btn pri" onclick="panelTargetApply('${esc(panelId)}','add','${key}')">添加</button>
      <button class="btn bad" onclick="panelTargetApply('${esc(panelId)}','del','${key}')">移除</button>
    </div>`);
}

async function panelTargetApply(panelId, op, key) {
  const raw = ($("#ptList") || {}).value || "";
  const ids = splitList(raw);
  if (!ids.length) return toast("请填写 openid", "bad");
  const body = { panel_id: panelId, op, [key]: ids };
  const j = await api("/panel/api/panels/target", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) {
    const mask = document.querySelector(".drawer-mask");
    if (mask) document.body.removeChild(mask);
    toast(op === "add" ? "已添加关联对象" : "已移除关联对象", "ok");
  } else toast("操作失败：" + j.error, "bad");
}

function menuDrawer() {
  drawer("编辑单聊自定义菜单", `
    <p style="color:var(--sub);font-size:13px">最多 10 项。支持 send_message（点击填入输入框）、link（https 链接）、menu（子菜单，最多 5 个）。保存会覆盖现有菜单。</p>
    <div id="menuItems"></div>
    <div class="row mt8"><button class="btn sm" onclick="addMenuRow()">添加菜单项</button></div>
    <div class="row mt12"><button class="btn pri" onclick="saveMenu()">保存菜单</button></div>`);
  api("/panel/api/menu").then(j => {
    const items = ((j.ok ? (j.data || {}) : {}).menu || {}).items || [];
    if (!items.length) addMenuRow();
    items.forEach(it => addMenuRow(it));
  });
}

function addMenuRow(it = null) {
  const box = $("#menuItems");
  if (!box) return;
  if (box.querySelectorAll(".menu-row").length >= 10) return toast("菜单项最多 10 个", "bad");
  const type = (it || {}).type || "send_message";
  box.insertAdjacentHTML("beforeend", `<div class="menu-row row" style="margin-bottom:8px">
    <input class="mn-name" style="width:110px" placeholder="按钮名" value="${esc((it || {}).name || "")}">
    <select class="mn-type" style="width:130px">
      <option value="send_message" ${type === "send_message" ? "selected" : ""}>发送消息</option>
      <option value="link" ${type === "link" ? "selected" : ""}>链接</option>
      <option value="menu" ${type === "menu" ? "selected" : ""}>子菜单</option>
    </select>
    <input class="mn-val grow" placeholder="send_message 文本 / https 链接" value="${esc((it || {}).send_message || (it || {}).link || "")}">
    <button class="btn sm bad" onclick="this.closest('.menu-row').remove()">删</button></div>`);
}

async function saveMenu() {
  const rows = Array.from(document.querySelectorAll("#menuItems .menu-row"));
  const items = [];
  for (const r of rows) {
    const name = ((r.querySelector(".mn-name") || {}).value || "").trim();
    const type = (r.querySelector(".mn-type") || {}).value || "send_message";
    const val = ((r.querySelector(".mn-val") || {}).value || "").trim();
    if (!name) continue;
    if (type === "send_message") items.push({ name, type, send_message: val });
    else if (type === "link") items.push({ name, type, link: val });
    else items.push({ name, type, sub_menu_items: [{ name: "子项", type: "send_message", send_message: val }] });
  }
  if (!items.length) return toast("至少填写一个菜单项", "bad");
  const j = await api("/panel/api/menu", { method: "POST", body: JSON.stringify({ menu: { items } }) });
  if (j.ok) {
    const mask = document.querySelector(".drawer-mask");
    if (mask) document.body.removeChild(mask);
    toast("菜单已保存", "ok");
    viewPanels(state.panelScope || "group");
  } else toast("保存失败：" + j.error, "bad");
}

/* ---------------- 审批策略（入群自动审批，全局） ---------------- */

async function viewApprovals() {
  $("#main").innerHTML = `<div class="topbar"><h1>审批策略</h1></div>${skeleton(4)}`;
  const j = await api("/panel/api/join-strategies?limit=100");
  if (!j.ok) { $("#main").innerHTML = `${approvalsHead()}<div class="panel"><div class="panel-b"><div class="badge warn">${esc(j.error)}</div></div></div>`; return; }
  const d = j.data || {}, rows = d.strategies || [];

  $("#main").innerHTML = `${approvalsHead()}
    <div class="panel"><div class="panel-h">新建策略<span class="hint">白名单号码的入群申请自动审批通过；机器人需为群管理员</span></div>
      <div class="panel-b">
        <div class="row" style="flex-wrap:wrap;gap:10px">
          <label class="field grow" style="margin:0;min-width:280px"><span>关联群 openid（多个用逗号/空格分隔）</span>
            <input id="stGroups" placeholder="可选当前群：${esc(state.group || "先从群管理复制 openid")}"></label>
          <label class="field" style="margin:0;min-width:180px"><span>备注</span><input id="stRemark" placeholder="例如：老成员拉群"></label>
          <label class="field" style="margin:0;min-width:190px"><span>过期时间（可选，RFC3339）</span><input id="stExpire" placeholder="留空 = 一年后过期"></label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;margin-top:18px">
            <input type="checkbox" id="stEnable" checked style="width:auto"> 创建后启用</label>
          <button class="btn pri" style="margin-top:18px" onclick="createStrategy()">创建</button>
        </div>
        ${state.group ? `<div class="hint mt8" style="color:var(--muted);font-size:12px">
          <button class="btn sm" onclick="if($('#stGroups'))$('#stGroups').value='${esc(state.group)}'">填入当前选中的群</button></div>` : ""}
        <div class="hint mt8" style="color:var(--muted);font-size:12px">策略为全局配置（一个机器人最多 20 个），写操作受 dry_run 硬锁约束。</div>
      </div>
    </div>
    <div class="panel"><div class="panel-h">策略列表<span class="sp"></span><span class="hint">${rows.length} 个</span></div>
      ${rows.length ? `<div class="flush"><table><thead><tr>
          <th style="width:170px">strategy_id</th><th>关联群</th><th style="width:74px">状态</th>
          <th style="width:76px">白名单</th><th style="width:160px">过期时间</th><th style="width:120px">备注</th>
          <th style="width:260px">操作</th></tr></thead><tbody>
          ${rows.map(s => `<tr>
            <td class="mono" style="font-size:11.5px">${esc(s.strategy_id)}</td>
            <td class="mono" style="font-size:11.5px;color:var(--sub)">${esc((s.group_openids || s.group_ids || []).join(", ") || "-")}</td>
            <td><span class="badge ${s.is_enable === "on" ? "ok" : "warn"}">${s.is_enable === "on" ? "启用" : "停用"}</span></td>
            <td class="num">${s.whitelist_user_count ?? 0}</td>
            <td style="color:var(--muted);font-size:12px">${esc(s.expire_at || "-")}</td>
            <td style="color:var(--muted);font-size:12px">${esc(s.remark || "-")}</td>
            <td>
              <button class="btn sm" onclick="toggleStrategy('${esc(s.strategy_id)}',${s.is_enable === "on"})">${s.is_enable === "on" ? "停用" : "启用"}</button>
              <button class="btn sm" onclick="whitelistDrawer('${esc(s.strategy_id)}',${s.whitelist_user_count ?? 0})">白名单</button>
              <button class="btn sm" onclick="execStrategy('${esc(s.strategy_id)}')">执行扫描</button>
              <button class="btn sm bad" onclick="delStrategy('${esc(s.strategy_id)}')">删除</button>
            </td></tr>`).join("")}
        </tbody></table></div>` : `<div class="panel-b">${empty("还没有审批策略", "创建策略并配置白名单 QQ 号后，命中白名单的入群申请会被自动通过")}</div>`}
    </div>`;
}

function approvalsHead() {
  return `<div class="topbar"><h1>审批策略</h1>
    <span class="badge info">入群自动审批</span><span class="sp"></span>
    <button class="btn sm" onclick="viewApprovals()">刷新</button></div>`;
}

async function strategyAction(name, payload, label) {
  const j = await api(`/panel/api/join-strategies/${name}`, { method: "POST", body: JSON.stringify(payload) });
  if (j.ok) { toast(`${label}成功`, "ok"); viewApprovals(); }
  else toast(`${label}失败：${j.error}`, "bad");
  return j;
}

async function createStrategy() {
  const groups = splitList($("#stGroups").value);
  if (!groups.length) return toast("请至少填写一个群 openid", "bad");
  const payload = { group_openids: groups, remark: $("#stRemark").value.trim(),
    is_enable: $("#stEnable").checked };
  const expire = $("#stExpire").value.trim();
  if (expire) payload.expire_at = expire;
  await strategyAction("create", payload, "创建策略");
}

function toggleStrategy(sid, cur) {
  strategyAction("update", { strategy_id: sid, is_enable: !cur }, cur ? "停用策略" : "启用策略");
}

async function delStrategy(sid) {
  if (!(await confirmBox("删除策略", `确认删除策略 ${sid}？不可恢复。`, true))) return;
  await strategyAction("delete", { strategy_id: sid }, "删除策略");
}

async function execStrategy(sid) {
  if (!(await confirmBox("执行策略", "对关联的全部群发起全量扫描，命中白名单的入群申请自动审批通过（异步，约 10 分钟完成）。", true))) return;
  await strategyAction("execute", { strategy_id: sid }, "执行扫描");
}

function whitelistDrawer(sid, count) {
  drawer(`白名单 · ${sid}`, `
    <p style="color:var(--sub);font-size:13px">当前白名单约 ${count} 个 QQ 号。每行或用逗号分隔，单次最多 10000 个。</p>
    <textarea id="wlText" rows="6" placeholder="123456789&#10;987654321" style="width:100%"></textarea>
    <div class="row mt8">
      <button class="btn pri" onclick="wlApply('${esc(sid)}','add')">添加</button>
      <button class="btn bad" onclick="wlApply('${esc(sid)}','del')">移除</button>
    </div>`);
}

async function wlApply(sid, op) {
  const users = splitList($("#wlText") ? $("#wlText").value : "");
  if (!users.length) return toast("请填写 QQ 号", "bad");
  const j = await strategyAction("whitelist", { strategy_id: sid, op, whitelist_users: users },
    op === "add" ? "添加白名单" : "移除白名单");
  if (j.ok) {
    const mask = document.querySelector(".drawer-mask");
    if (mask) document.body.removeChild(mask);
  }
}

/* ---------------- 启动 ---------------- */

function showLogin() {
  $("#login").classList.remove("hide");
  $("#app").classList.add("hide");
}

async function doLogin() {
  const pw = $("#pwd").value;
  const j = await api("/panel/api/login", { method: "POST", body: JSON.stringify({ password: pw }) });
  if (j.ok) { $("#pwd").value = ""; await boot(); }
  else { $("#loginHint").textContent = j.error || "登录失败"; }
}

async function softStarPrompt() {
  const j = await api("/panel/api/prompt/star").catch(() => ({ ok: false }));
  if (!j.ok || !j.data || !j.data.show) return;
  const d = j.data;
  const repo = d.repo || "cd1005-art/QQBOT";
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal">
    <h3>这个小工具如果对你有用</h3>
    <p>去 GitHub 点个 Star 就是最好的支持。提示间隔 ${d.interval_hours ? d.interval_hours + " 小时" : "仅此一次"}，
    点「以后再说」不会影响任何功能。</p>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost" data-x="0">以后再说</button>
      <a class="btn pri" style="text-decoration:none" target="_blank" rel="noopener"
         href="https://github.com/${esc(repo)}" data-x="1">去点 Star</a>
    </div></div>`;
  mask.addEventListener("click", async e => {
    const b = e.target.closest("[data-x]");
    if (!b) return;
    document.body.removeChild(mask);
    await api("/panel/api/prompt/star/dismiss", { method: "POST" }).catch(() => {});
  });
  document.body.appendChild(mask);
}

async function starGate() {
  const j = await api("/panel/api/star").catch(() => ({ ok: false }));
  if (!j.ok || !j.data || !j.data.required) return true;
  const d = j.data;
  if (d.starred) return true;

  const box = $("#stargate");
  box.classList.remove("hide");
  $("#login").classList.add("hide");
  $("#app").classList.add("hide");
  const repo = d.repo || "cd1005-art/QQBOT";
  $("#starRepo").textContent = `本项目完全免费，使用前请为 ${repo} 点一个 Star`;
  $("#starLink").href = `https://github.com/${repo}`;
  $("#starMsg").textContent = d.user
    ? `正在校验 GitHub 用户：${d.user}${d.error ? " · " + d.error : ""}`
    : (d.error || "未配置 GitHub 用户名");
  return false;
}

async function recheckStar() {
  $("#starMsg").textContent = "检测中…";
  const j = await api("/panel/api/star/check", { method: "POST" });
  if (j.ok && j.data && j.data.starred) {
    $("#stargate").classList.add("hide");
    toast("验证通过，感谢支持", "ok");
    boot();
  } else {
    $("#starMsg").textContent = (j.ok && j.data && j.data.error) || "还没检测到 Star，点完稍等几秒再试";
  }
}

async function boot() {
  const me = await api("/panel/api/me").catch(() => ({ ok: false }));
  if (!me.ok) return showLogin();
  state.me = me.data;
  softStarPrompt();
  $("#login").classList.add("hide");
  $("#app").classList.remove("hide");
  $("#nav").innerHTML = navHtml((location.hash.replace(/^#\/?/, "") || "dashboard").split("/")[0]);
  $("#lockState").innerHTML = me.data.dry_run
    ? '<span class="badge warn">dry_run 锁定</span>'
    : '<span class="badge ok">可执行</span>';
  const o = await api("/panel/api/overview");
  if (o.ok) {
    $("#botName").textContent = o.data.bot?.name || "未连接";
    $("#dotState").className = "dot" + (o.data.bot?.error ? " warn" : "");
  }
  await route();
}

window.addEventListener("hashchange", () => { if (!$("#app").classList.contains("hide")) route(); });
window.addEventListener("DOMContentLoaded", async () => {
  if (!(await starGate())) return;
  const me = await api("/panel/api/me").catch(() => ({ ok: false }));
  if (me.ok) boot(); else showLogin();
});
window.addEventListener("keydown", e => { if (e.key === "Enter" && $("#login") && !$("#login").classList.contains("hide")) doLogin(); });
