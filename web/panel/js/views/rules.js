/* QQBOT 控制台模块：views/rules（ES module，无构建） */
import { ago, api, confirmBox, empty, esc, groupLabel, safeJson, skeleton, state, toast, $, $$ } from "../core.js?v=20270101f";
import { disposalTable } from "./groups.js?v=20270101f";

export const ACTION_TEXT = { recall: "撤回", mute: "禁言", recall_mute: "撤回+禁言",
                      reply: "回复", recall_reply: "撤回+回复", warn: "警告", recall_warn: "撤回+警告" };

export async function viewRules() {
  $("#main").innerHTML = `<div class="topbar"><h1>规则</h1><span class="sp"></span>
    <span class="meta">命中即处置，处置结果写入「处置记录」</span>
    <button class="btn pri" onclick="toggleRuleForm()">新建规则</button></div>
    <div class="panel" id="lexCard"><div class="panel-h">违禁词词库<span class="sp"></span>
      <span class="hint" id="lexStat">一次粘几十个脏话 / 广告词，命中即按统一动作处置</span></div>
      <div class="panel-b">
        <div class="row" style="align-items:flex-end;margin-bottom:10px">
          <label style="display:flex;gap:8px;align-items:center;font-size:13px;margin-bottom:6px">
            <input type="checkbox" id="lexOn" style="width:auto"> 启用</label>
          <label class="field" style="margin:0;width:180px"><span>命中动作</span>
            <select id="lexAction">
              <option value="recall">仅撤回</option>
              <option value="mute">仅禁言</option>
              <option value="recall_mute">撤回 + 禁言</option>
              <option value="warn">警告（累计阶梯）</option>
              <option value="recall_warn">撤回 + 警告</option>
            </select></label>
          <label class="field" style="margin:0;width:110px"><span>禁言分钟</span>
            <input id="lexMinutes" type="number" min="1" max="43200" value="10"></label>
          <label class="field" style="margin:0;width:200px"><span>适用成员</span>
            <select id="lexRole">
              <option value="all">全部成员</option>
              <option value="member">仅普通成员（跳过管理员/群主）</option>
              <option value="admin">仅管理员/群主</option>
            </select></label>
          <button class="btn pri" onclick="saveLexicon()">保存配置</button>
        </div>
        <div class="row" style="align-items:flex-end">
          <label class="field grow" style="margin:0"><span>批量导入（每行一个词，也支持逗号 / 顿号 / 分号分隔，单次最多 2000 条）</span>
            <textarea id="lexWords" style="min-height:74px" placeholder="加微信&#10;刷单返现&#10;代开发票"></textarea></label>
          <label class="field" style="margin:0;width:130px"><span>类别</span>
            <select id="lexCat">
              <option value="dirty">脏话</option>
              <option value="ads">广告</option>
              <option value="custom" selected>自定义</option>
            </select></label>
          <button class="btn" id="lexImportBtn" onclick="importLexicon()">导入词条</button>
        </div>
      </div>
      <div class="flush" id="lexBox">${skeleton(3)}</div>
    </div>
    <div class="panel" id="visionChatCard"><div class="panel-h">图片识别<span class="sp"></span>
      <span class="hint">让模型看懂图，参与群聊回答</span></div>
      <div class="panel-b" style="border-bottom:1px solid var(--line)">
        <div class="row" style="justify-content:space-between">
          <div>
            <b style="font-size:13px">网络找图</b>
            <div class="hint" style="color:var(--muted);font-size:12px">
              群友说「来张二次元图片」「找张搞笑图」时，从图源找一张发到群里。支持：二次元、动漫、搞笑、沙雕、恐怖、风景、宠物、猫、狗、游戏、汽车、美食、美女。</div>
          </div>
          <label style="display:flex;gap:8px;align-items:center;font-size:13px">
            <input type="checkbox" id="vSearchOn" style="width:auto" onchange="saveVisionLite()"> 启用找图</label>
        </div>
        <div class="mt12" style="border-top:1px solid var(--line);padding-top:10px">
          <div class="hint" style="color:var(--muted);font-size:12px;margin-bottom:6px">
            允许的类别（<b style="color:#f7dca0">必须勾选才生效</b>；一个都不勾 = 全部禁止。美女/恐怖/沙雕易触发平台审核）</div>
          <div class="row" id="vCats" style="gap:12px"></div>
        </div>
        <div class="row" id="sinkRow" style="border-top:1px solid var(--line);margin-top:10px;padding-top:10px"></div>
      </div>
      <div class="panel-b">
        <div class="row" style="justify-content:space-between">
          <div>
            <b style="font-size:13px">对话时理解图片</b>
            <div class="hint" style="color:var(--muted);font-size:12px">
              开启后，@机器人 发图（或图配文字）会把图片一起交给模型；关闭则只按文字回答。</div>
          </div>
          <label style="display:flex;gap:8px;align-items:center;font-size:13px">
            <input type="checkbox" id="vChatOn" style="width:auto" onchange="saveVisionLite()"> 启用识别</label>
        </div>
      </div>
    </div>

    <div class="panel" id="visionCard"><div class="panel-h">图片审核<span class="sp"></span>
      <span class="hint">视觉模型判断违规，命中即处置</span></div>
      <div class="panel-b">
        <div class="row" style="align-items:flex-end;margin-bottom:10px">
          <label style="display:flex;gap:8px;align-items:center;font-size:13px;margin-bottom:6px">
            <input type="checkbox" id="vOn" style="width:auto"> 启用</label>
          <label class="field" style="margin:0;width:190px"><span>模型</span>
            <input id="vModel" placeholder="留空跟随对话模型"></label>
          <label class="field" style="margin:0;width:160px"><span>违规动作</span>
            <select id="vAction">
              <option value="recall_mute">撤回 + 禁言</option>
              <option value="recall">仅撤回</option>
              <option value="mute">仅禁言</option>
              <option value="none">只记录</option>
            </select></label>
          <label class="field" style="margin:0;width:110px"><span>禁言分钟</span>
            <input id="vMinutes" value="10"></label>
          <label class="field grow" style="margin:0"><span>违规提示（留空不发言）</span>
            <input id="vNotice" placeholder="图片违规，已处理"></label>
        </div>
        <label class="field" style="margin-bottom:8px"><span>判定提示词（留空用内置）</span>
          <textarea id="vPrompt" placeholder="留空使用内置提示词：只输出 JSON"></textarea></label>
        <div class="row">
          <button class="btn pri" id="vSaveBtn" onclick="saveVision()">保存审核配置</button>
          <span class="hint" id="vStat" style="color:var(--muted);font-size:12px"></span>
        </div>
      </div>
      <div class="flush" id="vResults"></div>
    </div>
    <div class="panel" id="textModCard"><div class="panel-h">文本广告 AI 审核<span class="sp"></span>
      <span class="hint">预筛 + 对话模型判断广告 / 引流（复用对话模型）</span></div>
      <div class="panel-b">
        <div class="row" style="align-items:flex-end;margin-bottom:10px">
          <label style="display:flex;gap:8px;align-items:center;font-size:13px;margin-bottom:6px">
            <input type="checkbox" id="tmOn" style="width:auto"> 启用</label>
          <label class="field" style="margin:0;width:180px"><span>命中动作</span>
            <select id="tmAction">
              <option value="recall_mute">撤回 + 禁言</option>
              <option value="recall">仅撤回</option>
              <option value="mute">仅禁言</option>
              <option value="none">只记审计</option>
            </select></label>
          <label class="field" style="margin:0;width:120px"><span>禁言分钟</span>
            <input id="tmMinutes" type="number" min="1" max="43200" value="10"></label>
          <label class="field grow" style="margin:0"><span>使用模型</span>
            <input id="tmModel" disabled></label>
        </div>
        <div class="row" style="gap:14px;margin-bottom:10px">
          <label style="display:flex;gap:8px;align-items:center;font-size:13px">
            <input type="checkbox" id="tmLink" style="width:auto"> 检测消息中的链接（只读抓取标题/摘要交模型判断钓鱼、诈骗、色情等）</label>
          <label class="field" style="margin:0;width:150px"><span>抓取超时（秒）</span>
            <input id="tmLinkTimeout" type="number" min="1" max="30" value="8"></label>
        </div>
        <label class="field" style="margin-bottom:8px"><span>判定提示词（留空用内置；需输出 JSON）</span>
          <textarea id="tmPrompt" placeholder="留空使用内置广告审核提示词"></textarea></label>
        <div class="row"><button class="btn pri" onclick="saveTextMod()">保存文本审核配置</button>
          <span class="hint" id="tmHint" style="color:var(--muted);font-size:12px"></span></div>
      </div>
    </div>
    <div class="panel" id="batchAuditCard"><div class="panel-h">整窗批量 AI 审核<span class="sp"></span>
      <span class="hint">每 60 秒汇总窗口内新消息一次送模型，落在 2 分钟撤回窗口内处置</span></div>
      <div class="panel-b">
        <div class="row" style="align-items:flex-end;margin-bottom:10px">
          <label style="display:flex;gap:8px;align-items:center;font-size:13px;margin-bottom:6px">
            <input type="checkbox" id="baOn" style="width:auto"> 启用</label>
          <label class="field" style="margin:0;width:180px"><span>命中动作</span>
            <select id="baAction">
              <option value="recall_mute">撤回 + 禁言</option>
              <option value="recall">仅撤回</option>
              <option value="mute">仅禁言</option>
              <option value="none">仅记录</option>
            </select></label>
          <label class="field" style="margin:0;width:120px"><span>禁言分钟</span>
            <input id="baMinutes" type="number" min="1" max="43200" value="10"></label>
          <label class="field" style="margin:0;width:140px"><span>间隔（秒，10~600）</span>
            <input id="baInterval" type="number" min="10" max="600" value="60"></label>
          <label class="field" style="margin:0;width:160px"><span>回看窗口（秒，10~600）</span>
            <input id="baWindow" type="number" min="10" max="600" value="90"></label>
        </div>
        <label class="field" style="margin-bottom:8px"><span>批量审核提示词（留空用内置；需输出 JSON 数组）</span>
          <textarea id="baPrompt" placeholder="留空使用内置批量审核提示词"></textarea></label>
        <div class="row"><button class="btn pri" onclick="saveBatchAudit()">保存批量审核配置</button>
          <span class="hint" id="baHint" style="color:var(--muted);font-size:12px"></span></div>
        <div class="hint mt8" style="color:var(--muted);font-size:12px">
          与实时规则/图片/文本审核互补：已有处置记录的消息自动跳过；同批同一成员只禁言一次；超出 2 分钟的消息只禁言不撤回；默认关闭，复用对话模型。</div>
      </div>
    </div>
    <div class="panel hide" id="ruleForm"><div class="panel-h" id="ruleFormTitle">新建规则</div><div class="panel-b">
      <div class="row" style="align-items:flex-end">
        <label class="field" style="margin:0;width:220px"><span>名称</span><input id="rName" placeholder="例如：广告词拦截"></label>
        <label class="field" style="margin:0;width:130px"><span>匹配方式</span>
          <select id="rType"><option value="contains">包含</option><option value="regex">正则</option></select></label>
        <label class="field grow" style="margin:0"><span>匹配内容</span><input id="rPattern" placeholder="广告 / 加群 / https?://"></label>
        <label class="field" style="margin:0;width:150px"><span>动作</span>
          <select id="rAction" onchange="syncMinutes()">
            <option value="recall">撤回</option>
            <option value="mute">禁言</option>
            <option value="recall_mute">撤回 + 禁言</option>
            <option value="reply">关键词回复</option>
            <option value="recall_reply">撤回 + 回复</option>
            <option value="warn">警告（累计阶梯，不撤回不禁言）</option>
            <option value="recall_warn">撤回 + 警告（累计阶梯）</option>
          </select></label>
        <label class="field" style="margin:0;width:110px"><span>禁言分钟</span><input id="rMinutes" value="10" disabled></label>
        <label class="field" style="margin:0;width:210px"><span>适用成员</span>
          <select id="rRole">
            <option value="all">全部成员</option>
            <option value="member">仅普通成员（跳过管理员/群主）</option>
            <option value="admin">仅管理员/群主</option>
          </select></label>
      </div>
      <label class="field mt12 hide" id="rReplyWrap"><span>回复内容（被动回复，随原消息发出）</span>
        <textarea id="rReply" placeholder="例如：本群禁止发广告，请自重。"></textarea></label>
      <div class="row mt12" style="align-items:flex-end">
        <label class="field" style="margin:0;width:170px"><span>生效时段</span>
          <select id="rHoursMode" onchange="syncHours()">
            <option value="all">全天生效</option>
            <option value="custom">仅指定时段</option>
          </select></label>
        <div id="rHoursWrap" class="row hide" style="gap:8px;align-items:flex-end;margin:0">
          <label class="field" style="margin:0;width:104px"><span>开始</span>
            <input id="rHoursStart" type="time" value="23:00" onchange="syncHours()"></label>
          <label class="field" style="margin:0;width:104px"><span>结束</span>
            <input id="rHoursEnd" type="time" value="07:00" onchange="syncHours()"></label>
        </div>
        <div class="hint" id="rHoursHint" style="font-size:11.5px;color:var(--muted);padding-bottom:6px"></div>
      </div>
      <div class="mt12" style="font-size:12px;color:var(--sub);margin-bottom:6px">作用群（不勾选 = 全部群）</div>
      <div id="rGroups" class="row" style="gap:14px"></div>
      <div class="row mt12">
        <input id="rTestText" class="grow" placeholder="测试文本：粘贴一段话验证是否命中">
        <label class="field" style="margin:0;width:132px"><span>以谁的身份测</span>
          <select id="rTestRole">
            <option value="member">普通成员</option>
            <option value="admin">管理员/群主</option>
          </select></label>
        <label class="field" style="margin:0;width:170px"><span>成员编号（单群豁免）</span>
          <input id="rTestMember" placeholder="仅勾 1 个作用群时生效" title="仅勾选 1 个作用群时，用于预演共享白名单豁免"></label>
        <button class="btn" onclick="testRule()">试一试</button>
        <button class="btn pri" id="ruleSaveBtn" onclick="saveRule()">保存规则</button>
        <button class="btn hide" id="ruleCancelBtn" onclick="cancelRuleEdit()">取消编辑</button>
      </div>
      <div class="hint mt8" id="rTestOut" style="font-size:12px;color:var(--muted)"></div>
    </div></div>
    <div class="panel"><div class="flush" id="ruleBox">${skeleton(4)}</div></div>`;
  const g = await api("/panel/api/groups");
  state.groups = g.ok ? g.data : [];
  $("#rGroups").innerHTML = state.groups.length
    ? state.groups.map(x => `<label style="display:flex;gap:6px;align-items:center;font-size:12.5px">
        <input type="checkbox" class="rg" value="${esc(x.group_openid)}" style="width:auto" title="${esc(x.group_openid)}">
        <span>${esc(groupLabel(x))}</span></label>`).join("")
    : '<span class="hint" style="color:var(--muted);font-size:12px">暂无群</span>';
  loadRules();
  loadLexicon();
  loadVision();
  loadTextMod();
  loadBatchAudit();
}

