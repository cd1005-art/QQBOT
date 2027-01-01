"""面板前端静态契约测试 + 线上只读冒烟。

静态部分（默认执行，不联网）：
  1. index.html 的 app.css / app.js 版本参数与所有 ES module 相对导入的 ?v= 一致
  2. 所有相对导入目标文件存在，具名导入的符号在目标模块里确有导出
  3. 内联事件处理器（onclick/onchange/oninput/onkeydown）引用的函数都能在导出里找到
     —— 之前 ESM 拆分漏导出导致按钮点不动，靠它兜住

线上部分（--live）：用面板密码走 HTTP 登录，逐个只读接口断言 ok，并检查静态文件缓存头。

用法：
  python tests/panel_frontend.py                    # 只跑静态检查
  python tests/panel_frontend.py --live             # 加跑线上只读冒烟（默认 https://qqbot.oddpp.com/panel/）
  python tests/panel_frontend.py --live <base_url>  # 指定面板地址
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PANEL = ROOT / "web" / "panel"

EXPORT_FN_RE = re.compile(r"export\s+(?:async\s+)?function\s+([A-Za-z_$][\w$]*)")
EXPORT_VAR_RE = re.compile(r"export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]*)")
EXPORT_LIST_RE = re.compile(r"export\s*\{([^}]+)\}")
IMPORT_RE = re.compile(r'import\s+(?:(\*\s+as\s+\w+)|\{([^}]+)\})\s+from\s+"(\.{1,2}/[^"]+)"')
HANDLER_RE = re.compile(r'on(?:click|change|input|keydown|submit)="([^"]+)"')
CALL_RE = re.compile(r"(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(")

# 内联处理器里允许出现的 JS 内置 / 浏览器全局，不属于面板导出
BUILTINS = {
    "if", "for", "while", "switch", "catch", "return", "function", "typeof", "new",
    "parseInt", "parseFloat", "String", "Number", "Boolean", "Array", "JSON", "Math",
    "Date", "Object", "Promise", "RegExp", "encodeURIComponent", "decodeURIComponent",
    "setTimeout", "setInterval", "clearTimeout", "alert", "confirm", "prompt", "fetch",
    "isNaN", "isFinite", "Error", "Map", "Set", "window", "document",
}


def _norm(p: Path) -> str:
    return p.resolve().as_posix()


def collect_exports(path: Path) -> set[str]:
    src = path.read_text(encoding="utf-8")
    names = set(EXPORT_FN_RE.findall(src)) | set(EXPORT_VAR_RE.findall(src))
    for block in EXPORT_LIST_RE.findall(src):
        for part in block.split(","):
            part = part.strip()
            if not part:
                continue
            # a as b → 外部可见名是 b
            names.add(part.split(" as ")[-1].strip())
    return names


def _data_attr_dataset_consistent(rel_map) -> bool:
    """带 ${} 插值的 data-* 属性必须同文件内有对应 dataset 读取（R2-S4 防回潮）。

    静态 data-*（如 confirmBox 的 data-x="0"）走 closest 选择器读取，不在此约束内。
    """
    for rel, p in rel_map.items():
        if not rel.startswith("js/views/"):
            continue
        src = p.read_text(encoding="utf-8")
        for name in set(re.findall(r'data-([a-z][a-z0-9-]*)="\$\{', src)):
            camel = re.sub(r"-([a-z])", lambda m: m.group(1).upper(), name)
            if f"dataset.{camel}" not in src:
                return False
    return True


def check_static() -> list[str]:
    errs: list[str] = []
    js_files = sorted(PANEL.rglob("*.js"))
    rel_map = {p.relative_to(PANEL).as_posix(): p for p in js_files}

    # 1) index.html 版本号
    html = (PANEL / "index.html").read_text(encoding="utf-8")
    m_css = re.search(r"app\.css\?v=([\w.]+)", html)
    m_js = re.search(r"app\.js\?v=([\w.]+)", html)
    if not m_css or not m_js:
        errs.append("index.html 缺少 app.css?v= / app.js?v= 版本参数")
        return errs
    ver = m_js.group(1)
    if m_css.group(1) != ver:
        errs.append(f"index.html 资源版本不一致：css={m_css.group(1)} js={ver}")

    # 2) 相对导入：目标存在 + 带同一版本 + 具名符号确实导出
    exports_cache: dict[str, set[str]] = {}

    def exports_of(rel: str) -> set[str]:
        if rel not in exports_cache:
            exports_cache[rel] = collect_exports(rel_map[rel]) if rel in rel_map else set()
        return exports_cache[rel]

    all_imports_ok = True
    for rel, p in rel_map.items():
        src = p.read_text(encoding="utf-8")
        for _star, names, target in IMPORT_RE.findall(src):
            target_path = target.split("?")[0]
            resolved = Path(os.path.normpath((PANEL / rel).parent / target_path))
            try:
                target_rel = resolved.relative_to(PANEL.resolve()).as_posix()
            except ValueError:
                errs.append(f"{rel}: 导入路径越界 {target}")
                all_imports_ok = False
                continue
            if target_rel not in rel_map:
                errs.append(f"{rel}: 导入目标不存在 {target}")
                all_imports_ok = False
                continue
            if not target.endswith(f"?v={ver}"):
                errs.append(f"{rel}: 导入 {target} 未带当前资源版本 ?v={ver}")
                all_imports_ok = False
            if names:
                have = exports_of(target_rel)
                for part in names.split(","):
                    part = part.strip()
                    if not part:
                        continue
                    origin = part.split(" as ")[0].strip()
                    if origin and origin not in have:
                        errs.append(f"{rel}: 从 {target_rel} 导入的 {origin} 并不存在")
                        all_imports_ok = False

    # 3) 内联处理器引用的函数必须可解析（app.js 把各模块导出挂到 window）
    known = set()
    for p in js_files:
        if p == PANEL / "app.js":
            continue
        known |= collect_exports(p)
    # app.js 自己导出的也全局暴露
    known |= collect_exports(PANEL / "app.js")

    for p in js_files + [PANEL / "index.html"]:
        src = p.read_text(encoding="utf-8")
        rel = p.relative_to(PANEL).as_posix()
        for attr in HANDLER_RE.findall(src):
            # 模板字符串里可能含 ${...} 插值，先去掉
            cleaned = re.sub(r"\$\{[^}]*\}", "0", attr)
            for name in CALL_RE.findall(cleaned):
                if name in BUILTINS or name in known:
                    continue
                errs.append(f"{rel}: 内联处理器调用未定义函数 {name}() → {attr[:80]}")

    # 4) 关键交互/文案契约（R5-01~R5-04 / R6-02、R6-05 修复防回归）
    groups_src = rel_map["js/views/groups.js"].read_text(encoding="utf-8")
    panels_src = rel_map["js/views/panels.js"].read_text(encoding="utf-8")
    app_src = rel_map["app.js"].read_text(encoding="utf-8")
    starmsg_src = rel_map["js/starmsg.js"].read_text(encoding="utf-8") if "js/starmsg.js" in rel_map else ""
    rules_src = rel_map["js/views/rules.js"].read_text(encoding="utf-8")
    events_src = rel_map["js/views/events.js"].read_text(encoding="utf-8")
    sharedlists_src = rel_map["js/views/sharedlists.js"].read_text(encoding="utf-8")
    setup_src = (PANEL / "setup.html").read_text(encoding="utf-8")
    contracts = [
        ("js/views/groups.js", 'id="platMoreBtn"' in groups_src, "缺少专门的分页按钮 id=platMoreBtn"),
        ("js/views/groups.js", 'querySelector("button.btn")' not in groups_src,
         "仍用宽泛选择器定位分页按钮（会命中首行操作按钮）"),
        ("js/views/groups.js", "_platLoading" in groups_src, "缺少平台成员请求重入闸门"),
        ("js/views/groups.js", "filterMembers();" in groups_src.split("export function renderPlatMembers")[-1][:400],
         "平台成员重渲染后未恢复搜索过滤"),
        ("js/views/groups.js", "params.enable ? \"全员禁言\" : \"解除全员禁言\"" in groups_src,
         "解除全员禁言的确认标题未按参数区分"),
        ("js/views/groups.js", "禁言时长：${params.minutes} 分钟" in groups_src, "禁言确认未显示时长"),
        ("js/views/groups.js", "采集 group_openid" not in groups_src and " · union：" not in groups_src
         and "平台成员接口未开通" not in groups_src and "平台黑名单接口权限未开放" not in groups_src,
         "成员页仍残留内部术语文案"),
        ("js/views/panels.js", "USER_OPENID" not in panels_src and "GROUP_OPENID" not in panels_src,
         "指令面板仍显示 USER_OPENID/GROUP_OPENID 占位符"),
        ("setup.html", "需要三项信息" not in setup_src and "初始化令牌与三项配置信息" in setup_src,
         "初始化页说明与实际输入项数不一致"),
        # R6-02：占位/检测中不得当作验证通过，前端必须单独处理 checking
        ("app.js", "d.checking" in app_src and "d.starred && !d.checking" in starmsg_src
         and "尚未完成检测" in app_src, "星标门槛未区分 checking 占位状态"),
        # R6-05：平台成员请求异常兜底，避免按钮卡在加载中
        # （v1.33.6 起 api() 统一网络兜底，不再绑死「必须手写 catch」的实现细节）
        ("js/views/groups.js", "网络请求失败，请重试" in groups_src
         and "_platLoading = false" in groups_src,
         "平台成员请求缺少异常兜底或未复位重入闸门"),
        # R6 UX：不可逆表述与可逆性一致；初始化页不暴露内部文件路径
        ("js/views/groups.js", "移出/拉黑后不可撤销" not in groups_src and "移出后仍可再次拉黑" in groups_src,
         "移出黑名单文案仍表述为不可撤销"),
        ("setup.html", "panel_setup_token.txt" not in setup_src and "config.toml" not in setup_src,
         "初始化页仍向普通用户暴露内部文件路径"),
        # R7-04/R7-05：重新检测必须有异常兜底；初始化页不得绝对承诺无需重启
        ("app.js", "starRecheckOutcome(j, rejected)" in app_src and "网络请求失败，请重试" in starmsg_src,
         "重新检测缺少网络异常兜底"),
        ("setup.html", "无需重启" not in setup_src, "初始化页仍绝对承诺无需重启"),
        # R8-S2/R9-S3：服务端/网关错误与未点 Star 分开判定，技术性错误文本统一清洗
        ("js/starmsg.js", "if (!j || !j.ok)" in starmsg_src and "检测服务请求失败，请稍后重试" in starmsg_src
         and "safeStarError" in starmsg_src, "重新检测未区分服务端/网关错误或未清洗错误文本"),
        # v1.33.1：试一试支持可选成员编号（白名单豁免预演），渲染词库通道与未选群提示
        ("js/views/rules.js", 'id="rTestMember"' in rules_src
         and "if (member) body.member = member;" in rules_src
         and '"rTestMember"' in rules_src, "试一试缺少可选成员编号输入或传参"),
        ("js/views/rules.js", "d.lexicon" in rules_src and "d.scope_note" in rules_src
         and "违禁词词库：" in rules_src, "预演结果未展示词库命中/跳过与未选群提示"),
        # v1.33.2：成员输入单群条件提示、自动处置重复原因去重、词库未启用措辞
        ("js/views/rules.js", "成员编号（单群豁免）" in rules_src
         and "白名单豁免按单个群判定" in rules_src
         and "仅勾 1 个作用群时生效" in rules_src, "成员编号输入未明示单群生效条件"),
        ("js/views/rules.js", "dupAutoOff" in rules_src and "lex.enabled === false" in rules_src
         and "lexBadge" in rules_src, "预演未去重自动处置原因或词库未启用仍显示未命中"),
        # v1.33.3 r2：审计动作中文映射（含本轮新增 schedule-toggle / schedule-del）
        ("js/views/events.js", "AUDIT_ACTION_TEXT" in events_src
         and "export function auditAction" in events_src
         and '"schedule-toggle": "启停定时任务"' in events_src
         and '"schedule-del": "删除定时任务"' in events_src
         and "esc(auditAction(r.action))" in events_src
         and "auditAction(r.action)" in events_src.split("export function exportAudit")[-1]
         and '"unmute": "解除禁言"' in events_src and '"welcome": "入群欢迎"' in events_src
         and '"leave": "退群播报"' in events_src and '"blacklist-add": "加入黑名单"' in events_src
         and 'key.startsWith("plugin:")' in events_src
         and r"replace(/[\r\n]+/g" in events_src,
         "审计页动作列/插件动作兜底或 CSV 换行清洗未覆盖"),
        # v1.33.6：R2-S4 data-* 改造防回归 + 处置表动作中文化
        ("js/views/groups.js", "DISPOSAL_ACTION_TEXT" in groups_src
         and 'manual: "人工标记待审"' in groups_src
         and 'appeal: "提交申诉"' in groups_src
         and "esc(disposalAction(d.action))" in groups_src,
         "处置表动作中文映射缺失（manual/appeal 未覆盖）"),
        ("js/views/panels.js", "面板编号" in panels_src and ">panel_id<" not in panels_src,
         "指令面板表头仍直显内部标识 panel_id"),
        ("js/views/sharedlists.js", "onclick='" not in sharedlists_src,
         "共享名单仍用单引号属性内联事件（JSON.stringify 注入面未消除）"),
        # 带 ${} 插值的 data-* 属性必须同文件内有对应 dataset 读取（防新增拼参回潮）
        ("js/views/*.js", _data_attr_dataset_consistent(rel_map), "data-* 插值属性缺少对应 this.dataset 读取"),
    ]
    for rel, ok, msg in contracts:
        if not ok:
            errs.append(f"{rel}: {msg}")

    # 5) 星标重测判定行为测试：Node 直接执行纯函数（R9-S2 / R9-S3）
    if "js/starmsg.js" not in rel_map:
        errs.append("缺少 js/starmsg.js，无法执行星标重测行为测试")
    else:
        js_url = rel_map["js/starmsg.js"].resolve().as_uri()
        script = f"""
