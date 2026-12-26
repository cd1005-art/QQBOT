/* QQBOT 控制台模块：views/events（ES module，无构建） */
import { api, drawer, empty, esc, pretty, skeleton, state, toast, ts, $ } from "../core.js?v=20261226n";

export async function viewEvents() {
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

export async function loadEvents() {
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

export function showPayload(i) {
  const e = state.evRows[i];
  drawer(e.event_type, `<div class="meta" style="color:var(--muted);margin-bottom:8px">${ts(e.received_at)} · ${esc(e.group_openid || "-")}</div>
    <pre>${esc(pretty(e.payload))}</pre>`);
}

/* ---------------- 审计 ---------------- */

export function auditTable(rows) {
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

export async function viewAudit() {
  $("#main").innerHTML = `<div class="topbar"><h1>审计</h1><span class="sp"></span>
    <button class="btn sm" onclick="exportAudit()">导出 CSV</button></div>
    <div class="panel"><div class="flush" id="auBox">${skeleton(5)}</div></div>`;
  const j = await api("/panel/api/audit?limit=200");
  state.audit = j.ok ? j.data : [];
  $("#auBox").innerHTML = auditTable(state.audit);
}

export function exportAudit() {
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
