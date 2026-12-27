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
import re
import secrets
import threading
import time

from .actions import run_group_action
from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store

DEFAULT_CODE_TEXT = "欢迎加入本群！请在 {seconds} 秒内发送 4 位验证码 {code} 完成验证，超时将被移出本群。"
DEFAULT_MATH_TEXT = "欢迎加入本群！请在 {seconds} 秒内回复下面算式的答案：{code}（只回复数字），超时将被移出本群。"
DEFAULT_BUTTON_MD = "## 入群验证\n\n请在 **{seconds}** 秒内点击下方按钮完成验证，超时将被移出本群。"


class VerifyEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=2000)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="verify", daemon=True)
        self._warned: dict[str, float] = {}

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
                self._remind()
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
            self._remind()
            self._expire()

    # ---------------- 业务 ----------------

    @staticmethod
    def _member_of(data: dict) -> str:
        return (data.get("member_openid") or (data.get("member") or {}).get("member_openid")
                or data.get("op_member_openid") or "")

    def _send_code(self, group: str, member: str, code: str, timeout: int, text_tpl: str,
                   mode: str = "code"):
        default_tpl = DEFAULT_MATH_TEXT if mode == "math" else DEFAULT_CODE_TEXT
        text = (text_tpl or default_tpl).replace("{code}", code).replace(
            "{seconds}", str(timeout)).replace("{name}", "新成员")
        # 群聊里纯文本无法真正 @ 人（平台只支持 Markdown 提及）；优先 Markdown @ 新成员，失败退回纯文本
        try:
            st, _ = self.api.send_message_at(group, text, member)
            return st
        except ApiError as exc:
            print(f"[verify] @ 验证消息发送失败({exc.code})，退回纯文本: {exc}", flush=True)
            st, _ = self.api.send_message(group, "【新成员验证】" + text)
            return st

    def _kick_blacklisted(self, group: str, member: str):
        """共享黑名单成员入群：立即移出。

        走 actions.run_group_action("kick") 而不是直调 API：dry_run 硬锁、allowed_groups、
        权限前置校验与审计口径都与面板/规则处置一致，避免出现绕过护栏的第二条写路径。
        """
        payload = json.dumps({"members": [member], "source": "shared-blacklist"},
                             ensure_ascii=False)
        try:
            run_group_action(self.cfg, self.store, self.api, "kick",
                             {"group": group, "members": [member], "blacklist": False})
            self.store.log_action("blacklist-kick", group, member, payload, True, "已移出（共享黑名单）")
            print(f"[verify] 黑名单移出 群={group[:8]}… 成员={member[:8]}…", flush=True)
        except (ApiError, PermissionError, ValueError) as exc:
            self.store.log_action("blacklist-kick", group, member, payload, False,
                                  f"{type(exc).__name__}: {exc}")
            print(f"[verify] 黑名单移出失败 群={group[:8]}…: {exc}", flush=True)

    def _handle_add(self, data: dict):
        group = data.get("group_openid") or ""
        member = self._member_of(data)
        if not group or not member or data.get("bot") is True:
            return
        # 共享黑名单：进群即移出（不进入验证流程）
        if self.store.is_blacklisted(group, member):
            self._kick_blacklisted(group, member)
            return
        # 白名单豁免：跳过入群验证
        if self.store.is_whitelisted(group, member):
            self.store.log_action("verify-exempt", group, member, "{}", True, "白名单豁免验证")
            print(f"[verify] 白名单豁免 群={group[:8]}… 成员={member[:8]}…", flush=True)
            return
        policy = self.store.get_group_policy(group)
        mode = policy.get("verify_mode") or "none"
        if mode not in ("code", "math", "button"):
            return
        timeout = max(30, min(600, int(policy.get("verify_timeout_sec") or 120)))
        remind_sec = max(0, min(600, int(policy.get("verify_remind_sec") or 0)))
        text_tpl = (policy.get("verify_text") or "").strip()
        challenge = ""
        code = ""
        if mode == "math":
            a = random.randint(2, 20)
            b = random.randint(2, 20)
            if random.random() < 0.5:
                challenge = f"{a} + {b} = ?"
                code = str(a + b)
            else:
                big, small = (a, b) if a >= b else (b, a)
                challenge = f"{big} - {small} = ?"
                code = str(big - small)
        else:
            code = f"{random.randint(0, 9999):04d}"
            challenge = code
        token = f"vf:{secrets.token_hex(6)}"

        if self.cfg.dry_run:
            vid = self.store.add_verification(group, member, mode,
                                              token if mode == "button" else code, timeout, remind_sec)
            self.store.mark_verification(vid, "dry_run")
            self.store.log_action("verify", group, member,
                                  json.dumps({"mode": mode, "timeout": timeout}, ensure_ascii=False),
                                  False, "dry_run 锁定，未发送验证消息")
            return

        if mode == "button":
            vid = self.store.add_verification(group, member, "button", token, timeout, remind_sec)
            md = (text_tpl or DEFAULT_BUTTON_MD).replace("{seconds}", str(timeout)).replace("{name}", "新成员")
            md = md.replace("{code}", "点击按钮验证")
            # Markdown 支持真正 @ 新成员；按钮未点到本人前由 @ 指明对象
            md = f'<qqbot-at-user id="{member}" />\n\n' + md
            buttons = [{
                "id": "verify",
                # visited_label 会在任何人点击后显示，不能写「已验证」误导他人，用中性文案
                "render_data": {"label": "点击验证", "visited_label": "已点击", "style": 1},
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
                vid = self.store.add_verification(group, member, "code", code, timeout, remind_sec)
                try:
                    st = self._send_code(group, member, code, timeout, text_tpl, mode="code")
                    self.store.log_action("verify-send", group, member,
                                          json.dumps({"mode": "code", "fallback": True, "timeout": timeout}),
                                          True, f"HTTP {st}")
                except ApiError as exc2:
                    self.store.mark_verification(vid, "send_failed")
                    self.store.log_action("verify-send", group, member,
                                          json.dumps({"mode": "code"}), False,
                                          f"{exc2.code} {exc2.message}")
                return

        # code / math 模式
        vid = self.store.add_verification(group, member, mode, code, timeout, remind_sec)
        try:
            st = self._send_code(group, member, challenge, timeout, text_tpl, mode=mode)
            self.store.log_action("verify-send", group, member,
                                  json.dumps({"mode": mode, "timeout": timeout}),
                                  True, f"HTTP {st}")
        except ApiError as exc:
            self.store.mark_verification(vid, "send_failed")
            self.store.log_action("verify-send", group, member,
                                  json.dumps({"mode": mode}), False, f"{exc.code} {exc.message}")
            print(f"[verify] 发送验证消息失败 群={group[:8]}…: {exc}", flush=True)

    def _handle_msg(self, data: dict):
        group = data.get("group_openid") or ""
        member = ((data.get("author") or {}).get("member_openid")
                  or (data.get("author") or {}).get("id") or "")
        if not group or not member:
            return
        pending = self.store.pending_verification(group, member)
        if not pending or pending["mode"] not in ("code", "math"):
            return
        content = (data.get("content") or "").strip()
        compact = "".join(content.split())
        if pending["mode"] == "math":
            ok = pending["code"] in re.findall(r"\d+", content) or compact == pending["code"]
        else:
            ok = pending["code"] in compact
        if ok:
            self._pass(group, member, pending, msg_id=data.get("id"))
            return
        # 答错：计次，达到上限按策略移出；未达上限可选提示剩余次数
        vid = pending["id"]
        attempts = self.store.bump_verification_attempt(vid)
        policy = self.store.get_group_policy(group)
        maxa = int(policy.get("verify_max_attempts") or 0)
        label = "答案" if pending["mode"] == "math" else "验证码"
        if maxa > 0 and attempts >= maxa:
            if self.cfg.dry_run:
                self.store.mark_verification(vid, "dry_run")
                self.store.log_action("verify-kick", group, member,
                                      json.dumps({"id": vid, "mode": pending["mode"]}), False,
                                      "dry_run 锁定，未移出")
                return
            if not int(policy.get("verify_kick", 1) or 0):
                self.store.mark_verification(vid, "exhausted")
                self.store.log_action("verify-timeout", group, member,
                                      json.dumps({"id": vid, "mode": pending["mode"], "attempts": attempts}),
                                      True, f"答错次数达到上限（{attempts}/{maxa}），策略设置为不移出")
                return
            try:
                st, _ = self.api.kick_members(group, [member], blacklist=False)
                self.store.mark_verification(vid, "kicked")
                self.store.log_action("verify-kick", group, member,
                                      json.dumps({"id": vid, "mode": pending["mode"], "attempts": attempts}),
                                      True, f"答错次数达到上限（{attempts}/{maxa}），HTTP {st} 已移出")
                print(f"[verify] 答错次数用尽移出 群={group[:8]}… 成员={member[:8]}…", flush=True)
            except ApiError as exc:
                self.store.mark_verification(vid, "kick_failed")
                self.store.log_action("verify-kick", group, member,
                                      json.dumps({"id": vid, "mode": pending["mode"], "attempts": attempts}),
                                      False, f"移出失败: {exc.code} {exc.message}")
            return
        if maxa > 0 and not self.cfg.dry_run:
            left = max(0, maxa - attempts)
            try:
                self.api.send_message(group, f"{label}不正确，还有 {left} 次机会。", msg_id=data.get("id"))
            except ApiError:
                pass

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
        if pending and pending["mode"] == "button" and pending["code"] == token:
            # 仅新成员本人点击才通过（按点击者 openid 与待验证记录绑定）
            self._pass(group, member, pending, event_id=iid)
            return
        # 别人点了新成员的按钮：不通过、不踢人，回应「没有权限」并温和提醒（同一 token 30 秒内只提醒一次）
        token_pending = (self.store.pending_verification_by_token(group, token)
                         if group else None)
        if token_pending and token_pending["mode"] == "button":
            if iid:
                try:
                    self.api.respond_interaction(iid, 4)
                except Exception:
                    pass
                now = time.time()
                if len(self._warned) > 200:
                    self._warned = {k: v for k, v in self._warned.items() if now - v < 60}
                if now - self._warned.get(token, 0) >= 30:
                    self._warned[token] = now
                    self._send_wrong_notice(group, member)
            self.store.log_action("verify-wrong-member", group, member,
                                  json.dumps({"token": token[:12]}), True,
                                  "非新成员本人点击按钮，未通过")
            return
        # 过期或已被替换的按钮：回应「重复操作」，避免客户端一直 loading
        if iid:
            try:
                self.api.respond_interaction(iid, 3)
            except Exception:
                pass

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
        # 通过后发确认消息：统一 @新成员（Markdown 提及），优先被动回复；失败逐级退回，结果写审计
        self._send_pass_notice(group, member, pending["mode"], msg_id=msg_id, event_id=event_id)

    def _try_send(self, attempts, group: str, member: str, payload: dict) -> bool:
        """依次尝试发送；成功/失败都写 verify-notice 审计，方便线上排查。"""
        errors = []
        for label, fn in attempts:
            try:
                st, _ = fn()
                self.store.log_action("verify-notice", group, member,
                                      json.dumps({**payload, "via": label}),
                                      True, f"HTTP {st} ({label})")
                return True
            except ApiError as exc:
                errors.append(f"{label}:{exc.code}")
            except Exception as exc:  # 兼容 mock/异常类型
                errors.append(f"{label}:{type(exc).__name__}")
        self.store.log_action("verify-notice", group, member,
                              json.dumps(payload), False, "; ".join(errors)[:200])
        print(f"[verify] 提示消息发送失败 群={group[:8]}…: {'; '.join(errors)}", flush=True)
        return False

    def _send_pass_notice(self, group: str, member: str, mode: str,
                          msg_id: str | None = None, event_id: str | None = None):
        """验证通过提示：统一 @新成员本人。event_id 回包平台实测不稳，改用主动消息并逐级兜底。"""
        text = "验证通过，欢迎加入本群！"
        attempts = []
        if msg_id:
            # 数字模式：用成员发验证码那条消息的 msg_id 做被动回复
            attempts.append(("at_passive", lambda: self.api.send_message_at(
                group, text, member, msg_id=msg_id)))
        attempts.append(("at_active", lambda: self.api.send_message_at(group, text, member)))
        if msg_id:
            attempts.append(("plain_passive", lambda: self.api.send_message(group, text, msg_id=msg_id)))
        attempts.append(("plain_active", lambda: self.api.send_message(group, text)))
        return self._try_send(attempts, group, member, {"mode": mode, "kind": "pass"})

    def _send_wrong_notice(self, group: str, clicker: str):
        """非新成员本人点击按钮时的提醒：@点击者说明必须本人操作，主动消息逐级兜底。"""
        text = "这个验证按钮仅限新成员本人点击，请由新成员本人操作，无需代点。"
        attempts = [
            ("at_active", lambda: self.api.send_message_at(group, text, clicker)),
            ("plain_active", lambda: self.api.send_message(group, text)),
        ]
        return self._try_send(attempts, group, clicker, {"kind": "wrong_member"})

    def _remind(self):
        """到期前倒计时提醒（每轮验证只提醒一次）。"""
        try:
            rows = self.store.due_verification_reminders(int(time.time()))
        except Exception:
            return
        now = int(time.time())
        for v in rows:
            vid, group, member, mode = v["id"], v["group_openid"], v["member_openid"], v["mode"]
            if self.cfg.dry_run:
                self.store.mark_verification_reminded(vid)
                continue
            left = max(1, int(v["expires_at"]) - now)
            action = ("点击验证按钮" if mode == "button"
                      else ("回复算式答案" if mode == "math" else "发送验证码"))
            text = f"验证提醒：请在剩余 {left} 秒内{action}，超时将被移出本群。"
            ok, res = False, ""
            try:
                st, _ = self.api.send_message_at(group, text, member)
                ok, res = True, f"HTTP {st}"
            except ApiError:
                try:
                    st, _ = self.api.send_message(group, text)
                    ok, res = True, f"HTTP {st} (plain)"
                except ApiError as exc:
                    res = f"{exc.code} {exc.message}"
            self.store.mark_verification_reminded(vid)
            self.store.log_action("verify-remind", group, member,
                                  json.dumps({"id": vid, "mode": mode, "left": left}), ok, res)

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
