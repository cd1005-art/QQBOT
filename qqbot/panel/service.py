"""面板业务服务层：只做数据查询与配置读写，不碰 HTTP。

分层位置：panel/http.py（HTTP/路由/登录） → panel/service.py（本模块） →
actions.py（群管理写操作） / star.py（点星门槛） / qqbot.api（OpenAPI）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from .. import cfgedit
from ..actions import guard_group_action, run_group_action, run_strategy_action
from ..appeal import feature_on, notify_appeal_result
from ..api import ApiError, QQOpenAPI, friendly_error
from ..auth import AuthError, TokenManager
from ..config import Config
from ..imagegen import ImageGenClient
from ..lexicon import CATEGORIES, match_word, parse_import
from ..llm import LLMClient
from ..scheduler import CronError, next_after, parse as cron_parse
from ..matching import active_in_window, matches as matching_matches, normalize_hours
from ..rules import Engine as RuleEngine
from ..star import StarService
from ..store import Store
from ..wordcloud import word_freq

SESSION_TTL = 12 * 3600


def _role_ok(role: str, scope: str) -> bool:
    """角色判定直接复用规则引擎的实现，避免面板预演与线上引擎口径分叉。"""
    return RuleEngine.role_allowed(role, scope)


def _active_hours_json(body: dict) -> str:
    """校验并序列化规则的生效时段。

    接受 {"all": true} 或 {"start":"23:00","end":"07:00","days":[...],"tz":"..."}。
    非法输入抛 ValueError（面板要告诉管理员哪里写错了），空输入返回 ""（全天）。
    """
    raw = body.get("active_hours")
    if raw in (None, "", {}, {"all": True}, {"all": "true"}):
        return ""
    if not isinstance(raw, dict):
        raise ValueError("生效时段格式不正确")
    if raw.get("all") is True or str(raw.get("all")).lower() in ("true", "1", "on"):
        return ""
    days = raw.get("days")
    norm_days = None
    if days is not None:
        if not isinstance(days, list):
            raise ValueError("生效日必须是数组")
        # 与读取路径 normalize_hours 统一口径：整数与字符串数字都按 int() 归一，
        # 非数字 / bool / 越界显式报错（之前 ["x"] / [9] 会被静默过滤成全周）
        norm_days = []
        for d in days:
            if isinstance(d, bool):
                raise ValueError("生效日只能是 0~6 的整数（0=周一 … 6=周日）")
            try:
                di = int(d)
            except (TypeError, ValueError):
                raise ValueError("生效日只能是 0~6 的整数（0=周一 … 6=周日）") from None
            if not 0 <= di <= 6:
                raise ValueError("生效日只能是 0~6 的整数（0=周一 … 6=周日）")
            if di not in norm_days:
                norm_days.append(di)
        norm_days.sort()
    cfg = normalize_hours(raw)
    if not cfg["valid"]:
        raise ValueError("生效时段不完整：起始与结束时间都要填，格式 HH:MM")
    if not cfg["enabled"]:
        # 起止相同或只填一端 → 按全天理解，避免存下一个永不生效的配置
        return ""
    return json.dumps({"start": raw.get("start"), "end": raw.get("end"),
                       "days": norm_days if norm_days is not None else cfg["days"],
                       "tz": cfg.get("tz") or "Asia/Shanghai"},
                      ensure_ascii=False)


class SetupWriteError(RuntimeError):
    """初始化写配置失败（只读/磁盘满等），与令牌校验/状态校验失败区分（R6-04）。"""


class PanelService:
    def __init__(self, cfg: Config, store: Store, tokens: TokenManager, api: QQOpenAPI,
                 plugins=None, on_initialized=None, on_rules_changed=None):
        self.cfg = cfg
        self.store = store
        self.tokens = tokens
        self.api = api
        self.plugins = plugins
        # 首次初始化成功后的热启动回调（由装配层 bootstrap 注入；None 表示只落配置不启动进程）
        self.on_initialized = on_initialized
        # 规则 / 词库变更后的缓存失效回调：引擎侧有 2 秒规则缓存，
        # 面板改完规则要立刻生效，不能让管理员等一个 TTL 周期
        self.on_rules_changed = on_rules_changed
        self._title_fail: dict[str, float] = {}
        # 不活跃清理按群互斥：面板是多线程 HTTP，两个并发请求可能对同一批成员重复移出
        self._inactive_busy: set[str] = set()
        self._inactive_lock = threading.Lock()
        # 首次初始化（未配置 AppID/AppSecret/面板密码）需要一次性引导令牌，防止远程抢注接管
        self._setup_lock = threading.Lock()
        self._setup_token = secrets.token_urlsafe(18) if self.setup_status()["needed"] else ""
        self._setup_token_written = False
        self.star = StarService(cfg, store)

    def _session_key(self) -> bytes:
        """会话签名密钥 = app_secret + 面板密码。

        绑定密码：改面板密码（设置页或初始化引导）后旧 Cookie 立即失效，不用等 12 小时过期。
        """
        raw = f"{self.cfg.app_secret or 'no-secret'}|{self.cfg.panel_password or ''}"
        return hashlib.sha256(raw.encode()).digest()

    @property
    def cookie_name(self) -> str:
        """多机器人实例隔离：不同实例用不同 Cookie 名，避免同域名下端口共享 Cookie 串号。"""
        return f"qqbot_sid_{self.cfg.bot_key}" if self.cfg.bot_key else "qqbot_sid"

    def issue(self) -> str:
        exp = str(int(time.time()) + SESSION_TTL).encode()
        sig = hmac.new(self._session_key(), exp, hashlib.sha256).hexdigest()[:32].encode()
        return base64.urlsafe_b64encode(exp + b"." + sig).decode()

    def valid(self, token: str) -> bool:
        try:
            raw = base64.urlsafe_b64decode(token.encode())
            exp, sig = raw.split(b".", 1)
            if int(exp) < time.time():
                return False
            key = self._session_key()
            return hmac.compare_digest(sig, hmac.new(key, exp, hashlib.sha256).hexdigest()[:32].encode())
        except Exception:
            return False

    def csrf_for(self, token: str) -> str:
        """由会话 Cookie 派生 CSRF Token（无状态，随会话过期与改密码自动失效）。

        前端从 GET /panel/api/me 读取后放在 X-CSRF-Token 头；跨站页面读不到该响应。
        """
        return hmac.new(self._session_key(), b"csrf|" + token.encode("utf-8"),
                        hashlib.sha256).hexdigest()[:32]

    def overview(self) -> dict:
        info = {}
        try:
            _, me = self.api.bot_self()
            info = {"name": me.get("username"), "id": me.get("id"), "avatar": me.get("avatar")}
        except (ApiError, AuthError) as exc:
            info = {"name": "未连接", "error": str(exc)}
        return {
            "bot": info,
            "stats": self.store.stats(),
            "dry_run": self.cfg.dry_run,
            "sandbox": self.cfg.sandbox,
            "groups": [dict(r) for r in self.store.list_groups()[:10]],
            "events": [dict(r) for r in self.store.event_stream(12)],
            "types": [dict(r) for r in self.store.event_types()[:10]],
            "hourly": self.store.hourly_messages(None, 24),
        }

    def sync_group_titles(self, limit: int = 8):
        """群名只能查 info 接口拿到，拉过就缓存；失败记 10 分钟，避免每次加载都重试。"""
        now = time.time()
        for g in self.store.groups_missing_title(limit):
            if now - self._title_fail.get(g, 0) < 600:
                continue
            try:
                _, info = self.api.request("GET", f"/v2/groups/{g}/info")
                title = info.get("group_name") or ""
                if title:
                    self.store.set_group_title(g, title)
                else:
                    self._title_fail[g] = now
            except (ApiError, AuthError) as exc:
                self._title_fail[g] = now
                print(f"[panel] 取群名失败 {g[:8]}…: {exc}", flush=True)

    def groups(self) -> list[dict]:
        self.sync_group_titles()
        return [dict(r) for r in self.store.list_groups()]

    def group_detail(self, g: str) -> dict:
        from ..ingest import group_state
        out: dict = {"group_openid": g, "info": None, "state": None, "error": None,
                     "snapshot": group_state(self.store, g)}
        try:
            _, info = self.api.group_info(g)
            out["info"] = info
            self.store.set_group_title(g, info.get("group_name") or "")
        except ApiError as exc:
            out["error"] = friendly_error(exc)
        try:
            _, state = self.api.bot_state(g)
            out["state"] = state
        except ApiError as exc:
            out["error"] = out["error"] or friendly_error(exc)
        out["hourly"] = self.store.hourly_messages(g, 24)
        out["top"] = [dict(r) for r in self.store.top_members(g, 5)]
        out["stats"] = self.store.stats()
        return out

    def llm_settings(self) -> dict:
        c = self.cfg
        masked = ("*" * 10 + c.llm_api_key[-4:]) if c.llm_api_key else ""
        return {
            "enabled": c.llm_enabled, "base_url": c.llm_base_url, "api_key": masked,
            "model": c.llm_model, "system": c.llm_system,
            "max_tokens": c.llm_max_tokens, "temperature": c.llm_temperature,
            "context_turns": c.llm_context_turns, "cooldown": c.llm_cooldown,
            "daily_limit": c.llm_daily_limit, "trigger": c.llm_trigger,
            "keywords": c.llm_keywords, "usage": self.store.chat_usage_today(),
            "reply_at_user": c.reply_at_user, "fallback_reply": c.llm_fallback_reply,
            "tools_enabled": c.llm_tools_enabled,
        }

    def save_llm(self, body: dict) -> dict:
        """整段一次性写盘：多次 patch 会产生「读-改-写」竞态，已出过事故。"""
        c = self.cfg
        items: dict = {}

        if "base_url" in body:
            c.llm_base_url = str(body["base_url"]).strip() or c.llm_base_url
            items["base_url"] = c.llm_base_url
        key = (body.get("api_key") or "").strip()
        if key and not key.startswith("****"):
            c.llm_api_key = key
            items["api_key"] = key
        if "model" in body:
            c.llm_model = str(body["model"]).strip() or c.llm_model
            items["model"] = c.llm_model
        if "system" in body:
            c.llm_system = str(body["system"]).strip() or c.llm_system
            items["system"] = c.llm_system
        if "trigger" in body:
            trig = str(body["trigger"])
            if trig not in ("at", "all"):
                raise ValueError("trigger 只能是 at 或 all")
            c.llm_trigger = trig
            items["trigger"] = trig
        for field_name, attr, cast in (
                ("max_tokens", "llm_max_tokens", int), ("temperature", "llm_temperature", float),
                ("context_turns", "llm_context_turns", int), ("cooldown", "llm_cooldown", int),
                ("daily_limit", "llm_daily_limit", int)):
            if field_name in body:
                val = cast(body[field_name])
                setattr(c, attr, val)
                items[field_name] = val
        if "keywords" in body:
            kws = [k.strip() for k in str(body["keywords"]).replace("，", ",").split(",") if k.strip()]
            c.llm_keywords = kws
            items["keywords"] = kws
        if "fallback_reply" in body:
            fb = str(body["fallback_reply"] or "").strip()
            if len(fb) > 200:
                raise ValueError("兜底回复不超过 200 字")
            c.llm_fallback_reply = fb
            items["fallback_reply"] = fb
        if "enabled" in body:
            c.llm_enabled = bool(body["enabled"])
            items["enabled"] = c.llm_enabled
        if "tools_enabled" in body:
            c.llm_tools_enabled = bool(body["tools_enabled"])
            items["tools_enabled"] = c.llm_tools_enabled

        if items:
            cfgedit.patch_many(c.source_path, "llm", items)
        self.store.log_action("llm-save", None, None,
                              json.dumps({k: v for k, v in body.items() if k != "api_key"},
                                         ensure_ascii=False), True, "saved")
        return self.llm_settings()

    def llm_test(self, prompt: str) -> dict:
        if not self.cfg.llm_api_key:
            raise ValueError("未配置 api_key")
        client = LLMClient(self.cfg.llm_base_url, self.cfg.llm_api_key, self.cfg.llm_model,
                           max_tokens=self.cfg.llm_max_tokens,
                           temperature=self.cfg.llm_temperature, timeout=30)
        answer, tokens = client.chat([
            {"role": "system", "content": self.cfg.llm_system},
            {"role": "user", "content": prompt},
        ])
        return {"answer": answer, "tokens": tokens, "model": self.cfg.llm_model}

    def storage_settings(self) -> dict:
        c = self.cfg
        st = self.store.image_stats()
        st["enabled"] = c.storage_enabled
        st["base_url"] = c.storage_base_url
        st["has_token"] = bool(c.storage_token)
        st["recent"] = [dict(r) for r in self.store.recent_images(8)]
        return st

    def save_storage(self, body: dict) -> dict:
        c = self.cfg
        if "enabled" in body:
            c.storage_enabled = bool(body["enabled"])
            cfgedit.patch_many(c.source_path, "storage", {"enabled": c.storage_enabled})
            self.store.log_action("storage", None, None, json.dumps(body), True, "saved")
        return self.storage_settings()

    def imagegen_settings(self) -> dict:
        c = self.cfg
        masked = ("*" * 10 + c.imagegen_api_key[-4:]) if c.imagegen_api_key else ""
        return {
            "enabled": c.imagegen_enabled,
            "base_url": c.imagegen_base_url,
            "effective_base": c.imagegen_base_url or c.llm_base_url,
            "api_key": masked,
            "model": c.imagegen_model,
            "size": c.imagegen_size,
            "prefix": c.imagegen_prefix,
        }

    def save_imagegen(self, body: dict) -> dict:
        c = self.cfg
        items = {}
        if "enabled" in body:
            c.imagegen_enabled = bool(body["enabled"]); items["enabled"] = c.imagegen_enabled
        for field, attr in (("base_url", "imagegen_base_url"), ("model", "imagegen_model"),
                            ("size", "imagegen_size"), ("prefix", "imagegen_prefix")):
            if field in body:
                val = str(body[field]).strip()
                setattr(c, attr, val)
                items[field] = val
        key = (body.get("api_key") or "").strip()
        if key and not key.startswith("****"):
            c.imagegen_api_key = key
            items["api_key"] = key
        if items:
            cfgedit.patch_many(c.source_path, "imagegen", items)
        self.store.log_action("imagegen-save", None, None,
                              json.dumps({k: v for k, v in body.items() if k != "api_key"},
                                         ensure_ascii=False), True, "saved")
        return self.imagegen_settings()

    def imagegen_test(self, prompt: str, size: str = "") -> dict:
        c = self.cfg
        client = ImageGenClient(c.imagegen_base_url or c.llm_base_url,
                                c.imagegen_api_key or c.llm_api_key,
                                c.imagegen_model or "", size or c.imagegen_size)
        url, blob, kind = client.generate((c.imagegen_prefix + prompt).strip())
        return {"kind": kind, "url": url, "bytes": len(blob or b""),
                "model": c.imagegen_model}

    def vision_settings(self) -> dict:
        c = self.cfg
        return {
            "enabled": c.vision_enabled,
            "chat_enabled": c.vision_chat_enabled,
            "image_search": c.image_search_enabled,
            "categories": c.image_categories,
            "all_categories": list(__import__("qqbot.imagepick", fromlist=["CATEGORIES"]).CATEGORIES.keys()),
            "model": c.vision_model or c.llm_model,
            "model_custom": bool(c.vision_model),
            "base_url": c.vision_base_url or c.llm_base_url,
            "action": c.vision_action,
            "minutes": c.vision_minutes,
            "notice": c.vision_notice,
            "prompt": c.vision_prompt,
            "usage": {
                "checked": len([r for r in self.store.recent_audit(200)
                                if r["action"] in ("vision", "vision-ok")]),
                "blocked": len([r for r in self.store.recent_disposals(200)
                                if (r["action"] or "").startswith("vision")]),
            },
        }

    def save_vision(self, body: dict) -> dict:
        c = self.cfg
        items = {}
        if "enabled" in body:
            c.vision_enabled = bool(body["enabled"]); items["enabled"] = c.vision_enabled
        if "chat_enabled" in body:
            c.vision_chat_enabled = bool(body["chat_enabled"])
            items["chat_enabled"] = c.vision_chat_enabled
        if "image_search" in body:
            c.image_search_enabled = bool(body["image_search"])
            cfgedit.patch_many(c.source_path, "image", {"search_enabled": c.image_search_enabled})
        if "categories" in body:
            from ..imagepick import CATEGORIES
            picked = [str(x) for x in (body.get("categories") or []) if str(x) in CATEGORIES]
            c.image_categories = picked
            cfgedit.patch_many(c.source_path, "image", {"categories": picked})
        if "model" in body:
            c.vision_model = str(body["model"]).strip(); items["model"] = c.vision_model
        if "base_url" in body:
            c.vision_base_url = str(body["base_url"]).strip(); items["base_url"] = c.vision_base_url
        if "action" in body:
            act = str(body["action"])
            if act not in ("recall", "mute", "recall_mute", "none"):
                raise ValueError("action 只能是 recall / mute / recall_mute / none")
            c.vision_action = act; items["action"] = act
        if "minutes" in body:
            m = int(body["minutes"])
            if not 1 <= m <= 43200:
                raise ValueError("minutes 1~43200")
            c.vision_minutes = m; items["minutes"] = m
        if "notice" in body:
            c.vision_notice = str(body["notice"]).strip(); items["notice"] = c.vision_notice
        if "prompt" in body:
            c.vision_prompt = str(body["prompt"]).strip(); items["prompt"] = c.vision_prompt
        if items:
            cfgedit.patch_many(c.source_path, "vision", items)
        self.store.log_action("vision-save", None, None,
                              json.dumps({k: v for k, v in body.items() if k != "api_key"},
                                         ensure_ascii=False), True, "saved")
        return self.vision_settings()

    def setup_status(self) -> dict:
        missing = []
        if not self.cfg.app_id:
            missing.append("app_id")
        if not self.cfg.app_secret:
            missing.append("app_secret")
        if not self.cfg.panel_password:
            missing.append("panel_password")
        return {"needed": bool(missing), "missing": missing,
                "sandbox": self.cfg.sandbox, "config": str(self.cfg.source_path)}

    def setup_token_path(self) -> Path:
        return Path(self.cfg.db_path).parent / "panel_setup_token.txt"

    def setup_token(self) -> str:
        return self._setup_token

    def setup_token_written(self) -> bool:
        return self._setup_token_written

    def do_setup(self, body: dict) -> dict:
        """首次初始化：校验一次性引导令牌，整段在锁内执行，成功后令牌永久作废。"""
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        with self._setup_lock:
            if not self.setup_status()["needed"]:
                raise PermissionError("已完成初始化，如需修改请直接编辑 config.toml")
            given = str(body.get("setup_token") or "").strip()
            expected = self._setup_token
            if not expected or not given or not hmac.compare_digest(given, expected):
                raise PermissionError("初始化令牌不正确：请查看服务端启动日志获取一次性令牌")
            app_id = (body.get("app_id") or "").strip()
            secret = (body.get("app_secret") or "").strip()
            password = body.get("panel_password") or ""
            if not app_id or not secret:
                raise ValueError("AppID 与 AppSecret 必填")
            if len(password) < 6:
                raise ValueError("面板密码至少 6 位")

            try:
                cfgedit.patch_many(self.cfg.source_path, "bot",
                                   {"app_id": app_id, "app_secret": secret})
                cfgedit.patch_many(self.cfg.source_path, "panel", {"password": password})
            except OSError as exc:
                # 包成专用异常：PermissionError 也是 OSError，不能被 HTTP 层的令牌校验分支误判成 403
                raise SetupWriteError(str(exc)) from exc

            # 热生效：cfg 与 token 缓存都是同一批对象
            self.cfg.app_id = app_id
            self.cfg.app_secret = secret
            self.cfg.panel_password = password
            self.tokens.app_id = app_id
            self.tokens.app_secret = secret
            self.tokens._token = None
            # 令牌消费后立即失效，并删除落盘文件
            self._setup_token = ""
            try:
                self.setup_token_path().unlink(missing_ok=True)
            except OSError:
                pass
            # 热启动机器人：绑定 webhook 验签、接上消息/事件回调并启动各引擎（R6-01）
            activated = True
            if self.on_initialized is not None:
                try:
                    self.on_initialized()
                except Exception as exc:
                    activated = False
                    print(f"[panel] 初始化后自动启动失败: {type(exc).__name__}: {exc}", flush=True)
            self.store.log_action("setup", None, None, json.dumps({"app_id": app_id}), True, "initialized")
            return {"ok": True, "activated": activated, "restart_required": not activated}

    def _lexicon_preview(self, text: str, role: str, auto_off: bool,
                         whitelisted: bool | None) -> dict:
        """预演违禁词词库通道：与 rules.Engine._eval_lexicon 同源的判定顺序。

        线上规则循环结束后还会走词库，预演若漏掉就会出现「预演说没有命中、
        线上却按词库处置」的误导（S-01）。
        """
        lex_on = self.store.get_kv("lexicon_on", "1") not in ("0", "false", "False", "")
        action = self.store.get_kv("lexicon_action", "recall") or "recall"
        if action not in ("recall", "mute", "recall_mute", "warn", "recall_warn"):
            action = "recall"
        try:
            minutes = int(self.store.get_kv("lexicon_minutes", "10") or 10)
        except ValueError:
            minutes = 10
        if not 1 <= minutes <= 43200:
            minutes = 10
        scope = self.store.get_kv("lexicon_role_scope", "all") or "all"
        if scope not in ("all", "member", "admin"):
            scope = "all"
        out = {"enabled": lex_on, "matched": False, "word": "", "category": "",
               "action": action, "minutes": minutes, "role_scope": scope,
               "skip_reason": ""}
        if auto_off:
            out["skip_reason"] = "该群已关闭自动处置，线上不会执行"
            return out
        if whitelisted:
            out["skip_reason"] = "该成员在共享白名单中，线上会豁免"
            return out
        if not lex_on:
            out["skip_reason"] = "违禁词词库未启用"
            return out
        if not _role_ok(role, scope):
            out["skip_reason"] = "当前测试角色不适用词库"
            return out
        for row in self.store.list_lexicon(enabled_only=True):
            e = dict(row)
            word = e.get("word") or ""
            if match_word(word, text):
                out.update({"matched": True, "word": word,
                            "category": e.get("category") or ""})
                return out
        return out

    def preview_rules(self, body: dict) -> dict:
        """规则「试一试」：用一段文本预演所有启用规则与违禁词词库，说明谁会命中、会做什么。

        与引擎同源的判定顺序（群范围 → 生效时段 → 角色 → 匹配，最后词库通道），
        但不执行任何动作、不写处置记录，纯只读。
        """
        text = str(body.get("text") or "")
        if not text.strip():
            raise ValueError("请填写要测试的文本")
        if len(text) > 2000:
            raise ValueError("测试文本不超过 2000 字")
        role = str(body.get("role") or "")
        group = str(body.get("group") or "")
        member = str(body.get("member") or "")
        try:
            at = float(body.get("at") or 0)
        except (TypeError, ValueError):
            raise ValueError("at 必须是时间戳") from None
        now_ts = at or time.time()

        # 群级「自动处置」开关与共享白名单：线上引擎在规则循环之前就短路，
        # 预演必须同样处理，否则会出现「预演说会命中、线上却不执行」的误导
        auto_off = bool(group) and self.store.get_group_setting(group).get("auto_rules", 1) == 0
        whitelisted = bool(self.store.is_whitelisted(group, member)) if (group and member) else None

        rules = []
        hit_count = 0
        scope_note = ""
        for r in self.store.list_rules(enabled_only=True):
            d = dict(r)
            try:
                params = json.loads(d.get("params") or "{}")
            except json.JSONDecodeError:
                params = {}
            try:
                scope = json.loads(d.get("groups") or "[]")
            except json.JSONDecodeError:
                scope = []
            item = {"id": d["id"], "name": d.get("name") or "",
                    "action": d.get("action") or "", "minutes": params.get("minutes"),
                    "role_scope": params.get("role_scope") or "all",
                    "groups_count": len(scope), "matched": False, "skip_reason": ""}
            if auto_off:
                item["skip_reason"] = "该群已关闭自动处置，线上不会执行"
            elif whitelisted:
                item["skip_reason"] = "该成员在共享白名单中，线上会豁免"
            elif scope and group and group not in scope:
                item["skip_reason"] = "该规则未勾选当前测试群"
            else:
                # 未指定测试群时不按群范围过滤，但要在未命中列表给出可见说明，
                # 避免这类规则既不算命中也不显示、导致「共 N 条」对不上账（S-05）
                unbounded = bool(scope and not group)
                if unbounded:
                    scope_note = "未指定测试群，按全部群预演"
                if not active_in_window(d.get("active_hours"), now_ts):
                    item["skip_reason"] = "当前不在规则生效时段内"
                elif not _role_ok(role, item["role_scope"]):
                    item["skip_reason"] = "当前测试角色不适用该规则"
                elif not matching_matches({"match_type": d.get("match_type"),
                                           "pattern": d.get("pattern")}, text):
                    item["skip_reason"] = (f"{scope_note}；文本未命中匹配内容"
                                           if unbounded else "文本未命中匹配内容")
                else:
                    item["matched"] = True
                    hit_count += 1
            item["active_hours"] = normalize_hours(d.get("active_hours"))
            rules.append(item)
        return {"text_len": len(text), "role": role, "group": group,
                "group_auto_rules": not auto_off, "whitelisted": whitelisted,
                "at": int(now_ts), "dry_run": bool(self.cfg.dry_run),
                "hit_count": hit_count, "total": len(rules), "rules": rules,
                "scope_note": scope_note,
                "lexicon": self._lexicon_preview(text, role, auto_off, whitelisted)}

    def _invalidate_rules_cache(self):
        """规则 / 词库变更后立刻让引擎缓存失效（引擎侧有 2 秒 TTL）。
        回调缺失或抛错都不能影响面板写操作本身。"""
        if not self.on_rules_changed:
            return
        try:
            self.on_rules_changed()
        except Exception as exc:
            print(f"[panel] 规则缓存失效回调失败: {type(exc).__name__}: {exc}", flush=True)

    def toggle_rule(self, rule_id: int, enabled: bool) -> dict:
        """启停规则并让引擎缓存立即失效（此前在路由里直接调 store，缓存要等 TTL）。"""
        rid = int(rule_id or 0)
        if not rid:
            raise ValueError("缺少规则 id")
        if not self.store.get_rule(rid):
            raise ValueError("规则不存在")
        self.store.set_rule_enabled(rid, bool(enabled))
        self._invalidate_rules_cache()
        self.store.log_action("rule-toggle", None, str(rid),
                              json.dumps({"enabled": bool(enabled)}, ensure_ascii=False),
                              True, "toggled")
        return {"id": rid, "enabled": bool(enabled)}

    def delete_rule(self, rule_id: int) -> dict:
        """删除规则并让引擎缓存立即失效。"""
        rid = int(rule_id or 0)
        if not rid:
            raise ValueError("缺少规则 id")
        if not self.store.get_rule(rid):
            raise ValueError("规则不存在")
        self.store.delete_rule(rid)
        self._invalidate_rules_cache()
        self.store.log_action("rule-del", None, str(rid), "{}", True, "deleted")
        return {"id": rid}

    def create_rule(self, body: dict) -> dict:
        name = (body.get("name") or "").strip()
        match_type = body.get("match_type") or "contains"
        pattern = (body.get("pattern") or "").strip()
        action = body.get("action") or "recall"
        minutes = int(body.get("minutes") or 10)
        reply = (body.get("reply") or "").strip()
        role_scope = str(body.get("role_scope") or "all")
        if role_scope not in ("all", "member", "admin"):
            raise ValueError("role_scope 只能是 all / member / admin")
        groups = [g for g in (body.get("groups") or []) if g]
        if not name or not pattern:
            raise ValueError("名称与匹配内容必填")
        if match_type not in ("contains", "regex"):
            raise ValueError("match_type 只能是 contains 或 regex")
        if action not in ("recall", "mute", "recall_mute", "reply", "recall_reply", "warn", "recall_warn"):
            raise ValueError("action 只能是 recall / mute / recall_mute / reply / recall_reply / warn / recall_warn")
        if action in ("reply", "recall_reply") and not reply:
            raise ValueError("回复类规则必须填写回复内容")
        if len(reply) > 400:
            raise ValueError("回复内容不超过 400 字")
        if match_type == "regex":
            import re as _re
            try:
                _re.compile(pattern)
            except _re.error as exc:
                raise ValueError(f"正则有误: {exc}")
        if action in ("mute", "recall_mute") and not 1 <= minutes <= 43200:
            raise ValueError("禁言时长 1~43200 分钟")

        rid = self.store.add_rule(name, match_type, pattern, action,
                                  json.dumps({"minutes": minutes, "reply": reply,
                                              "role_scope": role_scope}, ensure_ascii=False),
                                  json.dumps(groups, ensure_ascii=False),
                                  active_hours=_active_hours_json(body))
        self.store.log_action("rule-add", None, str(rid), json.dumps(body, ensure_ascii=False), True, "created")
        self._invalidate_rules_cache()
        return {"id": rid}

    def update_rule(self, body: dict) -> dict:
        rid = int(body.get("id") or 0)
        if not rid:
            raise ValueError("缺少规则 id")
        existing = self.store.get_rule(rid)
        if not existing:
            raise ValueError("规则不存在")
        name = (body.get("name") or "").strip()
        match_type = body.get("match_type") or "contains"
        pattern = (body.get("pattern") or "").strip()
        action = body.get("action") or "recall"
        minutes = int(body.get("minutes") or 10)
        reply = (body.get("reply") or "").strip()
        role_scope = str(body.get("role_scope") or "all")
        if role_scope not in ("all", "member", "admin"):
            raise ValueError("role_scope 只能是 all / member / admin")
        groups = [g for g in (body.get("groups") or []) if g]
        if not name or not pattern:
            raise ValueError("名称与匹配内容必填")
        if match_type not in ("contains", "regex"):
            raise ValueError("match_type 只能是 contains 或 regex")
        if action not in ("recall", "mute", "recall_mute", "reply", "recall_reply",
                          "warn", "recall_warn"):
            raise ValueError("action 只能是 recall / mute / recall_mute / reply / recall_reply / warn / recall_warn")
        if action in ("reply", "recall_reply") and not reply:
            raise ValueError("回复类规则必须填写回复内容")
        if len(reply) > 400:
            raise ValueError("回复内容不超过 400 字")
        if match_type == "regex":
            import re as _re
            try:
                _re.compile(pattern)
            except _re.error as exc:
                raise ValueError(f"正则有误: {exc}")
        if action in ("mute", "recall_mute") and not 1 <= minutes <= 43200:
            raise ValueError("禁言时长 1~43200 分钟")

        # 未传 active_hours 时保留原时段：之前一律走 _active_hours_json 会返回 ""，
        # 把已配置的时段静默清成全天（任何不感知该字段的调用方都会中招）
        if "active_hours" in body:
            hours_json = _active_hours_json(body)
        else:
            hours_json = existing["active_hours"] or ""
        self.store.update_rule(rid, name, match_type, pattern, action,
                               json.dumps({"minutes": minutes, "reply": reply,
                                           "role_scope": role_scope}, ensure_ascii=False),
                               json.dumps(groups, ensure_ascii=False),
                               active_hours=hours_json)
        self._invalidate_rules_cache()
        self.store.log_action("rule-update", None, str(rid),
                              json.dumps(body, ensure_ascii=False), True, "updated")
        return {"id": rid}

    # ---------------- 违禁词词库 ----------------

    def _lexicon_settings(self) -> dict:
        try:
            minutes = int(self.store.get_kv("lexicon_minutes", "10") or 10)
        except ValueError:
            minutes = 10
        action = self.store.get_kv("lexicon_action", "recall") or "recall"
        scope = self.store.get_kv("lexicon_role_scope", "all") or "all"
        return {
            "enabled": self.store.get_kv("lexicon_on", "1") not in ("0", "false", "False", ""),
            "action": action,
            "minutes": minutes,
            "role_scope": scope,
            "categories": CATEGORIES,
        }

    def lexicon_list(self) -> dict:
        return {"settings": self._lexicon_settings(),
                "stats": self.store.lexicon_stats(),
                "words": [dict(r) for r in self.store.list_lexicon()]}

    def lexicon_import(self, body: dict) -> dict:
        category = str(body.get("category") or "custom")
        if category not in CATEGORIES:
            raise ValueError("类别只能是 " + " / ".join(CATEGORIES))
        note = str(body.get("note") or "").strip()[:80]
        words = parse_import(str(body.get("text") or ""))
        if not words:
            raise ValueError("没有可导入的词条（每行一个，或用逗号 / 顿号分隔）")
        added, skipped = self.store.add_lexicon_words(words, category, note)
        self._invalidate_rules_cache()
        self.store.log_action("lexicon-import", None, None,
                              json.dumps({"category": category, "added": added, "skipped": skipped},
                                         ensure_ascii=False), True, f"新增 {added} 条")
        return {"added": added, "skipped": skipped, "stats": self.store.lexicon_stats()}

    def save_lexicon_settings(self, body: dict) -> dict:
        action = str(body.get("action") or "recall")
        minutes = int(body.get("minutes") or 10)
        scope = str(body.get("role_scope") or "all")
        if action not in ("recall", "mute", "recall_mute", "warn", "recall_warn"):
            raise ValueError("动作只能是 recall / mute / recall_mute / warn / recall_warn")
        if not 1 <= minutes <= 43200:
            raise ValueError("禁言时长 1~43200 分钟")
        if scope not in ("all", "member", "admin"):
            raise ValueError("role_scope 只能是 all / member / admin")
        self.store.set_kv("lexicon_on", "1" if body.get("enabled") else "0")
        self.store.set_kv("lexicon_action", action)
        self.store.set_kv("lexicon_minutes", str(minutes))
        self.store.set_kv("lexicon_role_scope", scope)
        self._invalidate_rules_cache()
        self.store.log_action("lexicon-settings", None, None, json.dumps(body, ensure_ascii=False), True, "saved")
        return self._lexicon_settings()

    def toggle_lexicon(self, lid: int, enabled: bool) -> dict:
        """启停词条并立即失效引擎缓存（与规则 toggle 通道保持一致）。"""
        iid = int(lid or 0)
        if not iid or not any(w["id"] == iid for w in self.store.list_lexicon()):
            raise ValueError("词条不存在")
        self.store.set_lexicon_enabled(iid, bool(enabled))
        self._invalidate_rules_cache()
        self.store.log_action("lexicon-toggle", None, str(iid),
                              json.dumps({"enabled": bool(enabled)}, ensure_ascii=False),
                              True, "toggled")
        return {"id": iid, "enabled": bool(enabled)}

    def delete_lexicon(self, lid: int) -> dict:
        """删除词条并立即失效引擎缓存。"""
        iid = int(lid or 0)
        if not iid or not any(w["id"] == iid for w in self.store.list_lexicon()):
            raise ValueError("词条不存在")
        self.store.delete_lexicon(iid)
        self._invalidate_rules_cache()
        self.store.log_action("lexicon-del", None, str(iid), "{}", True, "deleted")
        return {"id": iid}

    def create_schedule(self, body: dict) -> dict:
        name = (body.get("name") or "").strip()
        cron = (body.get("cron") or "").strip()
        text = (body.get("text") or "").strip()
        groups = [g for g in (body.get("groups") or []) if g]
        if not name or not cron or not text:
            raise ValueError("名称、cron、内容都必填")
        try:
            cron_parse(cron)
        except CronError as exc:
            raise ValueError(f"cron 无效: {exc}")
        sid = self.store.add_schedule(name, cron, text, json.dumps(groups, ensure_ascii=False))
        nxt = next_after(cron)
        self.store.finish_schedule(sid, nxt, "已排程")
        self.store.log_action("schedule-add", None, str(sid), json.dumps(body, ensure_ascii=False), True, "created")
        return {"id": sid, "next_run": nxt}

    def settings(self) -> dict:
        from .. import __version__ as _ver
        return {
            "version": _ver,
            "app_id": self.cfg.app_id,
            "app_secret": ("*" * 12 + self.cfg.app_secret[-4:]) if self.cfg.app_secret else "",
            "sandbox": self.cfg.sandbox,
            "dry_run": self.cfg.dry_run,
            "allowed_groups": self.cfg.allowed_groups,
            "at_all_template": self.cfg.at_all_template,
            "reply_at_user": self.cfg.reply_at_user,
            "repo": self.cfg.repo,
            "require_star": self.cfg.require_star,
            "star_user": self.cfg.star_user,
            "soft_prompt": self.cfg.soft_prompt,
            "soft_interval_hours": self.cfg.soft_interval_hours,
            "starred": self.star.checked(),
            "is_author": self.star.is_author(),
            "listen": f"{self.cfg.listen_host}:{self.cfg.listen_port}{self.cfg.webhook_path}",
            "panel": f"{self.cfg.panel_host}:{self.cfg.panel_port}",
            "db": str(self.cfg.db_path),
            "config": str(self.cfg.source_path),
            "db_size": self.store.db_info(),
            "retention_days": self.cfg.retention_days,
        }

    def textmod_settings(self) -> dict:
        c = self.cfg
        return {"enabled": c.text_mod_enabled, "action": c.text_mod_action,
                "minutes": c.text_mod_minutes, "prompt": c.text_mod_prompt,
                "link_check": c.text_mod_link_check, "link_timeout": c.text_mod_link_timeout,
                "model": c.llm_model, "has_llm_key": bool(c.llm_api_key)}

    def save_textmod(self, body: dict) -> dict:
        c = self.cfg
        items: dict = {}
        if "enabled" in body:
            c.text_mod_enabled = bool(body["enabled"])
            items["enabled"] = c.text_mod_enabled
        if "action" in body:
            act = str(body["action"] or "")
            if act not in ("none", "recall", "mute", "recall_mute"):
                raise ValueError("action 只能是 none / recall / mute / recall_mute")
            c.text_mod_action = act
            items["action"] = act
        if "minutes" in body:
            try:
                mins = int(body["minutes"] or 10)
            except (TypeError, ValueError):
                raise ValueError("minutes 必须是整数") from None
            if not 1 <= mins <= 43200:
                raise ValueError("minutes 取值 1~43200")
            c.text_mod_minutes = mins
            items["minutes"] = mins
        if "prompt" in body:
            pr = str(body["prompt"] or "").strip()
            if len(pr) > 2000:
                raise ValueError("提示词不超过 2000 字")
            c.text_mod_prompt = pr
            items["prompt"] = pr
        if "link_check" in body:
            c.text_mod_link_check = bool(body["link_check"])
            items["link_check"] = c.text_mod_link_check
        if "link_timeout" in body:
            try:
                lt = int(body["link_timeout"] or 8)
            except (TypeError, ValueError):
                raise ValueError("link_timeout 必须是整数") from None
            if not 1 <= lt <= 30:
                raise ValueError("link_timeout 取值 1~30")
            c.text_mod_link_timeout = lt
            items["link_timeout"] = lt
        if items:
            cfgedit.patch_many(c.source_path, "text_mod", items)
        self.store.log_action("textmod-save", None, None,
                              json.dumps({k: v for k, v in body.items() if k != "prompt"},
                                         ensure_ascii=False), True, "saved")
        return self.textmod_settings()

    def batchaudit_settings(self) -> dict:
        c = self.cfg
        return {"enabled": c.batch_audit_enabled, "interval": c.batch_audit_interval,
                "window_seconds": c.batch_audit_window, "action": c.batch_audit_action,
                "minutes": c.batch_audit_minutes, "max_messages": c.batch_audit_max_messages,
                "prompt": c.batch_audit_prompt, "model": c.llm_model,
                "has_llm_key": bool(c.llm_api_key)}

    def save_batchaudit(self, body: dict) -> dict:
        c = self.cfg
        items: dict = {}
        if "enabled" in body:
            c.batch_audit_enabled = bool(body["enabled"])
            items["enabled"] = c.batch_audit_enabled
        if "action" in body:
            act = str(body["action"] or "")
            if act not in ("none", "recall", "mute", "recall_mute"):
                raise ValueError("action 只能是 none / recall / mute / recall_mute")
            c.batch_audit_action = act
            items["action"] = act
        if "minutes" in body:
            try:
                m = int(body["minutes"] or 10)
            except (TypeError, ValueError):
                raise ValueError("minutes 必须是整数") from None
            if not 1 <= m <= 43200:
                raise ValueError("minutes 取值 1~43200")
            c.batch_audit_minutes = m
            items["minutes"] = m
        if "interval" in body:
            try:
                iv = int(body["interval"] or 60)
            except (TypeError, ValueError):
                raise ValueError("interval 必须是整数") from None
            if not 10 <= iv <= 600:
                raise ValueError("interval 取值 10~600")
            c.batch_audit_interval = iv
            items["interval"] = iv
        if "window_seconds" in body:
            try:
                w = int(body["window_seconds"] or 90)
            except (TypeError, ValueError):
                raise ValueError("window_seconds 必须是整数") from None
            if not 10 <= w <= 600:
                raise ValueError("window_seconds 取值 10~600")
            c.batch_audit_window = w
            items["window_seconds"] = w
        if "prompt" in body:
            pr = str(body["prompt"] or "").strip()
            if len(pr) > 2000:
                raise ValueError("提示词不超过 2000 字")
            c.batch_audit_prompt = pr
            items["prompt"] = pr
        if items:
            cfgedit.patch_many(c.source_path, "batch_audit", items)
        self.store.log_action("batchaudit-save", None, None,
                              json.dumps({k: v for k, v in body.items() if k != "prompt"},
                                         ensure_ascii=False), True, "saved")
        return self.batchaudit_settings()

    def save_retention(self, body: dict) -> dict:
        try:
            days = int(body.get("days") if body.get("days") not in (None, "") else 0)
        except (TypeError, ValueError):
            raise ValueError("days 必须是整数") from None
        if days < 0 or days > 3650:
            raise ValueError("保留天数取值 0~3650（0 表示关闭自动清理）")
        self.cfg.retention_days = days
        cfgedit.patch_many(self.cfg.source_path, "retention", {"days": days})
        self.store.log_action("retention-save", None, None, json.dumps({"days": days}), True, "saved")
        return {"retention_days": days}

    def backup_bytes(self) -> tuple[str, bytes]:
        """生成一致性备份并返回 (文件名, 内容)。"""
        import tempfile
        from datetime import datetime as _dt
        name = f"qqbot-backup-{_dt.now().strftime('%Y%m%d-%H%M%S')}.db"
        tmp = Path(tempfile.mkdtemp(prefix="qqbot-bak-")) / name
        try:
            self.store.backup_to(tmp)
            data = tmp.read_bytes()
        finally:
            try:
                tmp.unlink(missing_ok=True)
                tmp.parent.rmdir()
            except OSError:
                pass
        self.store.log_action("backup", None, None, json.dumps({"file": name, "bytes": len(data)}), True, "downloaded")
        return name, data

    def cleanup_data(self, body: dict) -> dict:
        """预览或执行数据清理：body={days, execute?}。"""
        raw_days = body.get("days")
        try:
            days = 30 if raw_days in (None, "") else int(raw_days)
        except (TypeError, ValueError):
            raise ValueError("days 必须是整数") from None
        if days < 1 or days > 3650:
            raise ValueError("清理天数取值 1~3650")
        cutoff = int(time.time()) - days * 86400
        if not body.get("execute"):
            return {"days": days, "cutoff": cutoff, "preview": self.store.cleanup_preview(cutoff)}
        counts = self.store.cleanup(cutoff)
        self.store.log_action("cleanup", None, None,
                              json.dumps({"days": days, "counts": counts}, ensure_ascii=False),
                              True, "cleaned")
        return {"days": days, "cutoff": cutoff, "deleted": counts}

    def joins(self, g: str, cursor: str = "", limit: int = 20) -> dict:
        _, data = self.api.join_requests(g, cursor, limit)
        return data or {}

    def group_announces(self, g: str, cursor: str = "", limit: int = 10) -> dict:
        _, data = self.api.group_announces(g, cursor, limit)
        return data or {}

    def platform_members(self, g: str, cursor: str = "") -> dict:
        """平台成员列表。只读展示，不回写 members 表（避免把 msg_count 当发言数污染）。

        平台返回 11253（白名单未开）时降级：返回本地最近 24h 活跃成员，前端可继续操作。
        """
        from ..api import ERR_NO_PERMISSION
        try:
            _, data = self.api.group_members(g, cursor)
            return data or {}
        except ApiError as exc:
            if exc.code != ERR_NO_PERMISSION:
                raise
            rows = [dict(r) for r in self.store.recent_active_members(g, hours=24, limit=30)]
            return {"members": rows, "next_cursor": "", "fallback": True,
                    "reason": "平台成员列表权限未开放，已改为显示最近 24 小时活跃成员"}

    def inactive_members(self, g: str, days: int = 30) -> dict:
        """不活跃成员预览：基于本地 members.last_seen（平台完整成员列表受 11253 限制）。

        不删任何数据；白名单成员单独列出并跳过。执行入口 inactive_cleanup 会重新校验，
        防止预览后成员已发言仍被移出。
        """
        g = (g or "").strip()
        if not g:
            raise ValueError("缺少 group")
        try:
            days = int(days)
        except (TypeError, ValueError):
            raise ValueError("days 必须是整数") from None
        if not 1 <= days <= 3650:
            raise ValueError("days 取值 1~3650")
        now = int(time.time())
        cutoff = now - days * 86400
        rows = self.store.inactive_members(g, days, limit=500)
        total_inactive = self.store.count_inactive_members(g, days)
        candidates: list[dict] = []
        skipped: list[dict] = []
        for r in rows:
            d = dict(r)
            d["inactive_days"] = max(0, int((now - int(d["last_seen"])) / 86400))
            if self.store.is_whitelisted(g, d["member_openid"]):
                skipped.append(d)
            else:
                candidates.append(d)
        return {"group_openid": g, "days": days, "cutoff": cutoff,
                "total_members": self.store.count_members(g),
                "total_inactive": total_inactive,
                "candidates": candidates, "skipped_whitelist": skipped,
                "truncated": total_inactive > len(rows)}

    def inactive_cleanup(self, body: dict) -> dict:
        """移出指定的不活跃成员：按 20 人分批走 actions 守卫（dry_run / 白名单 / 权限 / 审计）。"""
        from ..api import MAX_KICK_BATCH
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        g = str(body.get("group") or "").strip()
        if not g:
            raise ValueError("缺少 group")
        self._guard_write()
        try:
            days = int(body.get("days") or 30)
        except (TypeError, ValueError):
            raise ValueError("days 必须是整数") from None
        if not 1 <= days <= 3650:
            raise ValueError("days 取值 1~3650")
        raw = body.get("members") or []
        if not isinstance(raw, list):
            raise ValueError("members 必须是数组")
        picked = list(dict.fromkeys(str(x).strip() for x in raw if str(x).strip()))
        if not picked:
            raise ValueError("请先预览并选择要移出的成员")
        if len(picked) > 200:
            raise ValueError("单次最多移出 200 个成员")
        with self._inactive_lock:
            if g in self._inactive_busy:
                raise ValueError("该群正在执行不活跃清理，请稍后再试")
            self._inactive_busy.add(g)
        try:
            return self._inactive_cleanup_do(g, days, picked)
        finally:
            with self._inactive_lock:
                self._inactive_busy.discard(g)

    def _inactive_cleanup_do(self, g: str, days: int, picked: list[str]) -> dict:
        from ..api import MAX_KICK_BATCH

        def _eligible() -> set[str]:
            # 每批执行前重新核对候选资格，覆盖长批次执行期间成员重新发言或加入白名单的情况
            return {c["member_openid"] for c in self.inactive_members(g, days)["candidates"]}

        allowed = _eligible()
        targets = [m for m in picked if m in allowed]
        ignored = [m for m in picked if m not in allowed]
        if not targets:
            raise ValueError("所选成员已不在不活跃名单中（可能近期已发言或在白名单）")
        kicked: list[str] = []
        failed: list[dict] = []
        for i in range(0, len(targets), MAX_KICK_BATCH):
            chunk = targets[i:i + MAX_KICK_BATCH]
            if i:
                still = _eligible()
                dropped = [m for m in chunk if m not in still]
                if dropped:
                    ignored.extend(dropped)
                    chunk = [m for m in chunk if m in still]
                if not chunk:
                    continue
            try:
                res = run_group_action(self.cfg, self.store, self.api, "kick",
                                       {"group": g, "members": chunk})
            except ApiError as exc:
                failed.extend({"member": m, "error": friendly_error(exc)} for m in chunk)
                continue
            except PermissionError as exc:
                if i == 0:
                    raise
                failed.extend({"member": m, "error": str(exc)} for m in chunk)
                continue
            except ValueError as exc:
                failed.extend({"member": m, "error": str(exc)} for m in chunk)
                continue
            bad = {str(x) for x in ((res.get("data") or {}).get("fail_openids") or [])}
            for m in chunk:
                if m in bad:
                    failed.append({"member": m, "error": "平台返回失败"})
                else:
                    kicked.append(m)
        self.store.log_action("inactive-cleanup", g, None,
                              json.dumps({"days": days, "picked": len(picked),
                                          "kicked": len(kicked), "failed": len(failed),
                                          "ignored": len(ignored)}, ensure_ascii=False),
                              bool(kicked), f"ok={len(kicked)} failed={len(failed)} ignored={len(ignored)}")
        return {"group_openid": g, "days": days, "kicked": kicked,
                "failed": failed, "ignored": ignored}

    def blacklist(self, g: str, cursor: str = "", limit: int = 20) -> dict:
        _, data = self.api.member_blacklist(g, cursor, limit)
        return data or {}

    def strategies(self, cursor: str = "", limit: int = 20) -> dict:
        _, data = self.api.join_strategies(cursor, limit)
        return data or {}

    # ---------------- 群级策略中心 ----------------

    def broadcast(self, body: dict) -> dict:
        """多群批量发送同一条文本消息（主动消息，逐群走 actions 守卫与审计）。"""
        raw = body.get("groups") or []
        if not isinstance(raw, list):
            raise ValueError("groups 必须是群 openid 数组")
        groups = [str(x).strip() for x in raw if str(x).strip()]
        if not groups:
            raise ValueError("请选择至少一个目标群")
        if len(groups) > 50:
            raise ValueError("单次最多 50 个群")
        text = str(body.get("text") or "").strip()
        if not text:
            raise ValueError("消息内容为空")
        if len(text) > 500:
            raise ValueError("消息内容不超过 500 字")
        if self.cfg.dry_run:
            raise PermissionError("dry_run 硬锁开启，写操作被拒绝。到「设置 → 安全」点「解除锁定」即可，无需改文件")
        ok: list[str] = []
        failed: list[dict] = []
        for g in dict.fromkeys(groups):
            try:
                run_group_action(self.cfg, self.store, self.api, "send", {"group": g, "text": text})
                ok.append(g)
            except PermissionError as exc:
                failed.append({"group": g, "error": str(exc)})
            except ApiError as exc:
                failed.append({"group": g, "error": friendly_error(exc)})
            except ValueError as exc:
                failed.append({"group": g, "error": str(exc)})
        self.store.log_action("broadcast", None, None,
                              json.dumps({"groups": len(groups), "ok": len(ok),
                                          "failed": len(failed), "text": text[:120]},
                                         ensure_ascii=False), bool(ok),
                              f"ok={len(ok)} failed={len(failed)}")
        return {"ok_count": len(ok), "sent": ok, "failed": failed}

    def save_group_note(self, body: dict) -> dict:
        g = str(body.get("group") or "").strip()
        if not g:
            raise ValueError("缺少 group")
        note = str(body.get("note") or "").strip()
        if len(note) > 100:
            raise ValueError("群备注不超过 100 字")
        self.store.set_group_note(g, note)
        self.store.log_action("group-note", g, None, json.dumps({"note": note}, ensure_ascii=False),
                              True, "saved")
        return self.store.get_group_setting(g)

    def flag_for_review(self, body: dict) -> dict:
        """人工把一条消息标记为待复核（进入待复核队列）。"""
        g = str(body.get("group") or "").strip()
        mid = str(body.get("message_id") or "").strip()
        if not g or not mid:
            raise ValueError("缺少 group 或 message_id")
        row = self.store.message_row(g, mid)
        if not row:
            raise ValueError("消息不存在（可能已被清理）")
        note = str(body.get("note") or "").strip()[:100]
        did = self.store.log_disposal(None, g, row["member_openid"], mid, "manual", True,
                                      ("人工标记待审" + ("：" + note if note else "")))
        self.store.log_action("review-flag", g, row["member_openid"],
                              json.dumps({"message_id": mid, "note": note}, ensure_ascii=False),
                              True, "flagged")
        return {"id": did, "message_id": mid}

    def instances_info(self) -> list[dict]:
        """列出 config.toml 中配置的全部机器人实例（只读，当前实例标记 current）。"""
        from ..config import load_all
        try:
            cfgs = load_all(self.cfg.source_path)
        except Exception:
            cfgs = [self.cfg]
        out = []
        for i, c in enumerate(cfgs):
            key = c.bot_key or "default"
            out.append({
                "key": key,
                "name": c.bot_name or key,
                "app_id": (c.app_id[:4] + "****" + c.app_id[-4:]) if len(c.app_id) > 8 else "*" * len(c.app_id),
                "has_secret": bool(c.app_secret),
                "webhook_path": c.webhook_path,
                "panel": f"{c.panel_host}:{c.panel_port}",
                "panel_port": c.panel_port,
                "db": str(c.db_path),
                "dry_run": c.dry_run,
                "current": (i == 0 and not self.cfg.bot_key) or c.bot_key == self.cfg.bot_key,
            })
        return out

    def images_list(self, limit: int = 100) -> dict:
        rows = [dict(r) for r in self.store.list_images(max(1, min(limit, 300)))]
        st = self.store.image_stats()
        return {"count": st.get("count", 0), "bytes": st.get("bytes", 0), "items": rows}

    def pending_reviews(self, limit: int = 50, group: str = "", scope: str = "pending") -> list[dict]:
        if scope not in ("pending", "all"):
            raise ValueError("scope 只能是 pending 或 all")
        return [dict(r) for r in self.store.vision_alerts(limit, group or None, scope=scope)]

    def handle_review(self, body: dict) -> dict:
        """处理待复核项：recall 撤回消息 / mute 禁言成员 / ignore 忽略。"""
        try:
            did = int(body.get("id") or 0)
        except (TypeError, ValueError):
            raise ValueError("id 无效") from None
        op = str(body.get("op") or "")
        if op not in ("recall", "mute", "ignore"):
            raise ValueError("op 只能是 recall / mute / ignore")
        row = self.store.get_disposal(did)
        if not row:
            raise ValueError("处置记录不存在")
        if row["action"] == "appeal":
            raise ValueError("这是处罚申诉，请到「申诉」页签处理")
        if row["action"] not in ("vision-none", "manual", "report"):
            raise ValueError("该记录不是待复核项")
        if row["reviewed"]:
            raise ValueError("该记录已复核")
        g, m, mid = row["group_openid"], row["member_openid"], row["message_id"]
        if op == "ignore":
            self.store.mark_reviewed(did, "ignore")
            self.store.log_action("review-ignore", g, m, json.dumps({"disposal_id": did}), True, "ignored")
            return {"id": did, "op": op}
        if op == "recall":
            if not mid:
                raise ValueError("该记录没有 message_id，无法撤回")
            res = run_group_action(self.cfg, self.store, self.api, "recall",
                                   {"group": g, "message_id": mid})
            self.store.mark_reviewed(did, "recall")
            self.store.log_action("review", g, m,
                                  json.dumps({"disposal_id": did, "op": "recall"}, ensure_ascii=False),
                                  True, "recalled")
            return {"id": did, "op": op, **res}
        if not m:
            raise ValueError("该记录没有成员 openid，无法禁言")
        try:
            minutes = int(body.get("minutes") or 10)
        except (TypeError, ValueError):
            raise ValueError("minutes 无效") from None
        res = run_group_action(self.cfg, self.store, self.api, "mute",
                               {"group": g, "member": m, "minutes": minutes})
        self.store.mark_reviewed(did, f"mute:{minutes}")
        self.store.log_action("review", g, m,
                              json.dumps({"disposal_id": did, "op": "mute", "minutes": minutes},
                                         ensure_ascii=False), True, f"muted {minutes}min")
        return {"id": did, "op": op, **res}

    def group_quota(self, g: str) -> dict:
        return self.store.group_quota(g)

    def group_insights(self, g: str, days: int = 7, limit: int = 10) -> dict:
        """群数据看板：发言榜（时间窗内条数）、词云（未撤回消息词频）、签到统计与排行榜。"""
        # days 越界与 inactive_members 同口径显式 400（不再静默夹取，S-2）；limit 属展示密度，夹取即可
        try:
            days = int(days or 7)
        except (TypeError, ValueError):
            raise ValueError("days 必须是整数") from None
        if not 1 <= days <= 30:
            raise ValueError("days 取值 1~30")
        limit = max(3, min(int(limit or 10), 50))
        day = time.strftime("%Y-%m-%d")
        top = [dict(r) for r in self.store.members_rank(g, days, limit)]
        words = word_freq(self.store.message_texts(g, days, 5000), limit=40, min_count=2)
        checkin = {
            "today": day,
            "stats": self.store.checkin_stats(g, day),
            "rank": [dict(r) for r in self.store.checkin_rank(g, limit)],
        }
        return {"group_openid": g, "days": days, "top": top, "words": words, "checkin": checkin}

    def member_detail(self, g: str, m: str) -> dict:
        m = (m or "").strip()
        if not m:
            raise ValueError("缺少 member 参数")
        return self.store.member_detail(g, m, limit=20)

    def group_policy(self, g: str) -> dict:
        policy = self.store.get_group_policy(g)
        policy["group_openid"] = g
        policy["pending_mutes"] = [dict(r) for r in self.store.pending_mutes(g, 20)]
        return policy

    def save_group_policy(self, body: dict) -> dict:
        g = (body.get("group") or "").strip()
        if not g:
            raise ValueError("缺少 group")
        patch: dict = {}
        ints = {"flood_window_sec": (3, 600), "flood_max_msgs": (0, 100),
                "flood_repeat": (0, 50), "flood_mute_minutes": (1, 43200),
                "vision_minutes": (0, 43200)}
        bools = {"flood_enabled", "welcome_enabled", "leave_enabled"}
        for k in bools:
            if k in body:
                patch[k] = 1 if body[k] else 0
        for k, (lo, hi) in ints.items():
            if k in body and body[k] not in (None, ""):
                val = int(body[k])
                if not lo <= val <= hi:
                    raise ValueError(f"{k} 取值 {lo}~{hi}")
                patch[k] = val
        if "flood_action" in body:
            if body["flood_action"] not in ("mute", "recall_mute"):
                raise ValueError("flood_action 只能是 mute 或 recall_mute")
            patch["flood_action"] = body["flood_action"]
        if "vision_enabled" in body and body["vision_enabled"] not in (None, "", -1, 0, 1):
            raise ValueError("vision_enabled 只能是 -1(跟随全局)/0/1")
        if "vision_enabled" in body and body["vision_enabled"] not in (None, ""):
            patch["vision_enabled"] = int(body["vision_enabled"])
        if "vision_action" in body:
            act = str(body["vision_action"] or "")
            if act not in ("", "recall", "mute", "recall_mute", "none"):
                raise ValueError("vision_action 只能是 空/recall/mute/recall_mute/none")
            patch["vision_action"] = act
        if "welcome_text" in body:
            txt = str(body["welcome_text"] or "").strip()
            if len(txt) > 400:
                raise ValueError("欢迎文案不超过 400 字")
            patch["welcome_text"] = txt
        if "leave_text" in body:
            ltxt = str(body["leave_text"] or "").strip()
            if len(ltxt) > 400:
                raise ValueError("退群播报文案不超过 400 字")
            patch["leave_text"] = ltxt
        if "join_approval" in body:
            if body["join_approval"] not in ("manual", "auto"):
                raise ValueError("join_approval 只能是 manual 或 auto")
            patch["join_approval"] = body["join_approval"]
        if "join_approve_notify" in body and body["join_approve_notify"] not in (None, ""):
            patch["join_approve_notify"] = 1 if body["join_approve_notify"] else 0
        if "join_approve_text" in body:
            jt = str(body["join_approve_text"] or "").strip()
            if len(jt) > 300:
                raise ValueError("入群审批通知文案不超过 300 字")
            patch["join_approve_text"] = jt
        if "verify_mode" in body:
            if body["verify_mode"] not in ("none", "code", "math", "button"):
                raise ValueError("verify_mode 只能是 none / code / math / button")
            patch["verify_mode"] = body["verify_mode"]
        if "verify_timeout_sec" in body and body["verify_timeout_sec"] not in (None, ""):
            try:
                tsec = int(body["verify_timeout_sec"])
            except (TypeError, ValueError):
                raise ValueError("verify_timeout_sec 必须是整数") from None
            if not 30 <= tsec <= 600:
                raise ValueError("verify_timeout_sec 取值 30~600")
            patch["verify_timeout_sec"] = tsec
        if "verify_kick" in body:
            patch["verify_kick"] = 1 if body["verify_kick"] else 0
        if "verify_text" in body:
            vt = str(body["verify_text"] or "").strip()
            if len(vt) > 400:
                raise ValueError("验证文案不超过 400 字")
            patch["verify_text"] = vt
        if "verify_max_attempts" in body and body["verify_max_attempts"] not in (None, ""):
            try:
                ma = int(body["verify_max_attempts"])
            except (TypeError, ValueError):
                raise ValueError("verify_max_attempts 必须是整数") from None
            if not 0 <= ma <= 10:
                raise ValueError("verify_max_attempts 取值 0~10（0=不限）")
            patch["verify_max_attempts"] = ma
        if "verify_remind_sec" in body and body["verify_remind_sec"] not in (None, ""):
            try:
                rs = int(body["verify_remind_sec"])
            except (TypeError, ValueError):
                raise ValueError("verify_remind_sec 必须是整数") from None
            if not 0 <= rs <= 600:
                raise ValueError("verify_remind_sec 取值 0~600（0=关闭）")
            patch["verify_remind_sec"] = rs
        for key, lo, hi, default_label in (("warn_mute_at", 0, 20, "0~20"),
                                           ("warn_kick_at", 0, 20, "0~20"),
                                           ("warn_mute_minutes", 1, 43200, "1~43200"),
                                           ("warn_window_days", 1, 30, "1~30")):
            if key in body and body[key] not in (None, ""):
                try:
                    v = int(body[key])
                except (TypeError, ValueError):
                    raise ValueError(f"{key} 必须是整数") from None
                if not lo <= v <= hi:
                    raise ValueError(f"{key} 取值 {default_label}")
                patch[key] = v
        if "warn_text" in body:
            wt = str(body["warn_text"] or "").strip()
            if len(wt) > 300:
                raise ValueError("警告文案不超过 300 字")
            patch["warn_text"] = wt
        if "text_mod_enabled" in body and body["text_mod_enabled"] not in (None, "", -1, 0, 1):
            raise ValueError("text_mod_enabled 只能是 -1(跟随全局)/0/1")
        if "text_mod_enabled" in body and body["text_mod_enabled"] not in (None, ""):
            patch["text_mod_enabled"] = int(body["text_mod_enabled"])
        if "text_mod_action" in body:
            tact = str(body["text_mod_action"] or "")
            if tact not in ("", "none", "recall", "mute", "recall_mute"):
                raise ValueError("text_mod_action 只能是 空/none/recall/mute/recall_mute")
            patch["text_mod_action"] = tact
        if "text_mod_minutes" in body and body["text_mod_minutes"] not in (None, ""):
            tm = int(body["text_mod_minutes"])
            if not 0 <= tm <= 43200:
                raise ValueError("text_mod_minutes 取值 0~43200")
            patch["text_mod_minutes"] = tm
        if not patch:
            raise ValueError("没有可保存的策略字段")
        self.store.update_group_policy(g, patch)
        self.store.log_action("group-policy", g, None,
                              json.dumps(patch, ensure_ascii=False), True, "saved")
        return self.group_policy(g)

    # ---------------- 多群共享黑名单 / 白名单豁免 ----------------

    def shared_lists(self) -> list[dict]:
        rows = [dict(r) for r in self.store.list_shared_lists()]
        groups = {r["group_openid"]: dict(r) for r in self.store.list_groups()}
        for r in rows:
            g = groups.get(r.get("group_openid") or "")
            r["group_name"] = (g or {}).get("title") or ""
        return rows

    def shared_list_add(self, body: dict) -> dict:
        """新增名单项：kind=blacklist|whitelist，group 为空表示全部群。"""
        kind = str(body.get("kind") or "")
        if kind not in ("blacklist", "whitelist"):
            raise ValueError("kind 只能是 blacklist 或 whitelist")
        member = str(body.get("member") or "").strip()
        if not member:
            raise ValueError("请填写 member_openid")
        if len(member) > 128:
            raise ValueError("member_openid 过长")
        group = str(body.get("group") or "").strip()
        note = str(body.get("note") or "").strip()[:200]
        self.store.add_shared_list(kind, member, group, note, "panel")
        self.store.log_action("shared-list-add", group or None, member,
                              json.dumps({"kind": kind, "group": group, "note": note},
                                         ensure_ascii=False), True, "added")
        return {"kind": kind, "member": member, "group": group}

    def shared_list_del(self, body: dict) -> dict:
        kind = str(body.get("kind") or "")
        if kind not in ("blacklist", "whitelist"):
            raise ValueError("kind 只能是 blacklist 或 whitelist")
        member = str(body.get("member") or "").strip()
        if not member:
            raise ValueError("请填写 member_openid")
        group = str(body.get("group") or "").strip()
        n = self.store.remove_shared_list(kind, member, group)
        self.store.log_action("shared-list-del", group or None, member,
                              json.dumps({"kind": kind, "group": group}, ensure_ascii=False),
                              n > 0, f"removed={n}")
        return {"removed": n}

    def batch_auto_rules(self, body: dict) -> dict:
        """多群批量开启/关闭自动处置（group_settings.auto_rules）。"""
        raw = body.get("groups") or []
        if not isinstance(raw, list):
            raise ValueError("groups 必须是群 openid 数组")
        groups = [str(x).strip() for x in raw if str(x).strip()]
        if not groups:
            raise ValueError("请选择至少一个群")
        if len(groups) > 500:
            raise ValueError("群数量过多（上限 500）")
        if "enabled" not in body:
            raise ValueError("缺少 enabled")
        enabled = bool(body["enabled"])
        applied: list[str] = []
        for g in dict.fromkeys(groups):
            self.store.set_group_auto_rules(g, enabled)
            self.store.log_action("group-auto-rules-batch", g, None,
                                  json.dumps({"enabled": enabled}), True, "changed")
            applied.append(g)
        return {"enabled": enabled, "applied": applied}

    def copy_group_policy(self, body: dict) -> dict:
        """把某个群已保存的策略复制到若干目标群（批量下发）。

        只复制 Store.POLICY_DEFAULTS 里的字段；默认全部，也可用 fields 指定子集
        （如只下发刷屏检测或入群审批）。源群自己与重复目标自动跳过。
        """
        src = str(body.get("source") or "").strip()
        if not src:
            raise ValueError("缺少 source")
        raw_targets = body.get("targets") or []
        if not isinstance(raw_targets, list):
            raise ValueError("targets 必须是群 openid 数组")
        targets = [str(x).strip() for x in raw_targets if str(x).strip()]
        if not targets:
            raise ValueError("请选择至少一个目标群")
        if len(targets) > 500:
            raise ValueError("目标群过多（上限 500）")
        defaults = list(self.store.POLICY_DEFAULTS.keys())
        fields = body.get("fields")
        if fields:
            if not isinstance(fields, list):
                raise ValueError("fields 必须是字段名数组")
            bad = [str(f) for f in fields if str(f) not in self.store.POLICY_DEFAULTS]
            if bad:
                raise ValueError("未知策略字段：" + ", ".join(bad))
            keys = [str(f) for f in fields]
        else:
            keys = defaults
        if not keys:
            raise ValueError("没有可复制的策略字段")
        cur = self.store.get_group_policy(src)
        patch = {k: cur.get(k, self.store.POLICY_DEFAULTS[k]) for k in keys}
        applied: list[str] = []
        skipped: list[str] = []
        for t in dict.fromkeys(targets):  # 去重并保持顺序
            if t == src:
                skipped.append(t)
                continue
            self.store.update_group_policy(t, patch)
            self.store.log_action("group-policy-batch", t, None,
                                  json.dumps({"source": src, "fields": keys, "policy": patch},
                                             ensure_ascii=False),
                                  True, "copied")
            applied.append(t)
        return {"source": src, "applied": applied, "skipped": skipped, "fields": keys}

    # ---------------- 申诉审批 ----------------

    def list_appeals(self, status: str = "open", limit: int = 50, group: str = "") -> dict:
        """申诉列表：status 为空返回全部，否则按 open/accepted/rejected/ignored 过滤。

        附带 `open_count`（全部待处理数），供前端页签徽标提示，避免新申诉被忽略。
        """
        st = (status or "").strip()
        if st and st not in ("open", "accepted", "rejected", "ignored", "all"):
            raise ValueError("status 只能是 open / accepted / rejected / ignored / all")
        rows = self.store.list_appeals("" if st in ("", "all") else st,
                                       limit, group or None)
        return {"rows": [dict(r) for r in rows],
                "open_count": self.store.count_open_appeals(),
                "enabled": feature_on(self.store.get_kv("appeal_enabled", "0"))}

    def _appeal_result_notify(self, g: str, m: str, status: str, note: str = "", detail: str = ""):
        """申诉处理结果回执给当事人：失败只记审计，不影响结案。

        `notify_appeal_result` 内部已吞掉所有 ApiError 并返回 ok=False，
        因此这里按返回值写审计；dry_run 下返回 False（不发消息）但同样落审计，
        保证文档宣称的「dry_run 只留审计」真实成立。
        """
        try:
            # 白名单外的群不允许外发平台消息（与通过分支同一守卫口径），
            # 否则驳回/忽略会绕过 allowed_groups 往不受管的群发回执
            if self.cfg.allowed_groups and g not in self.cfg.allowed_groups:
                self.store.log_action("appeal-notify", g, m,
                                      json.dumps({"status": status, "skipped": "allowed_groups"},
                                                 ensure_ascii=False),
                                      False, "群不在 allowed_groups 内，未发送回执")
                return
            ok = notify_appeal_result(self.cfg, self.api, g, m, status, note, detail)
        except Exception as exc:  # 回执失败不得影响审批结果
            self.store.log_action("appeal-notify", g, m,
                                  json.dumps({"status": status}, ensure_ascii=False),
                                  False, f"回执失败: {type(exc).__name__}: {exc}")
            return
        if ok:
            self.store.log_action("appeal-notify", g, m,
                                  json.dumps({"status": status}, ensure_ascii=False),
                                  True, "已回执")
        elif self.cfg.dry_run:
            self.store.log_action("appeal-notify", g, m,
                                  json.dumps({"status": status, "dry_run": True},
                                             ensure_ascii=False),
                                  False, "dry_run 未发送（仅留审计）")
        else:
            self.store.log_action("appeal-notify", g, m,
                                  json.dumps({"status": status}, ensure_ascii=False),
                                  False, "回执发送失败（不影响结案）")

    def _mark_appeal_trace_reviewed(self, appeal: sqlite3.Row, note: str):
        """申诉痕迹（action='appeal' 的 disposals 行）结案时同步标 reviewed，
        避免在「全部告警」里长期挂着未复核的外观。用申诉行自带的 trace_id 定位，
        而不是被申诉的原处置 id（之前用 did 必然查不到痕迹行）。"""
        try:
            tid = int(appeal["trace_id"] or 0)
        except (TypeError, ValueError):
            return
        if not tid:
            return
        row = self.store.get_disposal(tid)
        if row and (row["action"] or "") == "appeal" and not row["reviewed"]:
            self.store.mark_reviewed(tid, note)

    def handle_appeal(self, body: dict) -> dict:
        """审批申诉：accept 撤销原处罚 / reject 驳回 / ignore 忽略。

        通过时复用 disposal_revert（解禁、移出黑名单、标记误判），受 dry_run 与群白名单约束。
        功能开关关闭时直接拒绝：审批链路存在平台侧未闭环风险，重构完成前不对外开放。
        """
        if not feature_on(self.store.get_kv("appeal_enabled", "0")):
            raise ValueError("处罚申诉功能当前未开放，面板暂未提供开关；如需启用请联系部署者")
        try:
            aid = int(body.get("id") or 0)
        except (TypeError, ValueError):
            raise ValueError("申诉编号无效") from None
        op = str(body.get("op") or "")
        if op not in ("accept", "reject", "ignore"):
            raise ValueError("op 只能是 accept / reject / ignore")
        if not aid:
            raise ValueError("申诉编号无效")
        note = str(body.get("note") or "").strip()[:200]
        if op == "reject" and not note:
            raise ValueError("驳回时需要填写理由，便于当事人理解")
        row = self.store.get_appeal(aid)
        if not row:
            raise ValueError("申诉记录不存在")
        if row["status"] != "open":
            raise ValueError("该申诉已处理")

        g = row["group_openid"]
        m = row["member_openid"]
        did = int(row["disposal_id"] or 0)
        # 处理人服务端固定为 "panel"（当前面板未接入具体登录名，请求体里的 by 不可信）
        handled_by = "panel"

        if op == "ignore":
            if not self.store.set_appeal_status(aid, "ignored", note, handled_by, "ignored"):
                raise ValueError("该申诉已处理")
            self._mark_appeal_trace_reviewed(row, "appeal:ignored")
            self.store.log_action("appeal-ignore", g, m,
                                  json.dumps({"appeal_id": aid, "disposal_id": did},
                                             ensure_ascii=False), True, "ignored")
            # 忽略也要回执：成员只看到「已收到」，否则会以为还没处理
            self._appeal_result_notify(g, m, "ignored")
            return {"id": aid, "op": op, "status": "ignored"}

        if op == "reject":
            if not self.store.set_appeal_status(aid, "rejected", note, handled_by, "rejected"):
                raise ValueError("该申诉已处理")
            self._mark_appeal_trace_reviewed(row, "appeal:rejected")
            self.store.log_action("appeal-reject", g, m,
                                  json.dumps({"appeal_id": aid, "disposal_id": did,
                                              "note": note}, ensure_ascii=False),
                                  True, f"rejected: {note[:60]}")
            self._appeal_result_notify(g, m, "rejected", note)
            return {"id": aid, "op": op, "status": "rejected", "note": note}

        # accept：先过守卫（dry_run / allowed_groups），再原子认领，再撤销，成功后才标 accepted；
        # 守卫必须在认领之前，否则 403 会把申诉卡在 processing
        guard_group_action(self.cfg, g)
        if not self.store.claim_appeal(aid, handled_by):
            raise ValueError("该申诉已处理")
        disp = self.store.get_disposal(did)
        if disp and disp["reverted"]:
            # 该处置已在别处（误判回滚）撤销过：直接结案，不再重复调平台接口
            detail = "原处置已回滚，无需重复撤销"
            self.store.finish_claimed_appeal(aid, "accepted", note, handled_by, detail)
            self._mark_appeal_trace_reviewed(row, "appeal:accepted")
            self.store.log_action("appeal-accept", g, m,
                                  json.dumps({"appeal_id": aid, "disposal_id": did,
                                              "already_reverted": True}, ensure_ascii=False),
                                  True, detail)
            self._appeal_result_notify(g, m, "accepted", note, detail)
            return {"id": aid, "op": op, "status": "accepted", "reverted": True,
                    "done": [detail], "failed": []}
        try:
            res = self.disposal_revert({"id": did})
        except Exception:
            self.store.release_appeal(aid)
            raise
        detail = "; ".join(res.get("done") or []) + ("；" if res.get("failed") else "") \
            + "; ".join(res.get("failed") or [])
        if not res.get("reverted"):
            self.store.release_appeal(aid)
            self.store.log_action("appeal-accept-failed", g, m,
                                  json.dumps({"appeal_id": aid, "disposal_id": did},
                                             ensure_ascii=False), False, detail[:300])
            return {"id": aid, "op": op, "status": "open", "reverted": False,
                    "done": res.get("done") or [], "failed": res.get("failed") or []}
        # 认领后状态是 processing，set_appeal_status 只接受 open，这里直接置 accepted
        self.store.finish_claimed_appeal(aid, "accepted", note, handled_by, detail[:400])
        self._mark_appeal_trace_reviewed(row, "appeal:accepted")
        self.store.log_action("appeal-accept", g, m,
                              json.dumps({"appeal_id": aid, "disposal_id": did},
                                         ensure_ascii=False), True, detail[:300])
        self._appeal_result_notify(g, m, "accepted", note, detail)
        return {"id": aid, "op": op, "status": "accepted", "reverted": True,
                "done": res.get("done") or [], "failed": res.get("failed") or []}

    # ---------------- 处置误判标记与回滚 ----------------

    def disposal_revert(self, body: dict) -> dict:
        """标记误判并执行回滚（解禁 / 不再恢复已撤回消息）。

        先过 `actions.guard_group_action`：dry_run 硬锁 + allowed_groups 白名单
        与 run_group_action 同源。回滚动作本身不走 run_group_action，因为
        unmute / blacklist-del 需要返回部分成功的明细（done / failed）。
        """
        did = int(body.get("id") or 0)
        if not did:
            raise ValueError("缺少处置记录 id")
        row = self.store.get_disposal(did)
        if not row:
            raise ValueError("处置记录不存在")
        # 守卫在“已回滚”判断之前：dry_run / allowed_groups 的 403 不受业务状态影响，
        # 否则白名单外群的请求先被 400 拒绝，绕开了 403 的权限语义
        guard_group_action(self.cfg, row["group_openid"] or "")
        if row["reverted"]:
            raise ValueError("该处置已回滚过")
        action = row["action"] or ""
        g, m = row["group_openid"], row["member_openid"]
        done: list[str] = []
        failed: list[str] = []
        if ("mute" in action) and m and g:
            if row["mute_id"]:
                # 平台只能按「群 + 成员」解禁，无法只解某一条；
                # 因此先确认该禁言之后没有更新的待解禁记录，否则解禁必然连带解除后续处罚
                later = [r for r in self.store.pending_mutes_after(g, m, int(row["mute_id"]))
                         if int(r["id"]) > int(row["mute_id"])]
                still_pending = self.store.mute_is_pending(int(row["mute_id"]))
                if later:
                    failed.append(
                        f"该成员在原处罚之后还有 {len(later)} 条未到期禁言，"
                        "平台无法只解除其中一条；请先确认是否一并解除，或等其到期后再处理")
                elif not still_pending:
                    done.append("无待解禁记录（原禁言已到期或已解除）")
                else:
                    try:
                        st, _ = self.api.unmute_member(g, m)
                        cleared = self.store.clear_mute_by_id(int(row["mute_id"]))
                        done.append(f"unmute HTTP {st}（清 {cleared} 条关联禁言）")
                    except ApiError as exc:
                        failed.append(f"unmute 失败: {exc.code} {exc.message}")
            else:
                # 旧数据无关联：只在最新待解禁记录时间严格早于处置时解禁，
                # 同秒或更晚一律不解禁，避免连带解除同秒新加的人工禁言
                latest = self.store.latest_pending_mute(g, m)
                if latest is not None and int(latest["created_at"]) < int(row["created_at"] or 0):
                    try:
                        st, _ = self.api.unmute_member(g, m)
                        cleared = self.store.clear_mutes_up_to(g, m, int(latest["id"]))
                        done.append(f"unmute HTTP {st}（清 {cleared} 条禁言）")
                    except ApiError as exc:
                        failed.append(f"unmute 失败: {exc.code} {exc.message}")
                elif latest is not None:
                    failed.append("存在更新或同秒的禁言记录，未解禁（避免误伤新处罚）")
                else:
                    done.append("无待解禁记录（原禁言已到期或已解除）")
        if action == "blacklist-add" and m and g:
            # 只有拉黑类处置才需要移出黑名单；HTTP 200 不代表全部成功，
            # 平台会用 fail_openids 报告部分失败，必须逐个核对
            try:
                st, data = self.api.update_member_blacklist(g, "del", [m])
                if not isinstance(data, dict):
                    failed.append("blacklist-del 失败: 平台返回格式异常")
                else:
                    bad = {str(x) for x in (data.get("fail_openids") or [])}
                    if m in bad:
                        failed.append("blacklist-del 失败: 平台返回 fail_openids")
                    else:
                        done.append(f"blacklist-del HTTP {st}")
            except ApiError as exc:
                failed.append(f"blacklist-del 失败: {exc.code} {exc.message}")
        if not done and not failed:
            if "kick" in action:
                done.append("已标记误判（移出成员不可恢复，如需请让成员重新加群）")
            else:
                # 纯撤回类处置：撤回无法恢复，仅标记误判
                done.append("已标记误判（撤回类处置不可恢复）")
        # warn 类处置：先按 warning_id 找同批升级处置（warn-mute / warn-kick）一并撤销，
        # 再冲销警告；否则外层 warn 通过后阶梯禁言仍然生效（r4-H-01）
        if "warn" in action and m and g:
            esc_ids = []
            if row["warning_id"]:
                for esc in self.store.disposals_by_warning(int(row["warning_id"])):
                    if int(esc["id"]) == int(did):
                        continue
                    esc_action = esc["action"] or ""
                    if esc_action.endswith("-mute") and esc["mute_id"]:
                        esc_ids.append(esc["id"])
                        later = [r for r in self.store.pending_mutes_after(
                            g, m, int(esc["mute_id"])) if int(r["id"]) > int(esc["mute_id"])]
                        if later:
                            failed.append(f"阶梯禁言之后还有 {len(later)} 条未到期禁言，未解禁")
                        elif not self.store.mute_is_pending(int(esc["mute_id"])):
                            done.append("阶梯禁言已到期，无需解禁")
                        else:
                            try:
                                st, _ = self.api.unmute_member(g, m)
                                self.store.clear_mute_by_id(int(esc["mute_id"]))
                                done.append(f"已解除阶梯禁言（warn-mute #{esc['id']}，HTTP {st}）")
                            except ApiError as exc:
                                failed.append(f"阶梯禁言解禁失败: {exc.code} {exc.message}")
                    elif esc_action.endswith("-kick"):
                        esc_ids.append(esc["id"])
                        done.append("阶梯移出不可恢复（已标记误判）")
            try:
                if row["warning_id"]:
                    done.append("已冲销一条警告" if self.store.void_warning_by_id(int(row["warning_id"]))
                                else "警告已不存在（无需冲销）")
                elif self.store.void_latest_warning(g, m, int(row["created_at"] or 0)):
                    done.append("已冲销一条警告")
                else:
                    done.append("未找到可冲销的警告记录")
            except Exception as exc:
                failed.append(f"冲销警告失败: {type(exc).__name__}: {exc}")
            # 升级行一并标记已回滚，避免再次被申诉
            for eid in esc_ids:
                try:
                    self.store.mark_disposal_mistaken(int(eid), True,
                                                     reverted=not failed)
                except Exception:
                    pass
        self.store.mark_disposal_mistaken(did, True, reverted=bool(done and not failed))
        self.store.log_action("disposal-revert", g, m,
                              json.dumps({"disposal_id": did, "action": action}, ensure_ascii=False),
                              not failed, "; ".join(done + failed))
        return {"id": did, "reverted": not failed, "done": done, "failed": failed}

    # ---------------- 自定义菜单 / 指令面板 ----------------

    def _guard_write(self):
        if self.cfg.dry_run:
            raise PermissionError("dry_run 硬锁开启，写操作被拒绝。到「设置 → 安全」点「解除锁定」即可，无需改文件")

    def plugins_info(self) -> dict:
        if self.plugins is None:
            return {"enabled": bool(self.cfg.plugins_enabled), "dir": str(self.cfg.plugins_dir),
                    "plugins": [], "errors": []}
        return {"enabled": bool(self.cfg.plugins_enabled), "dir": str(self.cfg.plugins_dir),
                "plugins": self.plugins.describe(), "errors": list(self.plugins.errors)}

    def get_menu(self) -> dict:
        _, data = self.api.get_menu()
        return data or {}

    def save_menu(self, body: dict) -> dict:
        """覆盖全局自定义菜单（仅单聊）。校验官方限制：最多 10 项、子菜单最多 5 项。"""
        self._guard_write()
        menu = body.get("menu")
        if not isinstance(menu, dict):
            raise ValueError("缺少 menu 对象")
        items = menu.get("items") or []
        if not isinstance(items, list):
            raise ValueError("menu.items 必须是数组")
        if len(items) > 10:
            raise ValueError("菜单项最多 10 个")
        for it in items:
            if not isinstance(it, dict):
                raise ValueError("菜单项必须是对象")
            t = it.get("type")
            if t not in ("switch", "send_message", "link", "menu"):
                raise ValueError(f"菜单项类型不合法: {t}")
            if not (it.get("name") or "").strip():
                raise ValueError("菜单项缺少 name")
            if t == "link" and not str(it.get("link") or "").startswith("https://"):
                raise ValueError("link 必须以 https:// 开头")
            if t == "menu":
                subs = it.get("sub_menu_items") or []
                if len(subs) > 5:
                    raise ValueError("子菜单最多 5 个")
                for sub in subs:
                    if sub.get("type") not in ("send_message", "link"):
                        raise ValueError("子菜单只支持 send_message / link")
        st, data = self.api.set_menu(menu)
        self.store.log_action("menu-save", None, None,
                              json.dumps({"items": len(items)}, ensure_ascii=False),
                              True, f"HTTP {st}")
        return {"version": (data or {}).get("version"), "items": len(items)}

    def panels(self, scope: str = "group", cursor: str = "", limit: int = 20) -> dict:
        _, data = self.api.list_panels(scope, cursor, limit)
        return data or {}

    def save_panel(self, body: dict) -> dict:
        """创建或修改指令面板（带 panel_id 为修改）。"""
        self._guard_write()
        panel_id = (body.get("panel_id") or "").strip()
        scope = (body.get("scope") or "group").strip()
        target_type = (body.get("target_type") or "all").strip()
        if scope not in ("c2c", "group", "channel", "dm"):
            raise ValueError("scope 只能是 c2c/group/channel/dm")
        if target_type not in ("all", "specific"):
            raise ValueError("target_type 只能是 all 或 specific")
        if scope in ("channel", "dm") and target_type == "specific":
            raise ValueError("channel/dm 场景只支持 all")
        panel = body.get("panel")
        if not isinstance(panel, dict):
            raise ValueError("缺少 panel 对象")
        items = panel.get("items") or []
        if not isinstance(items, list) or len(items) > 20:
            raise ValueError("panel.items 最多 20 个元素")
        for it in items:
            if it.get("type") not in ("command", "link"):
                raise ValueError("面板元素 type 只能是 command 或 link")
            if not (it.get("name") or "").strip():
                raise ValueError("面板元素缺少 name")
            if it.get("type") == "link" and not str(it.get("link") or "").startswith("https://"):
                raise ValueError("link 必须以 https:// 开头")
        if target_type == "specific":
            gs = [x for x in (body.get("group_openids") or []) if str(x).strip()]
            us = [x for x in (body.get("user_openids") or []) if str(x).strip()]
            if scope == "group" and not gs:
                raise ValueError("group + specific 需要 group_openids")
            if scope == "c2c" and not us:
                raise ValueError("c2c + specific 需要 user_openids")
        if panel_id:
            patch = {"panel": panel}
            if body.get("target_type") is not None:
                patch["target_type"] = target_type
            st, data = self.api.update_panel(panel_id, patch)
            action = "panel-update"
        else:
            req: dict = {"scope": scope, "target_type": target_type, "panel": panel}
            if target_type == "specific":
                if scope == "group":
                    req["group_openids"] = [str(x).strip() for x in (body.get("group_openids") or [])][:20]
                elif scope == "c2c":
                    req["user_openids"] = [str(x).strip() for x in (body.get("user_openids") or [])][:20]
            st, data = self.api.create_panel(req)
            action = "panel-create"
        self.store.log_action(action, None, panel_id or None,
                              json.dumps({"scope": scope, "target_type": target_type,
                                          "items": len(items)}, ensure_ascii=False),
                              True, f"HTTP {st}")
        return data or {}

    def delete_panel(self, panel_id: str) -> dict:
        self._guard_write()
        if not panel_id:
            raise ValueError("缺少 panel_id")
        st, data = self.api.delete_panel(panel_id)
        self.store.log_action("panel-delete", None, panel_id, "{}", True, f"HTTP {st}")
        return data or {}

    def panel_target(self, body: dict) -> dict:
        self._guard_write()
        panel_id = (body.get("panel_id") or "").strip()
        if not panel_id:
            raise ValueError("缺少 panel_id")
        op = body.get("op") or "add"
        gs = [str(x).strip() for x in (body.get("group_openids") or []) if str(x).strip()]
        us = [str(x).strip() for x in (body.get("user_openids") or []) if str(x).strip()]
        st, data = self.api.update_panel_target(panel_id, op, gs or None, us or None)
        self.store.log_action("panel-target", None, panel_id,
                              json.dumps({"op": op, "groups": len(gs), "users": len(us)}),
                              True, f"HTTP {st}")
        return data or {}

    # ---------------- 兼容入口：写操作委托给 actions.py ----------------

    def action(self, name: str, p: dict) -> dict:
        return run_group_action(self.cfg, self.store, self.api, name, p)

    def strategy_action(self, name: str, p: dict) -> dict:
        return run_strategy_action(self.cfg, self.store, self.api, name, p)

    # ---------------- Star 门槛（委托 StarService） ----------------

    def star_status(self, force: bool = False) -> dict:
        return self.star.status(force)

    def star_checked(self):
        return self.star.checked()

    def star_prompt(self) -> dict:
        return self.star.prompt()

    def is_author(self) -> bool:
        return self.star.is_author()