const {{ starRecheckOutcome, safeStarError }} = await import({json.dumps(js_url)});
const eq = (a, b, m) => {{ if (a !== b) throw new Error(m + ": got " + JSON.stringify(a)); }};
eq(starRecheckOutcome({{ ok: false, error: "服务繁忙，请稍后再试" }}).msg, "服务繁忙，请稍后再试", "ok=false msg");
const r2 = starRecheckOutcome({{ ok: false, error: "<html>502 Bad Gateway</html>" }});
eq(r2.pass, false, "html pass"); eq(r2.msg, "检测服务请求失败，请稍后重试", "html 清洗");
eq(starRecheckOutcome({{ ok: false, error: "" }}).msg, "检测服务请求失败，请稍后重试", "空 error 兜底");
const r4 = starRecheckOutcome(null, true);
eq(r4.pass, false, "reject pass"); eq(r4.msg, "网络请求失败，请重试", "reject msg");
const r5 = starRecheckOutcome({{ ok: true, data: {{ starred: false, checking: true }} }});
eq(r5.pass, false, "checking pass"); eq(r5.msg, "检测中，请稍后重试", "checking msg");
eq(starRecheckOutcome({{ ok: true, data: {{ starred: true, checking: false }} }}).pass, true, "pass");
eq(starRecheckOutcome({{ ok: true, data: {{ starred: false, error: null }} }}).msg,
   "还没检测到 Star，点完稍等几秒再试", "未点 Star 文案");
