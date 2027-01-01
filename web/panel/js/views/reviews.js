/* QQBOT 控制台模块：views/reviews（ES module，无构建） */
import { api, confirmBox, empty, esc, groupLabel, state, toast, ts, who, $ } from "../core.js?v=20270101f";

export const REVIEW_PRESETS = [[10, "10 分钟"], [60, "1 小时"], [1440, "1 天"], [10080, "7 天"]];
export const RV_TABS = [["pending", "待复核"], ["all", "全部告警"], ["appeals", "申诉"]];

const AUTO_DONE_LABEL = {
  "vision-recall": "已自动撤回",
  "vision-mute": "已自动禁言",
  "vision-recall_mute": "已自动撤回+禁言",
  // scope=all 还会返回这三类非图片告警，文案与处置表（groups.js）跨页一致（r2-A1）
  manual: "人工标记待审",
  report: "群内举报",
  appeal: "提交申诉",
};

export function reviewNoteLabel(note) {
  const n = String(note || "");
  if (!n) return "已复核";
  if (n === "ignore") return "已忽略";
  if (n === "recall") return "已撤回";
  if (n.startsWith("mute:")) return `已禁言 ${n.slice(5)} 分钟`;
  return n;
}

export async function viewReviews() {
  if (state.rvScope !== "all" && state.rvScope !== "appeals") state.rvScope = "pending";
  $("#main").innerHTML = `<div class="topbar"><h1>待复核</h1><span class="sp"></span>
      <span class="meta">图片审核告警 · 人工标记 · 成员举报 · 处罚申诉</span>
      <button class="btn sm" onclick="loadReviews()">刷新</button></div>
    <div class="panel" id="rvTabs">
      <div class="tabs">${RV_TABS.map(([k, n]) => `<button data-rv="${k}" class="${state.rvScope === k ? "on" : ""}" onclick="setReviewScope(this.dataset.rv)">${n}</button>`).join("")}</div>
    </div>
    <div class="panel"><div class="flush" id="rvBox"></div></div>`;
  loadReviews();
  refreshAppealBadgeCount();
}

export async function refreshAppealBadgeCount() {
  try {
    const j = await api("/panel/api/appeals?limit=1&status=open");
    if (j.ok) refreshAppealBadge(Number(j.open_count) || 0);
  } catch (e) { /* 徽标失败不影响主流程 */ }
}

export function setReviewScope(scope) {
  state.rvScope = scope === "all" ? "all" : (scope === "appeals" ? "appeals" : "pending");
  document.querySelectorAll("#rvTabs [data-rv]").forEach(b => b.classList.toggle("on", b.dataset.rv === state.rvScope));
  loadReviews();
}

export function refreshAppealBadge(n) {
  const btn = document.querySelector('#rvTabs [data-rv="appeals"]');
  if (!btn) return;
  btn.textContent = n > 0 ? `申诉 (${n})` : "申诉";
  btn.classList.toggle("badge-on", n > 0);
}

