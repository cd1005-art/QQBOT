"""入群欢迎：GROUP_MEMBER_ADD 事件 → 按群策略发欢迎消息（文案支持 {name} 占位）。

设计要点：
1. 文案来自群策略 welcome_text；welcome_enabled=0 时不发。
2. 成员是机器人（bot=true）时不欢迎，避免两个机器人互相刷。
3. 仅走被动回复/直接发送均可：成员刚入群，机器人主动消息开关由群主控制，
   发送失败只记日志，不影响其他流程。
4. dry_run 生效：只写审计，不实际发送。
"""

from __future__ import annotations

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
            self.q.put_nowait(dict(data))
        except queue.Full:
            print("[welcome] 队列已满，丢弃一条入群事件", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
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

        if self.cfg.dry_run:
            self.store.log_action("welcome", group, member,
                                  f'{{"content": "{content[:80]}"}}', False, "dry_run 锁定，未发送")
            return
        try:
            st, _ = self.api.send_message(group, content)
            self.store.log_action("welcome", group, member,
                                  f'{{"content": "{content[:80]}"}}', True, f"HTTP {st}")
        except ApiError as exc:
            self.store.log_action("welcome", group, member,
                                  f'{{"content": "{content[:80]}"}}', False, f"{exc.code} {exc.message}")
            print(f"[welcome] 发送失败 群={group[:8]}…: {exc}", flush=True)
