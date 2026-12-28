/* QQBOT 控制台入口：路由、启动、登录；把模块函数挂到 window 供内联 onclick 使用 */

import * as core from "./js/core.js?v=20261227m";
import { $, $$, state, esc, toast, api, showLogin, initTheme } from "./js/core.js?v=20261227m";
import { viewDashboard } from "./js/views/dashboard.js?v=20261227m";
import { viewGroups } from "./js/views/groups.js?v=20261227m";
import { viewChat } from "./js/views/chat.js?v=20261227m";
import { viewEvents, viewAudit } from "./js/views/events.js?v=20261227m";
import { viewSettings } from "./js/views/settings.js?v=20261227m";
import { viewRules } from "./js/views/rules.js?v=20261227m";
import { viewSchedules } from "./js/views/schedules.js?v=20261227m";
import { viewPanels } from "./js/views/panels.js?v=20261227m";
import { viewApprovals } from "./js/views/approvals.js?v=20261227m";
import { viewReviews } from "./js/views/reviews.js?v=20261227m";
import { viewGallery } from "./js/views/gallery.js?v=20261227m";
import { viewSharedLists } from "./js/views/sharedlists.js?v=20261227m";
import * as dashboard from "./js/views/dashboard.js?v=20261227m";
import * as groups from "./js/views/groups.js?v=20261227m";
import * as joins from "./js/views/joins.js?v=20261227m";
import * as chat from "./js/views/chat.js?v=20261227m";
import * as events from "./js/views/events.js?v=20261227m";
import * as settings from "./js/views/settings.js?v=20261227m";
import * as rules from "./js/views/rules.js?v=20261227m";
import * as schedules from "./js/views/schedules.js?v=20261227m";
import * as panels from "./js/views/panels.js?v=20261227m";
import * as approvals from "./js/views/approvals.js?v=20261227m";
import * as reviews from "./js/views/reviews.js?v=20261227m";
import * as gallery from "./js/views/gallery.js?v=20261227m";
import * as sharedlists from "./js/views/sharedlists.js?v=20261227m";

/* 内联 onclick/onchange 依赖全局函数：统一暴露 */
Object.assign(window, core, dashboard, groups, joins, chat, events, settings, rules, schedules, panels, approvals, reviews, gallery, sharedlists);

export const ROUTES = [
  { id: "dashboard", name: "总览", ico: "▦" },
  { id: "groups", name: "群管理", ico: "◉" },
  { id: "reviews", name: "待复核", ico: "⚖" },
  { id: "gallery", name: "图片归档", ico: "▧" },
  { id: "sharedlists", name: "共享名单", ico: "⛨" },
  { id: "approvals", name: "审批策略", ico: "☑" },
  { id: "panels", name: "指令面板", ico: "▤" },
  { id: "rules", name: "规则", ico: "⚑" },
  { id: "schedules", name: "定时", ico: "◷" },
  { id: "chat", name: "对话", ico: "✦" },
  { id: "events", name: "事件", ico: "≡" },
  { id: "audit", name: "审计", ico: "✓" },
  { id: "settings", name: "设置", ico: "⚙" },
];

export function navHtml(active) {
  return ROUTES.map(r => `<a href="#/${r.id}" class="${r.id === active ? "on" : ""}">
    <span class="ico">${r.ico}</span>${r.name}${r.soon ? '<span class="soon">P1</span>' : ""}</a>`).join("");
}