export async function loadReviews() {
  const box = $("#rvBox");
  if (!box) return;
  if (state.rvScope === "appeals") { loadAppeals(); return; }
  const scope = state.rvScope === "all" ? "all" : "pending";
  box.innerHTML = `<div class="panel-b" style="color:var(--muted);font-size:12.5px">加载中…</div>`;
  const j = await api(`/panel/api/reviews?limit=100&scope=${scope}`);
  if (!j.ok) { box.innerHTML = empty("读取失败", j.error || "接口错误"); return; }
  const rows = j.data || [];
  if (!rows.length) {
    box.innerHTML = scope === "all"
      ? empty("暂无图片审核告警", "图片审核命中违规后会在这里留档，包含自动处置与待复核告警")
      : empty("没有待复核的告警", "图片审核「只提示」的告警、群消息「标记待审」与群内「/举报」都会进入这里等待人工处理");
    return;
  }
  box.innerHTML = `<table><thead><tr>
      <th style="width:100px">时间</th><th style="width:170px">群</th><th style="width:160px">成员</th>
      <th>告警说明</th><th style="width:200px">消息状态</th><th style="width:150px">处理状态</th>
      <th style="width:210px">复核操作</th></tr></thead><tbody>
    ${rows.map(r => {
      const recalled = !!r.message_recalled;
      const snippet = (r.message_content || "").slice(0, 60);
      const isManual = r.action === "manual";
      const isReport = r.action === "report";
      const isPending = r.action === "vision-none" || isManual || isReport;
      const needReview = isPending && !r.reviewed;
      const tag = isReport ? ' <span class="badge info">成员举报</span>'
        : (isManual ? ' <span class="badge info">人工标记</span>' : "");
      const status = needReview
        ? `<span class="badge warn">待复核</span>${tag}`
        : (isPending ? `<span class="badge info">${esc(reviewNoteLabel(r.review_note))}</span>`
                     : `<span class="badge ok">${esc(AUTO_DONE_LABEL[r.action] || r.action)}</span>`);
      const ops = needReview
        ? `${r.message_id && !recalled ? `<button class="btn sm bad" onclick="reviewRecall(${r.id})">撤回</button>` : ""}
           ${r.member_openid ? `<button class="btn sm" onclick="askReviewMute(${r.id})">禁言</button>` : ""}
           <button class="btn sm" onclick="reviewIgnore(${r.id})">忽略</button>`
        : '<span style="color:var(--muted);font-size:12px">—</span>';
      return `<tr>
        <td style="color:var(--muted)">${ts(r.created_at)}</td>
        <td title="${esc(r.group_openid || "")}">${esc(groupLabel({ title: r.group_title, group_openid: r.group_openid || "" }))}</td>
        <td>${who(r.nickname, r.member_openid || "")}</td>
        <td style="font-size:12.5px">${esc((r.result || "").slice(0, 120))}</td>
        <td style="font-size:12px">${recalled ? '<span class="badge warn">已撤回</span>' : '<span class="badge ok">消息仍在</span>'}
          <div class="mono" style="color:var(--muted);font-size:11px;margin-top:3px">${esc(r.message_id || "-")}</div>
          ${snippet ? `<div style="color:var(--muted);font-size:11.5px;margin-top:2px">${esc(snippet)}</div>` : ""}</td>
        <td>${status}</td>
        <td>${ops}</td></tr>`;
    }).join("")}
  </tbody></table>`;
}

export async function reviewRecall(id) {
  const ok = await confirmBox("确认撤回该消息", "将立即撤回这条消息，并把告警标记为已复核。", true);
  if (!ok) return;
  const j = await api("/panel/api/reviews/handle", { method: "POST", body: JSON.stringify({ id, op: "recall" }) });
  if (j.ok) { toast("已撤回并标记复核", "ok"); loadReviews(); }
  else toast("撤回失败：" + j.error, "bad");
}

export async function reviewIgnore(id) {
  const ok = await confirmBox("忽略该告警", "仅标记为已复核，不对消息和成员做任何操作。", false);
  if (!ok) return;
  const j = await api("/panel/api/reviews/handle", { method: "POST", body: JSON.stringify({ id, op: "ignore" }) });
  if (j.ok) { toast("已忽略", "ok"); loadReviews(); }
  else toast("操作失败：" + j.error, "bad");
}

