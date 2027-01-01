/* QQBOT 控制台模块：views/groups（ES module，无构建） */
import { ago, api, card, confirmBox, drawer, empty, esc, groupLabel, groupName, lineChart, skeleton, splitList, state, toast, ts, who, $, $$ } from "../core.js?v=20270101f";
import { groupJoins } from "./joins.js?v=20270101f";

// 处置动作中文映射：与审计页口径统一，未知动作回落原串
const DISPOSAL_ACTION_TEXT = {
  recall: "撤回", mute: "禁言", recall_mute: "撤回+禁言", reply: "回复", recall_reply: "撤回+回复",
  warn: "警告", recall_warn: "撤回+警告", "warn-mute": "警告后禁言", "warn-kick": "警告后移出",
  report: "群内举报", "blacklist-add": "拉黑", "blacklist-del": "移出黑名单", mute_all: "全员禁言",
  manual: "人工标记待审", appeal: "提交申诉",
};
const DISPOSAL_PREFIX = { vision: "图片审核", textai: "文本审核", batchaudit: "批量审核", flood: "刷屏检测" };
const DISPOSAL_SUFFIX = { recall: "撤回", mute: "禁言", recall_mute: "撤回+禁言", warn: "警告",
  recall_warn: "撤回+警告", none: "仅提示", record: "仅记录", only: "仅提示" };

export function disposalAction(a) {
  const key = String(a || "");
  if (DISPOSAL_ACTION_TEXT[key]) return DISPOSAL_ACTION_TEXT[key];
  const i = key.indexOf("-");
  if (i > 0) {
    const p = DISPOSAL_PREFIX[key.slice(0, i)], s = DISPOSAL_SUFFIX[key.slice(i + 1)];
    if (p && s) return `${p} · ${s}`;
  }
  return key;
}

export async function viewGroups() {
  $("#main").innerHTML = `<div class="topbar"><h1>群管理</h1></div>${skeleton(5)}`;
  const j = await api("/panel/api/groups");
  state.groups = j.ok ? j.data : [];
  if (!state.groups.length) {
    $("#main").innerHTML = `<div class="topbar"><h1>群管理</h1></div>
      <div class="panel">${empty("还没有群记录", "机器人加入群后，群里任意一条消息即可自动记录该群")}</div>`;
    return;
  }
  if (!state.group || !state.groups.some(g => g.group_openid === state.group)) state.group = state.groups[0].group_openid;
  $("#main").innerHTML = `
    <div class="topbar"><h1>群管理</h1><span class="sp"></span>
      <select id="gsel" style="width:auto;min-width:280px" onchange="state.group=this.value;state.gtab='overview';loadGroup();if($('#gidHint'))$('#gidHint').textContent=this.value">
        ${state.groups.map(g => `<option value="${esc(g.group_openid)}" title="${esc(g.group_openid)}" ${g.group_openid === state.group ? "selected" : ""}>${esc(groupLabel(g))}　成员 ${g.members} · 消息 ${g.messages}</option>`).join("")}
      </select>
      <button class="btn sm" onclick="batchRulesDialog()">批量自动处置</button>
      <button class="btn sm" onclick="broadcastDialog()">批量发送</button>
      <button class="btn sm" onclick="loadGroup()">刷新</button>
      <span class="meta mono" id="gidHint" style="color:var(--muted);font-size:11.5px"></span>
    </div>
    <div id="gtabs" class="panel" style="margin-bottom:16px">
      <div class="tabs">
        ${GROUP_TABS.map(([k, n]) => `<button data-tab="${k}" class="${state.gtab === k ? "on" : ""}" onclick="state.gtab=this.dataset.tab;loadGroup()">${n}</button>`).join("")}
      </div>
      <div id="gbody">${skeleton(4)}</div>
    </div>`;
  $("#gidHint").textContent = state.group ? state.group : "";
  loadGroup();
}

export const GROUP_TABS = [["overview", "概览"], ["members", "成员"], ["messages", "消息"],
  ["insights", "数据"], ["joins", "入群申请"], ["policy", "策略"], ["announces", "公告"], ["blacklist", "黑名单"], ["disposal", "处置"]];

export const PERM_LABEL = { remove_member: "移出成员", recall_others_message: "撤回他人消息", at_all_members: "@全体成员" };

export const ROLE_LABEL = { member: "普通成员", admin: "管理员", owner: "群主" };

export const SCOPE_LABEL = { all: "全部消息", only_mention: "仅 @", mention_and_context: "@ 及上下文" };

export async function loadGroup() {
  const g = state.group;
  const hint = document.getElementById("gidHint");
  if (hint) hint.textContent = g || "";
  $("#gtabs .tabs").innerHTML = GROUP_TABS
    .map(([k, n]) => `<button data-tab="${k}" class="${state.gtab === k ? "on" : ""}" onclick="state.gtab=this.dataset.tab;loadGroup()">${n}</button>`).join("");
  $("#gbody").innerHTML = skeleton(4);
  if (state.gtab === "overview") return groupOverview(g);
  if (state.gtab === "members") return groupMembers(g);
  if (state.gtab === "messages") return groupMessages(g);
  if (state.gtab === "insights") return groupInsights(g);
  if (state.gtab === "joins") return groupJoins(g);
  if (state.gtab === "policy") return groupPolicy(g);
  if (state.gtab === "announces") return groupAnnounces(g);
  if (state.gtab === "blacklist") return groupBlacklist(g);
  if (state.gtab === "disposal") return groupDisposal(g);
}

/* ---------------- 数据看板：发言榜 / 词云 / 签到打卡 ---------------- */

export const INSIGHT_DAYS = [1, 7, 30];

export async function groupInsights(g) {
  const box = $("#gbody");
  if (!box) return;
  const days = Number(state.insightDays || 7);
  const j = await api(`/panel/api/groups/${g}/insights?days=${days}&limit=10`);
  if (!box.isConnected) return;
  const head = `<div class="panel-b">
      <div class="row" style="gap:8px;flex-wrap:wrap">
        <b style="font-size:13px">统计窗口</b>
        ${INSIGHT_DAYS.map(d => `<button class="btn sm ${d === days ? "pri" : ""}"
          onclick="state.insightDays=${d};loadGroup()">${d === 1 ? "今天" : `近 ${d} 天`}</button>`).join("")}
        <span class="sp" style="flex:1"></span>
        <span class="hint" style="color:var(--muted);font-size:12px">发言榜与词云来自本地已落库的群消息，未撤回消息才计入</span>
      </div>
    </div>`;
  if (!j.ok) { box.innerHTML = head + `<div class="panel-b"><div class="badge warn">${esc(j.error)}</div></div>`; return; }
  const d = j.data || {};
  const top = d.top || [], words = d.words || [];
  const ck = d.checkin || {}, stats = ck.stats || {}, rank = ck.rank || [];
  const maxWord = words.length ? words[0].n : 1;
  const maxTop = top.length ? top[0].n : 1;
  box.innerHTML = head + `
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">发言榜（近 ${days === 1 ? "24 小时" : days + " 天"}）</b>
      ${top.length ? `<div class="flush mt8"><table><thead><tr>
          <th style="width:60px">排名</th><th>成员</th><th style="width:120px">发言</th></tr></thead><tbody>
        ${top.map((r, i) => `<tr>
          <td>${i + 1}</td>
          <td>${who(r.nickname, r.member_openid)}</td>
          <td><div class="row" style="gap:6px;align-items:center">
            <div style="flex:1;height:6px;border-radius:3px;background:var(--panel2);overflow:hidden">
              <div style="height:100%;width:${Math.round((r.n / maxTop) * 100)}%;background:var(--accent, #4f8cff)"></div></div>
            <span class="num" style="font-size:12px">${r.n}</span></div></td></tr>`).join("")}
      </tbody></table></div>` : empty("该时间窗内没有发言")}
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">词云（高频词 TOP ${words.length}）</b>
      ${words.length ? `<div class="mt8" style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;line-height:1.4">
        ${words.map(w => {
          const size = 12 + Math.round((w.n / maxWord) * 14);
          const op = 0.55 + (w.n / maxWord) * 0.45;
          return `<span title="${esc(w.word)} × ${w.n}" style="font-size:${size}px;opacity:${op.toFixed(2)};color:var(--fg, inherit)">${esc(w.word)}</span>`;
        }).join("")}</div>` : empty("该时间窗内暂无可统计的词", "消息量较少时词频 <2 不展示")}
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">签到打卡</b>
      <div class="row mt8" style="gap:8px;flex-wrap:wrap">
        <span class="badge ok">今日签到 ${stats.today ?? 0} 人</span>
        <span class="badge info">累计签到 ${stats.total ?? 0} 次</span>
        <span class="badge">参与成员 ${stats.members ?? 0} 人</span>
        ${stats.best_streak ? `<span class="badge">最长连续 ${stats.best_streak} 天（${esc(who("", stats.best_member))}）</span>` : ""}
      </div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">群友在群里发送「签到」或「打卡」即可参与；当天重复签到不重复计分，连续签到每次得分递增（第 N 天得 min(N,7) 分）。</div>
      ${rank.length ? `<div class="flush mt8"><table><thead><tr>
          <th style="width:60px">排名</th><th>成员</th><th style="width:90px">累计天数</th>
          <th style="width:90px">连续天数</th><th style="width:90px">总积分</th></tr></thead><tbody>
        ${rank.map((r, i) => `<tr><td>${i + 1}</td><td>${who(r.nickname, r.member_openid)}</td>
          <td class="num">${r.days}</td><td class="num">${r.best_streak}</td><td class="num">${r.points}</td></tr>`).join("")}
      </tbody></table></div>` : empty("还没有人签到")}
    </div>`;
}