export async function loadBatchAudit() {
  const j = await api("/panel/api/batchaudit");
  if (!j.ok || !$("#baOn")) return;
  const d = j.data || {};
  $("#baOn").checked = !!d.enabled;
  $("#baAction").value = d.action || "recall_mute";
  $("#baMinutes").value = d.minutes || 10;
  $("#baInterval").value = d.interval || 60;
  $("#baWindow").value = d.window_seconds || 90;
  $("#baPrompt").value = d.prompt || "";
  $("#baHint").textContent = d.has_llm_key
    ? (d.enabled ? "已启用：每轮把窗口内新消息打包交模型判断" : "当前未启用")
    : "未配置对话模型 API Key";
}

export async function saveBatchAudit() {
  const body = {
    enabled: $("#baOn").checked,
    action: $("#baAction").value,
    minutes: parseInt($("#baMinutes").value || "10", 10),
    interval: parseInt($("#baInterval").value || "60", 10),
    window_seconds: parseInt($("#baWindow").value || "90", 10),
    prompt: $("#baPrompt").value.trim(),
  };
  const j = await api("/panel/api/batchaudit", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("整窗批量审核配置已保存", "ok"); loadBatchAudit(); }
  else toast("保存失败：" + j.error, "bad");
}

export async function loadTextMod() {
  const j = await api("/panel/api/textmod");
  if (!j.ok || !$("#tmOn")) return;
  const d = j.data || {};
  $("#tmOn").checked = !!d.enabled;
  $("#tmAction").value = d.action || "recall_mute";
  $("#tmMinutes").value = d.minutes || 10;
  $("#tmModel").value = d.has_llm_key ? (d.model || "-") : "未配置对话模型 API Key";
  $("#tmPrompt").value = d.prompt || "";
  if ($("#tmLink")) $("#tmLink").checked = d.link_check !== false;
  if ($("#tmLinkTimeout")) $("#tmLinkTimeout").value = d.link_timeout || 8;
  $("#tmHint").textContent = d.enabled ? "已启用：命中的可疑消息会交模型判断" : "当前未启用";
}