export function askReviewMute(id) {
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal">
    <h3>禁言并标记复核</h3>
    <p>禁言时长 1 ~ 43200 分钟（最长 30 天）。禁言到期后由调度器自动解禁。</p>
    <label class="field"><span>禁言时长（分钟）</span>
      <input id="rvMuteMin" type="number" min="1" max="43200" step="1" value="10"></label>
    <div class="row" style="gap:6px;margin-bottom:14px">
      ${REVIEW_PRESETS.map(([m, n]) => `<button type="button" class="btn sm" data-min="${m}">${n}</button>`).join("")}
    </div>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost" data-x="0">取消</button>
      <button class="btn pri" data-x="1">确认禁言</button>
    </div></div>`;
  const input = mask.querySelector("#rvMuteMin");
  const close = () => { if (mask.parentNode) document.body.removeChild(mask); };
  const submit = async () => {
    const n = parseInt(input.value, 10);
    if (!n || n < 1 || n > 43200) { toast("时长无效（1 ~ 43200 分钟）", "bad"); input.focus(); return; }
    close();
    const j = await api("/panel/api/reviews/handle", {
      method: "POST", body: JSON.stringify({ id, op: "mute", minutes: n }) });
    if (j.ok) { toast(`已禁言 ${n} 分钟并标记复核`, "ok"); loadReviews(); }
    else toast("禁言失败：" + j.error, "bad");
  };
  mask.addEventListener("click", e => {
    const p = e.target.closest("[data-min]");
    if (p) { input.value = p.dataset.min; input.focus(); return; }
    const b = e.target.closest("[data-x]");
    if (b) { if (b.dataset.x === "1") submit(); else close(); return; }
    if (e.target === mask) close();
  });
  input.addEventListener("keydown", e => { if (e.key === "Enter") submit(); });
  document.body.appendChild(mask);
  input.focus();
  input.select();
}

// ---------------- 申诉审批 ----------------

const APPEAL_STATUS = {
  open: '<span class="badge warn">待处理</span>',
  accepted: '<span class="badge ok">已通过</span>',
  rejected: '<span class="badge info">已驳回</span>',
  ignored: '<span class="badge info">已忽略</span>',
};

export function appealActionLabel(action) {
  const a = String(action || "");
  if (!a) return "-";
  if (a === "blacklist-add") return "拉黑";
  if (a.includes("recall_mute") || a === "vision-recall_mute") return "撤回+禁言";
  if (a.includes("mute")) return "禁言";
  if (a.includes("recall")) return "撤回";
  if (a.includes("kick")) return "移出成员";
  if (a.includes("warn")) return "警告";
  return "其他处罚";
}

export async function loadAppeals() {
  const box = $("#rvBox");
  if (!box) return;
  box.innerHTML = `<div class="panel-b" style="color:var(--muted);font-size:12.5px">加载中…</div>`;
  const j = await api("/panel/api/appeals?limit=100&status=all");
  if (!j.ok) { box.innerHTML = empty("读取失败", j.error || "接口错误"); return; }
  refreshAppealBadge(Number(j.open_count) || 0);
  const rows = j.data || [];
  if (!rows.length) {
    box.innerHTML = j.enabled === false
      ? empty("处罚申诉未启用", "该功能当前未开放，群内 /申诉 不会响应；启用后管理员可在此审批成员申诉")
      : empty("暂无申诉", "被处罚的成员在群里 @机器人 发送「/申诉 理由」后会出现在这里，通过即自动撤销原处罚");
    return;
  }
  box.innerHTML = `<table><thead><tr>
      <th style="width:100px">时间</th><th style="width:150px">群</th><th style="width:150px">成员</th>
      <th>申诉理由</th><th style="width:190px">原处罚</th><th style="width:130px">状态</th>
      <th style="width:220px">处理</th></tr></thead><tbody>
    ${rows.map(r => {
      const open = r.status === "open";
      const note = r.note ? `<div style="color:var(--muted);font-size:11.5px;margin-top:3px">结论：${esc(r.note)}</div>` : "";
      const res = r.result && r.status === "accepted"
        ? `<div style="color:var(--muted);font-size:11.5px;margin-top:3px">${esc(String(r.result).slice(0, 80))}</div>` : "";
      const ops = open
        ? `<button class="btn sm pri" onclick="appealAccept(${r.id})">通过并撤销</button>
           <button class="btn sm" onclick="appealReject(${r.id})">驳回</button>
           <button class="btn sm" onclick="appealIgnore(${r.id})">忽略</button>`
        : '<span style="color:var(--muted);font-size:12px">—</span>';
      return `<tr>
        <td style="color:var(--muted)">${ts(r.created_at)}</td>
        <td title="${esc(r.group_openid || "")}">${esc(groupLabel({ title: r.group_title, group_openid: r.group_openid || "" }))}</td>
        <td>${who(r.nickname, r.member_openid || "")}</td>
        <td style="font-size:12.5px">${esc(r.reason || "")}${note}${res}</td>
        <td style="font-size:12px">${esc(appealActionLabel(r.disposal_action || r.action))}
          <div class="mono" style="color:var(--muted);font-size:11px;margin-top:3px">处置 #${esc(String(r.disposal_id || ""))} · ${ts(r.disposal_at)}</div></td>
        <td>${APPEAL_STATUS[r.status] || esc(r.status || "")}</td>
        <td>${ops}</td></tr>`;
    }).join("")}
  </tbody></table>`;
}

export async function appealAccept(id) {
  const ok = await confirmBox("通过该申诉并撤销处罚",
    "将通过并自动撤销原处罚：禁言会被解禁、拉黑会被移出黑名单、撤回类只能标记误判、移出成员无法恢复。操作不可撤销。",
    true);
  if (!ok) return;
  const j = await api("/panel/api/appeals/handle", { method: "POST", body: JSON.stringify({ id, op: "accept" }) });
  if (j.ok) {
    const d = j.data || {};
    if (d.status === "accepted") {
      const irreversible = (d.done || []).some(x => /不可恢复/.test(String(x)));
      toast(irreversible ? "申诉已通过，已标记误判（该类处罚无法恢复）" : "申诉已通过，处罚已撤销", "ok");
    } else toast("撤销未完成：" + ((d.failed || []).join("；") || "请检查平台权限后重试"), "bad");
    loadAppeals();
  } else toast("操作失败：" + j.error, "bad");
}

export function appealReject(id) {
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal">
    <h3>驳回申诉</h3>
    <p>驳回理由会同步回执给当事人，必填，最多 200 字。</p>
    <label class="field"><span>驳回理由</span>
      <input id="apNote" maxlength="200" data-hint="例如：该消息确实包含广告链接"></label>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost" data-x="0">取消</button>
      <button class="btn pri" data-x="1">确认驳回</button>
    </div></div>`;
  const input = mask.querySelector("#apNote");
  const close = () => { if (mask.parentNode) document.body.removeChild(mask); };
  const submit = async () => {
    const note = input.value.trim();
    if (!note) { toast("请填写驳回理由", "bad"); input.focus(); return; }
    close();
    const j = await api("/panel/api/appeals/handle", { method: "POST", body: JSON.stringify({ id, op: "reject", note }) });
    if (j.ok) { toast("已驳回", "ok"); loadAppeals(); }
    else toast("操作失败：" + j.error, "bad");
  };
  mask.addEventListener("click", e => {
    const b = e.target.closest("[data-x]");
    if (b) { if (b.dataset.x === "1") submit(); else close(); return; }
    if (e.target === mask) close();
  });
  input.addEventListener("keydown", e => { if (e.key === "Enter") submit(); });
  document.body.appendChild(mask);
  input.focus();
}

export async function appealIgnore(id) {
  const ok = await confirmBox("忽略该申诉", "仅标记为已忽略，不撤销任何处罚。", false);
  if (!ok) return;
  const j = await api("/panel/api/appeals/handle", { method: "POST", body: JSON.stringify({ id, op: "ignore" }) });
  if (j.ok) { toast("已忽略", "ok"); loadAppeals(); }
  else toast("操作失败：" + j.error, "bad");
}

export async function appealRejectQuick(id) { appealReject(id); }
