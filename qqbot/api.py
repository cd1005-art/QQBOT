"""QQ 开放平台 OpenAPI 客户端：只封装本项目需要的接口，标准库实现。"""

from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .auth import TokenManager
from .config import Config

PROD_BASE = "https://api.sgroup.qq.com"
SANDBOX_BASE = "https://sandbox.api.sgroup.qq.com"
CST = timezone(timedelta(hours=8))

MAX_MUTE_MINUTES = 30 * 24 * 60
MAX_KICK_BATCH = 20
MAX_RETRIES = 2
PANEL_SCOPES = ("c2c", "group", "channel", "dm")


ERR_TOKEN_INVALID = 40011027


class ApiError(RuntimeError):
    """平台错误。code 是旧错误码（如 11253），err_code 是官方现行错误码。

    两个字段可能同时出现且取值不同（例如 code=11241、err_code=40011005），
    因此都保留；判断某个错误时用 has_code() 同时匹配，避免只看一边漏判。
    """

    def __init__(self, status: int, code, message: str, body: str = "",
                 err_code=None, trace_id: str = ""):
        self.status = status
        self.code = code
        self.err_code = err_code
        self.trace_id = trace_id or ""
        self.message = message
        self.body = body
        text = f"HTTP {status} code={code} msg={message}"
        if err_code is not None:
            text += f" err_code={err_code}"
        if self.trace_id:
            text += f" trace_id={self.trace_id}"
        super().__init__(text)

    def has_code(self, *codes) -> bool:
        return self.code in codes or self.err_code in codes


def rfc3339(dt: datetime) -> str:
    return dt.astimezone(CST).isoformat(timespec="seconds")


