"""进退群播报：GROUP_MEMBER_ADD / GROUP_MEMBER_REMOVE → 按群策略发欢迎或退群播报。

设计要点：
1. 文案来自群策略 welcome_text / leave_text；welcome_enabled / leave_enabled 为 0 时不发。
2. 成员是机器人（bot=true）时不播报，避免两个机器人互相刷。
3. 入群时若成员在共享黑名单则不发欢迎（马上会被移出，避免割裂）。
4. 仅走被动回复/直接发送均可：机器人主动消息开关由群主控制，
   发送失败只记日志，不影响其他流程。
5. dry_run 生效：只写审计，不实际发送。
6. 退群播报的昵称取本地成员表，取不到用「某位成员」，不把 member_openid 发到群里。
"""

from __future__ import annotations

import json
import queue
import threading

from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store


class WelcomeEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=1000)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="welcome", daemon=True)

    # ---------------- 生命周期 ----------------

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def submit(self, data: dict):
        """入队即返回：网络调用不放在 webhook 写入线程里做。"""
        try:
            self.q.put_nowait(("add", dict(data)))
        except queue.Full:
            print("[welcome] 队列已满，丢弃一条入群事件", flush=True)

    def submit_leave(self, data: dict):
        """退群事件入队（同样异步，不阻塞 webhook 响应）。"""
        try:
            self.q.put_nowait(("remove", dict(data)))
        except queue.Full:
            print("[welcome] 队列已满，丢弃一条退群事件", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                item = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            # 兼容旧格式：直接放 dict 视为入群事件
            kind, data = item if isinstance(item, tuple) else ("add", item)
            try:
                if kind == "remove":
                    self.handle_member_remove(data)
                else:
                    self.handle_member_add(data)
            except Exception as exc:
                print(f"[welcome] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    # ---------------- 业务 ----------------

    def handle_member_add(self, data: dict) -> None:
        group = data.get("group_openid") or ""
        member = (data.get("member_openid") or (data.get("member") or {}).get("member_openid")
                  or data.get("op_member_openid") or "")
        if not group or not member:
            return
        if data.get("bot") is True:
            return
        # 共享黑名单成员会被立即移出，不发欢迎（避免刚欢迎就踢的割裂）
        if self.store.is_blacklisted(group, member):
            return
        policy = self.store.get_group_policy(group)
        if not policy.get("welcome_enabled"):
            return
        text = (policy.get("welcome_text") or "").strip()
        if not text:
            return
        name = data.get("username") or data.get("member_nickname") or "新成员"
        content = text.replace("{name}", name)
        self._send_notice("welcome", group, member, content, "欢迎")

    def _send_notice(self, action: str, group: str, member: str, content: str, note: str):
        """播报统一出口：dry_run 只记审计，失败只记日志不抛出。"""
        payload = json.dumps({"content": content[:80]}, ensure_ascii=False)
        if self.cfg.dry_run:
            self.store.log_action(action, group, member, payload, False, "dry_run 锁定，未发送")
            return
        try:
            st, _ = self.api.send_message(group, content)
            self.store.log_action(action, group, member, payload, True, f"HTTP {st}")
        except ApiError as exc:
            self.store.log_action(action, group, member, payload, False, f"{exc.code} {exc.message}")
            print(f"[welcome] {note}发送失败 群={group[:8]}…: {exc}", flush=True)

    def handle_member_remove(self, data: dict) -> None:
        """退群播报：按群策略 leave_text 发一条消息（{name} 替换为成员昵称）。"""
        group = data.get("group_openid") or ""
        member = (data.get("member_openid") or data.get("op_member_openid")
                  or (data.get("member") or {}).get("member_openid") or "")
        if not group or not member:
            return
        if data.get("bot") is True:
            return
        policy = self.store.get_group_policy(group)
        if not policy.get("leave_enabled"):
            return
        text = (policy.get("leave_text") or "").strip()
        if not text:
            return
        # 优先事件里的昵称，其次本地成员表记录，都取不到用「某位成员」避免把 openid 发进群
        name = (data.get("username") or data.get("member_nickname")
                or self.store.member_nickname(group, member) or "某位成员")
        content = text.replace("{name}", name)
        self._send_notice("leave", group, member, content, "退群播报")