export async function groupOverview(g) {
  const [j, setting, me, qj] = await Promise.all([
    api(`/panel/api/groups/${g}/stats`),
    api(`/panel/api/groups/${g}/setting`),
    api("/panel/api/me"),
    api(`/panel/api/groups/${g}/quota`),
  ]);
  const locked = me.ok ? !!me.data.dry_run : true;
  const d = j.ok ? j.data : {};
  const autoOn = setting.ok ? !!setting.data.auto_rules : true;
  const q = qj.ok ? qj.data : null;
  const info = d.info || {};
  const snap = d.snapshot || {};
  const st = (d.state && Object.keys(d.state).length) ? { ...snap, ...d.state } : snap;
  const perms = st.admin_permissions || [];
  const gbody = $("#gbody");
  if (!gbody) return;  // 异步返回时用户可能已切走页面
  gbody.innerHTML = `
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
      ${info.owner_openid ? `<div class="hint mt8" style="color:var(--muted);font-size:11.5px">群主编号：<span class="mono">${esc(info.owner_openid)}</span>${info.owner_union_openid ? ` · 统一编号：<span class="mono">${esc(info.owner_union_openid)}</span>` : ""}</div>` : ""}
      <div class="mt12 row" style="border-top:1px solid var(--line);padding-top:12px">
        <span style="font-size:12.5px;color:var(--sub)">自动处置规则</span>
        <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-size:12.5px">
          <input type="checkbox" id="autoRules" style="width:auto" onchange="toggleGroupRules(this.checked)">
          对本群生效</label>
        <span class="hint" style="color:var(--muted);font-size:12px" id="autoRulesHint"></span>
      </div>
      <div class="mt12 row">
        <span style="font-size:12.5px;color:var(--sub)">群备注 / 标签</span>
        <input id="gNote" class="grow" style="max-width:320px" maxlength="100" value="${esc((setting.ok && setting.data.note) || "")}" placeholder="例如：主力群、测试群">
        <button class="btn sm" onclick="saveGroupNote()">保存备注</button>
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
        <button class="btn" onclick="act('at-all',{text:$('#sendText').value})" ${q && !q.at_all_left ? 'disabled title="今日 @全体 次数已用完（每群每天 1 次）"' : ""}>发 @全体</button>
        <button class="btn bad" onclick="act('recall',{})">撤回最近一条</button>
        <button class="btn" onclick="act('mute-all',{enable:true})">全员禁言</button>
        <button class="btn" onclick="act('mute-all',{enable:false})">解除全员</button>
      </div>
      ${q ? `<div class="row mt12" style="gap:8px;align-items:center;border-top:1px solid var(--line);padding-top:10px">
        <span class="badge ${q.at_all_left ? "ok" : "warn"}" title="${q.at_all_last ? "最近使用：" + ts(q.at_all_last) : "今日尚未使用"}">@全体 今日${q.at_all_left ? `可用（剩余 ${q.at_all_left}/${q.at_all_limit}）` : "已用完（1/1）"}</span>
        <span class="badge info" title="面板发送 ${q.send_today} + 定时任务 ${q.schedule_today} + @全体 ${q.at_all_used}">主动消息 今日已发 ${q.active_today} 条</span>
        <span class="hint" style="color:var(--muted);font-size:11.5px">@全体每群每天 1 次；主动消息参考上限 1000 条/天（仅统计本服务成功记录，平台实际配额以接口为准）</span>
      </div>` : ""}
    </div>`;
}

export async function saveGroupNote() {
  const note = ($("#gNote") || {}).value || "";
  const j = await api("/panel/api/groups/note", { method: "POST",
    body: JSON.stringify({ group: state.group, note }) });
  if (j.ok) toast("群备注已保存", "ok");
  else toast("保存失败：" + j.error, "bad");
}

export async function groupMembers(g) {
  const j = await api(`/panel/api/groups/${g}/members`);
  const rows = j.ok ? j.data : [];
  $("#gbody").innerHTML = `
    <div class="panel-b" style="padding-bottom:0">
      <div class="row"><input id="msearch" class="grow" placeholder="按成员编号或昵称过滤" oninput="filterMembers()">
        <button class="btn" onclick="loadPlatMembers()">从平台拉取成员</button></div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        本地数据来自消息事件，未发言成员不会出现。平台成员列表权限未开放，无法拉取时会给出提示。</div>
      <div id="platbox"></div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <div class="row" style="gap:8px;flex-wrap:wrap">
        <b style="font-size:13px">不活跃成员清理</b>
        <label class="field" style="margin:0;width:170px"><span>超过多少天未发言</span>
          <input id="inactiveDays" type="number" min="1" max="3650" value="${Number(state.inactiveDays || 30)}"></label>
        <button class="btn sm" onclick="previewInactive()">预览不活跃成员</button>
      </div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        按机器人已记录的最近发言时间筛选；只能看到曾在本群发言过的成员，从未发言的成员不在列表中。白名单成员会自动跳过，移出前需先在预览中勾选确认。</div>
      <div id="inactbox"></div>
    </div>
    <div class="flush" id="mtab">${membersTable(rows)}</div>`;
  state.members = rows;
  if (state.plat && state.plat.g === g) renderPlatMembers(state.plat.data);
}

