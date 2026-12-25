"""入群申请自动审批（群级策略 join_approval = "auto" 时生效）。

行为：
- 只处理群策略 join_approval == "auto" 的群；
- 低风险申请（平台无 risk_tips、非机器人账号）自动通过，回传 join_request_id；
- 命中 risk_tips 或机器人账号的申请不自动处理，写一条审计标记「转人工」，留给面板「入群申请」工作台；
- dry_run 生效：只记审计不调接口；异常记审计不抛出。
"""

from __future__ import annotations

import json
import queue
import threading

from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store


class JoinEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=1000)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="joinflow", daemon=True)

    # ---------------- 生命周期 ----------------

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def submit(self, data: dict):
        """入队即返回：审批 API 调用不阻塞 webhook 写入线程。"""
        try:
            self.q.put_nowait(dict(data))
        except queue.Full:
            print("[join] 队列已满，丢弃一条入群申请", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.handle_join_request(data)
            except Exception as exc:
                print(f"[join] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    # ---------------- 业务 ----------------

    def handle_join_request(self, data: dict) -> None:
        group = data.get("group_openid") or ""
        member = data.get("member_openid") or ""
        if not group or not member:
            return
        policy = self.store.get_group_policy(group)
        if (policy.get("join_approval") or "manual") != "auto":
            return

        jr = data.get("join_request_id") or ""
        risk = (str(data.get("risk_tips") or "")).strip()
        is_bot = bool(data.get("bot"))
        payload = json.dumps({"join_request_id": jr, "risk_tips": risk, "bot": is_bot},
                             ensure_ascii=False)

        if is_bot or risk:
            reason = "机器人账号" if is_bot else f"平台风险提示：{risk[:60]}"
            self.store.log_action("join-review", group, member, payload, True,
                                  f"转人工（{reason}）")
            print(f"[join] 转人工 群={group[:8]}… 成员={member[:8]}… {reason}", flush=True)
            return

        if self.cfg.dry_run:
            self.store.log_action("join-auto", group, member, payload, False,
                                  "dry_run 锁定，未自动通过")
            return

        try:
            st, _ = self.api.approval_join(group, member, "approve",
                                           join_request_id=jr or None)
            self.store.log_action("join-auto", group, member, payload, True, f"HTTP {st}")
            print(f"[join] 自动通过 群={group[:8]}… 成员={member[:8]}… HTTP {st}", flush=True)
        except ApiError as exc:
            self.store.log_action("join-auto", group, member, payload, False,
                                  f"{exc.code} {exc.message}")
            print(f"[join] 自动通过失败 群={group[:8]}…: {exc}", flush=True)
