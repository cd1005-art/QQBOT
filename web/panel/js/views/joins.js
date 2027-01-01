/* QQBOT 控制台模块：views/joins（ES module，无构建） */
import { api, confirmBox, empty, esc, skeleton, state, toast, who, $ } from "../core.js?v=20270101f";

export const SRC_LABEL = { self_apply: "主动申请", invited: "被邀请" };

export const APPROVAL_KEYWORDS = ["广告", "引流", "兼职", "刷单", "福利", "秒杀", "代开", "VX", "vx", "微信", "QQ号", "http"];

export function joinReasonText(r) {
  const v = r.verify_info || {};
  const parts = [];
  if (v.verify_message) parts.push(v.verify_message);
  (v.review_qa_list || []).forEach(q => parts.push(`${q.question}：${q.answer}`));
  return parts.join("；");
}

export function joinSuspicious(r) {
  const text = joinReasonText(r);
  const hit = APPROVAL_KEYWORDS.filter(k => (text + " " + (r.username || "")).includes(k));
  if (r.bot) hit.push("机器人账号");
  return hit;
}

export function pendingJoinRows() {
  return Array.from(document.querySelectorAll("#joinTable tbody tr:not(.hidden-row)"));
}

export function updateJoinSelection() {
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

export function selectAllJoins(checked) {
  pendingJoinRows().forEach(tr => { const c = tr.querySelector(".join-chk"); if (c) c.checked = checked; });
  updateJoinSelection();
}

export function filterJoins() {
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

export async function groupJoins(g, cursor = "", append = false) {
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
      ? `<button class="btn sm" onclick="groupJoins(state.group,this.dataset.cursor,true)" data-cursor="${esc(d.next_cursor)}">下一页</button>` : "";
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
        <input id="joinSearch" class="grow" placeholder="按昵称 / 成员编号 / 申请信息过滤" oninput="filterJoins()">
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
      ? `<button class="btn sm" onclick="groupJoins(state.group,this.dataset.cursor,true)" data-cursor="${esc(d.next_cursor)}">下一页</button>` : ""}</div>`;
  filterJoins();
}

export function joinRowsHtml(rows) {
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
      <td><button class="btn sm pri" onclick="approveJoin(this.dataset.member,'approve',this.dataset.req || '')" data-member="${esc(r.member_openid)}" data-req="${esc(r.join_request_id || "")}">通过</button>
          <button class="btn sm bad" onclick="approveJoin(this.dataset.member,'decline',this.dataset.req || '')" data-member="${esc(r.member_openid)}" data-req="${esc(r.join_request_id || "")}">拒绝</button></td></tr>`;
  }).join("");
}

export function declineExtras() {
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

export async function approveJoin(member, op, joinRequestId) {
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

export async function batchApproveJoins(op) {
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