export function platTable(d) {
  const rows = (d && d.members) || [];
  const fb = d && d.fallback
    ? `<div class="hint mt8" style="color:var(--muted);font-size:12px">${esc(d.reason || "平台成员名单权限未开放，已改为显示本地活跃成员")}</div>`
    : "";
  if (!rows.length) return `<div class="hint mt8" style="color:var(--muted);font-size:12px">${d && d.fallback ? esc(d.reason || "无活跃成员") : "平台未返回成员数据"}</div>`;
  if (d && d.fallback) {
    return `${fb}<div class="flush mt8" style="border-top:1px solid var(--line)"><table><thead><tr>
        <th style="width:200px">活跃成员</th><th>成员编号</th><th style="width:70px">发言</th>
        <th style="width:110px">最近活跃</th><th style="width:260px">操作</th></tr></thead><tbody>
        ${rows.map(m => `<tr>
          <td>${who(m.nickname, m.member_openid)}</td>
          <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(m.member_openid)}</td>
          <td class="num">${m.recent_msgs ?? m.msg_count ?? 0}</td>
          <td style="color:var(--muted);font-size:12px">${ago(m.last_seen)}</td>
          <td><button class="btn sm" onclick="memberDrawer(this.dataset.mid)" data-mid="${esc(m.member_openid)}">画像</button>
              <button class="btn sm" onclick="askMute(this.dataset.mid)" data-mid="${esc(m.member_openid)}">禁言</button>
              <button class="btn sm bad" onclick="askKick(this.dataset.mid)" data-mid="${esc(m.member_openid)}">移出</button>
              <button class="btn sm" onclick="act('blacklist-add',{member:this.dataset.mid})" data-mid="${esc(m.member_openid)}">拉黑</button></td></tr>`).join("")}
      </tbody></table></div>`;
  }
  const roleCls = r => r === "owner" ? "info" : r === "admin" ? "ok" : "";
  return `${fb}<div class="flush mt8" style="border-top:1px solid var(--line)"><table><thead><tr>
      <th style="width:200px">平台成员</th><th>成员编号</th><th style="width:86px">角色</th>
      <th style="width:150px">入群时间</th><th style="width:290px">操作</th></tr></thead><tbody>
      ${rows.map(m => `<tr>
        <td>${who(m.username, m.member_openid)}${m.bot ? ' <span class="badge info">机器人</span>' : ""}</td>
        <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(m.member_openid)}</td>
        <td><span class="badge ${roleCls(m.member_role)}">${ROLE_LABEL[m.member_role] || esc(m.member_role || "-")}</span></td>
        <td style="color:var(--muted);font-size:12px">${esc(m.joined_at || "-")}</td>
        <td><button class="btn sm" onclick="memberDrawer(this.dataset.mid)" data-mid="${esc(m.member_openid)}">画像</button>
            <button class="btn sm" onclick="askMute(this.dataset.mid)" data-mid="${esc(m.member_openid)}">禁言</button>
            <button class="btn sm bad" onclick="askKick(this.dataset.mid)" data-mid="${esc(m.member_openid)}">移出</button>
            <button class="btn sm" onclick="act('blacklist-add',{member:this.dataset.mid})" data-mid="${esc(m.member_openid)}">拉黑</button></td></tr>`).join("")}
    </tbody></table></div>
    ${d.next_cursor ? `<div class="panel-b"><button class="btn sm" id="platMoreBtn" onclick="loadPlatMembers(this.dataset.cursor)" data-cursor="${esc(d.next_cursor)}">加载下一页</button></div>` : ""}`;
}

// 平台成员请求重入闸门：防止连点同一游标并发拉取导致重复追加（R5-01）
let _platLoading = false;

export function renderPlatMembers(d) {
  const box = $("#platbox");
  if (box) {
    box.innerHTML = platTable(d);
    filterMembers();  // 重渲染后恢复当前搜索条件（R5-02）
  }
}

export async function loadPlatMembers(cursor = "") {
  const g = state.group;
  const box = $("#platbox");
  if (!box || _platLoading) return;
  const btn = cursor ? $("#platMoreBtn") : null;
  _platLoading = true;
  if (!cursor) {
    box.innerHTML = `<div class="hint mt8" style="color:var(--muted);font-size:12px">拉取中…</div>`;
  } else if (btn) {
    btn.disabled = true;
    btn.textContent = "加载中…";
  }
  try {
    const q = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    const j = await api(`/panel/api/groups/${g}/platform-members${q}`);
    if (!box.isConnected) return;
    if (!j.ok) {
      if (cursor && state.plat && state.plat.g === g) {
        toast("加载下一页失败：" + j.error, "bad");
        renderPlatMembers(state.plat.data);  // 恢复原按钮状态并保持过滤
      } else {
        box.innerHTML = `<div class="mt8 badge warn">${esc(j.error)}</div>`;
      }
      return;
    }
    const d = j.data || {};
    if (cursor && state.plat && state.plat.g === g) {
      const prev = state.plat.data || {};
      // 按成员编号去重合并，避免平台游标边界返回重复成员
      const seen = new Map();
      [...(prev.members || []), ...(d.members || [])].forEach(m => {
        const k = m.member_openid || JSON.stringify(m);
        if (!seen.has(k)) seen.set(k, m);
      });
      state.plat = { g, data: { ...d, members: [...seen.values()] } };
    } else {
      state.plat = { g, data: d };
    }
    renderPlatMembers(state.plat.data);
  } catch (e) {
    // 网络异常/401 等被 api() 直接 reject：恢复原列表或空态并提示重试，不能让按钮卡在“加载中”（R6-05）
    if (box.isConnected) {
      if (cursor && state.plat && state.plat.g === g) {
        toast("网络请求失败，请重试", "bad");
        renderPlatMembers(state.plat.data);
      } else {
        box.innerHTML = `<div class="hint mt8" style="color:var(--muted);font-size:12px">网络请求失败，请重试</div>`;
      }
    }
  } finally {
    _platLoading = false;
  }
}

/* ---------------- 不活跃成员清理 ---------------- */

export async function previewInactive() {
  const g = state.group;
  const box = $("#inactbox");
  if (!box) return;
  const days = Math.max(1, Math.min(3650, parseInt(($("#inactiveDays") || {}).value, 10) || 30));
  state.inactiveDays = days;
  box.innerHTML = `<div class="hint mt8" style="color:var(--muted);font-size:12px">统计中…</div>`;
  const j = await api(`/panel/api/groups/${g}/inactive?days=${days}`);
  if (!box.isConnected) return;
  if (!j.ok) { box.innerHTML = `<div class="mt8 badge warn">${esc(j.error)}</div>`; return; }
  const d = j.data || {};
  const cands = d.candidates || [], skipped = d.skipped_whitelist || [];
  const head = `<div class="row mt8" style="gap:8px;flex-wrap:wrap">
      <span class="badge">本地成员 ${d.total_members ?? 0} 人</span>
      <span class="badge ${d.total_inactive ? "warn" : "ok"}">超过 ${d.days} 天未发言 ${d.total_inactive ?? 0} 人</span>
      <span class="badge info">可移出 ${cands.length} 人</span>
      ${skipped.length ? `<span class="badge ok">白名单跳过 ${skipped.length} 人</span>` : ""}
      ${d.truncated ? '<span class="badge warn">列表已截断（仅展示最久未活跃的 500 人）</span>' : ""}
    </div>`;
  const body = cands.length ? `<div class="flush mt8" style="border-top:1px solid var(--line)"><table><thead><tr>
      <th style="width:34px"><input type="checkbox" id="inactAll" style="width:auto" onchange="toggleAllInactive(this.checked)"></th>
      <th style="width:200px">成员</th><th>成员编号</th><th style="width:70px">发言</th>
      <th style="width:110px">最近活跃</th><th style="width:90px">未活跃</th></tr></thead><tbody>
      ${cands.map(m => `<tr>
        <td><input type="checkbox" name="inactPick" value="${esc(m.member_openid)}" style="width:auto"></td>
        <td>${who(m.nickname, m.member_openid)}</td>
        <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(m.member_openid)}</td>
        <td class="num">${m.msg_count}</td>
        <td style="color:var(--muted);font-size:12px">${ago(m.last_seen)}</td>
        <td class="num">${m.inactive_days} 天</td></tr>`).join("")}
    </tbody></table></div>
    <div class="row mt8" style="gap:8px;align-items:center">
      <button class="btn bad" id="inactCleanupBtn" onclick="inactiveCleanup()">移出所选成员</button>
      <span class="hint" style="color:var(--muted);font-size:12px">会给 QQ 群真正移出成员，单次最多 200 人，分批处理</span>
    </div>` : empty("没有需要清理的不活跃成员", "本地成员都在时间窗内有发言记录");
  const sk = skipped.length
    ? `<div class="hint mt8" style="color:var(--muted);font-size:12px">白名单豁免：${skipped.map(m => esc(m.nickname || m.member_openid)).join("、")}</div>`
    : "";
  box.innerHTML = head + body + sk;
}

export function toggleAllInactive(checked) {
  $$('input[name="inactPick"]').forEach(el => { el.checked = !!checked; });
}

// 提交闸门：覆盖确认弹窗阶段，防止连点弹出多个确认框后并发提交（R2-20261227-01）
let _inactiveBusy = false;