export async function saveTextMod() {
  const body = {
    enabled: $("#tmOn").checked,
    action: $("#tmAction").value,
    minutes: parseInt($("#tmMinutes").value || "10", 10),
    prompt: $("#tmPrompt").value.trim(),
    link_check: !!($("#tmLink") || {}).checked,
    link_timeout: parseInt(($("#tmLinkTimeout") || {}).value || "8", 10),
  };
  const j = await api("/panel/api/textmod", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("文本广告审核配置已保存", "ok"); loadTextMod(); }
  else toast("保存失败：" + j.error, "bad");
}

export async function loadVision() {
  const j = await api("/panel/api/vision");
  if (!j.ok || !$("#vOn")) return;
  const d = j.data;
  $("#vOn").checked = !!d.enabled;
  $("#vChatOn").checked = !!d.chat_enabled;
  $("#vSearchOn").checked = !!d.image_search;
  const RISKY = ["美女", "恐怖", "沙雕"];
  const picked = (d.categories || []);
  $("#vCats").innerHTML = (d.all_categories || []).map(k => `
    <label style="display:flex;gap:5px;align-items:center;font-size:12.5px;color:${RISKY.includes(k) ? "#f7dca0" : "inherit"}">
      <input type="checkbox" class="vcat" value="${esc(k)}" style="width:auto" ${(d.categories || []).includes(k) ? "checked" : ""}>
      ${esc(k)}${RISKY.includes(k) ? " ⚠" : ""}</label>`).join("")
    + (picked.length ? "" : `<span style="font-size:12px;color:#f7dca0">当前没有勾选任何类别，找图不会生效</span>`);
  $("#vModel").value = d.model_custom ? d.model : "";
  $("#vModel").placeholder = d.model_custom ? "" : `留空跟随：${d.model || "-"}`;
  $("#vAction").value = d.action || "recall_mute";
  $("#vMinutes").value = d.minutes || 10;
  $("#vNotice").value = d.notice || "";
  $("#vPrompt").value = d.prompt || "";
  $("#vStat").textContent = `近 200 次操作中：识别 ${(d.usage || {}).checked || 0} 次，拦截 ${(d.usage || {}).blocked || 0} 次`;
  loadVisionResults();
  loadStorage();
}

