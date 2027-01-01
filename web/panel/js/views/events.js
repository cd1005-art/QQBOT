/* QQBOT 控制台模块：views/events（ES module，无构建） */
import { api, drawer, empty, esc, pretty, skeleton, state, toast, ts, $ } from "../core.js?v=20270101f";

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

// 审计动作中文映射：未知动作回落原串（避免把新增的内部动作标识直接展示给管理员）
export const AUDIT_ACTION_TEXT = {
  setup: "初始化", login: "登录", "panel-password": "修改面板密码",
  "panel-delete": "删除指令面板", "panel-target": "设置面板关联对象",
  backup: "下载备份", cleanup: "数据清理", "auto-cleanup": "自动清理",
  "retention-save": "保存保留天数", "dry-run": "安全锁定拦截", storage: "存储设置",
  appeal: "提交申诉", "appeal-accept": "申诉通过", "appeal-accept-failed": "申诉撤销失败",
  "appeal-ignore": "忽略申诉", "appeal-notify": "申诉结果回执", "appeal-reject": "驳回申诉",
  approve: "审批通过", "at-all": "@全体", "auto-unmute": "自动解禁",
  batchaudit: "批量 AI 审核", "batchaudit-save": "保存批量审核设置",
  "blacklist-kick": "黑名单移出踢出", broadcast: "批量发送", chat: "对话", checkin: "签到",
  "disposal-revert": "撤销处置", "group-auto-rules": "群自动处置开关",
  "group-auto-rules-batch": "批量开关自动处置", "group-note": "修改群备注",
  "group-policy": "修改群策略", "group-policy-batch": "批量下发群策略",
  image: "图片审核", imagegen: "生成图片", "imagegen-save": "保存生图设置",
  "inactive-cleanup": "不活跃成员清理", "join-approve": "入群审批通过",
  "join-approve-denied": "入群审批拒绝", "join-approve-notice": "发送入群审批通知",
  "join-auto": "入群自动审批", "join-notify": "入群申请通知", "join-review": "入群申请转人工",
  kick: "移出成员", "lexicon-del": "删除违禁词", "lexicon-import": "导入违禁词",
  "lexicon-settings": "保存词库设置", "lexicon-toggle": "启停违禁词",
  "llm-save": "保存对话设置", "llm-tool": "群管指令执行", "menu-save": "保存单聊菜单",
  "mute-all": "全员禁言", mute: "禁言", "unmute": "解除禁言",
  "blacklist-add": "加入黑名单", "blacklist-del": "移出黑名单",
  "panel-create": "新建指令面板", "panel-update": "修改指令面板",
  "welcome": "入群欢迎", "leave": "退群播报",
  recall: "撤回消息", "reply-at": "@回复", report: "群内举报",
  review: "人工复核", "review-flag": "标记待审", "review-ignore": "忽略待审",
  "rule-add": "新增规则", "rule-del": "删除规则", "rule-toggle": "启停规则", "rule-update": "修改规则",
  schedule: "发送定时消息", "schedule-add": "新增定时任务", "schedule-del": "删除定时任务",
  "schedule-toggle": "启停定时任务", send: "发送消息",
  "shared-list-add": "新增共享名单", "shared-list-del": "删除共享名单",
  "strategy-create": "新建入群策略", "strategy-delete": "删除入群策略",
  "strategy-execute": "执行入群策略", "strategy-update": "修改入群策略",
  "strategy-whitelist": "策略白名单变更", textai: "文本 AI 审核",
  "textmod-save": "保存文本审核设置", verify: "入群验证", "verify-exempt": "验证豁免",
  "verify-fallback": "验证降级", "verify-kick": "验证失败移出", "verify-notice": "验证通知",
  "verify-pass": "验证通过", "verify-remind": "验证提醒", "verify-send": "发送验证消息",
  "verify-timeout": "验证超时", "verify-wrong-member": "验证身份不符",
  vision: "图片识别", "vision-ok": "图片识别通过", "vision-save": "保存图片审核设置",
  warn: "警告", "warn-kick": "警告达到阈值移出", "warn-mute": "警告达到阈值禁言",
  whitelist: "白名单豁免",
};

export function auditAction(a) {
  const key = String(a || "");
  if (AUDIT_ACTION_TEXT[key]) return AUDIT_ACTION_TEXT[key];
  // 插件动作是动态串（plugin:<插件名>:<动作>），按前缀兜底，避免逐插件补表
  if (key.startsWith("plugin:")) {
    const p = key.split(":");
    return "插件操作" + (p.length >= 3 ? ` · ${p[1]} · ${p[2]}` : "");
  }
  return key;
}

export function auditTable(rows) {
  if (!rows.length) return empty("暂无记录");
  return `<table><thead><tr><th style="width:100px">时间</th><th style="width:110px">动作</th>
    <th>群</th><th>对象</th><th style="width:150px">结果</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td style="color:var(--muted)">${ts(r.ts)}</td><td>${esc(auditAction(r.action))}</td>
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
  const body = rows.map(r => [new Date(r.ts * 1000).toLocaleString("zh-CN"), auditAction(r.action),
    r.group_openid || "", r.target_openid || "", r.ok ? "成功" : "失败", (r.result || "").replace(/,/g, "，")]
    // 导出前清洗换行与回车，避免多行结果在表格软件中断行
    .map(v => `"${String(v).replace(/[\r\n]+/g, " ").replace(/"/g, '""')}"`).join(",")).join("\n");
  const blob = new Blob(["\ufeff" + head + "\n" + body], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `qqbot-audit-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

/* ---------------- 设置 ---------------- */
