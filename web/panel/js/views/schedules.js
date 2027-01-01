/* QQBOT 控制台模块：views/schedules（ES module，无构建） */
import { api, confirmBox, empty, esc, groupLabel, safeJson, skeleton, state, toast, ts, $, $$ } from "../core.js?v=20270101f";

export async function viewSchedules() {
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
  const sg = $("#sGroups");
  if (!sg) return;  // 异步返回时用户可能已经切走页面
  state.groups = g.ok ? g.data : [];
  sg.innerHTML = state.groups.length
    ? state.groups.map(x => `<label style="display:flex;gap:6px;align-items:center;font-size:12.5px">
        <input type="checkbox" class="sg" value="${esc(x.group_openid)}" style="width:auto" title="${esc(x.group_openid)}">
        <span>${esc(groupLabel(x))}</span></label>`).join("")
    : '<span class="hint" style="color:var(--muted);font-size:12px">暂无群</span>';
  loadSchedules();
}

export function toggleSchedForm() { $("#schedForm").classList.toggle("hide"); }

export async function createSchedule() {
  const body = { name: $("#sName").value.trim(), cron: $("#sCron").value.trim(),
    text: $("#sText").value.trim(), groups: $$(".sg:checked").map(x => x.value) };
  const j = await api("/panel/api/schedules", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("任务已创建", "ok"); $("#schedForm").classList.add("hide"); loadSchedules(); }
  else toast(j.error || "创建失败", "bad");
}

export async function loadSchedules() {
  const j = await api("/panel/api/schedules");
  const box = $("#schedBox");
  if (!box) return;
  const rows = j.ok ? j.data : [];
  if (!rows.length) { box.innerHTML = empty("还没有定时任务"); return; }
  box.innerHTML = `<table><thead><tr><th>名称</th><th style="width:120px">cron</th>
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
            <button class="btn sm bad" onclick="delSched(${r.id},this.dataset.name)" data-name="${esc(r.name)}">删除</button></td>
      </tr>`;
    }).join("")}
  </tbody></table>`;
}

export async function toggleSched(id, enabled) {
  const j = await api("/panel/api/schedules/toggle", { method: "POST", body: JSON.stringify({ id, enabled: !!enabled }) });
  if (j.ok) { toast("已更新", "ok"); loadSchedules(); } else toast(j.error || "失败", "bad");
}

export async function delSched(id, name) {
  if (!await confirmBox("删除任务", `确认删除「${name}」？`, true)) return;
  const j = await api("/panel/api/schedules/delete", { method: "POST", body: JSON.stringify({ id }) });
  if (j.ok) { toast("已删除", "ok"); loadSchedules(); } else toast(j.error || "失败", "bad");
}

/* ---------------- 动作 ---------------- */
