/* QQBOT 控制台模块：views/panels（ES module，无构建） */
import { api, confirmBox, drawer, empty, esc, skeleton, splitList, state, toast, $ } from "../core.js?v=20270101f";

export const PANEL_SCOPES = [["group", "群聊"], ["c2c", "单聊"], ["channel", "文字子频道"], ["dm", "频道私信"]];

export async function viewPanels(scope = "group") {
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
          ${PANEL_SCOPES.map(([k, n]) => `<button class="btn sm ${k === scope ? "pri" : ""}" data-k="${k}" onclick="state.panelScope=this.dataset.k;viewPanels(this.dataset.k)">${n}</button>`).join("")}
          <span class="sp" style="flex:1"></span>
          <button class="btn pri sm" onclick="panelDrawer()">新建面板</button>
        </div>
        ${pj.ok ? "" : `<div class="mt8 badge warn">${esc(pj.error || "读取失败")}</div>`}
      </div>
      ${panels.length ? `<div class="flush"><table><thead><tr>
          <th style="width:190px">面板编号</th><th style="width:80px">场景</th><th style="width:90px">范围</th>
          <th>元素</th><th style="width:120px">备注</th><th style="width:180px">操作</th></tr></thead><tbody>
          ${panels.map(pl => `<tr>
            <td class="mono" style="font-size:11.5px">${esc(pl.panel_id || "-")}</td>
            <td>${esc(pl.scope || "-")}</td>
            <td><span class="badge ${pl.target_type === "specific" ? "warn" : "info"}">${pl.target_type === "specific" ? "指定" : "全局"}</span></td>
            <td style="font-size:12px;color:var(--sub)">${((pl.panel || {}).items || []).map(it => `<span class="badge">${esc(it.name || "")}</span>`).join(" ") || "-"}</td>
            <td style="color:var(--muted);font-size:12px">${esc((pl.panel || {}).remark || "-")}</td>
            <td><button class="btn sm" onclick="panelDrawer(${panels.indexOf(pl)})">编辑</button>
                <button class="btn sm" onclick="panelTargetDrawer(this.dataset.pid,this.dataset.scope)" data-pid="${esc(pl.panel_id || "")}" data-scope="${esc(pl.scope || "group")}">关联对象</button>
                <button class="btn sm bad" onclick="delPanel(this.dataset.pid)" data-pid="${esc(pl.panel_id || "")}">删除</button></td></tr>`).join("")}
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

export function panelDrawer(idxOrPl = null) {
  let pl = idxOrPl;
  if (typeof idxOrPl === "number") {
    // indexOf 失配返回 -1 时按无效下标处理，避免编辑动作退化成新建面板（S-5）
    if (idxOrPl < 0) return;
    pl = (state.panelData || [])[idxOrPl] || null;
  }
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
    <div class="row mt12"><button class="btn pri" onclick="savePanel(this.dataset.pid)" data-pid="${esc((pl || {}).panel_id || "")}">保存</button></div>`);
  if (!rows) addPanelRow();
}

export function addPanelRow() {
  const tb = $("#pdTable tbody");
  if (!tb) return;
  if (tb.querySelectorAll("tr").length >= 20) return toast("最多 20 个元素", "bad");
  tb.insertAdjacentHTML("beforeend", `<tr><td><input class="pd-name" placeholder="指令名"></td>
    <td><input class="pd-desc" placeholder="描述"></td>
    <td><select class="pd-type"><option value="command">指令</option><option value="link">链接</option></select></td>
    <td><input class="pd-link" placeholder="https://（仅链接）"></td></tr>`);
}

export async function savePanel(panelId) {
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

export async function delPanel(panelId) {
  if (!(await confirmBox("删除指令面板", `确认删除 ${panelId}？`, true))) return;
  const j = await api("/panel/api/panels/delete", { method: "POST", body: JSON.stringify({ panel_id: panelId }) });
  if (j.ok) { toast("已删除", "ok"); viewPanels(state.panelScope || "group"); }
  else toast("删除失败：" + j.error, "bad");
}

export function panelTargetDrawer(panelId, scope) {
  const key = scope === "c2c" ? "user_openids" : "group_openids";
  drawer(`关联对象 · ${panelId}`, `
    <p style="color:var(--sub);font-size:13px">仅 specific 模式可用。${scope === "c2c" ? "填用户编号" : "填群编号"}，多个用逗号或换行分隔，单次最多 20 个。</p>
    <textarea id="ptList" rows="4" style="width:100%" placeholder="${scope === "c2c" ? "输入用户编号" : "输入群编号"}"></textarea>
    <div class="row mt8">
      <button class="btn pri" onclick="panelTargetApply(this.dataset.pid,'add',this.dataset.key)" data-pid="${esc(panelId)}" data-key="${key}">添加</button>
      <button class="btn bad" onclick="panelTargetApply(this.dataset.pid,'del',this.dataset.key)" data-pid="${esc(panelId)}" data-key="${key}">移除</button>
    </div>`);
}

export async function panelTargetApply(panelId, op, key) {
  const raw = ($("#ptList") || {}).value || "";
  const ids = splitList(raw);
  if (!ids.length) return toast("请填写编号", "bad");
  const body = { panel_id: panelId, op, [key]: ids };
  const j = await api("/panel/api/panels/target", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) {
    const mask = document.querySelector(".drawer-mask");
    if (mask) document.body.removeChild(mask);
    toast(op === "add" ? "已添加关联对象" : "已移除关联对象", "ok");
  } else toast("操作失败：" + j.error, "bad");
}

export function menuDrawer() {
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

export function addMenuRow(it = null) {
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

export async function saveMenu() {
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