export async function loadStorage() {
  const j = await api("/panel/api/storage");
  if (!j.ok || !$("#sinkRow")) return;
  const d = j.data;
  const mb = (d.bytes / 1024 / 1024).toFixed(2);
  $("#sinkRow").innerHTML = `
    <div style="flex:1">
      <b style="font-size:12.5px">图片归档</b>
      <span style="font-size:12px;color:var(--muted);margin-left:8px">
        ${d.has_token
          ? `已上传 ${d.count} 张 · ${mb} MB${d.last_at ? " · 最近 " + ago(d.last_at) : ""}`
          : "未配置 token，未启用"}
      </span>
    </div>
    <button class="btn sm ${d.enabled ? "pri" : ""}" onclick="toggleStorage(${d.enabled})">
      ${d.enabled ? "已开启" : "已关闭"}</button>`;
}

export async function toggleStorage(current) {
  const j = await api("/panel/api/storage", { method: "POST",
    body: JSON.stringify({ enabled: !current }) });
  if (j.ok) { toast(`图片归档已${!current ? "开启" : "关闭"}`, "ok"); loadStorage(); }
  else toast(j.error || "操作失败", "bad");
}

export async function saveVisionLite() {
  const j = await api("/panel/api/vision", { method: "POST",
    body: JSON.stringify({ chat_enabled: $("#vChatOn").checked,
                           image_search: $("#vSearchOn").checked }) });
  if (j.ok) toast("图片能力已更新", "ok");
  else { toast(j.error || "保存失败", "bad"); $("#vChatOn").checked = !$("#vChatOn").checked; }
}

