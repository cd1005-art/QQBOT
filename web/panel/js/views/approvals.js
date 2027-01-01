/* QQBOT 控制台模块：views/approvals（ES module，无构建） */
import { api, confirmBox, drawer, empty, esc, groupLabel, skeleton, splitList, state, toast, $ } from "../core.js?v=20270101f";

export async function viewApprovals() {
  $("#main").innerHTML = `<div class="topbar"><h1>审批策略</h1></div>${skeleton(4)}`;
  const [j, gj] = await Promise.all([
    api("/panel/api/join-strategies?limit=100"),
    api("/panel/api/groups"),
  ]);
  const groups = gj.ok ? (gj.data || []) : [];
  if (!j.ok) { $("#main").innerHTML = `${approvalsHead()}<div class="panel"><div class="panel-b"><div class="badge warn">${esc(j.error)}</div></div></div>`; return; }
  const d = j.data || {}, rows = d.strategies || [];

  $("#main").innerHTML = `${approvalsHead()}
    <div class="panel"><div class="panel-h">新建策略<span class="hint">白名单号码的入群申请自动审批通过；机器人需为群管理员</span></div>
      <div class="panel-b">
        <div class="row" style="flex-wrap:wrap;gap:10px">
          <label class="field grow" style="margin:0;min-width:280px"><span>关联群编号（多个用逗号/空格分隔）</span>
            <input id="stGroups" placeholder="可选当前群：${esc(state.group || "先从群管理复制群编号")}"></label>
          <label class="field" style="margin:0;min-width:180px"><span>备注</span><input id="stRemark" placeholder="例如：老成员拉群"></label>
          <label class="field" style="margin:0;min-width:190px"><span>过期时间（可选，RFC3339）</span><input id="stExpire" placeholder="留空 = 一年后过期"></label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;margin-top:18px">
            <input type="checkbox" id="stEnable" checked style="width:auto"> 创建后启用</label>
          <button class="btn pri" style="margin-top:18px" onclick="createStrategy()">创建</button>
        </div>
        ${groups.length ? `<div class="row mt8" style="gap:6px">
          <select id="stPick" style="width:auto;max-width:320px">
            ${groups.map(x => `<option value="${esc(x.group_openid)}"${x.group_openid === state.group ? " selected" : ""}>${esc(groupLabel(x))}</option>`).join("")}
          </select>
          <button class="btn sm" onclick="pickStrategyGroup()">+ 加入关联群</button>
          <span class="hint" style="color:var(--muted);font-size:12px">可多次点选，群编号会追加到上面的输入框</span>
        </div>` : `<div class="hint mt8" style="color:var(--muted);font-size:12px">还没有群数据，可先从「群管理」复制群编号粘贴到上方</div>`}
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
              <button class="btn sm" onclick="toggleStrategy(this.dataset.sid,${s.is_enable === "on"})" data-sid="${esc(s.strategy_id)}">${s.is_enable === "on" ? "停用" : "启用"}</button>
              <button class="btn sm" onclick="whitelistDrawer(this.dataset.sid,${s.whitelist_user_count ?? 0})" data-sid="${esc(s.strategy_id)}">白名单</button>
              <button class="btn sm" onclick="execStrategy(this.dataset.sid)" data-sid="${esc(s.strategy_id)}">执行扫描</button>
              <button class="btn sm bad" onclick="delStrategy(this.dataset.sid)" data-sid="${esc(s.strategy_id)}">删除</button>
            </td></tr>`).join("")}
        </tbody></table></div>` : `<div class="panel-b">${empty("还没有审批策略", "创建策略并配置白名单 QQ 号后，命中白名单的入群申请会被自动通过")}</div>`}
    </div>`;
}

export function approvalsHead() {
  return `<div class="topbar"><h1>审批策略</h1>
    <span class="badge info">入群自动审批</span><span class="sp"></span>
    <button class="btn sm" onclick="viewApprovals()">刷新</button></div>`;
}

export async function strategyAction(name, payload, label) {
  const j = await api(`/panel/api/join-strategies/${name}`, { method: "POST", body: JSON.stringify(payload) });
  if (j.ok) { toast(`${label}成功`, "ok"); viewApprovals(); }
  else toast(`${label}失败：${j.error}`, "bad");
  return j;
}

export function pickStrategyGroup() {
  const box = $("#stGroups"), pick = $("#stPick");
  if (!box || !pick || !pick.value) return;
  const cur = splitList(box.value);
  if (cur.includes(pick.value)) return toast("该群已在关联列表里", "");
  cur.push(pick.value);
  box.value = cur.join(", ");
}

export async function createStrategy() {
  const groups = splitList($("#stGroups").value);
  if (!groups.length) return toast("请至少填写一个群编号", "bad");
  const payload = { group_openids: groups, remark: $("#stRemark").value.trim(),
    is_enable: $("#stEnable").checked };
  const expire = $("#stExpire").value.trim();
  if (expire) payload.expire_at = expire;
  await strategyAction("create", payload, "创建策略");
}

export function toggleStrategy(sid, cur) {
  strategyAction("update", { strategy_id: sid, is_enable: !cur }, cur ? "停用策略" : "启用策略");
}

export async function delStrategy(sid) {
  if (!(await confirmBox("删除策略", `确认删除策略 ${sid}？不可恢复。`, true))) return;
  await strategyAction("delete", { strategy_id: sid }, "删除策略");
}

export async function execStrategy(sid) {
  if (!(await confirmBox("执行策略", "对关联的全部群发起全量扫描，命中白名单的入群申请自动审批通过（异步，约 10 分钟完成）。", true))) return;
  await strategyAction("execute", { strategy_id: sid }, "执行扫描");
}

export function whitelistDrawer(sid, count) {
  drawer(`白名单 · ${sid}`, `
    <p style="color:var(--sub);font-size:13px">当前白名单约 ${count} 个 QQ 号。每行或用逗号分隔，单次最多 10000 个。</p>
    <textarea id="wlText" rows="6" placeholder="123456789&#10;987654321" style="width:100%"></textarea>
    <div class="row mt8">
      <button class="btn pri" onclick="wlApply(this.dataset.sid,'add')" data-sid="${esc(sid)}">添加</button>
      <button class="btn bad" onclick="wlApply(this.dataset.sid,'del')" data-sid="${esc(sid)}">移除</button>
    </div>`);
}

export async function wlApply(sid, op) {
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
