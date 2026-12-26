/* QQBOT 控制台模块：views/dashboard（ES module，无构建） */
import { ago, api, card, empty, esc, lineChart, skeleton, state, ts, $ } from "../core.js?v=20261226p";

export async function viewDashboard() {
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
      <div class="panel-h">快捷操作<span class="sp"></span><span class="hint">跳转到对应工作台</span></div>
      <div class="panel-b">
        <div class="row">
          <button class="btn" onclick="openGroupTab('joins')">拉取入群申请</button>
          <button class="btn" onclick="openGroupTab('announces')">查看群公告</button>
          <button class="btn" onclick="openGroupTab('members')">成员管理</button>
          <button class="btn" onclick="openGroupTab('messages')">消息与撤回</button>
          <button class="btn" onclick="location.hash='#/reviews'">待复核队列</button>
          <button class="btn" onclick="location.hash='#/gallery'">图片归档</button>
        </div>
        <div class="hint mt8" style="color:var(--muted);font-size:11.5px">发公告暂无官方写接口（只能查看群公告）；群级操作在「群管理」内完成。</div>
      </div>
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

export function openGroupTab(tab) {
  if (!state.group && state.groups && state.groups.length) state.group = state.groups[0].group_openid;
  state.gtab = tab || "overview";
  if (location.hash === "#/groups") route();
  else location.hash = "#/groups";
}

export function eventTable(rows) {
  if (!rows.length) return empty("还没有事件", "确认平台回调地址已保存，并在群里发一条消息");
  return `<table><thead><tr><th style="width:96px">时间</th><th>类型</th><th>群</th></tr></thead><tbody>
    ${rows.map(e => `<tr><td class="meta" style="color:var(--muted)">${ts(e.received_at)}</td>
      <td>${esc(e.event_type)}</td><td class="mono" style="color:var(--muted)">${esc((e.group_openid || "-").slice(0, 10))}…</td></tr>`).join("")}
  </tbody></table>`;
}

export function typeTable(rows) {
  if (!rows.length) return empty("暂无数据");
  return `<table><thead><tr><th>类型</th><th style="width:60px">数量</th><th style="width:80px">最近</th></tr></thead><tbody>
    ${rows.map(t => `<tr><td>${esc(t.event_type)}</td><td class="num">${t.n}</td>
      <td style="color:var(--muted)">${ago(t.last_at)}</td></tr>`).join("")}
  </tbody></table>`;
}

export function toggleAuto() {
  if (state.timer) { clearInterval(state.timer); state.timer = null; }
  if ($("#autoRef").checked) {
    state.timer = setInterval(async () => {
      const j = await api("/panel/api/overview");
      if (j.ok && $("#evStream")) $("#evStream").innerHTML = eventTable(j.data.events || []);
    }, 12000);
  }
}

/* ---------------- 群管理 ---------------- */
