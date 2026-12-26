/* QQBOT 控制台模块：views/gallery（ES module，无构建） */
import { api, empty, esc, skeleton, toast, ts, $ } from "../core.js?v=20261226n";

export async function viewGallery() {
  $("#main").innerHTML = `<div class="topbar"><h1>图片归档</h1><span class="sp"></span>
      <span class="meta" id="imgMeta"></span>
      <button class="btn sm" onclick="loadGallery()">刷新</button></div>
    <div class="panel"><div class="panel-b" id="imgBox">${skeleton(4)}</div></div>`;
  loadGallery();
}

export async function loadGallery() {
  const box = $("#imgBox");
  if (!box) return;
  const j = await api("/panel/api/images?limit=200");
  if (!j.ok) { box.innerHTML = empty("读取失败", j.error || "接口错误"); return; }
  const d = j.data || {};
  const items = d.items || [];
  if ($("#imgMeta")) {
    const mb = ((d.bytes || 0) / 1024 / 1024).toFixed(2);
    $("#imgMeta").textContent = `共 ${d.count ?? items.length} 张 · ${mb} MB`;
  }
  if (!items.length) {
    box.innerHTML = empty("还没有归档图片", "开启图片归档后，审核过的图片与 AI 生成的图片会自动上传到图床并记在这里");
    return;
  }
  box.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px">
    ${items.map(it => `<div class="card" style="padding:10px">
      <a href="${esc(it.url)}" target="_blank" rel="noopener" title="打开原图">
        <img src="${esc(it.url)}" loading="lazy" alt="归档图片"
             style="width:100%;height:150px;object-fit:cover;border-radius:8px;background:var(--panel2);display:block"></a>
      <div class="row mt8" style="gap:6px;flex-wrap:wrap">
        <span class="badge">${esc(it.source || "unknown")}</span>
        ${it.width && it.height ? `<span class="badge info">${it.width}×${it.height}</span>` : ""}
        ${it.size ? `<span class="badge">${Math.round(it.size / 1024)} KB</span>` : ""}
      </div>
      <div style="color:var(--muted);font-size:11.5px;margin-top:6px">${ts(it.created_at)}</div>
      <div class="row mt8" style="gap:6px">
        <button class="btn sm" onclick="copyGalleryUrl(${JSON.stringify(String(it.url)).replace(/"/g, "&quot;")})">复制链接</button>
      </div>
    </div>`).join("")}
  </div>`;
}

export function copyGalleryUrl(url) {
  if (navigator.clipboard) {
    navigator.clipboard.writeText(url).then(() => toast("已复制图片链接", "ok")).catch(() => {});
  } else {
    toast("剪贴板不可用", "bad");
  }
}
