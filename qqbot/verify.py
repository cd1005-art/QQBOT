"""入群验证：新成员入群后限时完成数字验证码或按钮验证，超时按策略移出。

两种方式（群策略 verify_mode）：
    code   发送 4 位随机数字，新成员在时限内发消息包含该数字即通过，超时不通过则移出
    button 发送 Markdown + 内联键盘按钮，点击后平台推送 INTERACTION_CREATE，回应并标记通过；
           若平台不允许 Markdown/键盘（如 304036 无权限），自动降级为数字验证码

设计要点：
1. 入队异步执行，不阻塞 webhook 的 3 秒响应；验证记录落 SQLite（verifications），重启不丢。
2. 待验证成员的消息在 bootstrap 层被拦截（不进入规则/刷屏/对话），验证码消息本身不会触发处置。
3. dry_run 生效：只记审计与状态，不实际发消息、不踢人。
4. 超时由引擎线程每 0.5 秒扫描处理；发送失败（机器人不能主动发言等）记为 send_failed，不踢人。
"""

from __future__ import annotations

import json
import queue
import random
import secrets
import threading
import time

from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store

DEFAULT_CODE_TEXT = "欢迎加入本群！请在 {seconds} 秒内发送 4 位验证码 {code} 完成验证，超时将被移出本群。"
DEFAULT_BUTTON_MD = "## 入群验证\n\n请在 **{seconds}** 秒内点击下方按钮完成验证，超时将被移出本群。"


class VerifyEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=2000)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="verify", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    # ---------------- 入队 / 同步查询 ----------------

    def has_pending(self, group: str, member: str) -> bool:
        if not group or not member:
            return False
        try:
            return self.store.pending_verification(group, member) is not None
        except Exception:
            return False

    def _put(self, kind: str, data: dict):
        try:
            self.q.put_nowait((kind, data))
        except queue.Full:
            print("[verify] 队列已满，丢弃一条", flush=True)

    def submit_member_add(self, data: dict):
        self._put("add", data)

    def submit_message(self, data: dict):
        self._put("msg", data)

    def submit_interaction(self, data: dict):
        self._put("interaction", data)

    # ---------------- 主循环 ----------------

    def _run(self):
        while not self._stop.is_set():
            try:
                kind, data = self.q.get(timeout=0.5)
            except queue.Empty:
                self._expire()
                continue
            try:
                if kind == "add":
                    self._handle_add(data)
                elif kind == "msg":
                    self._handle_msg(data)
                elif kind == "interaction":
                    self._handle_interaction(data)
            except Exception as exc:
                print(f"[verify] 处理失败: {type(exc).__name__}: {exc}", flush=True)
            self._expire()

    # ---------------- 业务 ----------------

    @staticmethod
    def _member_of(data: dict) -> str:
        return (data.get("member_openid") or (data.get("member") or {}).get("member_openid")
                or data.get("op_member_openid") or "")

    def _send_code(self, group: str, member: str, code: str, timeout: int, text_tpl: str):
        text = (text_tpl or DEFAULT_CODE_TEXT).replace("{code}", code).replace(
            "{seconds}", str(timeout)).replace("{name}", "新成员")
        st, _ = self.api.send_message(group, text)
        return st

    def _handle_add(self, data: dict):
        group = data.get("group_openid") or ""
        member = self._member_of(data)
        if not group or not member or data.get("bot") is True:
            return
        policy = self.store.get_group_policy(group)
        mode = policy.get("verify_mode") or "none"
        if mode not in ("code", "button"):
            return
        timeout = max(30, min(600, int(policy.get("verify_timeout_sec") or 120)))
        text_tpl = (policy.get("verify_text") or "").strip()
        code = f"{random.randint(0, 9999):04d}"
        token = f"vf:{secrets.token_hex(6)}"

        if self.cfg.dry_run:
            vid = self.store.add_verification(group, member, mode, token if mode == "button" else code, timeout)
            self.store.mark_verification(vid, "dry_run")
            self.store.log_action("verify", group, member,
                                  json.dumps({"mode": mode, "timeout": timeout}, ensure_ascii=False),
                                  False, "dry_run 锁定，未发送验证消息")
            return

        if mode == "button":
            vid = self.store.add_verification(group, member, "button", token, timeout)
            md = (text_tpl or DEFAULT_BUTTON_MD).replace("{seconds}", str(timeout)).replace("{name}", "新成员")
            md = md.replace("{code}", "点击按钮验证")
            buttons = [{
                "id": "verify",
                "render_data": {"label": "点击验证", "visited_label": "已验证", "style": 1},
                "action": {"type": 1, "permission": {"type": 2, "specify_user_ids": [],
                                                     "specify_role_ids": []},
                           "data": token, "unsupport_tips": "请升级 QQ 客户端后点击按钮验证"},
            }]
            try:
                st, _ = self.api.send_buttons(group, md, buttons)
                self.store.log_action("verify-send", group, member,
                                      json.dumps({"mode": "button", "timeout": timeout}),
                                      True, f"HTTP {st}")
                return
            except ApiError as exc:
                # 平台可能无 Markdown/按钮权限：降级为数字验证码
                self.store.mark_verification(vid, "fallback")
                self.store.log_action("verify-fallback", group, member,
                                      json.dumps({"mode": "button", "error": f"{exc.code}"}),
                                      False, f"按钮消息失败 {exc.code}，降级数字验证")
                code = f"{random.randint(0, 9999):04d}"
                vid = self.store.add_verification(group, member, "code", code, timeout)
                try:
                    st = self._send_code(group, member, code, timeout, text_tpl)
                    self.store.log_action("verify-send", group, member,
                                          json.dumps({"mode": "code", "fallback": True, "timeout": timeout}),
                                          True, f"HTTP {st}")
                except ApiError as exc2:
                    self.store.mark_verification(vid, "send_failed")
                    self.store.log_action("verify-send", group, member,
                                          json.dumps({"mode": "code"}), False,
                                          f"{exc2.code} {exc2.message}")
                return

        # code 模式
        vid = self.store.add_verification(group, member, "code", code, timeout)
        try:
            st = self._send_code(group, member, code, timeout, text_tpl)
            self.store.log_action("verify-send", group, member,
                                  json.dumps({"mode": "code", "timeout": timeout}),
                                  True, f"HTTP {st}")
        except ApiError as exc:
            self.store.mark_verification(vid, "send_failed")
            self.store.log_action("verify-send", group, member,
                                  json.dumps({"mode": "code"}), False, f"{exc.code} {exc.message}")
            print(f"[verify] 发送验证消息失败 群={group[:8]}…: {exc}", flush=True)

    def _handle_msg(self, data: dict):
        group = data.get("group_openid") or ""
        member = ((data.get("author") or {}).get("member_openid")
                  or (data.get("author") or {}).get("id") or "")
        if not group or not member:
            return
        pending = self.store.pending_verification(group, member)
        if not pending or pending["mode"] != "code":
            return
        content = (data.get("content") or "").strip()
        compact = "".join(content.split())
        if pending["code"] not in compact:
            return
        self._pass(group, member, pending, msg_id=data.get("id"))

    def _handle_interaction(self, data: dict):
        typ = data.get("type")
        resolved = (data.get("data") or {}).get("resolved") or {}
        token = str(resolved.get("button_data") or "")
        if typ != 11 or not token.startswith("vf:"):
            return
        group = data.get("group_openid") or ""
        member = data.get("group_member_openid") or ""
        iid = data.get("id") or ""
        pending = self.store.pending_verification(group, member) if group and member else None
        if not pending or pending["mode"] != "button" or pending["code"] != token:
            # 过期或已被替换的按钮：告知用户重复/失效，避免客户端一直 loading
            if iid:
                try:
                    self.api.respond_interaction(iid, 3)
                except Exception:
                    pass
            return
        self._pass(group, member, pending, event_id=iid)

    def _pass(self, group: str, member: str, pending, msg_id: str | None = None,
              event_id: str | None = None):
        vid = pending["id"]
        if self.cfg.dry_run:
            self.store.mark_verification(vid, "dry_run")
            self.store.log_action("verify-pass", group, member,
                                  json.dumps({"id": vid, "mode": pending["mode"]}), False,
                                  "dry_run 锁定，未执行")
            if event_id:
                try:
                    self.api.respond_interaction(event_id, 0)
                except Exception:
                    pass
            return
        self.store.mark_verification(vid, "passed")
        if event_id:
            try:
                self.api.respond_interaction(event_id, 0)
            except ApiError as exc:
                print(f"[verify] 回应交互失败: {exc}", flush=True)
        self.store.log_action("verify-pass", group, member,
                              json.dumps({"id": vid, "mode": pending["mode"]}),
                              True, f"passed ({pending['mode']})")
        # 通过后发一条简短确认（被动回复，失败不影响结果）
        try:
            self.api.send_message(group, "验证通过，欢迎加入本群！", msg_id=msg_id, event_id=event_id)
        except ApiError:
            pass

    def _expire(self):
        try:
            rows = self.store.due_verifications(int(time.time()))
        except Exception:
            return
        for v in rows:
            group, member, vid = v["group_openid"], v["member_openid"], v["id"]
            policy = self.store.get_group_policy(group)
            if self.cfg.dry_run:
                self.store.mark_verification(vid, "dry_run")
                self.store.log_action("verify-timeout", group, member,
                                      json.dumps({"id": vid}), False, "dry_run 锁定，未移出")
                continue
            if not int(policy.get("verify_kick", 1) or 0):
                self.store.mark_verification(vid, "expired")
                self.store.log_action("verify-timeout", group, member,
                                      json.dumps({"id": vid, "mode": v["mode"]}), True,
                                      "超时未验证（策略设置为不移出）")
                continue
            try:
                st, _ = self.api.kick_members(group, [member], blacklist=False)
                self.store.mark_verification(vid, "kicked")
                self.store.log_action("verify-kick", group, member,
                                      json.dumps({"id": vid, "mode": v["mode"]}),
                                      True, f"超时未验证，HTTP {st} 已移出")
                print(f"[verify] 超时移出 群={group[:8]}… 成员={member[:8]}… HTTP {st}", flush=True)
            except ApiError as exc:
                self.store.mark_verification(vid, "kick_failed")
                self.store.log_action("verify-kick", group, member,
                                      json.dumps({"id": vid, "mode": v["mode"]}), False,
                                      f"移出失败: {exc.code} {exc.message}")
                print(f"[verify] 移出失败 群={group[:8]}…: {exc}", flush=True)
