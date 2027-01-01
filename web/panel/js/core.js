/* QQBOT 控制台模块：core（ES module，无构建） */

export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
export const state = { editingRule: null, me: null, overview: null, groups: [], group: null, gtab: "overview", timer: null };

/* ---------------- 基础工具 ---------------- */

export function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

export function ts(t, withDate = true) {
  if (!t) return "-";
  const d = new Date(t * 1000);
  const p = n => String(n).padStart(2, "0");
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}`;
  return withDate ? `${p(d.getMonth() + 1)}-${p(d.getDate())} ${hm}` : hm;
}

export function ago(t) {
  if (!t) return "-";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - t));
  if (s < 60) return `${s}s 前`;
  if (s < 3600) return `${Math.floor(s / 60)}m 前`;
  if (s < 86400) return `${Math.floor(s / 3600)}h 前`;
  return `${Math.floor(s / 86400)}d 前`;
}

export function pretty(s) { try { return JSON.stringify(JSON.parse(s), null, 2); } catch (e) { return String(s || ""); } }

/* CSRF Token：登录响应或 /panel/api/me 下发，写请求放在 X-CSRF-Token 头（跨站页面读不到也带不上） */
let _csrf = "";
export function setCsrf(t) { _csrf = String(t || ""); }

export async function api(path, opt = {}) {
  const method = String(opt.method || "GET").toUpperCase();
  const headers = { "Content-Type": "application/json", ...(opt.headers || {}) };
  if (method !== "GET" && _csrf) headers["X-CSRF-Token"] = _csrf;
  let r, txt;
  try {
    r = await fetch(path, { credentials: "same-origin", ...opt, headers });
    txt = await r.text();
  } catch (e) {
    // 断网 / 服务端断连统一兜底：返回可读失败结果并提示，避免各视图未 catch 导致无反馈（S-7）
    toast("网络请求失败，请稍后重试", "bad");
    return { ok: false, error: "网络请求失败，请稍后重试", network: true };
  }
  let j; try { j = JSON.parse(txt); } catch (e) { j = { ok: false, error: txt.slice(0, 300) || `HTTP ${r.status}` }; }
  if (r.status === 401) { showLogin(); throw new Error("未登录"); }
  if (j && j.ok && j.data && j.data.csrf) setCsrf(j.data.csrf);
  return j;
}

/* ---------------- 浮层组件 ---------------- */

export function showLogin() {
  setCsrf("");  // 会话失效时清掉旧 Token，避免用过期 Token 继续提交
  $("#login").classList.remove("hide");
  $("#app").classList.add("hide");
}

export let toastTimer = null;

export function toast(msg, kind = "") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = `toast show ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast"; }, 3600);
}

export function confirmBox(title, text, danger = false) {
  return new Promise(resolve => {
    const mask = document.createElement("div");
    mask.className = "mask";
    mask.innerHTML = `<div class="modal">
      <h3>${esc(title)}</h3><p>${esc(text)}</p>
      <div class="row"><button class="btn ghost" data-x="0">取消</button>
      <button class="btn ${danger ? "bad" : "pri"}" data-x="1">确认执行</button></div></div>`;
    mask.addEventListener("click", e => {
      const b = e.target.closest("[data-x]");
      if (b) { document.body.removeChild(mask); resolve(b.dataset.x === "1"); }
      else if (e.target === mask) { document.body.removeChild(mask); resolve(false); }
    });
    document.body.appendChild(mask);
  });
}

export function drawer(title, html) {
  const mask = document.createElement("div");
  mask.className = "drawer-mask";
  mask.innerHTML = `<div class="drawer"><header><b>${esc(title)}</b><span class="sp" style="flex:1"></span>
    <button class="btn sm" data-close>关闭</button></header><div class="body">${html}</div></div>`;
  mask.addEventListener("click", e => {
    if (e.target === mask || e.target.closest("[data-close]")) document.body.removeChild(mask);
  });
  document.body.appendChild(mask);
  return mask;
}

/* ---------------- 主题（深色 / 浅色，localStorage 记忆） ---------------- */

export function applyTheme(theme) {
  const light = theme === "light";
  if (light) document.documentElement.dataset.theme = "light";
  else document.documentElement.removeAttribute("data-theme");
  const btn = $("#themeBtn");
  if (btn) btn.textContent = light ? "☀" : "☾";
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = light ? "#f3f5f9" : "#0e1116";
}

