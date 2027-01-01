/* QQBOT 控制台模块：views/sharedlists（ES module，无构建） */
import { api, empty, esc, skeleton, toast, ts, $ } from "../core.js?v=20270101f";

export async function viewSharedLists() {
  $("#main").innerHTML = `<div class="topbar"><h1>共享名单</h1><span class="sp"></span>
      <span class="meta" id="slMeta"></span>
      <button class="btn sm" onclick="loadSharedLists()">刷新</button></div>
    <div class="panel">
      <div class="panel-b">
        <div class="row" style="gap:8px;flex-wrap:wrap">
          <select id="slKind" style="width:150px">
            <option value="blacklist">共享黑名单</option>
            <option value="whitelist">白名单豁免</option></select>
          <select id="slGroup" class="grow"><option value="">全部群（所有群生效）</option></select>
          <input id="slMember" class="grow" placeholder="成员编号">
          <input id="slNote" style="width:180px" placeholder="备注（可选）">
          <button class="btn pri" onclick="addSharedList()">添加</button>
        </div>
        <div class="hint mt8" style="color:var(--muted);font-size:12px">
          共享黑名单：命中成员的入群申请自动拒绝，若已在群内则进群即移出，且跳过规则与欢迎。
          白名单豁免：跳过入群验证、规则处置与入群审批（直接通过）。留空群编号表示对所有群生效。</div>
      </div>
      <div class="panel-b" id="slBox" style="border-top:1px solid var(--line)">${skeleton(3)}</div>
    </div>`;
  loadSharedLists();
  loadSlGroups();
}

export async function loadSlGroups() {
  const sel = $("#slGroup");
  if (!sel) return;
  const j = await api("/panel/api/groups").catch(() => ({ ok: false }));
  const groups = (j.ok && j.data) || [];
  sel.innerHTML = `<option value="">全部群（所有群生效）</option>` + groups.map(g =>
    `<option value="${esc(g.group_openid)}">${esc(g.title || g.group_openid)}</option>`).join("");
}

export async function loadSharedLists() {
  const box = $("#slBox");
  if (!box) return;
  const j = await api("/panel/api/shared-lists");
  if (!j.ok) { box.innerHTML = empty("读取失败", j.error || "接口错误"); return; }
  const rows = j.data || [];
  if ($("#slMeta")) $("#slMeta").textContent = `共 ${rows.length} 条`;
  if (!rows.length) { box.innerHTML = empty("暂无共享名单", "可在上方添加成员，或从群黑名单页一键加入"); return; }
  box.innerHTML = `<table><thead><tr>
      <th style="width:110px">类型</th><th style="width:180px">生效范围</th>
      <th>成员编号</th><th>备注</th><th style="width:150px">添加时间</th><th style="width:80px">操作</th>
    </tr></thead><tbody>
    ${rows.map(r => `<tr>
      <td><span class="badge ${r.kind === "blacklist" ? "bad" : "ok"}">${r.kind === "blacklist" ? "黑名单" : "白名单"}</span></td>
      <td style="font-size:12px">${r.group_openid ? esc(r.group_name || r.group_openid) : '<span class="badge info">全部群</span>'}</td>
      <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(r.member_openid)}</td>
      <td style="font-size:12px;color:var(--muted)">${esc(r.note || "-")}</td>
      <td style="font-size:12px;color:var(--muted)">${ts(r.created_at)}</td>
      <td><button class="btn sm bad" data-kind="${esc(r.kind)}" data-group="${esc(r.group_openid || "")}" data-member="${esc(r.member_openid)}" onclick="delSharedList(this.dataset.kind,this.dataset.group,this.dataset.member)">移除</button></td>
    </tr>`).join("")}</tbody></table>`;
}

export async function addSharedList() {
  const kind = ($("#slKind") || {}).value || "blacklist";
  const group = (($("#slGroup") || {}).value || "").trim();
  const member = (($("#slMember") || {}).value || "").trim();
  const note = (($("#slNote") || {}).value || "").trim();
  if (!member) { toast("请填写成员编号", "warn"); return; }
  const j = await api("/panel/api/shared-lists/add", {
    method: "POST", body: JSON.stringify({ kind, group, member, note }),
  });
  if (!j.ok) { toast(j.error || "添加失败", "bad"); return; }
  toast("已添加", "ok");
  if ($("#slMember")) $("#slMember").value = "";
  loadSharedLists();
}

export async function delSharedList(kind, group, member) {
  const j = await api("/panel/api/shared-lists/del", {
    method: "POST", body: JSON.stringify({ kind, group, member }),
  });
  if (!j.ok) { toast(j.error || "移除失败", "bad"); return; }
  toast("已移除", "ok");
  loadSharedLists();
}