eq(starRecheckOutcome({{ ok: true, data: {{ starred: false, error: "Error: boom " + "x".repeat(200) }} }}).msg,
   "检测服务请求失败，请稍后重试", "超长文本清洗");
eq(safeStarError("Error: boom"), "检测服务请求失败，请稍后重试", "Error 前缀清洗");
eq(safeStarError("Exception: boom"), "检测服务请求失败，请稍后重试", "Exception 前缀清洗");
eq(safeStarError("RuntimeError: boom"), "检测服务请求失败，请稍后重试", "RuntimeError 前缀清洗");
eq(safeStarError("HTTP 502"), "检测服务请求失败，请稍后重试", "HTTP 状态清洗");
eq(safeStarError("HTTP 404"), "检测服务请求失败，请稍后重试", "HTTP 4xx 清洗");
eq(safeStarError("<!doctype html><p>x</p>"), "检测服务请求失败，请稍后重试", "doctype 清洗");
eq(safeStarError("<?xml version=\\"1.0\\"?><e/>"), "检测服务请求失败，请稍后重试", "xml 清洗");
eq(safeStarError("x".repeat(80)), "x".repeat(80), "80 字符边界保留");
eq(safeStarError("x".repeat(81)), "检测服务请求失败，请稍后重试", "81 字符边界清洗");
eq(safeStarError("服务繁忙，请稍后再试"), "服务繁忙，请稍后再试", "正常中文提示保留");
eq(safeStarError("尚未配置 GitHub 用户名，请联系部署者完成配置"),
   "尚未配置 GitHub 用户名，请联系部署者完成配置", "配置缺失提示保留");