export function initTheme() {
  let t = "dark";
  try { t = localStorage.getItem("qqbot-theme") || "dark"; } catch (e) { /* 隐私模式忽略 */ }
  applyTheme(t);
}

export function toggleTheme() {
  const light = document.documentElement.dataset.theme !== "light";
  try { localStorage.setItem("qqbot-theme", light ? "light" : "dark"); } catch (e) { /* 忽略 */ }
  applyTheme(light ? "light" : "dark");
  toast(`已切换到${light ? "浅色" : "深色"}主题`, "ok");
}

export function skeleton(rows = 5) {
  return `<div class="panel-b">${Array.from({ length: rows }, () => `<div class="skel"></div>`).join("")}</div>`;
}

export function empty(title, hint = "") {
  return `<div class="empty"><b>${esc(title)}</b>${esc(hint)}</div>`;
}

/* ---------------- 折线图 ---------------- */

export function lineChart(data, opt = {}) {
  const w = 720, h = opt.height || 150, pad = { l: 30, r: 8, t: 10, b: 18 };
  const pts = data && data.length ? data : [];
  if (!pts.length) return empty("暂无数据");
  const max = Math.max(1, ...pts.map(d => d.n));
  const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
  const x = i => pad.l + (pts.length === 1 ? iw / 2 : (i / (pts.length - 1)) * iw);
  const y = v => pad.t + ih - (v / max) * ih;
  const line = pts.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(d.n).toFixed(1)}`).join(" ");
  const area = `${line} L${x(pts.length - 1).toFixed(1)},${(pad.t + ih).toFixed(1)} L${x(0).toFixed(1)},${(pad.t + ih).toFixed(1)} Z`;
  const labels = [0, 1, 2].map(k => {
    const v = Math.round((max / 2) * (2 - k));
    const yy = pad.t + (ih / 2) * k;
    return `<line class="grid" x1="${pad.l}" y1="${yy}" x2="${w - pad.r}" y2="${yy}"/>
            <text x="4" y="${yy + 3}">${v}</text>`;
  }).join("");
  const ticks = pts.map((d, i) => i % 6 === 0
    ? `<text x="${x(i) - 12}" y="${h - 4}">${ts(d.bucket, false)}</text>` : "").join("");
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <defs><linearGradient id="grad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#4f8cff" stop-opacity=".55"/>
      <stop offset="100%" stop-color="#4f8cff" stop-opacity="0"/>
    </linearGradient></defs>
    ${labels}<path class="area" d="${area}"/><path class="line" d="${line}"/>${ticks}</svg>`;
}

/* ---------------- 路由 ---------------- */

export function who(nick, openid, fallback = "未知") {
  const o = openid || "";
  if (!o) return "—";
  const name = (nick || "").trim() || fallback;
  const short = o.length > 6 ? o.slice(-6) : o;
  return `<span title="${esc(o)}" class="who" data-openid="${esc(o)}"
    style="cursor:copy" onclick="copyText(this.dataset.openid)">${esc(name)}
    <span style="color:var(--muted);font-size:11.5px">（${esc(short)}）</span></span>`;
}

export function copyText(t) {
  navigator.clipboard?.writeText(t).then(() => toast("已复制成员编号", "ok")).catch(() => {});
}

export function groupLabel(g) {
  const t = (g.title || "").trim();
  const short = g.group_openid ? g.group_openid.slice(0, 8) + "…" : "";
  return t ? `${t}（${short}）` : short;
}

export function groupName(gid) {
  const g = (state.groups || []).find(x => x.group_openid === gid);
  return g && g.title ? `${g.title}（${gid.slice(0, 8)}…）` : gid.slice(0, 10) + "…";
}

export function card(k, v, d) {
  return `<div class="card"><div class="k">${esc(k)}</div><div class="v">${v == null ? 0 : v}</div>
    <div class="d">${esc(d || "")}</div></div>`;
}

export function splitList(s) {
  return String(s || "").split(/[\s,，;；]+/).map(x => x.trim()).filter(Boolean);
}

export function safeJson(s, d) { try { return JSON.parse(s); } catch (e) { return d; } }