export async function inactiveCleanup() {
  const g = state.group;
  const members = $$('input[name="inactPick"]:checked').map(el => el.value);
  if (!members.length) return toast("请先勾选要移出的成员", "bad");
  if (_inactiveBusy) return;
  const btn = $("#inactCleanupBtn");
  if (btn && btn.disabled) return;
  const days = Math.max(1, Math.min(3650, parseInt(($("#inactiveDays") || {}).value, 10) || state.inactiveDays || 30));
  _inactiveBusy = true;
  if (btn) btn.disabled = true;
  try {
    const ok = await confirmBox("确认移出不活跃成员",
      `将移出 ${members.length} 名超过 ${days} 天未发言的成员。\n此操作会真实发往 QQ 平台且不可撤销。`, true);
    if (!ok) return;
    if (btn) btn.textContent = "正在移出…";
    let j;
    try {
      j = await api("/panel/api/groups/inactive/cleanup", { method: "POST",
        body: JSON.stringify({ group: g, days, members }) });
    } catch (e) {
      toast("网络异常，请稍后重试", "bad");  // fetch 抛错时 api() 不会返回 {ok:false}
      return;
    }
    if (j.ok) {
      const d = j.data || {}, failed = d.failed || [], ignored = d.ignored || [];
      const reasons = [...new Set(failed.map(x => x.error).filter(Boolean))].slice(0, 2).join("；");
      toast(`已移出 ${(d.kicked || []).length} 人${failed.length ? `，失败 ${failed.length} 人${reasons ? "（" + reasons + "）" : ""}` : ""}${ignored.length ? `，跳过 ${ignored.length} 人` : ""}`,
        failed.length ? "bad" : "ok");
      previewInactive();
    } else toast("清理失败：" + j.error, "bad");
  } finally {
    _inactiveBusy = false;
    const cur = $("#inactCleanupBtn");
    if (cur && cur.isConnected) { cur.disabled = false; cur.textContent = "移出所选成员"; }
  }
}