export async function saveVision() {
  const btn = $("#vSaveBtn");
  const label = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "保存中…"; }
  const cats = $$(".vcat:checked").map(x => x.value);
  const body = { enabled: $("#vOn").checked, chat_enabled: $("#vChatOn").checked,
    categories: cats,
    model: $("#vModel").value.trim(),
    action: $("#vAction").value, minutes: parseInt($("#vMinutes").value || "10", 10),
    notice: $("#vNotice").value.trim(), prompt: $("#vPrompt").value.trim() };
  try {
    const j = await api("/panel/api/vision", { method: "POST", body: JSON.stringify(body) });
    if (j.ok) { toast("图片审核配置已保存", "ok"); loadVision(); }
    else toast(j.error || "保存失败", "bad");
  } catch (e) {
    toast("保存失败：" + e.message, "bad");
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = label; }
  }
}

export async function loadVisionResults() {
  const j = await api("/panel/api/vision/results?limit=8");
  const box = $("#vResults");
  if (!box) return;
  const rows = (j.ok ? j.data : []).filter(r => (r.action || "").startsWith("vision") || r.action === "vision-ok");
  box.innerHTML = rows.length
    ? disposalTable(rows)
    : empty("暂无识别记录", "群里有图片消息时会自动判断");
}

export function toggleRuleForm() {
  const box = $("#ruleForm");
  if (!box) return;
  const show = box.classList.contains("hide");
  box.classList.toggle("hide", !show);
  // 表单在图片审核面板下方，展开后滚到可见处并聚焦名称，否则点击右上角像没反应
  if (show) {
    box.scrollIntoView({ behavior: "smooth", block: "center" });
    const name = $("#rName");
    if (name) setTimeout(() => name.focus({ preventScroll: true }), 80);
  }
}

export function syncMinutes() {
  const a = $("#rAction").value;
  const needMute = a === "mute" || a === "recall_mute";
  const needReply = a === "reply" || a === "recall_reply";
  $("#rMinutes").disabled = !needMute;
  $("#rReplyWrap").classList.toggle("hide", !needReply);
}

export function ruleGroups() { return $$(".rg:checked").map(x => x.value); }

const DAY_TEXT = ["一", "二", "三", "四", "五", "六", "日"];

export function syncHours() {
  const mode = ($("#rHoursMode") || {}).value || "all";
  const wrap = $("#rHoursWrap");
  const hint = $("#rHoursHint");
  if (wrap) wrap.classList.toggle("hide", mode !== "custom");
  if (!hint) return;
  if (mode !== "custom") { hint.textContent = ""; return; }
  const s = ($("#rHoursStart") || {}).value || "";
  const e = ($("#rHoursEnd") || {}).value || "";
  if (!s || !e) { hint.textContent = "请填写开始与结束时间"; return; }
  hint.textContent = s > e ? `跨零点：${s} 到次日 ${e}` : `当天 ${s} 到 ${e}`;
}

export function hoursPayload() {
  const mode = ($("#rHoursMode") || {}).value || "all";
  if (mode !== "custom") return { all: true };
  return { start: ($("#rHoursStart") || {}).value || "",
           end: ($("#rHoursEnd") || {}).value || "",
           days: [0, 1, 2, 3, 4, 5, 6], tz: "Asia/Shanghai" };
}