class QQOpenAPI:
    def __init__(self, cfg: Config, tokens: TokenManager):
        self.cfg = cfg
        self.tokens = tokens
        self.base = SANDBOX_BASE if cfg.sandbox else PROD_BASE

    def _send(self, method: str, path: str, body: dict | None, params: dict | None, token: str):
        url = self.base + path
        if params:
            clean = {k: v for k, v in params.items() if v not in (None, "")}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={"Authorization": f"QQBot {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.cfg.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                parsed = json.loads(raw) if raw.strip() else {}
                # 官方指南：失败看 err_code（成功为 0），不能只看 HTTP 状态。
                # HTTP 200 带非零 err_code/code 是失败，不能当成功落审计/计配额。
                # 201/202 是异步成功且可能带 error body，保持原样返回不误杀。
                if resp.status == 200 and isinstance(parsed, dict):
                    err_code = parsed.get("err_code")
                    code = parsed.get("code")
                    bad = (isinstance(err_code, int) and err_code != 0) or (
                        err_code is None and isinstance(code, int) and code != 0)
                    if bad:
                        raise ApiError(resp.status, code,
                                       parsed.get("message") or "平台返回错误", raw,
                                       err_code=err_code,
                                       trace_id=str(parsed.get("trace_id") or ""))
                return resp.status, parsed
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                parsed = {}
            if not isinstance(parsed, dict):
                parsed = {}
            raise ApiError(exc.code, parsed.get("code"),
                           parsed.get("message", exc.reason), raw,
                           err_code=parsed.get("err_code"),
                           trace_id=str(parsed.get("trace_id") or "")) from None
        except urllib.error.URLError as exc:
            raise ApiError(0, None, f"网络错误: {exc.reason}") from None

    def request(self, method: str, path: str, body: dict | None = None,
                params: dict | None = None, _retry: bool = True,
                _backoff: float | None = None):
        """带凭证刷新与指数退避重试的请求入口。

        重试策略对齐官方《API 调用指南》「错误处理与重试策略」：
        只有 err_code 50000000~59999999（服务端内部错误）与 40011027
        （AccessToken 无效或过期）可以重试，其它错误不能重试；
        异常重试可能被平台暂停接口能力。无 err_code 时才用旧口径兜底：
        HTTP 401 刷新凭证一次、HTTP 5xx 退避重试。403 是权限类错误，
        刷新凭证解决不了，不再重试。网络层错误（status=0）仅对幂等
        方法（GET/DELETE）重试，避免重复发送消息。
        """
        token = self.tokens.get()
        delay = 0.5 if _backoff is None else _backoff
        attempts = 0
        while True:
            try:
                return self._send(method, path, body, params, token)
            except ApiError as exc:
                token_err = exc.has_code(ERR_TOKEN_INVALID) or (
                    exc.err_code is None and exc.status == 401)
                if token_err and _retry:
                    self.tokens.get(force=True)
                    return self.request(method, path, body, params,
                                        _retry=False, _backoff=_backoff)
                if isinstance(exc.err_code, int):
                    server_err = 50000000 <= exc.err_code <= 59999999
                else:
                    server_err = (exc.status >= 500 or (isinstance(exc.code, int)
                                                        and 50000000 <= exc.code <= 59999999))
                net_err = exc.status == 0 and method.upper() in ("GET", "DELETE")
                if (server_err or net_err) and attempts < MAX_RETRIES:
                    attempts += 1
                    if delay > 0:
                        backoff = delay * (2 ** (attempts - 1))
                        time.sleep(backoff + random.uniform(0, backoff * 0.25))
                    token = self.tokens.get()
                    continue
                raise

    # ---------------- 群管理 ----------------

    def recall_message(self, group_openid: str, message_id: str):
        return self.request("DELETE", f"/v2/groups/{group_openid}/messages/{message_id}")

    def mute_member(self, group_openid: str, member_openid: str, minutes: int):
        minutes = max(1, min(int(minutes), MAX_MUTE_MINUTES))
        expire = datetime.now(CST) + timedelta(minutes=minutes)
        body = {"members": [{"op": "add", "member_openid": member_openid,
                             "mute_expire_at": rfc3339(expire)}]}
        return self.request("POST", f"/v2/groups/{group_openid}/restrict_chat_setting", body)

    def unmute_member(self, group_openid: str, member_openid: str):
        body = {"members": [{"op": "del", "member_openid": member_openid, "mute_expire_at": ""}]}
        return self.request("POST", f"/v2/groups/{group_openid}/restrict_chat_setting", body)

    def mute_all(self, group_openid: str, enable: bool):
        body = {"global_rule": {"mode": "always" if enable else "none"}}
        return self.request("POST", f"/v2/groups/{group_openid}/restrict_chat_setting", body)

    def kick_members(self, group_openid: str, member_openids: list[str], blacklist: bool = False):
        if not member_openids:
            raise ValueError("member_openids 不能为空")
        if len(member_openids) > MAX_KICK_BATCH:
            raise ValueError(f"单次最多 {MAX_KICK_BATCH} 个成员")
        body = {"member_openids": member_openids, "add_to_member_blacklist": bool(blacklist)}
        return self.request("POST", f"/v2/groups/{group_openid}/batch_remove_members", body)

    def join_requests(self, group_openid: str, cursor: str = "", limit: int = 20):
        return self.request("GET", f"/v2/groups/{group_openid}/join_request_list",
                            params={"cursor": cursor, "limit": limit})

    def approval_join(self, group_openid: str, member_openid: str, action: str = "approve",
                      join_request_id: str | None = None, reject_reason: str | None = None,
                      add_to_blacklist: bool = False):
        """审批入群申请。join_request_id 可选（官方文档标注建议回传）。"""
        if action not in ("approve", "decline"):
            raise ValueError("action 只能是 approve 或 decline")
        body: dict = {"op": action}
        if join_request_id:
            body["join_request_id"] = join_request_id
        if action == "decline":
            if reject_reason:
                body["reject_reason"] = reject_reason
            if add_to_blacklist:
                body["add_to_member_blacklist"] = True
        return self.request(
            "POST", f"/v2/groups/{group_openid}/approval_join_request/{member_openid}",
            body)

    def send_message(self, group_openid: str, content: str,
                     msg_id: str | None = None, msg_seq: int = 1,
                     event_id: str | None = None):
        body: dict = {"content": content, "msg_type": 0, "msg_seq": msg_seq}
        if msg_id:
            body["msg_id"] = msg_id
        if event_id:
            body["event_id"] = event_id
        return self.request("POST", f"/v2/groups/{group_openid}/messages", body)

    def send_buttons(self, group_openid: str, markdown: str, buttons: list[dict],
                     msg_id: str | None = None, event_id: str | None = None,
                     msg_seq: int = 1):
        """发送 Markdown + 内嵌键盘（按钮）消息。buttons 为一行内的 Button 列表。"""
        body: dict = {
            "msg_type": 2,
            "markdown": {"content": markdown},
            "keyboard": {"content": {"rows": [{"buttons": buttons}]}},
            "msg_seq": msg_seq,
        }
        if msg_id:
            body["msg_id"] = msg_id
        if event_id:
            body["event_id"] = event_id
        return self.request("POST", f"/v2/groups/{group_openid}/messages", body)

    def respond_interaction(self, interaction_id: str, code: int = 0):
        """回应 INTERACTION_CREATE（仅 type=11/12 需要，否则客户端一直 loading）。"""
        return self.request("PUT", f"/interactions/{interaction_id}", {"code": int(code)})

    def send_message_at(self, group_openid: str, content: str, member_openid: str,
                        msg_id: str | None = None, msg_seq: int = 1,
                        event_id: str | None = None):
        """markdown 消息 + @某人。群聊里 @ 用户只支持 markdown。"""
        md = f'<qqbot-at-user id="{member_openid}" /> {content}'
        body: dict = {"msg_type": 2, "markdown": {"content": md}, "msg_seq": msg_seq}
        if msg_id:
            body["msg_id"] = msg_id
        if event_id:
            body["event_id"] = event_id
        return self.request("POST", f"/v2/groups/{group_openid}/messages", body)

    def send_image(self, group_openid: str, image_url: str,
                   msg_id: str | None = None, msg_seq: int = 1):
        """先按 URL 让平台转存，再发富媒体消息。失败时退回二进制上传。"""
        st, data = self.request("POST", f"/v2/groups/{group_openid}/files", {
            "file_type": 1, "url": image_url, "srv_send_msg": False})
        file_info = (data or {}).get("file_info")
        if not file_info:
            raise ApiError(st, None, "上传未返回 file_info", str(data)[:200])

        body: dict = {"msg_type": 7, "media": {"file_info": file_info}, "msg_seq": msg_seq}
        if msg_id:
            body["msg_id"] = msg_id
        return self.request("POST", f"/v2/groups/{group_openid}/messages", body)

    def upload_image_bytes(self, group_openid: str, blob: bytes, file_name: str = "image.png"):
        """二进制直传（≤5MB），用于 URL 转存失败的情况。"""
        import base64
        return self.request("POST", f"/v2/groups/{group_openid}/files", {
            "file_type": 1, "file_name": file_name,
            "file_data": base64.b64encode(blob).decode(), "srv_send_msg": False})

    def send_c2c_image(self, user_openid: str, image_url: str,
                       msg_id: str | None = None, msg_seq: int = 1):
        """私聊发图：先上传富媒体，再发 msg_type=7。"""
        st, data = self.request("POST", f"/v2/users/{user_openid}/files", {
            "file_type": 1, "url": image_url, "srv_send_msg": False})
        info = (data or {}).get("file_info")
        if not info:
            raise ApiError(st, None, "私聊上传未返回 file_info", str(data)[:200])
        return self.send_c2c_media(user_openid, info, msg_id, msg_seq)

    def send_c2c_media(self, user_openid: str, file_info: str,
                       msg_id: str | None = None, msg_seq: int = 1):
        body: dict = {"msg_type": 7, "media": {"file_info": file_info}, "msg_seq": msg_seq}
        if msg_id:
            body["msg_id"] = msg_id
        return self.request("POST", f"/v2/users/{user_openid}/messages", body)

    def upload_c2c_image(self, user_openid: str, blob: bytes, file_name: str = "image.png"):
        import base64
        return self.request("POST", f"/v2/users/{user_openid}/files", {
            "file_type": 1, "file_name": file_name,
            "file_data": base64.b64encode(blob).decode(), "srv_send_msg": False})

    def send_c2c(self, user_openid: str, content: str,
                 msg_id: str | None = None, msg_seq: int = 1):
        """私聊（C2C）文本回复，接口与群聊不同：/v2/users/{openid}/messages。"""
        body: dict = {"content": content, "msg_type": 0, "msg_seq": msg_seq}
        if msg_id:
            body["msg_id"] = msg_id
        return self.request("POST", f"/v2/users/{user_openid}/messages", body)

    def bot_self(self):
        return self.request("GET", "/users/@me")

    # ---------------- 群信息 / 状态 / 权限（2026-12 能力） ----------------

    def group_info(self, group_openid: str):
        return self.request("GET", f"/v2/groups/{group_openid}/info")

    def bot_state(self, group_openid: str):
        """返回 member_role / recv_msg_setting / admin_permissions 等群内状态。"""
        return self.request("GET", f"/v2/groups/{group_openid}/bot_state")

    def group_announces(self, group_openid: str, cursor: str = "", limit: int = 10):
        """群公告 + 入群须知合并列表（游标分页）。"""
        return self.request("GET", f"/v2/groups/{group_openid}/announces",
                            params={"cursor": cursor, "limit": limit})

    def group_members(self, group_openid: str, cursor: str = ""):
        """群成员列表（每页最多 30，官方标注内邀接入中，无权限返回 11253）。"""
        return self.request("GET", f"/v2/groups/{group_openid}/members",
                            params={"cursor": cursor})

    def group_member(self, group_openid: str, member_openid: str):
        return self.request("GET", f"/v2/groups/{group_openid}/members/{member_openid}")

    def member_blacklist(self, group_openid: str, cursor: str = "", limit: int = 20):
        return self.request("GET", f"/v2/groups/{group_openid}/member_blacklist",
                            params={"cursor": cursor, "limit": limit})

    def update_member_blacklist(self, group_openid: str, op: str, member_openids: list[str]):
        """op=add 拉黑（目标须不在群中）/ op=del 移出黑名单，单次最多 20 个。"""
        if op not in ("add", "del"):
            raise ValueError("op 只能是 add 或 del")
        if not member_openids:
            raise ValueError("member_openids 不能为空")
        if len(member_openids) > MAX_KICK_BATCH:
            raise ValueError(f"单次最多 {MAX_KICK_BATCH} 个成员")
        return self.request("POST", f"/v2/groups/{group_openid}/member_blacklist",
                            {"op": op, "member_openids": member_openids})

    def user_info(self, user_openid: str):
        return self.request("GET", f"/v2/users/{user_openid}/info")

    # ---------------- 入群自动审批策略（2026-08 能力） ----------------

    def join_strategies(self, cursor: str = "", limit: int = 20):
        return self.request("GET", "/v2/groups/join_approval_strategy",
                            params={"cursor": cursor, "limit": limit})

    def create_join_strategy(self, body: dict):
        return self.request("POST", "/v2/groups/join_approval_strategy", body)

    def update_join_strategy(self, strategy_id: str, body: dict):
        return self.request("PATCH", f"/v2/groups/join_approval_strategy/{strategy_id}", body)

    def delete_join_strategy(self, strategy_id: str):
        return self.request("DELETE", f"/v2/groups/join_approval_strategy/{strategy_id}")

    def execute_join_strategy(self, strategy_id: str):
        return self.request("POST", f"/v2/groups/join_approval_strategy/{strategy_id}/execute", {})

    def update_strategy_whitelist(self, strategy_id: str, op: str, users: list[str]):
        """批量增删策略白名单 QQ 号，单次最多 10000 个。"""
        if op not in ("add", "del"):
            raise ValueError("op 只能是 add 或 del")
        if not users:
            raise ValueError("whitelist_users 不能为空")
        if len(users) > 10000:
            raise ValueError("单次最多 10000 个号码")
        return self.request(
            "POST", f"/v2/groups/join_approval_strategy/{strategy_id}/whitelist_users",
            {"op": op, "whitelist_users": users})


    # ---------------- 自定义菜单 / 指令面板（2026-08 能力） ----------------

    def get_menu(self):
        return self.request("GET", "/v2/menu")

    def set_menu(self, menu: dict):
        """覆盖全局自定义菜单（仅 C2C 单聊场景）。menu 形如 {"items": [...]}。"""
        return self.request("PUT", "/v2/menu", {"menu": menu or {}})

    def list_panels(self, scope: str, cursor: str = "", limit: int = 20):
        if scope not in PANEL_SCOPES:
            raise ValueError(f"scope 只能是 {'/'.join(PANEL_SCOPES)}")
        return self.request("GET", "/v2/panels",
                            params={"scope": scope, "cursor": cursor, "limit": limit})

    def get_panel(self, panel_id: str):
        return self.request("GET", f"/v2/panels/{panel_id}")

    def create_panel(self, body: dict):
        return self.request("POST", "/v2/panels", body)

    def update_panel(self, panel_id: str, body: dict):
        return self.request("PUT", f"/v2/panels/{panel_id}", body)

    def delete_panel(self, panel_id: str):
        return self.request("DELETE", f"/v2/panels/{panel_id}")

    def update_panel_target(self, panel_id: str, op: str, group_openids: list[str] | None = None,
                            user_openids: list[str] | None = None):
        """specific 模式面板增删关联群/用户，单次最多 20 个。"""
        if op not in ("add", "del"):
            raise ValueError("op 只能是 add 或 del")
        body: dict = {"op": op}
        if group_openids:
            if len(group_openids) > 20:
                raise ValueError("单次最多 20 个群")
            body["group_openids"] = group_openids
        if user_openids:
            if len(user_openids) > 20:
                raise ValueError("单次最多 20 个用户")
            body["user_openids"] = user_openids
        if len(body) == 1:
            raise ValueError("需要 group_openids 或 user_openids")
        return self.request("PUT", f"/v2/panels/{panel_id}/target", body)


ERR_NO_PERMISSION = 11253


def friendly_error(exc: ApiError) -> str:
    """11253 是平台白名单灰度：转成面向管理员的说明，不向界面暴露内部错误码。"""
    if exc.has_code(ERR_NO_PERMISSION):
        return "当前机器人暂未获得该功能的平台权限，请联系管理员在 QQ 开放平台开通后重试"
    return str(exc)
