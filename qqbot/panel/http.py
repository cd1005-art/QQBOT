"""面板 HTTP 层：路由、登录 Cookie、JSON 响应。业务全部委托 PanelService。"""

from __future__ import annotations

import hmac
import json
import os
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .. import cfgedit
from ..api import ApiError, QQOpenAPI, friendly_error
from ..auth import AuthError, TokenManager
from ..config import Config
from ..imagegen import GenError
from ..llm import LLMError
from ..scheduler import next_after
from ..store import Store
from .service import SESSION_TTL, PanelService, SetupWriteError

STATIC = Path(__file__).resolve().parent.parent.parent / "web" / "panel"

# 面板 API 请求体上限（nginx 也限制 1m，这里是直连端口时的兜底）
MAX_BODY = 2 * 1024 * 1024
# 登录防爆破：同一 IP 在窗口期内连续失败超过上限后短暂拒绝
LOGIN_MAX_FAILS = 5
LOGIN_WINDOW = 300


def _parse_id(value) -> int:
    """路由层统一解析记录 id：非数字 / 列表 / 布尔 / 非正数一律归 0。

    交给 service 走「规则不存在 / 词条不存在」的固定中文提示，
    不把 int() 的 Python 异常文本回给前端（S-A）。
    """
    if isinstance(value, bool) or value is None:
        return 0
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        # inf 会让 int() 抛 OverflowError，nan 抛 ValueError，均归 0（R2-S1）
        return 0
    # 超过 2**53 的 id 无法安全落入 SQLite INTEGER（否则 get_rule 会抛 OverflowError
    # 导致连接断开），统一归 0 走固定中文「不存在」400
    return n if 0 < n <= 2 ** 53 else 0


MAX_QUERY_INT = 10000  # 远高于所有 GET 业务上限（<=200），同时避免 SQLite LIMIT 溢出


def _reject_constant(s: str):
    """json.loads(parse_constant=…) 回调：拒掉 Infinity/NaN 等非法数值常量（S-3）。

    JSON 标准本不含这些字面量，Python 默认解析成 float('inf') 后，下游 int() 会抛
    OverflowError（非 ValueError）穿成 500；在这里抛 ValueError 统一走 400 通道。
    """
    raise ValueError(f"非法数值常量 {s}")