export async function testRule() {
  const text = $("#rTestText").value;
  const pattern = ($("#rPattern") || {}).value || "";
  const member = (($("#rTestMember") || {}).value || "").trim();
  const body = { text, role: ($("#rTestRole") || {}).value || "member",
                 match_type: $("#rType").value, pattern,
                 active_hours: hoursPayload() };
  if (member) body.member = member;
  const groups = ruleGroups();
  if (groups.length === 1) body.group = groups[0];
  const j = await api("/panel/api/rules/test", { method: "POST", body: JSON.stringify(body) });
  const out = $("#rTestOut");
  if (!j.ok) { out.innerHTML = `<span class="badge bad">${esc(j.error)}</span>`; return; }
  const d = j.data || {};
  const act = (a) => ACTION_TEXT[a] || a;
  const lex = d.lexicon || null;
  // 当前填写内容的命中结果：即使已有别的启用规则也必须显示，
  // 否则管理员新建/修改规则时看不到自己写的匹配内容是否会命中
  const draft = pattern.trim()
    ? (d.hit ? '<span class="badge ok">当前填写的内容会命中</span>'
             : '<span class="badge">当前填写的内容未命中</span>')
    : "";
  const notes = [];
  const autoOff = d.group_auto_rules === false;
  if (autoOff) notes.push("该群已关闭自动处置，线上不会执行任何规则");
  if (d.whitelisted === true) notes.push("该成员在共享白名单中，线上会豁免全部规则");
  // 白名单豁免按单个群判定：未勾或勾了多个作用群时填成员编号不会生效，必须明示
  if (member && groups.length !== 1) {
    notes.push("白名单豁免按单个群判定，请仅勾选一个作用群后再测成员豁免");
  }
  const noteHtml = notes.length
    ? `<div style="margin-top:4px"><span class="badge warn">${esc(notes.join("；"))}</span></div>` : "";
  // 词库是规则循环之后的独立通道：命中要显示动作，跳过要给出原因（S-01）
  const lexLine = lex && lex.matched
    ? `<span class="badge ok">会命中：违禁词「${esc(lex.word)}」 → ${esc(act(lex.action))}${
        ["mute", "recall_mute"].includes(lex.action) ? ` ${lex.minutes || 10} 分钟` : ""}</span>`
    : "";
  // 群关闭自动处置时顶层已说明，逐条重复同一原因只造成噪音；其它原因仍保留
  const dupAutoOff = (reason) => autoOff && reason.includes("该群已关闭自动处置");
  const lexSkip = lex && !lex.matched && lex.skip_reason && !dupAutoOff(lex.skip_reason)
    ? `<div style="color:var(--muted);font-size:11.5px">· 违禁词词库：${esc(lex.skip_reason)}</div>` : "";
  const scopeNoteHtml = d.scope_note
    ? `<div style="color:var(--muted);font-size:11.5px">· ${esc(d.scope_note)}</div>` : "";
  if (!d.rules || !d.rules.length) {
    // 词库未启用时跳过原因已说明真因，不再叠加「未命中」暗示评估过
    const lexBadge = lexLine || (lex && lex.enabled === false
      ? "" : '<span class="badge">违禁词词库未命中</span>');
    out.innerHTML = `${draft || '<span class="badge">暂无启用的规则可预演</span>'} ${
      lexBadge}${noteHtml}${lexSkip}`;
    return;
  }
  const hit = d.rules.filter(r => r.matched);
  const lines = [...hit.map(r => `<span class="badge ok">会命中：${esc(r.name)} → ${esc(act(r.action))}${
        ["mute", "recall_mute"].includes(r.action) ? ` ${r.minutes || 10} 分钟` : ""}</span>`),
      lexLine].filter(Boolean).join(" ")
    || `<span class="badge">当前条件下没有规则或词库会命中</span>`;
  const skipped = d.rules.filter(r => !r.matched && r.skip_reason && !dupAutoOff(r.skip_reason))
    .map(r => `<div style="color:var(--muted);font-size:11.5px">· ${esc(r.name)}：${esc(r.skip_reason)}</div>`)
    .join("");
  out.innerHTML = `${draft ? draft + " " : ""}${lines}
    <div style="margin-top:4px;font-size:11.5px;color:var(--muted)">
      共 ${d.total} 条启用规则，${d.hit_count} 条会命中${
        lex && lex.matched ? "，另有 1 条违禁词词库命中" : ""}${
        d.dry_run ? "（当前为 dry_run，不会真的执行）" : ""}
    </div>${scopeNoteHtml}${noteHtml}${skipped}${lexSkip}`;
}

export function cancelRuleEdit() {
  state.editingRule = null;
  $("#ruleFormTitle").textContent = "新建规则";
  $("#ruleSaveBtn").textContent = "保存规则";
  $("#ruleCancelBtn").classList.add("hide");
  $("#ruleForm").classList.add("hide");
  ["rName", "rPattern", "rReply", "rTestText", "rTestMember"].forEach(id => { const el = $("#" + id); if (el) el.value = ""; });
  if ($("#rHoursMode")) $("#rHoursMode").value = "all";
  if ($("#rHoursStart")) $("#rHoursStart").value = "23:00";
  if ($("#rHoursEnd")) $("#rHoursEnd").value = "07:00";
  syncHours();
  const out = $("#rTestOut"); if (out) out.innerHTML = "";
}