export async function route() {
  const id = (location.hash.replace(/^#\/?/, "") || "dashboard").split("/")[0];
  $$("#nav a").forEach(a => a.classList.toggle("on", a.getAttribute("href") === `#/${id}`));
  if (state.timer) { clearInterval(state.timer); state.timer = null; }
  const fn = { dashboard: viewDashboard, groups: viewGroups, reviews: viewReviews,
    gallery: viewGallery, sharedlists: viewSharedLists, approvals: viewApprovals, panels: viewPanels, rules: viewRules,
    schedules: viewSchedules, chat: viewChat, events: viewEvents,
    audit: viewAudit, settings: viewSettings }[id];
  await (fn || viewDashboard)();
}

/* ---------------- 总览 ---------------- */

export async function doLogin() {
  const pw = $("#pwd").value;
  const j = await api("/panel/api/login", { method: "POST", body: JSON.stringify({ password: pw }) });
  if (j.ok) { $("#pwd").value = ""; await boot(); }
  else { $("#loginHint").textContent = j.error || "登录失败"; }
}

export async function softStarPrompt() {
  const j = await api("/panel/api/prompt/star").catch(() => ({ ok: false }));
  if (!j.ok || !j.data || !j.data.show) return;
  const d = j.data;
  const repo = d.repo || "cd1005-art/QQBOT";
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal">
    <h3>这个小工具如果对你有用</h3>
    <p>去 GitHub 点个 Star 就是最好的支持。提示间隔 ${d.interval_hours ? d.interval_hours + " 小时" : "仅此一次"}，
    点「以后再说」不会影响任何功能。</p>
    <div class="row" style="justify-content:flex-end">
      <button class="btn ghost" data-x="0">以后再说</button>
      <a class="btn pri" style="text-decoration:none" target="_blank" rel="noopener"
         href="https://github.com/${esc(repo)}" data-x="1">去点 Star</a>
    </div></div>`;
  mask.addEventListener("click", async e => {
    const b = e.target.closest("[data-x]");
    if (!b) return;
    document.body.removeChild(mask);
    await api("/panel/api/prompt/star/dismiss", { method: "POST" }).catch(() => {});
  });
  document.body.appendChild(mask);
}

export async function starGate() {
  const j = await api("/panel/api/star").catch(() => ({ ok: false }));
  if (!j.ok || !j.data || !j.data.required) return true;
  const d = j.data;
  if (d.starred) return true;

  const box = $("#stargate");
  box.classList.remove("hide");
  $("#login").classList.add("hide");
  $("#app").classList.add("hide");
  const repo = d.repo || "cd1005-art/QQBOT";
  $("#starRepo").textContent = `本项目完全免费，使用前请为 ${repo} 点一个 Star`;
  $("#starLink").href = `https://github.com/${repo}`;
  // checking=true 表示尚未检测/检测进行中，不能当成“验证通过”，提示用户手动点击重新检测（R6-02）
  $("#starMsg").textContent = d.checking
    ? "尚未完成检测，请点击下方「重新检测」"
    : (d.user
      ? `正在校验 GitHub 用户：${d.user}${d.error ? " · " + d.error : ""}`
      : (d.error || "未配置 GitHub 用户名"));
  return false;
}

export async function recheckStar() {
  $("#starMsg").textContent = "检测中…";
  let j;
  try {
    j = await api("/panel/api/star/check", { method: "POST" });
  } catch (e) {
    $("#starMsg").textContent = "网络请求失败，请重试";  // 断网/401 时不能停在“检测中…”（R7-04）
    return;
  }
  if (!j.ok) {
    // 500/502/503 等会以 {ok:false,error} 返回：必须报服务错误，不能误报成“还没点 Star”（R8-S2）
    $("#starMsg").textContent = j.error || "检测服务请求失败，请稍后重试";
    return;
  }
  const d = j.data || {};
  if (d.starred && !d.checking) {
    $("#stargate").classList.add("hide");
    toast("验证通过，感谢支持", "ok");
    boot();
  } else {
    $("#starMsg").textContent = d.checking
      ? "检测中，请稍后重试"
      : (d.error || "还没检测到 Star，点完稍等几秒再试");
  }
}

export async function boot() {
  const me = await api("/panel/api/me").catch(() => ({ ok: false }));
  if (!me.ok) return showLogin();
  state.me = me.data;
  softStarPrompt();
  $("#login").classList.add("hide");
  $("#app").classList.remove("hide");
  $("#nav").innerHTML = navHtml((location.hash.replace(/^#\/?/, "") || "dashboard").split("/")[0]);
  $("#lockState").innerHTML = me.data.dry_run
    ? '<span class="badge warn">dry_run 锁定</span>'
    : '<span class="badge ok">可执行</span>';
  if ($("#verState")) $("#verState").textContent = "QQBOT v" + (me.data.version || "-");
  const o = await api("/panel/api/overview");
  if (o.ok) {
    $("#botName").textContent = o.data.bot?.name || "未连接";
    $("#dotState").className = "dot" + (o.data.bot?.error ? " warn" : "");
  }
  await route();
}

window.addEventListener("hashchange", () => { if (!$("#app").classList.contains("hide")) route(); });
window.addEventListener("DOMContentLoaded", async () => {
  initTheme();
  if (!(await starGate())) return;
  const me = await api("/panel/api/me").catch(() => ({ ok: false }));
  if (me.ok) boot(); else showLogin();
});
window.addEventListener("keydown", e => { if (e.key === "Enter" && $("#login") && !$("#login").classList.contains("hide")) doLogin(); });

/* 入口自身函数同样给内联 handler 用 */
Object.assign(window, { route, navHtml, doLogin, softStarPrompt, starGate, recheckStar, boot, showLogin });