console.log("starmsg ok");
"""
        try:
            pr = subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(ROOT),
                                capture_output=True, text=True, timeout=30)
            if pr.returncode != 0:
                errs.append("星标重测判定行为测试失败（node）：" + (pr.stderr or pr.stdout).strip()[:300])
        except FileNotFoundError:
            errs.append("缺少 node，无法执行星标重测判定行为测试")
        except subprocess.TimeoutExpired:
            errs.append("星标重测判定行为测试超时")

    return errs


# ---------------- 线上只读冒烟 ----------------

def _password() -> str:
    pw = os.getenv("QQBOT_PANEL_PASSWORD", "")
    if pw:
        return pw
    cfg = ROOT / "config.toml"
    if cfg.exists():
        m = re.search(r'(?ms)^\[panel\].*?^\s*password\s*=\s*"([^"]*)"', cfg.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return ""


def check_live(base: str) -> list[str]:
    errs: list[str] = []
    base = base.rstrip("/")
    if not base.endswith("/panel"):
        base += "/panel"

    # 不走系统代理：本机 curl 经验同样适用于 urllib
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )

    def req(path: str, data: dict | None = None):
        url = base + path
        body = json.dumps(data).encode() if data is not None else None
        r = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with opener.open(r, timeout=15) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, dict(resp.headers), raw

    # 静态：index 版本号与 JS 缓存头
    try:
        st, hd, raw = req("/index.html")
        html = raw.decode("utf-8", "replace")
        m = re.search(r"app\.js\?v=([\w.]+)", html)
        if st != 200 or not m:
            errs.append(f"线上 index.html 异常 status={st}")
            return errs
        ver = m.group(1)
        st, hd, js = req(f"/app.js?v={ver}")
        if st != 200:
            errs.append(f"线上 app.js 取不到 status={st}")
        if not js.decode("utf-8", "replace").startswith("/* QQBOT"):
            errs.append("线上 app.js 内容异常")
        st, hd, _ = req(f"/js/views/groups.js?v={ver}")
        cc = (hd.get("Cache-Control") or "").lower()
        if "no-cache" not in cc:
            errs.append(f"线上 JS 缓存头不是 no-cache（实际 {hd.get('Cache-Control')!r}）")
        print(f"  静态  index v={ver} / JS Cache-Control={hd.get('Cache-Control')}")
    except Exception as exc:  # noqa: BLE001
        errs.append(f"线上静态检查失败：{exc}")
        return errs

    # 登录
    pw = _password()
    if not pw:
        errs.append("缺少面板密码（env QQBOT_PANEL_PASSWORD 或 config.toml [panel].password）")
        return errs
    try:
        st, _, raw = req("/api/login", {"password": pw})
        j = json.loads(raw)
        if not j.get("ok"):
            errs.append(f"线上登录失败：{j.get('error')}")
            return errs
    except Exception as exc:  # noqa: BLE001
        errs.append(f"线上登录请求失败：{exc}")
        return errs

    # 只读接口逐个断言
    def get(path: str):
        return json.loads(req(path)[2])

    checks: list[tuple[str, str]] = [
        ("me", "/api/me"),
        ("overview", "/api/overview"),
        ("groups", "/api/groups"),
        ("rules", "/api/rules"),
        ("schedules", "/api/schedules"),
        ("disposals", "/api/disposals?limit=1"),
        ("events", "/api/events?limit=1"),
        ("reviews", "/api/reviews?limit=1"),
        ("reviews-all", "/api/reviews?scope=all&limit=1"),
        ("audit", "/api/audit?limit=1"),
        ("plugins", "/api/plugins"),
        ("join-strategies", "/api/join-strategies?limit=5"),
        ("menu", "/api/menu"),
        ("panels", "/api/panels"),
        ("settings", "/api/settings"),
        ("storage", "/api/storage"),
        ("vision", "/api/vision"),
        ("llm", "/api/llm"),
        ("chat", "/api/chat?limit=1"),
        ("imagegen", "/api/imagegen"),
        ("textmod", "/api/textmod"),
        ("instances", "/api/instances"),
        ("images", "/api/images?limit=1"),
        ("shared-lists", "/api/shared-lists"),
    ]
    for name, path in checks:
        try:
            j = get(path)
            if not j.get("ok"):
                errs.append(f"线上只读接口 {name} 失败：{j.get('error')}")
        except Exception as exc:  # noqa: BLE001
            errs.append(f"线上只读接口 {name} 异常：{exc}")

    # 有群数据就再查群维度的只读接口
    try:
        groups = get("/api/groups").get("data") or []
        if groups:
            g = groups[0]["group_openid"]
            for name, path in [
                ("group-stats", f"/api/groups/{g}/stats"),
                ("group-policy", f"/api/groups/{g}/policy"),
                ("group-members", f"/api/groups/{g}/members"),
                ("group-announces", f"/api/groups/{g}/announces?limit=5"),
                ("platform-members", f"/api/groups/{g}/platform-members"),
                ("group-joins", f"/api/joins?group={g}&limit=1"),
                ("group-setting", f"/api/groups/{g}/setting"),
                ("group-quota", f"/api/groups/{g}/quota"),
                ("group-insights", f"/api/groups/{g}/insights?days=7&limit=5"),
                ("group-inactive", f"/api/groups/{g}/inactive?days=30"),
            ]:
                try:
                    j = get(path)
                    if not j.get("ok"):
                        errs.append(f"线上群接口 {name} 失败：{j.get('error')}")
                except Exception as exc:  # noqa: BLE001
                    errs.append(f"线上群接口 {name} 异常：{exc}")
            # 成员画像需要真实成员 openid：取第一个本地成员
            gm = get(f"/api/groups/{g}/members").get("data") or []
            if gm:
                mid = gm[0]["member_openid"]
                j = get(f"/api/groups/{g}/member?member={urllib.parse.quote(mid)}")
                if not j.get("ok"):
                    errs.append(f"线上成员画像接口失败：{j.get('error')}")
                group_checks = 11
            else:
                group_checks = 10
            print(f"  接口  {len(checks)} 个只读接口 + {group_checks} 个群接口已检查（首个群 {g[:8]}…）")
        else:
            print(f"  接口  {len(checks)} 个只读接口已检查（暂无群数据，跳过群维度）")
    except Exception as exc:  # noqa: BLE001
        errs.append(f"线上群接口检查异常：{exc}")
    return errs


def main() -> int:
    errs = check_static()
    if errs:
        print(f"panel frontend FAIL ({len(errs)} 项)")
        for e in errs[:30]:
            print("  -", e)
        return 1
    print(f"panel frontend static ok（{len(list(PANEL.rglob('*.js')))} 个模块）")

    if "--live" in sys.argv:
        args = [a for a in sys.argv[1:] if not a.startswith("--")]
        base = args[0] if args else os.getenv("QQBOT_PANEL_URL", "https://qqbot.oddpp.com")
        print(f"线上只读冒烟：{base}")
        live_errs = check_live(base)
        if live_errs:
            print(f"panel live FAIL ({len(live_errs)} 项)")
            for e in live_errs[:30]:
                print("  -", e)
            return 1
        print("panel live ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