export async function editRule(id) {
  const j = await api("/panel/api/rules");
  const rule = (j.ok ? j.data : []).find(r => r.id === id);
  if (!rule) { toast("规则不存在，刷新试试", "bad"); return; }
  const params = safeJson(rule.params, {});
  const groups = safeJson(rule.groups, []);

  state.editingRule = id;
  $("#ruleForm").classList.remove("hide");
  $("#ruleFormTitle").textContent = `编辑规则 #${id}`;
  $("#ruleSaveBtn").textContent = "保存修改";
  $("#ruleCancelBtn").classList.remove("hide");

  $("#rName").value = rule.name || "";
  $("#rType").value = rule.match_type || "contains";
  $("#rPattern").value = rule.pattern || "";
  $("#rAction").value = rule.action || "recall";
  $("#rMinutes").value = params.minutes || 10;
  $("#rReply").value = params.reply || "";
  $("#rRole").value = params.role_scope || "all";
  // 生效时段回填：有配置即「仅指定时段」
  const hours = safeJson(rule.active_hours, null);
  const mode = (hours && hours.start && hours.end) ? "custom" : "all";
  $("#rHoursMode").value = mode;
  if (mode === "custom") {
    $("#rHoursStart").value = hours.start;
    $("#rHoursEnd").value = hours.end;
  }
  syncHours();
  syncMinutes();
  $$(".rg").forEach(box => { box.checked = groups.includes(box.value); });
  $("#ruleForm").scrollIntoView({ behavior: "smooth", block: "center" });
}

export async function saveRule() {
  const body = { name: $("#rName").value.trim(), match_type: $("#rType").value,
    pattern: $("#rPattern").value.trim(), action: $("#rAction").value,
    minutes: parseInt($("#rMinutes").value || "10", 10),
    reply: $("#rReply").value.trim(), groups: ruleGroups(),
    role_scope: ($("#rRole") || {}).value || "all",
    active_hours: hoursPayload() };
  const editing = state.editingRule;
  if (editing) body.id = editing;
  const j = await api(editing ? "/panel/api/rules/update" : "/panel/api/rules",
    { method: "POST", body: JSON.stringify(body) });
  if (j.ok) {
    toast(editing ? "规则已更新" : "规则已创建", "ok");
    cancelRuleEdit();
    loadRules();
  } else toast(j.error || "保存失败", "bad");
}

export function hoursTag(raw) {
  const h = safeJson(raw, null);
  if (!h || !h.start || !h.end) return "";
  const cross = h.start > h.end;
  return ` <span class="badge info" title="仅在 ${h.start}~${h.end}${cross ? "（跨零点）" : ""} 生效">${h.start}~${h.end}</span>`;
}

export async function loadRules() {
  const j = await api("/panel/api/rules");
  const rows = j.ok ? j.data : [];
  if (!rows.length) { $("#ruleBox").innerHTML = empty("还没有规则", "点右上角「新建规则」开始"); return; }
  $("#ruleBox").innerHTML = `<table style="display:inline-table;width:auto"><thead><tr>
    <th style="width:1%;white-space:nowrap">名称</th><th style="width:1%;white-space:nowrap">方式</th>
    <th style="width:1%;white-space:nowrap">匹配</th><th style="width:1%;white-space:nowrap">动作</th>
    <th style="width:1%;white-space:nowrap">作用群</th><th style="width:1%;white-space:nowrap">命中</th>
    <th style="width:1%;white-space:nowrap">最近</th>
    <th style="width:1%;white-space:nowrap">操作</th></tr></thead><tbody>
    ${rows.map(r => {
      const groups = safeJson(r.groups, []);
      const params = safeJson(r.params, {});
      return `<tr>
        <td style="max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(r.name)}">${esc(r.name)}</td>
        <td style="white-space:nowrap">${r.match_type === "regex" ? "正则" : "包含"}</td>
        <td class="mono" style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(r.pattern)}">${esc(r.pattern)}</td>
        <td style="white-space:nowrap">${ACTION_TEXT[r.action] || esc(r.action)}${["mute", "recall_mute"].includes(r.action) ? `<span class="muted" style="font-size:11px"> ${params.minutes || 10}m</span>` : ""}${["reply", "recall_reply"].includes(r.action) ? `<div class="muted" style="font-size:11px;max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">“${esc(params.reply || "")}”</div>` : ""}</td>
        <td style="color:var(--muted);font-size:12px;white-space:nowrap">${groups.length ? groups.length + " 个群" : "全部"}${params.role_scope === "member" ? ' <span class="badge info">仅普通成员</span>' : params.role_scope === "admin" ? ' <span class="badge info">仅管理员</span>' : ""}${hoursTag(r.active_hours)}</td>
        <td class="num" style="white-space:nowrap">${r.hits}</td>
        <td style="color:var(--muted);white-space:nowrap">${r.last_hit_at ? ago(r.last_hit_at) : "-"}</td>
        <td style="white-space:nowrap"><button class="btn sm" onclick="editRule(${r.id})">编辑</button>
            <button class="btn sm" onclick="toggleRule(${r.id},${r.enabled ? 0 : 1})">${r.enabled ? "停用" : "启用"}</button>
            <button class="btn sm bad" onclick="delRule(${r.id},this.dataset.name)" data-name="${esc(r.name)}">删除</button></td>
      </tr>`;
    }).join("")}
  </tbody></table>`;
}