def _query_int(qs: dict, key: str, default: int) -> int:
    """GET 查询参数安全解析：缺省回落 default，非正数报固定中文 400，超大值夹到上限。

    既避免 `invalid literal for int()…` 文本回显，也防止负数绕过 LIMIT 上限
    或 400 位整数触发 SQLite OverflowError 500（S-1/S-2）。
    超过 MAX_QUERY_INT 静默夹到上限属预期行为（A-4）：业务层若另有更严上限，
    以业务层二次收口为准（如 group_insights 的 days <= 30）。
    """
    raw = qs.get(key, [None])[0]
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ValueError(f"参数 {key} 无效")
    try:
        n = int(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"参数 {key} 无效") from None
    if n <= 0:
        raise ValueError(f"参数 {key} 无效")
    return min(n, MAX_QUERY_INT)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "qqbot-panel/0.3"

    def log_message(self, fmt, *args):
        return

    @property
    def panel(self) -> PanelService:
        return self.server.panel

    # ---------- 工具 ----------

    def _send(self, code: int, body: bytes, ctype="application/json; charset=utf-8", cookie=None,
              extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def _cookie_token(self) -> str:
        name = self.panel.cookie_name
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                if k == name:
                    return v
        return ""

    def _authed(self) -> bool:
        return self.panel.valid(self._cookie_token())

    def _origin_ok(self) -> bool:
        """写请求来源校验：按同源定义比较 主机 + 生效端口 + 协议（经代理时用 X-Forwarded-Proto）。

        非浏览器客户端（无 Origin/Referer/Sec-Fetch-Site）放行，由 CSRF Token/初始化令牌兜底；
        login/setup/star-check 无 Token 时靠这里拦截跨站浏览器请求。
        """
        if (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return False
        raw = (self.headers.get("Origin") or self.headers.get("Referer") or "").strip()
        if not raw:
            return True
        try:
            h = urllib.parse.urlsplit("//" + host)
            o = urllib.parse.urlsplit(raw)
            h_host = (h.hostname or "").lower()
            o_host = (o.hostname or "").lower()
            o_scheme = (o.scheme or "").lower()
            if not h_host or not o_host or h_host != o_host or o_scheme not in ("http", "https"):
                return False
            # 期望协议：反代透传 X-Forwarded-Proto，直连面板默认 http
            fwd = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            scheme = fwd if fwd in ("http", "https") else "http"
            if o_scheme != scheme:
                return False
            h_port = h.port or (443 if scheme == "https" else 80)
            o_port = o.port or (443 if o_scheme == "https" else 80)
            return o_port == h_port
        except ValueError:
            return False

    def _csrf_ok(self) -> bool:
        """已登录写请求必须带与会话绑定的 X-CSRF-Token（调用前需已通过 _authed）。"""
        given = (self.headers.get("X-CSRF-Token") or "").strip()
        if not given:
            return False
        return hmac.compare_digest(given, self.panel.csrf_for(self._cookie_token()))

    def _client_ip(self) -> str:
        # nginx 用 X-Real-IP 覆盖真实客户端地址；X-Forwarded-For 取最后一段（nginx 追加的那个），
        # 取第一段会允许客户端伪造头部绕过登录限流。直连时退回 socket 对端。
        real = (self.headers.get("X-Real-IP") or "").strip()
        if real:
            return real
        xff = [x.strip() for x in (self.headers.get("X-Forwarded-For") or "").split(",") if x.strip()]
        if xff:
            return xff[-1]
        return self.client_address[0] if self.client_address else "?"

    def _login_retry_after(self) -> int:
        """返回还需等待的秒数；0 表示未封禁。"""
        now = time.time()
        srv = self.server
        ip = self._client_ip()
        with srv.login_lock:
            fails = srv.login_fails.get(ip) or []
            fails = [t for t in fails if now - t < LOGIN_WINDOW]
            if fails:
                srv.login_fails[ip] = fails
            else:
                srv.login_fails.pop(ip, None)
            if len(fails) < LOGIN_MAX_FAILS:
                return 0
            # 从第 LOGIN_MAX_FAILS 次失败开始算冷却：窗口内最早那次还没过期就继续等
            return max(1, int(LOGIN_WINDOW - (now - fails[-LOGIN_MAX_FAILS])))

    def _login_fail(self):
        now = time.time()
        srv = self.server
        ip = self._client_ip()
        with srv.login_lock:
            fails = [t for t in (srv.login_fails.get(ip) or []) if now - t < LOGIN_WINDOW]
            fails.append(now)
            # 只保留最近 LOGIN_MAX_FAILS 条，避免长期占内存
            srv.login_fails[ip] = fails[-LOGIN_MAX_FAILS:]
            # 全局上限：极端情况下被大量 IP 打时清掉过期项
            if len(srv.login_fails) > 500:
                srv.login_fails = {k: v for k, v in srv.login_fails.items()
                                   if v and now - v[-1] < LOGIN_WINDOW}

    def _login_ok(self):
        with self.server.login_lock:
            self.server.login_fails.pop(self._client_ip(), None)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0:
            return {}
        if n > MAX_BODY:
            # 路由入口已先拒 413；这里兜底，防止直接调用时把超大 body 读进内存
            raise ValueError(f"请求体过大（上限 {MAX_BODY // (1024 * 1024)} MB）")
        try:
            # parse_constant 一次拒掉 Infinity/NaN：json 默认会把它们解析成 float('inf')，
            # 下游 int(inf) 抛 OverflowError（非 ValueError）会穿成 500（S-3）
            return json.loads(self.rfile.read(n).decode("utf-8", "replace") or "{}",
                              parse_constant=_reject_constant)
        except json.JSONDecodeError:
            return {}

    # ---------- 路由 ----------

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)

        if path in ("/panel", "/panel/", "/panel/index.html"):
            html = (STATIC / "index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8")
            return
        if path.startswith("/panel/") and not path.startswith("/panel/api/"):
            name = path[len("/panel/"):] or "index.html"
            root = STATIC.resolve()
            f = (root / name).resolve()
            # 用 is_relative_to 而不是字符串前缀：避免 /panel/../panel_xxx 这类同前缀兄弟目录被读
            if f.is_file() and f.is_relative_to(root):
                ctype = {"css": "text/css; charset=utf-8",
                         "js": "application/javascript; charset=utf-8",
                         "html": "text/html; charset=utf-8"}.get(f.suffix.lstrip("."), "application/octet-stream")
                self._send(200, f.read_bytes(), ctype)
            else:
                self._send(404, b"not found", "text/plain")
            return
        if path == "/panel/api/health":
            self._json({"ok": True, "panel": True})
            return
        if path == "/panel/api/star":
            self._json({"ok": True, "data": self.panel.star_status()})
            return
        if path == "/panel/api/prompt/star":
            self._json({"ok": True, "data": self.panel.star_prompt()})
            return
        if path == "/panel/api/setup/status":
            self._json({"ok": True, "data": self.panel.setup_status()})
            return

        if not path.startswith("/panel/api/"):
            self._send(404, b"not found", "text/plain")
            return
        if not self._authed():
            self._json({"ok": False, "error": "unauthorized"}, 401)
            return

        p = self.panel
        try:
            if path == "/panel/api/overview":
                self._json({"ok": True, "data": p.overview()})
            elif path == "/panel/api/groups":
                self._json({"ok": True, "data": p.groups()})
            elif path.startswith("/panel/api/groups/") and path.endswith("/platform-members"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.platform_members(g, qs.get("cursor", [""])[0])})
            elif path.startswith("/panel/api/groups/") and path.endswith("/inactive"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.inactive_members(
                    g, _query_int(qs, "days", 30))})
            elif path.startswith("/panel/api/groups/") and path.endswith("/announces"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.group_announces(
                    g, qs.get("cursor", [""])[0], min(_query_int(qs, "limit", 10), 50))})
            elif path.startswith("/panel/api/groups/") and path.endswith("/blacklist"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.blacklist(
                    g, qs.get("cursor", [""])[0], min(_query_int(qs, "limit", 20), 100))})
            elif path == "/panel/api/join-strategies":
                self._json({"ok": True, "data": p.strategies(
                    qs.get("cursor", [""])[0], min(_query_int(qs, "limit", 50), 100))})
            elif path.startswith("/panel/api/groups/") and path.endswith("/member") \
                    and len(path.split("/")) == 6:
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.member_detail(g, qs.get("member", [""])[0])})
            elif path.startswith("/panel/api/groups/") and path.endswith("/members"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": [dict(r) for r in p.store.list_members(g, 200)]})
            elif path.startswith("/panel/api/groups/") and path.endswith("/messages"):
                g = path.split("/")[4]
                q = qs.get("q", [""])[0]
                n = _query_int(qs, "limit", 50)
                rows = (p.store.search_messages(g, q, n) if q else p.store.messages(g, n))
                self._json({"ok": True, "data": [dict(r) for r in rows]})
            elif path == "/panel/api/reviews":
                self._json({"ok": True, "data": p.pending_reviews(
                    min(_query_int(qs, "limit", 50), 200), qs.get("group", [""])[0],
                    qs.get("scope", ["pending"])[0])})
            elif path == "/panel/api/appeals":
                res = p.list_appeals(
                    qs.get("status", ["open"])[0], min(_query_int(qs, "limit", 50), 200),
                    qs.get("group", [""])[0])
                self._json({"ok": True, "data": res["rows"],
                            "open_count": res["open_count"],
                            "enabled": res["enabled"]})
            elif path == "/panel/api/events":
                t = qs.get("type", [None])[0]
                n = _query_int(qs, "limit", 50)
                self._json({"ok": True, "data": [dict(r) for r in p.store.event_stream(n, t)]})
            elif path == "/panel/api/audit":
                self._json({"ok": True, "data": [dict(r) for r in p.store.recent_audit(_query_int(qs, "limit", 50))]})
            elif path.startswith("/panel/api/groups/") and path.endswith("/stats"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.group_detail(g)})
            elif path.startswith("/panel/api/groups/") and path.endswith("/insights"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.group_insights(
                    g, _query_int(qs, "days", 7), _query_int(qs, "limit", 10))})
            elif path.startswith("/panel/api/groups/") and path.endswith("/quota"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.group_quota(g)})
            elif path == "/panel/api/storage":
                self._json({"ok": True, "data": p.storage_settings()})
            elif path == "/panel/api/imagegen":
                self._json({"ok": True, "data": p.imagegen_settings()})
            elif path == "/panel/api/instances":
                self._json({"ok": True, "data": p.instances_info()})
            elif path == "/panel/api/images":
                self._json({"ok": True, "data": p.images_list(
                    _query_int(qs, "limit", 100))})
            elif path == "/panel/api/batchaudit":
                self._json({"ok": True, "data": p.batchaudit_settings()})
            elif path == "/panel/api/shared-lists":
                self._json({"ok": True, "data": p.shared_lists()})
            elif path == "/panel/api/textmod":
                self._json({"ok": True, "data": p.textmod_settings()})
            elif path == "/panel/api/vision":
                self._json({"ok": True, "data": p.vision_settings()})
            elif path == "/panel/api/vision/results":
                self._json({"ok": True, "data": [dict(r) for r in
                                                 p.store.recent_disposals(_query_int(qs, "limit", 30))]})
            elif path == "/panel/api/llm":
                self._json({"ok": True, "data": p.llm_settings()})
            elif path == "/panel/api/chat":
                self._json({"ok": True, "data": [dict(r) for r in
                                                 p.store.recent_chats(_query_int(qs, "limit", 40))]})
            elif path == "/panel/api/rules":
                self._json({"ok": True, "data": [dict(r) for r in p.store.list_rules()]})
            elif path == "/panel/api/lexicon":
                self._json({"ok": True, "data": p.lexicon_list()})
            elif path == "/panel/api/disposals":
                self._json({"ok": True, "data": [dict(r) for r in
                                                 p.store.recent_disposals(_query_int(qs, "limit", 60))]})
            elif path == "/panel/api/schedules":
                self._json({"ok": True, "data": [dict(r) for r in p.store.list_schedules()]})
            elif path.startswith("/panel/api/groups/") and path.endswith("/setting"):
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.store.get_group_setting(g)})
            elif path.startswith("/panel/api/groups/") and path.endswith("/policy") \
                    and len(path.split("/")) == 6:
                g = path.split("/")[4]
                self._json({"ok": True, "data": p.group_policy(g)})
            elif path == "/panel/api/menu":
                self._json({"ok": True, "data": p.get_menu()})
            elif path == "/panel/api/plugins":
                self._json({"ok": True, "data": p.plugins_info()})
            elif path == "/panel/api/panels":
                self._json({"ok": True, "data": p.panels(
                    qs.get("scope", ["group"])[0], qs.get("cursor", [""])[0],
                    min(_query_int(qs, "limit", 20), 50))})
            elif path == "/panel/api/settings":
                self._json({"ok": True, "data": p.settings()})
            elif path == "/panel/api/joins":
                self._json({"ok": True, "data": p.joins(
                    qs.get("group", [""])[0], qs.get("cursor", [""])[0],
                    min(_query_int(qs, "limit", 20), 100))})
            elif path == "/panel/api/backup":
                fname, data = p.backup_bytes()
                self._send(200, data, "application/octet-stream",
                           extra={"Content-Disposition": f'attachment; filename="{fname}"'})
            elif path == "/panel/api/me":
                from .. import __version__ as _ver
                self._json({"ok": True, "data": {"dry_run": p.cfg.dry_run,
                                                 "allowed_groups": p.cfg.allowed_groups,
                                                 "csrf": p.csrf_for(self._cookie_token()),
                                                 "version": _ver}})
            else:
                self._json({"ok": False, "error": "not found"}, 404)
        except ApiError as exc:
            self._json({"ok": False, "error": friendly_error(exc)}, 400)
        except AuthError as exc:
            self._json({"ok": False, "error": str(exc)}, 400)
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:
            # 500 不回显异常类名/原文，服务端打印留痕（S-5）
            print(f"[panel] 未预期异常 {type(exc).__name__}: {exc}", flush=True)
            self._json({"ok": False, "error": "服务暂时不可用，请稍后重试"}, 500)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            n = 0
        if n > MAX_BODY:
            self._json({"ok": False, "error": f"请求体过大（上限 {MAX_BODY // (1024 * 1024)} MB）"}, 413)
            return
        p = self.panel

        if not self._origin_ok():
            self._json({"ok": False, "error": "跨站请求被拒绝"}, 403)
            return

        if path == "/panel/api/star/check":
            # 冷却 + 单飞守卫已下沉到 StarService.refresh()（R6-03），这里不再维护第二套锁
            self._json({"ok": True, "data": p.star_status(force=True)})
            return

        if path == "/panel/api/setup":
            try:
                self._json(p.do_setup(self._body()))
            except SetupWriteError:
                # 配置写入失败（只读/磁盘满）时保留初始化令牌，返回可读错误供重试
                self._json({"ok": False, "error": "无法保存配置，请检查配置文件写权限后重试"}, 500)
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except OSError:
                self._json({"ok": False, "error": "无法保存配置，请检查配置文件写权限后重试"}, 500)
            return

        if path == "/panel/api/login":
            wait = self._login_retry_after()
            if wait > 0:
                self._send(429, json.dumps({"ok": False,
                           "error": f"尝试过于频繁，请 {wait} 秒后再试"},
                           ensure_ascii=False).encode(),
                           extra={"Retry-After": wait})
                return
            body = self._body()
            if not p.cfg.panel_password:
                self._json({"ok": False, "error": "未设置 panel.password，拒绝登录"}, 503)
                return
            given = str(body.get("password", "")).strip()
            # 按字节比较：str 版在遇到非 ASCII 密码时会抛 TypeError
            if not hmac.compare_digest(given.encode("utf-8"),
                                       p.cfg.panel_password.encode("utf-8")):
                self._login_fail()
                self._json({"ok": False, "error": "密码错误"}, 403)
                return
            self._login_ok()
            tok = p.issue()
            cookie = (f"{p.cookie_name}={tok}; Path=/panel; HttpOnly; "
                      f"SameSite=Lax; Max-Age={SESSION_TTL}")
            body = json.dumps({"ok": True, "data": {"csrf": p.csrf_for(tok)}}).encode()
            self._send(200, body, cookie=cookie)
            return

        if not self._authed():
            self._json({"ok": False, "error": "unauthorized"}, 401)
            return

        if not self._csrf_ok():
            self._json({"ok": False, "error": "CSRF 校验失败，请刷新页面后重试"}, 403)
            return

        if path == "/panel/api/prompt/star/dismiss":
            p.store.set_kv("star_prompt_at", str(int(time.time())))
            self._json({"ok": True, "data": p.star_prompt()})
            return

        if path == "/panel/api/storage":
            self._json({"ok": True, "data": p.save_storage(self._body())})
            return

        if path == "/panel/api/imagegen":
            try:
                self._json({"ok": True, "data": p.save_imagegen(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/imagegen/test":
            body = self._body()
            prompt = (body.get("prompt") or "一只橘猫").strip()
            try:
                self._json({"ok": True, "data": p.imagegen_test(prompt, body.get("size") or "")})
            except GenError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/vision":
            try:
                self._json({"ok": True, "data": p.save_vision(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/llm":
            try:
                self._json({"ok": True, "data": p.save_llm(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/llm/test":
            body = self._body()
            prompt = (body.get("prompt") or "你好，用一句话介绍你自己").strip()
            try:
                self._json({"ok": True, "data": p.llm_test(prompt)})
            except LLMError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/rules":
            try:
                self._json({"ok": True, "data": p.create_rule(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/rules/update":
            try:
                self._json({"ok": True, "data": p.update_rule(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/rules/toggle":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.toggle_rule(
                    _parse_id(body.get("id")), bool(body.get("enabled")))})
            except (ValueError, TypeError, OverflowError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/rules/delete":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.delete_rule(_parse_id(body.get("id")))})
            except (ValueError, TypeError, OverflowError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/rules/test":
            body = self._body()
            from ..matching import matches as _matches
            rule = {"match_type": body.get("match_type") or "contains",
                    "pattern": body.get("pattern") or ""}
            text = body.get("text") or ""
            try:
                hit = _matches(rule, text)
            except Exception as exc:
                print(f"[panel] 预演异常 {type(exc).__name__}: {exc}", flush=True)
                self._json({"ok": False, "error": "预演失败，请稍后重试"}, 400)
                return
            # 新增：完整预演（哪条规则命中、会执行什么、是否被时段/角色/群范围挡掉）
            try:
                preview = p.preview_rules(body)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            except Exception as exc:
                print(f"[panel] 预演异常 {type(exc).__name__}: {exc}", flush=True)
                self._json({"ok": False, "error": "预演失败，请稍后重试"}, 400)
                return
            self._json({"ok": True, "data": {"hit": hit, **preview}})
            return

        if path == "/panel/api/lexicon/import":
            try:
                self._json({"ok": True, "data": p.lexicon_import(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/lexicon/settings":
            try:
                self._json({"ok": True, "data": p.save_lexicon_settings(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/lexicon/toggle":
            try:
                body = self._body()
                self._json({"ok": True, "data": p.toggle_lexicon(
                    _parse_id(body.get("id")), bool(body.get("enabled")))})
            except (ValueError, TypeError, OverflowError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/lexicon/delete":
            try:
                body = self._body()
                self._json({"ok": True, "data": p.delete_lexicon(_parse_id(body.get("id")))})
            except (ValueError, TypeError, OverflowError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/schedules":
            try:
                self._json({"ok": True, "data": p.create_schedule(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/schedules/toggle":
            # 与 rules / lexicon 同口径：安全解析 id + 存在性校验 + 固定中文 400（R2-S3）
            try:
                body = self._body()
                sid = _parse_id(body.get("id"))
                rows = p.store.list_schedules()
                if not sid or not any(r["id"] == sid for r in rows):
                    raise ValueError("定时任务不存在")
                enabled = bool(body.get("enabled"))
                p.store.set_schedule_enabled(sid, enabled)
                if enabled:
                    for r in rows:
                        if r["id"] == sid:
                            p.store.finish_schedule(sid, next_after(r["cron"]), r["last_result"] or "已排程")
                p.store.log_action("schedule-toggle", None, str(sid),
                                   json.dumps({"enabled": enabled}, ensure_ascii=False), True, "toggled")
                self._json({"ok": True, "data": {"id": sid, "enabled": enabled}})
            except (ValueError, TypeError, OverflowError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/schedules/delete":
            try:
                body = self._body()
                sid = _parse_id(body.get("id"))
                if not sid or not any(r["id"] == sid for r in p.store.list_schedules()):
                    raise ValueError("定时任务不存在")
                p.store.delete_schedule(sid)
                p.store.log_action("schedule-del", None, str(sid), "{}", True, "deleted")
                self._json({"ok": True, "data": {"id": sid}})
            except (ValueError, TypeError, OverflowError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/shared-lists/add":
            try:
                self._json({"ok": True, "data": p.shared_list_add(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/shared-lists/del":
            try:
                self._json({"ok": True, "data": p.shared_list_del(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/groups/auto-rules/batch":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.batch_auto_rules(body)})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/groups/auto-rules":
            body = self._body()
            g = body.get("group") or ""
            if not g:
                self._json({"ok": False, "error": "缺少 group"}, 400)
                return
            p.store.set_group_auto_rules(g, bool(body.get("enabled")))
            p.store.log_action("group-auto-rules", g, None,
                               json.dumps({"enabled": body.get("enabled")}), True, "changed")
            self._json({"ok": True})
            return

        if path == "/panel/api/settings/allowed-groups":
            body = self._body()
            groups = [str(g).strip() for g in (body.get("groups") or []) if str(g).strip()]
            cfgedit.patch_many(p.cfg.source_path, "safety", {"allowed_groups": groups})
            p.cfg.allowed_groups = groups
            p.store.log_action("whitelist", None, None,
                               json.dumps({"groups": groups}, ensure_ascii=False), True, "saved")
            self._json({"ok": True, "data": {"allowed_groups": groups}})
            return

        if path == "/panel/api/settings/reply-at":
            body = self._body()
            enable = bool(body.get("enable"))
            cfgedit.patch_many(p.cfg.source_path, "reply", {"at_user": enable})
            p.cfg.reply_at_user = enable
            p.store.log_action("reply-at", None, None, json.dumps({"enable": enable}), True, "changed")
            self._json({"ok": True, "data": {"at_user": enable}})
            return

        if path == "/panel/api/settings/password":
            body = self._body()
            old, new = str(body.get("old") or "").strip(), str(body.get("new") or "").strip()
            if not hmac.compare_digest(old.encode("utf-8"),
                                       p.cfg.panel_password.encode("utf-8")):
                self._json({"ok": False, "error": "原密码不正确"}, 403)
                return
            if len(new) < 6:
                self._json({"ok": False, "error": "新密码至少 6 位"}, 400)
                return
            cfgedit.patch(p.cfg.source_path, "panel", "password", new)
            p.cfg.panel_password = new
            p.store.log_action("panel-password", None, None, "{}", True, "changed")
            self._json({"ok": True})
            return

        if path == "/panel/api/settings/dry-run":
            body = self._body()
            enable = bool(body.get("enable"))
            cfgedit.patch(p.cfg.source_path, "safety", "dry_run", enable)
            p.cfg.dry_run = enable
            p.store.log_action("dry-run", None, None, json.dumps({"enable": enable}), True, "changed")
            self._json({"ok": True, "data": {"dry_run": enable}})
            return

        if path in ("/panel/api/menu", "/panel/api/panels/save", "/panel/api/panels/delete",
                    "/panel/api/panels/target"):
            body = self._body()
            try:
                if path == "/panel/api/menu":
                    data = p.save_menu(body)
                elif path == "/panel/api/panels/save":
                    data = p.save_panel(body)
                elif path == "/panel/api/panels/delete":
                    data = p.delete_panel(str(body.get("panel_id") or ""))
                else:
                    data = p.panel_target(body)
                self._json({"ok": True, "data": data})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ApiError as exc:
                self._json({"ok": False, "error": friendly_error(exc)}, 400)
            return

        if path == "/panel/api/broadcast":
            try:
                self._json({"ok": True, "data": p.broadcast(self._body())})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/groups/note":
            try:
                self._json({"ok": True, "data": p.save_group_note(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/messages/flag":
            try:
                self._json({"ok": True, "data": p.flag_for_review(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/batchaudit":
            try:
                self._json({"ok": True, "data": p.save_batchaudit(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/textmod":
            try:
                self._json({"ok": True, "data": p.save_textmod(self._body())})
            except (ValueError, TypeError) as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/settings/retention":
            try:
                self._json({"ok": True, "data": p.save_retention(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/maintenance/cleanup":
            try:
                self._json({"ok": True, "data": p.cleanup_data(self._body())})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/groups/inactive/cleanup":
            try:
                self._json({"ok": True, "data": p.inactive_cleanup(self._body())})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ApiError as exc:
                self._json({"ok": False, "error": friendly_error(exc)}, 400)
            return

        if path == "/panel/api/groups/policy/batch":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.copy_group_policy(body)})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/groups/policy":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.save_group_policy(body)})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/panel/api/reviews/handle":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.handle_review(body)})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ApiError as exc:
                self._json({"ok": False, "error": friendly_error(exc)}, 400)
            return

        if path == "/panel/api/appeals/handle":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.handle_appeal(body)})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ApiError as exc:
                self._json({"ok": False, "error": friendly_error(exc)}, 400)
            return

        if path == "/panel/api/disposals/revert":
            body = self._body()
            try:
                self._json({"ok": True, "data": p.disposal_revert(body)})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ApiError as exc:
                self._json({"ok": False, "error": friendly_error(exc)}, 400)
            return

        if path == "/panel/api/action":
            body = self._body()
            try:
                data = p.action(body.get("action", ""), body)
                self._json({"ok": True, "data": data})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ApiError as exc:
                self._json({"ok": False, "error": friendly_error(exc)}, 400)
            except AuthError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:
                print(f"[panel] 未预期异常 {type(exc).__name__}: {exc}", flush=True)
                self._json({"ok": False, "error": "服务暂时不可用，请稍后重试"}, 500)
            return

        if path.startswith("/panel/api/join-strategies/"):
            name = path.rsplit("/", 1)[-1]
            try:
                data = p.strategy_action(name, self._body())
                self._json({"ok": True, "data": data})
            except PermissionError as exc:
                self._json({"ok": False, "error": str(exc)}, 403)
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except ApiError as exc:
                self._json({"ok": False, "error": friendly_error(exc)}, 400)
            except AuthError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:
                print(f"[panel] 未预期异常 {type(exc).__name__}: {exc}", flush=True)
                self._json({"ok": False, "error": "服务暂时不可用，请稍后重试"}, 500)
            return

        self._json({"ok": False, "error": "not found"}, 404)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, panel: PanelService):
        super().__init__(addr, handler)
        self.panel = panel
        # 登录防爆破状态：{ip: [最近失败时间戳]}，受 login_lock 保护
        self.login_lock = threading.Lock()
        self.login_fails: dict[str, list[float]] = {}


def build_server(cfg: Config, store: Store, tokens: TokenManager, api: QQOpenAPI,
                 plugins=None, on_initialized=None, on_rules_changed=None) -> ThreadingHTTPServer:
    """构造面板服务（不启动），由主进程负责线程与关停。"""
    panel = PanelService(cfg, store, tokens, api, plugins=plugins,
                         on_initialized=on_initialized,
                         on_rules_changed=on_rules_changed)
    httpd = _Server((cfg.panel_host, cfg.panel_port), _Handler, panel)
    if not cfg.panel_password:
        print("[panel] 警告：未设置 panel.password，登录会被拒绝", flush=True)
    if panel.setup_token():
        # 首次初始化令牌：mkstemp 直接以 0600 创建临时文件再原子替换（避免默认权限窗口），
        # 失败时如实记录状态，由启动日志兜底展示（R5-06）
        tf = panel.setup_token_path()
        try:
            tf.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".panel_setup_", dir=str(tf.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(panel.setup_token() + "\n")
                os.replace(tmp_name, tf)
            except OSError:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            panel._setup_token_written = True
        except OSError as exc:
            print(f"[panel] 警告：初始化令牌文件写入 {tf} 失败（{type(exc).__name__}），"
                  f"请从启动日志获取令牌", flush=True)
    return httpd
