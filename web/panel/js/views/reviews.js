/* QQBOT 控制台模块：views/reviews（ES module，无构建） */
import { api, confirmBox, empty, esc, groupLabel, state, toast, ts, who, $ } from "../core.js?v=20261226u";

export const REVIEW_PRESETS = [[10, "10 分钟"], [60, "1 小时"], [1440, "1 天"], [10080, "7 天"]];
export const RV_TABS = [["pending", "待复核"], ["all", "全部告警"]];

const AUTO_DONE_LABEL = {
  "vision-recall": "已自动撤回",
  "vision-mute": "已自动禁言",
  "vision-recall_mute": "已自动撤回+禁言",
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
  if (state.rvScope !== "all") state.rvScope = "pending";
  $("#main").innerHTML = `<div class="topbar"><h1>待复核</h1><span class="sp"></span>
      <span class="meta">图片审核告警 · 由人工决定撤回 / 禁言 / 忽略</span>
      <button class="btn sm" onclick="loadReviews()">刷新</button></div>
    <div class="panel" id="rvTabs">
      <div class="tabs">${RV_TABS.map(([k, n]) => `<button data-rv="${k}" class="${state.rvScope === k ? "on" : ""}" onclick="setReviewScope('${k}')">${n}</button>`).join("")}</div>
    </div>
    <div class="panel"><div class="flush" id="rvBox"></div></div>`;
  loadReviews();
}

export function setReviewScope(scope) {
  state.rvScope = scope === "all" ? "all" : "pending";
  document.querySelectorAll("#rvTabs [data-rv]").forEach(b => b.classList.toggle("on", b.dataset.rv === state.rvScope));
  loadReviews();
}

export async function loadReviews() {
  const box = $("#rvBox");
  if (!box) return;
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