export async function toggleRule(id, enabled) {
  const j = await api("/panel/api/rules/toggle", { method: "POST", body: JSON.stringify({ id, enabled: !!enabled }) });
  if (j.ok) { toast("已更新", "ok"); loadRules(); } else toast(j.error || "失败", "bad");
}

export async function delRule(id, name) {
  if (!await confirmBox("删除规则", `确认删除「${name}」？历史处置记录保留。`, true)) return;
  const j = await api("/panel/api/rules/delete", { method: "POST", body: JSON.stringify({ id }) });
  if (j.ok) { toast("已删除", "ok"); loadRules(); } else toast(j.error || "失败", "bad");
}

/* ---------------- 违禁词词库 ---------------- */

const LEX_CAT = { dirty: "脏话", ads: "广告", custom: "自定义" };

export async function loadLexicon() {
  const j = await api("/panel/api/lexicon");
  if (!j.ok || !$("#lexOn")) return;
  const d = j.data || {};
  const s = d.settings || {};
  $("#lexOn").checked = !!s.enabled;
  $("#lexAction").value = s.action || "recall";
  $("#lexMinutes").value = s.minutes || 10;
  $("#lexRole").value = s.role_scope || "all";
  const st = d.stats || {};
  $("#lexStat").textContent = `共 ${st.total || 0} 条词条，已启用 ${st.enabled || 0} 条`
    + (s.enabled ? "" : "（词库总开关未开，命中不处置）");
  const rows = d.words || [];
  if (!rows.length) {
    $("#lexBox").innerHTML = empty("词库还是空的", "把脏话 / 广告词粘到上面批量导入");
    return;
  }
  const shown = rows.slice(0, 300);
  $("#lexBox").innerHTML = `<table><thead><tr>
    <th>词条</th><th style="width:1%;white-space:nowrap">类别</th>
    <th style="width:1%;white-space:nowrap">命中</th><th style="width:1%;white-space:nowrap">最近</th>
    <th style="width:1%;white-space:nowrap">操作</th></tr></thead><tbody>
    ${shown.map(r => `<tr>
      <td class="mono" style="max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(r.word)}">${esc(r.word)}${r.enabled ? "" : ' <span class="badge">已停用</span>'}</td>
      <td style="white-space:nowrap">${esc(LEX_CAT[r.category] || r.category || "自定义")}</td>
      <td class="num" style="white-space:nowrap">${r.hits || 0}</td>
      <td style="color:var(--muted);white-space:nowrap">${r.last_hit_at ? ago(r.last_hit_at) : "-"}</td>
      <td style="white-space:nowrap">
        <button class="btn sm" onclick="toggleLexicon(${r.id},${r.enabled ? 0 : 1})">${r.enabled ? "停用" : "启用"}</button>
        <button class="btn sm bad" onclick="delLexicon(${r.id},this.dataset.word)" data-word="${esc(r.word)}">删除</button></td>
    </tr>`).join("")}
  </tbody></table>${rows.length > shown.length
    ? `<div class="hint" style="padding:8px 12px;color:var(--muted);font-size:12px">仅显示最近 ${shown.length} 条（共 ${rows.length} 条）</div>` : ""}`;
}

export async function saveLexicon() {
  const body = {
    enabled: $("#lexOn").checked,
    action: $("#lexAction").value,
    minutes: parseInt($("#lexMinutes").value || "10", 10),
    role_scope: $("#lexRole").value,
  };
  const j = await api("/panel/api/lexicon/settings", { method: "POST", body: JSON.stringify(body) });
  if (j.ok) { toast("词库配置已保存", "ok"); loadLexicon(); }
  else toast("保存失败：" + (j.error || ""), "bad");
}

export async function importLexicon() {
  const text = ($("#lexWords").value || "").trim();
  if (!text) { toast("先粘贴要导入的词", "bad"); return; }
  const btn = $("#lexImportBtn");
  if (btn) btn.disabled = true;
  const j = await api("/panel/api/lexicon/import", { method: "POST", body: JSON.stringify({
    text, category: $("#lexCat").value }) });
  if (btn) btn.disabled = false;
  if (!j.ok) { toast("导入失败：" + (j.error || ""), "bad"); return; }
  const d = j.data || {};
  $("#lexWords").value = "";
  toast(`已导入 ${d.added || 0} 条${d.skipped ? `，${d.skipped} 条已存在` : ""}`, "ok");
  loadLexicon();
}

export async function toggleLexicon(id, enabled) {
  const j = await api("/panel/api/lexicon/toggle", { method: "POST", body: JSON.stringify({ id, enabled: !!enabled }) });
  if (j.ok) { toast("已更新", "ok"); loadLexicon(); } else toast(j.error || "失败", "bad");
}

export async function delLexicon(id, word) {
  if (!await confirmBox("删除词条", `确认从词库删除「${word}」？`, true)) return;
  const j = await api("/panel/api/lexicon/delete", { method: "POST", body: JSON.stringify({ id }) });
  if (j.ok) { toast("已删除", "ok"); loadLexicon(); } else toast(j.error || "失败", "bad");
}

/* ---------------- 定时 ---------------- */