export async function groupAnnounces(g) {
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
  ${d.next_cursor ? `<div class="panel-b"><span class="hint" style="color:var(--muted);font-size:12px">还有更多公告未显示</span></div>` : ""}`;
}

export async function groupBlacklist(g) {
  $("#gbody").innerHTML = skeleton(3);
  const j = await api(`/panel/api/groups/${g}/blacklist?limit=100`);
  const head = `<div class="panel-b">
      <div class="row"><input id="blInput" class="grow" placeholder="待拉黑的成员编号（多个用空格/逗号分隔）">
        <button class="btn bad" onclick="act('blacklist-add',{member:($('#blInput')||{}).value||''})">拉黑</button></div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">目标须不在群中才能拉黑；平台黑名单权限暂未开放。</div>
    </div>`;
  if (!j.ok) { $("#gbody").innerHTML = head + `<div class="panel-b"><div class="badge warn">${esc(j.error)}</div></div>`; return; }
  const d = j.data || {}, users = d.users || [];
  $("#gbody").innerHTML = head + (users.length
    ? `<div class="flush" style="border-top:1px solid var(--line)"><table><thead><tr>
        <th style="width:200px">成员</th><th>成员编号</th><th style="width:170px">拉黑时间</th><th style="width:230px">操作</th></tr></thead><tbody>
        ${users.map(u => `<tr><td>${who(u.username, u.member_openid)}${u.bot ? ' <span class="badge info">机器人</span>' : ""}</td>
          <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(u.member_openid)}</td>
          <td style="color:var(--muted);font-size:12px">${esc(u.banned_at || "-")}</td>
          <td><button class="btn sm" onclick="act('blacklist-del',{member:this.dataset.mid})" data-mid="${esc(u.member_openid)}">移出</button>
            <button class="btn sm" onclick="shareBlacklist(this.dataset.mid)" data-mid="${esc(u.member_openid)}">加入共享黑名单</button></td></tr>`).join("")}
      </tbody></table></div>${d.next_cursor ? `<div class="panel-b"><span class="hint" style="color:var(--muted);font-size:12px">还有更多成员未显示</span></div>` : ""}`
    : `<div class="panel-b" style="border-top:1px solid var(--line)">${empty("黑名单为空")}</div>`);
}

/* 把群黑名单成员加入「共享黑名单」（接口层只增不调平台，dry_run 无关） */
export async function shareBlacklist(member) {
  if (!member) return;
  const j = await api("/panel/api/shared-lists/add", {
    method: "POST",
    body: JSON.stringify({ kind: "blacklist", group: state.group, member, note: "来自群黑名单" }),
  });
  if (j.ok) toast("已加入共享黑名单", "ok");
  else toast(`加入失败：${j.error}`, "bad");
}

export function membersTable(rows) {
  if (!rows.length) return empty("暂无成员记录", "等群成员发一条消息");
  return `<table><thead><tr><th style="width:200px">成员</th><th>成员编号</th>
    <th style="width:64px">发言</th><th style="width:110px">首次出现</th>
    <th style="width:90px">最近</th><th style="width:270px">操作</th></tr></thead><tbody>
    ${rows.map(m => `<tr data-k="${esc((m.member_openid + " " + (m.nickname || "")).toLowerCase())}">
      <td>${who(m.nickname, m.member_openid)}</td>
      <td class="mono" style="font-size:11.5px;color:var(--muted)">${esc(m.member_openid)}</td>
      <td class="num">${m.msg_count}</td>
      <td style="color:var(--muted);font-size:12px">${m.first_seen ? ts(m.first_seen, false) : "-"}</td>
      <td style="color:var(--muted)">${ago(m.last_seen)}</td>
      <td><button class="btn sm" onclick="memberDrawer(this.dataset.mid)" data-mid="${esc(m.member_openid)}">画像</button>
          <button class="btn sm" onclick="askMute(this.dataset.mid)" data-mid="${esc(m.member_openid)}">禁言</button>
          <button class="btn sm" onclick="act('unmute',{member:this.dataset.mid})" data-mid="${esc(m.member_openid)}">解禁</button>
          <button class="btn sm bad" onclick="askKick(this.dataset.mid)" data-mid="${esc(m.member_openid)}">移出</button></td></tr>`).join("")}
  </tbody></table>`;
}

export function filterMembers() {
  const q = ($("#msearch")?.value || "").trim().toLowerCase();
  // 本地成员表与平台成员表一起过滤，避免“从平台拉取成员”后搜索失效
  $$("#mtab tbody tr, #platbox tbody tr").forEach(tr => {
    const hay = (tr.dataset.k || tr.textContent || "").toLowerCase();
    tr.style.display = !q || hay.includes(q) ? "" : "none";
  });
}

export const MUTE_PRESETS = [[10, "10 分钟"], [60, "1 小时"], [1440, "1 天"], [43200, "30 天"]];

export function askMute(member) {
  // 用页内弹窗替代原生 prompt：原生弹窗样式不可控，部分内置浏览器还会直接拦截
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal">
    <h3>禁言成员</h3>
    <p>对象 <span class="mono">${esc(member)}</span><br>时长 1 ~ 43200 分钟（最长 30 天）。</p>
    <label class="field"><span>禁言时长（分钟）</span>
      <input id="muteMin" type="number" min="1" max="43200" step="1" value="10"></label>
    <div class="row" style="gap:6px;margin-bottom:14px">
      ${MUTE_PRESETS.map(([m, n]) => `<button type="button" class="btn sm" data-min="${m}">${n}</button>`).join("")}
    </div>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost" data-x="0">取消</button>
      <button class="btn pri" data-x="1">下一步</button>
    </div></div>`;
  const input = mask.querySelector("#muteMin");
  const close = () => { if (mask.parentNode) document.body.removeChild(mask); };
  const submit = () => {
    const n = parseInt(input.value, 10);
    if (!n || n < 1 || n > 43200) { toast("时长无效（1 ~ 43200 分钟）", "bad"); input.focus(); return; }
    close();
    act("mute", { member, minutes: n });  // 仍走 act 的二次确认与审计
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

export function askKick(member) {
  act("kick", { member });
}

/* ---------------- 成员画像 ---------------- */

export async function memberDrawer(member) {
  if (!state.group) return toast("请先选择群", "bad");
  const g = state.group;
  const dm = drawer("成员画像", skeleton(3));
  const box = dm.querySelector(".body");
  const j = await api(`/panel/api/groups/${g}/member?member=${encodeURIComponent(member)}`);
  if (!j.ok) { box.innerHTML = empty("读取失败", j.error || "接口错误"); return; }
  const d = j.data || {}, mb = d.member || {};
  const muteLine = d.mute
    ? `<div style="color:var(--warn);font-size:12.5px;margin-top:6px">禁言中 · ${d.mute.minutes} 分钟（来源 ${esc(d.mute.source)}）· 到 ${ts(d.mute.expires_at)} 自动解禁</div>`
    : `<div style="color:var(--muted);font-size:12.5px;margin-top:6px">当前无有效禁言记录</div>`;
  const msgRows = (d.messages || []).length
    ? d.messages.map(x => `<tr>
        <td style="color:var(--muted)">${ts(x.created_at)}</td>
        <td>${esc((x.content || "").slice(0, 200)) || '<span style="color:var(--muted)">[非文本或空]</span>'}</td>
        <td>${x.recalled ? '<span class="badge warn">已撤回</span>' : '<span class="badge ok">正常</span>'}</td></tr>`).join("")
    : `<tr><td colspan="3" style="color:var(--muted)">暂无留存消息</td></tr>`;
  const dispRows = (d.disposals || []).length
    ? d.disposals.map(x => `<tr>
        <td style="color:var(--muted)">${ts(x.created_at)}</td>
        <td>${esc(disposalAction(x.action))}</td>
        <td>${x.mistaken ? '<span class="badge info">误判</span>' : (x.ok ? '<span class="badge ok">成功</span>' : '<span class="badge warn">失败/未执行</span>')}${x.reverted ? ' <span class="badge ok">已回滚</span>' : ""}</td>
        <td style="color:var(--muted);font-size:12px">${esc((x.result || "").slice(0, 80))}</td></tr>`).join("")
    : `<tr><td colspan="4" style="color:var(--muted)">暂无处置记录</td></tr>`;
  box.innerHTML = `
    <div class="panel-b" style="padding-top:0">
      <div class="row"><b style="font-size:15px">${esc(mb.nickname || "（本地无昵称）")}</b>
        ${d.mute ? '<span class="badge warn">禁言中</span>' : ''}
        ${d.member ? '' : '<span class="badge info">未在本地成员表</span>'}</div>
      <div class="mono" style="font-size:11.5px;color:var(--muted);margin-top:4px">${esc(member)}</div>
      ${muteLine}
      <div class="row mt8" style="gap:6px;flex-wrap:wrap">
        <button class="btn sm" onclick="memberAct('mute',this.dataset.mid)" data-mid="${esc(member)}">禁言</button>
        <button class="btn sm" onclick="memberAct('unmute',this.dataset.mid)" data-mid="${esc(member)}">解禁</button>
        <button class="btn sm bad" onclick="memberAct('kick',this.dataset.mid)" data-mid="${esc(member)}">移出</button>
        <button class="btn sm" onclick="memberAct('blacklist',this.dataset.mid)" data-mid="${esc(member)}">拉黑</button>
      </div>
    </div>
    <div class="cards" style="margin:12px 0 4px">
      ${card("发言次数", mb.msg_count ?? 0, "来自消息事件")}
      ${card("最近活跃", ago(mb.last_seen), mb.last_seen ? ts(mb.last_seen) : "-")}
      ${card("首次出现", mb.first_seen ? ts(mb.first_seen, false) : "-", mb.first_seen ? ago(mb.first_seen) : "未知")}
      ${card("留存消息", d.kept_messages ?? 0, `已撤回 ${d.recalled_messages ?? 0}`)}
      ${card("近 7 天警告", d.warn_count_7d ?? 0, "warn 累计")}
    </div>
    <div style="margin:14px 0 6px;font-size:12.5px;color:var(--sub)">最近消息</div>
    <div class="flush" style="border:1px solid var(--line);border-radius:8px;overflow:hidden">
      <table><thead><tr><th style="width:96px">时间</th><th>内容</th><th style="width:70px">状态</th></tr></thead>
      <tbody>${msgRows}</tbody></table>
    </div>
    <div style="margin:14px 0 6px;font-size:12.5px;color:var(--sub)">最近处置</div>
    <div class="flush" style="border:1px solid var(--line);border-radius:8px;overflow:hidden">
      <table><thead><tr><th style="width:96px">时间</th><th style="width:110px">动作</th><th style="width:110px">结果</th><th>说明</th></tr></thead>
      <tbody>${dispRows}</tbody></table>
    </div>
    <div style="margin:14px 0 6px;font-size:12.5px;color:var(--sub)">最近警告（${(d.warnings || []).length}）</div>
    <div class="flush" style="border:1px solid var(--line);border-radius:8px;overflow:hidden">
      <table><thead><tr><th style="width:96px">时间</th><th>理由</th><th style="width:80px">来源</th></tr></thead>
      <tbody>${(d.warnings || []).length ? d.warnings.map(x => `<tr>
        <td style="color:var(--muted)">${ts(x.created_at)}</td>
        <td>${esc(x.reason || "-")}</td>
        <td><span class="badge warn">${esc(x.source || "warn")}</span></td></tr>`).join("")
        : `<tr><td colspan="3" style="color:var(--muted)">暂无警告记录</td></tr>`}</tbody></table>
    </div>`;
}

export function memberAct(kind, member) {
  const dm = document.querySelector(".drawer-mask");
  if (dm) dm.remove();
  if (kind === "mute") return askMute(member);
  if (kind === "kick") return askKick(member);
  if (kind === "unmute") return act("unmute", { member });
  if (kind === "blacklist") return act("blacklist-add", { member });
}

/* ---------------- 入群申请（人工审批工作台） ---------------- */

export async function groupMessages(g) {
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

export function messagesTable(rows) {
  if (!rows.length) return empty("暂无消息");
  const now = Date.now() / 1000;
  return `<table><thead><tr><th style="width:90px">时间</th><th style="width:160px">成员</th><th>内容</th>
    <th style="width:110px">可撤回</th><th style="width:150px">操作</th></tr></thead><tbody>
    ${rows.map(m => {
      const left = Math.floor(120 - (now - m.created_at));
      const able = !m.recalled && left > 0;
      return `<tr><td style="color:var(--muted)">${ts(m.created_at, false)}</td>
        <td>${who(m.nickname, m.member_openid)}</td>
        <td>${esc(m.content || "")}${m.recalled ? ' <span class="badge">已撤回</span>' : ""}</td>
        <td>${m.recalled ? '<span class="badge">—</span>' : able ? `<span class="badge ok">${left}s</span>` : '<span class="badge warn">已超时</span>'}</td>
        <td>${able ? `<button class="btn sm" onclick="act('recall',{message_id:this.dataset.mid})" data-mid="${esc(m.message_id)}">撤回</button>` : ""}
            <button class="btn sm" onclick="flagReview(this.dataset.mid)" data-mid="${esc(m.message_id)}">标记待审</button></td></tr>`;
    }).join("")}
  </tbody></table>`;
}

export async function flagReview(messageId) {
  const j = await api("/panel/api/messages/flag", { method: "POST",
    body: JSON.stringify({ group: state.group, message_id: messageId }) });
  if (j.ok) toast("已加入待复核队列", "ok");
  else toast("标记失败：" + j.error, "bad");
}

export async function searchMsgs() {
  const q = encodeURIComponent(($("#msearch2").value || "").trim());
  const j = await api(`/panel/api/groups/${state.group}/messages?limit=60&q=${q}`);
  $("#msgbox").innerHTML = messagesTable(j.ok ? j.data : []);
}

export async function groupDisposal(g) {
  const j = await api("/panel/api/disposals?limit=100");
  const rows = (j.ok ? j.data : []).filter(r => r.group_openid === g);
  $("#gbody").innerHTML = rows.length ? disposalTable(rows) : empty("该群暂无自动处置记录", "命中规则后在这里留痕");
}

export function disposalTable(rows) {
  return `<table><thead><tr><th style="width:96px">时间</th><th style="width:70px">规则</th>
    <th>成员</th><th style="width:100px">动作</th><th style="width:70px">结果</th><th>详情</th>
    <th style="width:120px">标记</th></tr></thead><tbody>
    ${rows.map(d => `<tr><td style="color:var(--muted)">${ts(d.created_at)}</td>
      <td class="num">#${d.rule_id ?? "-"}</td>
      <td>${who(d.nickname, d.member_openid)}</td>
      <td>${esc(disposalAction(d.action))}</td>
      <td>${d.mistaken ? '<span class="badge info">误判</span>' : (d.ok ? '<span class="badge ok">成功</span>' : '<span class="badge warn">未执行/失败</span>')}</td>
      <td style="color:var(--muted);font-size:12px">${esc(d.result || "")}${d.reverted ? ' <span class="badge ok">已回滚</span>' : ""}</td>
      <td>${d.mistaken ? "-" : `<button class="btn sm" onclick="revertDisposal(${d.id})">误判/回滚</button>`}</td></tr>`).join("")}
  </tbody></table>`;
}

export async function revertDisposal(id) {
  const ok = await confirmBox("标记误判并回滚", "将标记该处置为误判；若动作包含禁言会立即解禁。撤回类动作无法恢复消息。", false);
  if (!ok) return;
  const j = await api("/panel/api/disposals/revert", { method: "POST", body: JSON.stringify({ id }) });
  if (j.ok) { toast("已标记误判并回滚", "ok"); loadGroup(); }
  else toast("回滚失败：" + j.error, "bad");
}

/* ---------------- 群级策略中心 ---------------- */

export async function groupPolicy(g) {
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
      <b style="font-size:13px">警告（warn）与阶梯处罚</b>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label class="field" style="margin:0;width:150px"><span>达到几次自动禁言（0=关）</span>
          <input id="pfWarnMuteAt" type="number" min="0" max="20" value="${p.warn_mute_at ?? 2}"></label>
        <label class="field" style="margin:0;width:140px"><span>阶梯禁言分钟</span>
          <input id="pfWarnMuteMin" type="number" min="1" max="43200" value="${p.warn_mute_minutes ?? 10}"></label>
        <label class="field" style="margin:0;width:150px"><span>达到几次自动移出（0=关）</span>
          <input id="pfWarnKickAt" type="number" min="0" max="20" value="${p.warn_kick_at ?? 3}"></label>
        <label class="field" style="margin:0;width:140px"><span>统计窗口（天）</span>
          <input id="pfWarnWin" type="number" min="1" max="30" value="${p.warn_window_days ?? 7}"></label>
      </div>
      <label class="field grow" style="margin:8px 0 0"><span>警告文案（留空用内置；可用 {reason} {count} {mute_at} {kick_at} {window_days} {hint}）</span>
        <input id="pfWarnText" maxlength="300" value="${esc(p.warn_text || "")}" placeholder="留空使用内置模板"></label>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        规则动作为「警告」或「撤回+警告」时累计：窗口内第 N 次警告达到禁言阈值自动禁言，达到移出阈值自动移出；同时写入处置记录、审计与成员画像。警告消息 @成员本人。</div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">文本广告 AI 审核（群级）</b>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label class="field" style="margin:0;width:200px"><span>启用</span>
          <select id="pfTextEn">${opt(p.text_mod_enabled ?? -1, [["-1", "跟随全局"], ["0", "本群关闭"], ["1", "本群开启"]])}</select></label>
        <label class="field" style="margin:0;width:200px"><span>动作（空=跟随全局）</span>
          <select id="pfTextAct">${opt(p.text_mod_action || "", [["", "跟随全局"], ["none", "只记审计"], ["recall", "撤回"], ["mute", "禁言"], ["recall_mute", "撤回+禁言"]])}</select></label>
        <label class="field" style="margin:0;width:160px"><span>禁言分钟（0=跟随全局）</span>
          <input id="pfTextMin" type="number" min="0" max="43200" value="${p.text_mod_minutes ?? 0}"></label>
      </div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        先按广告特征词 / 链接 / 长数字预筛，再把可疑消息交对话模型判定；正常聊天不送模型。全局开关与动作在「规则」页配置。</div>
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
      <b style="font-size:13px" id="pfLeaveTitle">退群播报</b>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px">
          <input type="checkbox" id="pfLeaveEn" style="width:auto" ${p.leave_enabled ? "checked" : ""}> 启用</label>
        <label class="field grow" style="margin:0;min-width:300px"><span>退群播报文案（{name} 会替换成成员昵称）</span>
          <input id="pfLeaveText" maxlength="400" value="${esc(p.leave_text || "")}" placeholder="感谢 {name} 的陪伴，江湖再见！"></label>
      </div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">成员退群时在群内播报；昵称取群事件或本地记录，取不到时用「某位成员」，不会把成员编号发进群。</div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">入群审批模式</b>
      <div class="row mt8">
        <label class="field" style="margin:0;width:280px"><span>入群申请处理方式</span>
          <select id="pfJoinApp">${opt(p.join_approval || "manual", [["manual", "人工审核（面板工作台处理）"], ["auto", "自动通过低风险（风险提示/机器人转人工）"]])}</select></label>
      </div>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        自动通过只针对平台无风险提示、非机器人账号的入群申请；带风险提示或机器人账号会记审计「转人工」并留在入群申请列表。</div>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;margin-top:2px">
          <input type="checkbox" id="pfJoinNotify" style="width:auto" ${p.join_approve_notify ? "checked" : ""}> 群内发带「同意 / 拒绝」按钮的审批通知（仅管理员可点）</label>
      </div>
      <label class="field grow" style="margin:8px 0 0"><span>审批通知文案（留空用内置；可用 {name} {risk}）</span>
        <input id="pfJoinNotifyText" maxlength="300" value="${esc(p.join_approve_text || "")}" placeholder="留空使用内置模板"></label>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        开启后，需要人工处理的入群申请会在群内发一条按钮通知，管理员点击即调用审批接口（24 小时有效，处理过的按钮再点为「重复操作」）；按钮按平台「仅管理员可操作」下发，服务端再校验点击者角色。dry_run 锁定期间只记审计不发送。</div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <b style="font-size:13px">入群验证</b>
      <div class="row mt8" style="gap:12px;flex-wrap:wrap">
        <label class="field" style="margin:0;width:320px"><span>验证方式</span>
          <select id="pfVerifyMode">${opt(p.verify_mode || "none", [["none", "关闭（不验证）"], ["code", "数字验证码（4 位数字限时回复）"], ["math", "算式验证（随机加减法，回复答案）"], ["button", "按钮验证（Markdown 按钮，失败降级数字）"]])}</select></label>
        <label class="field" style="margin:0;width:150px"><span>时限（秒，30~600）</span>
          <input id="pfVerifyTimeout" type="number" min="30" max="600" value="${p.verify_timeout_sec ?? 120}"></label>
        <label class="field" style="margin:0;width:150px"><span>答错上限（0=不限）</span>
          <input id="pfVerifyMaxAtt" type="number" min="0" max="10" value="${p.verify_max_attempts ?? 3}"></label>
        <label class="field" style="margin:0;width:160px"><span>到期前提醒（秒，0=关）</span>
          <input id="pfVerifyRemind" type="number" min="0" max="600" value="${p.verify_remind_sec ?? 60}"></label>
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;margin-top:18px">
          <input type="checkbox" id="pfVerifyKick" style="width:auto" ${p.verify_kick === 0 ? "" : "checked"}> 超时/答错用尽移出群</label>
      </div>
      <label class="field grow" style="margin:8px 0 0"><span>验证文案（留空用内置；可用 {code} {seconds} {name}）</span>
        <input id="pfVerifyText" maxlength="400" value="${esc(p.verify_text || "")}" placeholder="留空用内置文案；可用 {code} {seconds} {name}（算式模式的 {code} 是算式题目）"></label>
      <div class="hint mt8" style="color:var(--muted);font-size:12px">
        新成员入群后收到验证消息（@新成员本人），验证通过前其消息不会进入规则/对话；支持数字码 / 算式题 / 按钮三种方式。答错达到上限或超时未验证按上面开关移出；到期前按「提醒秒数」@新成员倒计时提醒一次。按钮验证需要平台 Markdown/键盘权限，发送失败会自动降级为数字验证码；移出需要机器人有移除成员权限。</div>
    </div>
    <div class="panel-b" style="border-top:1px solid var(--line)">
      <div class="row mt12">
        <button class="btn pri" onclick="saveGroupPolicy()">保存策略</button>
        <button class="btn" onclick="policyCopyDialog()">复制到其他群…</button>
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

export async function saveGroupPolicy() {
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
    leave_enabled: $("#pfLeaveEn").checked,
    leave_text: ($("#pfLeaveText") || {}).value || "",
    join_approval: $("#pfJoinApp").value,
    join_approve_notify: $("#pfJoinNotify").checked,
    join_approve_text: ($("#pfJoinNotifyText") || {}).value || "",
    verify_mode: $("#pfVerifyMode").value,
    verify_timeout_sec: Number($("#pfVerifyTimeout").value || 120),
    verify_max_attempts: Number($("#pfVerifyMaxAtt").value ?? 3),
    verify_remind_sec: Number($("#pfVerifyRemind").value ?? 60),
    verify_kick: $("#pfVerifyKick").checked,
    verify_text: ($("#pfVerifyText") || {}).value || "",
    text_mod_enabled: Number($("#pfTextEn").value),
    text_mod_action: $("#pfTextAct").value,
    text_mod_minutes: Number($("#pfTextMin").value || 0),
    warn_mute_at: Number($("#pfWarnMuteAt").value || 0),
    warn_mute_minutes: Number($("#pfWarnMuteMin").value || 10),
    warn_kick_at: Number($("#pfWarnKickAt").value || 0),
    warn_window_days: Number($("#pfWarnWin").value || 7),
    warn_text: ($("#pfWarnText") || {}).value || "",
  };
  const j = await api("/panel/api/groups/policy", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("群策略已保存", "ok"); groupPolicy(state.group); }
  else toast("保存失败：" + j.error, "bad");
}

/* ---------------- 批量下发群策略 ---------------- */

export const POLICY_GROUPS = [
  ["flood", "刷屏/复读检测", ["flood_enabled", "flood_window_sec", "flood_max_msgs", "flood_repeat", "flood_mute_minutes", "flood_action"]],
  ["vision", "图片审核覆盖", ["vision_enabled", "vision_action", "vision_minutes"]],
  ["welcome", "进退群播报", ["welcome_enabled", "welcome_text", "leave_enabled", "leave_text"]],
  ["join", "入群审批模式", ["join_approval", "join_approve_notify", "join_approve_text"]],
];

export function policyCopyDialog() {
  if (!state.group) return toast("请先选择群", "bad");
  const others = (state.groups || []).filter(g => g.group_openid !== state.group);
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal" style="max-width:560px">
    <h3>复制策略到其他群</h3>
    <p>把当前群【${esc(groupLabel({ title: (state.groups || []).find(g => g.group_openid === state.group)?.title, group_openid: state.group }))}】
      的<b>已保存</b>策略套用到所选群（覆盖它们在所选项目上的设置）。表单里未保存的修改不会带入。</p>
    <div style="font-size:12.5px;color:var(--sub);margin-bottom:6px">复制项目</div>
    <div class="row" style="gap:14px;flex-wrap:wrap;margin-bottom:12px">
      ${POLICY_GROUPS.map(([k, label]) => `<label style="display:flex;align-items:center;gap:6px;font-size:12.5px">
        <input type="checkbox" name="pcField" value="${k}" checked style="width:auto"> ${esc(label)}</label>`).join("")}
    </div>
    <div class="row" style="margin-bottom:6px">
      <span style="font-size:12.5px;color:var(--sub)">目标群（${others.length}）</span><span class="sp" style="flex:1"></span>
      <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)">
        <input type="checkbox" id="pcAll" onchange="toggleAllTargets(this.checked)" style="width:auto"> 全选</label>
    </div>
    ${others.length ? `<div style="max-height:210px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px 10px">
      ${others.map(g => `<label style="display:flex;align-items:center;gap:8px;padding:4px 0;font-size:12.5px;cursor:pointer">
        <input type="checkbox" name="pcTarget" value="${esc(g.group_openid)}" style="width:auto">
        ${esc(groupLabel(g))} <span style="color:var(--muted);font-size:11.5px">成员 ${g.members ?? 0}</span></label>`).join("")}
    </div>` : `<div class="hint" style="color:var(--muted);font-size:12.5px">没有其他群可复制。</div>`}
    <div class="row" style="justify-content:flex-end;margin-top:14px">
      <button class="btn ghost" data-x="0">取消</button>
      <button class="btn pri" data-x="1" ${others.length ? "" : "disabled"}>应用</button>
    </div></div>`;
  const close = () => { if (mask.parentNode) document.body.removeChild(mask); };
  mask.addEventListener("click", e => {
    const b = e.target.closest("[data-x]");
    if (b) { if (b.dataset.x === "1") { const req = collectPolicyCopy(mask); close(); if (req) policyCopyApply(req); } else close(); return; }
    if (e.target === mask) close();
  });
  document.body.appendChild(mask);
}

export function toggleAllTargets(checked) {
  $$('input[name="pcTarget"]').forEach(el => { el.checked = !!checked; });
}

export function collectPolicyCopy(root) {
  const fields = [];
  (root || document).querySelectorAll('input[name="pcField"]:checked').forEach(el => {
    const g = POLICY_GROUPS.find(x => x[0] === el.value);
    if (g) fields.push(...g[2]);
  });
  const targets = [];
  (root || document).querySelectorAll('input[name="pcTarget"]:checked').forEach(el => targets.push(el.value));
  if (!fields.length) { toast("至少选择一个复制项目", "bad"); return null; }
  if (!targets.length) { toast("至少选择一个目标群", "bad"); return null; }
  return { source: state.group, targets, fields };
}

export async function policyCopyApply(req) {
  const ok = await confirmBox("确认批量下发策略",
    `将把当前群已保存策略的所选项目写入 ${req.targets.length} 个群，会覆盖这些群的对应设置。`, false);
  if (!ok) return;
  const j = await api("/panel/api/groups/policy/batch", { method: "POST", body: JSON.stringify(req) });
  if (j.ok) {
    const d = j.data || {};
    toast(`已应用到 ${(d.applied || []).length} 个群` + ((d.skipped || []).length ? `，跳过 ${d.skipped.length} 个` : ""), "ok");
  } else toast("批量下发失败：" + j.error, "bad");
}

/* ---------------- 多群批量发送 ---------------- */

export function broadcastDialog() {
  const gs = state.groups || [];
  if (!gs.length) return toast("还没有群记录", "bad");
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal" style="max-width:560px">
    <h3>多群批量发送</h3>
    <p>向所选群发送同一条<b>主动消息</b>，会消耗各群主动消息配额（每群参考 1000 条/天）；每群单独写审计「send」并留一条「broadcast」汇总。受 dry_run 与群白名单约束。</p>
    <label class="field"><span>消息内容（≤500 字）</span>
      <textarea id="bcText" maxlength="500" placeholder="例如：今晚 8 点全服维护，预计 30 分钟，请提前下线。"></textarea></label>
    <div class="row" style="margin-bottom:6px">
      <span style="font-size:12.5px;color:var(--sub)">目标群（${gs.length}）</span><span class="sp" style="flex:1"></span>
      <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)">
        <input type="checkbox" id="bcAll" onchange="toggleAllBc(this.checked)" style="width:auto"> 全选</label>
    </div>
    <div style="max-height:220px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px 10px">
      ${gs.map(g => `<label style="display:flex;align-items:center;gap:8px;padding:4px 0;font-size:12.5px;cursor:pointer">
        <input type="checkbox" name="bcGroup" value="${esc(g.group_openid)}" style="width:auto">
        <span style="flex:1">${esc(groupLabel(g))}</span>
        <span style="color:var(--muted);font-size:11.5px">成员 ${g.members ?? 0}</span></label>`).join("")}
    </div>
    <div class="row" style="justify-content:flex-end;margin-top:14px">
      <button class="btn ghost" data-x="0">取消</button>
      <button class="btn pri" data-x="1">发送</button>
    </div></div>`;
  const close = () => { if (mask.parentNode) document.body.removeChild(mask); };
  mask.addEventListener("click", e => {
    const b = e.target.closest("[data-x]");
    if (b) {
      if (b.dataset.x !== "1") { close(); return; }
      const text = (mask.querySelector("#bcText") || {}).value.trim();
      const groups = Array.from(mask.querySelectorAll('input[name="bcGroup"]:checked')).map(el => el.value);
      if (!text) { toast("消息内容不能为空", "bad"); return; }
      if (!groups.length) { toast("至少选择一个群", "bad"); return; }
      close();
      broadcastApply(groups, text);
      return;
    }
    if (e.target === mask) close();
  });
  document.body.appendChild(mask);
}

export function toggleAllBc(checked) {
  $$('input[name="bcGroup"]').forEach(el => { el.checked = !!checked; });
}

export async function broadcastApply(groups, text) {
  const ok = await confirmBox("确认批量发送",
    `将向 ${groups.length} 个群发送同一条消息，每条都会真实发往 QQ 平台并占用主动消息配额。`, true);
  if (!ok) return;
  const j = await api("/panel/api/broadcast", { method: "POST", body: JSON.stringify({ groups, text }) });
  if (j.ok) {
    const d = j.data || {};
    const fail = (d.failed || []).length;
    toast(`已发送 ${d.ok_count || 0} 个群` + (fail ? `，失败 ${fail} 个` : ""), fail ? "bad" : "ok");
    api("/panel/api/groups").then(r => { if (r.ok) state.groups = r.data; });
  } else toast("批量发送失败：" + j.error, "bad");
}

/* ---------------- 多群批量自动处置开关 ---------------- */

export function batchRulesDialog() {
  const gs = state.groups || [];
  if (!gs.length) return toast("还没有群记录", "bad");
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal" style="max-width:560px">
    <h3>批量设置自动处置</h3>
    <p>统一开启或关闭所选群的「自动处置规则」（命中关键词规则时的撤回/禁言等）。关闭后本群仍会记录消息，但规则不会执行。</p>
    <div class="row" style="gap:14px;margin-bottom:12px">
      <label style="display:flex;align-items:center;gap:6px;font-size:12.5px">
        <input type="radio" name="brAction" value="1" checked style="width:auto"> 开启</label>
      <label style="display:flex;align-items:center;gap:6px;font-size:12.5px">
        <input type="radio" name="brAction" value="0" style="width:auto"> 关闭</label>
    </div>
    <div class="row" style="margin-bottom:6px">
      <span style="font-size:12.5px;color:var(--sub)">目标群（${gs.length}）</span><span class="sp" style="flex:1"></span>
      <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)">
        <input type="checkbox" id="brAll" onchange="toggleAllAuto(this.checked)" style="width:auto"> 全选</label>
    </div>
    <div style="max-height:240px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px 10px">
      ${gs.map(g => {
        const on = g.auto_rules == null ? true : !!g.auto_rules;
        return `<label style="display:flex;align-items:center;gap:8px;padding:4px 0;font-size:12.5px;cursor:pointer">
          <input type="checkbox" name="brGroup" value="${esc(g.group_openid)}" style="width:auto">
          <span style="flex:1">${esc(groupLabel(g))}</span>
          <span class="badge ${on ? "ok" : "warn"}">${on ? "自动处置：开" : "自动处置：关"}</span>
          <span style="color:var(--muted);font-size:11.5px">成员 ${g.members ?? 0}</span></label>`;
      }).join("")}
    </div>
    <div class="row" style="justify-content:flex-end;margin-top:14px">
      <button class="btn ghost" data-x="0">取消</button>
      <button class="btn pri" data-x="1">应用</button>
    </div></div>`;
  const close = () => { if (mask.parentNode) document.body.removeChild(mask); };
  mask.addEventListener("click", e => {
    const b = e.target.closest("[data-x]");
    if (b) {
      if (b.dataset.x !== "1") { close(); return; }
      const groups = Array.from(mask.querySelectorAll('input[name="brGroup"]:checked')).map(el => el.value);
      const enabled = (mask.querySelector('input[name="brAction"]:checked') || {}).value === "1";
      if (!groups.length) { toast("至少选择一个群", "bad"); return; }
      close();
      batchAutoRulesApply(groups, enabled);
      return;
    }
    if (e.target === mask) close();
  });
  document.body.appendChild(mask);
}

export function toggleAllAuto(checked) {
  $$('input[name="brGroup"]').forEach(el => { el.checked = !!checked; });
}

export async function batchAutoRulesApply(groups, enabled) {
  const ok = await confirmBox(enabled ? "确认批量开启自动处置" : "确认批量关闭自动处置",
    `将对 ${groups.length} 个群${enabled ? "开启" : "关闭"}自动处置规则。`, !enabled);
  if (!ok) return;
  const j = await api("/panel/api/groups/auto-rules/batch", {
    method: "POST", body: JSON.stringify({ groups, enabled }) });
  if (j.ok) {
    toast(`已${enabled ? "开启" : "关闭"} ${((j.data || {}).applied || []).length} 个群的自动处置`, "ok");
    api("/panel/api/groups").then(r => { if (r.ok) state.groups = r.data; });
    // 当前群开关可能变化：重新加载概览里的开关状态
    if (state.gtab === "overview") loadGroup();
  } else toast("批量设置失败：" + j.error, "bad");
}

export async function toggleGroupRules(enabled) {
  const j = await api("/panel/api/groups/auto-rules", { method: "POST",
    body: JSON.stringify({ group: state.group, enabled }) });
  if (j.ok) toast(`本群自动处置已${enabled ? "开启" : "关闭"}`, "ok");
  else { toast(j.error || "操作失败", "bad"); $("#autoRules").checked = !enabled; }
}

/* ---------------- 对话 ---------------- */

export async function act(action, params = {}) {
  if (!state.group) return toast("请先选择群", "bad");
  let label = { send: "发送消息", "at-all": "发 @全体", recall: "撤回", mute: "禁言", unmute: "解禁",
    "mute-all": "全员禁言", kick: "移出成员", approve: "审批",
    "blacklist-add": "拉黑", "blacklist-del": "移出黑名单" }[action] || action;
  if (action === "mute-all") label = params.enable ? "全员禁言" : "解除全员禁言";  // 解除时标题不能写成禁言
  const targetLabel = { kick: "将移出成员", mute: "将禁言成员", "blacklist-add": "将拉黑成员",
    "blacklist-del": "将移出黑名单" }[action];
  const raw = params.members ?? params.member;
  const targets = Array.isArray(raw) ? raw.flatMap(x => splitList(x))
    : (typeof raw === "string" ? splitList(raw) : []);
  if (targetLabel && !targets.length) return toast("请填写成员编号", "bad");  // 先校验再弹确认，避免空提交
  if (action !== "send" && action !== "unmute") {
    const lines = [`目标群：${state.group}`];
    if (targetLabel) {
      lines.push(`${targetLabel}（${targets.length} 人）：${targets.slice(0, 5).join("、")}${targets.length > 5 ? " 等" : ""}`);
    }
    if (action === "mute" && params.minutes) lines.push(`禁言时长：${params.minutes} 分钟`);
    // 移出黑名单可通过再次拉黑恢复，不能写成“不可撤销”
    const warn = { kick: "此操作会真实发往 QQ 平台，移出后不可撤销。",
      "blacklist-add": "此操作会真实发往 QQ 平台，拉黑后不可撤销。",
      "blacklist-del": "此操作会真实发往 QQ 平台，移出后仍可再次拉黑。" }[action];
    lines.push(warn || "此操作会真实发往 QQ 平台。");
    const danger = ["recall", "mute", "kick", "blacklist-add", "blacklist-del"].includes(action)
      || (action === "mute-all" && !!params.enable);
    const ok = await confirmBox(`确认${label}`, lines.join("\n"), danger);
    if (!ok) return;
  }
  const j = await api("/panel/api/action", { method: "POST", body: JSON.stringify({ action, group: state.group, ...params }) });
  if (j.ok) { toast(`${label} 成功`, "ok"); setTimeout(() => loadGroup(), 600); }
  else toast(`${label} 失败：${j.error}`, "bad");
}

/* ---------------- 指令面板 / 自定义菜单（QQ 原生） ---------------- */
