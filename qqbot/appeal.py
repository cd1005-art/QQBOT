"""群内成员申诉：被处置的当事人可以在群里发起申诉，管理员在面板审批。

触发方式：`/申诉 理由`（也接受「／申诉」「申诉 理由」）。理由可为空，为空时提示补一句原因。

设计要点：
1. 申诉只能针对**本人**最近一次可申诉的处置（mute / blacklist-add / recall / warn 类），
   不允许替他人申诉，也不允许无限回溯：默认只看最近 7 天、最近 5 条候选处置。
2. 申诉写入 `appeals` 表，并在待复核队列中以 action='appeal' 呈现，管理员通过后调用
   面板既有的 `disposal_revert()` 完成撤销（解禁 / 移出黑名单 / 标记误判），复用 dry_run、
   群白名单、权限与审计守卫，本模块不直接调平台写接口。
3. 受理与结果回执都在群内 @ 当事人；dry_run 下只留审计，不发群消息。
4. 防刷：同一成员 10 秒内最多提交一次；同一处置记录只能申诉一次（UNIQUE 约束兜底）。
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time

from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store

# 「/申诉」「／申诉」「申诉 xxx」；单独的“申诉一下”不带理由也算指令
APPEAL_RE = re.compile(r"^\s*(?:[/／]\s*申诉|申诉(?=[\s@<:：]|$))\s*[:：,，]?\s*(.*)$", re.S)
MIN_APPEAL_INTERVAL = 10  # 秒，同一成员防刷
APPEALABLE_WINDOW = 7 * 86400  # 只允许申诉最近 7 天内的处置
MAX_REASON = 200

# 可以申诉的处置动作（report 是举报、join-* 是审批，都不属于处罚）
APPEALABLE_ACTIONS = ("mute", "recall_mute", "recall", "warn", "recall_warn",
                      "blacklist-add", "kick", "vision-recall", "vision-mute",
                      "vision-recall_mute", "flood-mute", "warn-mute", "warn-kick")


def parse_appeal_command(content: str) -> str | None:
    """是申诉指令返回理由文本（可能为空串），否则返回 None。"""
    m = APPEAL_RE.match(content or "")
    if not m:
        return None
    return (m.group(1) or "").strip()


def appealable(action: str) -> bool:
    """该处置动作是否允许申诉。"""
    a = (action or "").strip()
    if not a:
        return False
    if a in APPEALABLE_ACTIONS:
        return True
    # 兜底：任何带 mute / recall / kick / blacklist 语义的处置都允许申诉
    return any(k in a for k in ("mute", "recall", "kick", "blacklist"))


class AppealEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=300)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="appeal", daemon=True)
        self._last: dict[tuple[str, str], float] = {}

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    @staticmethod
    def is_command(content: str) -> bool:
        return parse_appeal_command(content) is not None

    def submit(self, data: dict):
        try:
            self.q.put_nowait(dict(data))
        except queue.Full:
            print("[appeal] 队列已满，丢弃一条申诉", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.handle(data)
            except Exception as exc:
                print(f"[appeal] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    # ---------------- 业务 ----------------

    def _reply(self, group: str, text: str, msg_id: str):
        if self.cfg.dry_run:
            return
        try:
            self.api.send_message(group, text, msg_id=msg_id)
        except ApiError as exc:
            print(f"[appeal] 回执发送失败 群={group[:8]}…: {exc}", flush=True)

    def handle(self, data: dict) -> None:
        group = data.get("group_openid") or ""
        author = data.get("author") or {}
        member = author.get("member_openid") or author.get("id") or ""
        message_id = data.get("id") or ""
        content = data.get("content") or ""
        if not group or not member or author.get("bot"):
            return
        reason = parse_appeal_command(content)
        if reason is None:
            return

        now = time.time()
        if len(self._last) > 500:
            self._last = {k: v for k, v in self._last.items() if now - v < 60}
        # 冷却只对「已受理」计次：格式提示、无记录提示不占用配额，
        # 否则用户看到提示后立刻补交正确格式会被静默丢弃（体验缺陷）
        if now - self._last.get((group, member), 0) < MIN_APPEAL_INTERVAL:
            return

        if not reason:
            self._reply(group, "申诉格式：「/申诉 理由」，例如「/申诉 我是新群友，发的是自己店铺链接」。",
                        message_id)
            return

        target = self.store.latest_appealable_disposal(group, member, int(now) - APPEALABLE_WINDOW)
        if not target:
            self._reply(group, "最近 7 天内没有可申诉的处罚记录。如认为更早的处罚有误，请联系群管理员。",
                        message_id)
            return
        did = int(target["id"])
        if self.store.appeal_exists(did):
            self._reply(group, "这条处罚已经提交过申诉，管理员会尽快处理。", message_id)
            return

        self._last[(group, member)] = now
        aid = self.store.add_appeal(group, member, did, reason[:MAX_REASON],
                                    str(target["action"] or ""))
        if not aid:
            self._reply(group, "这条处罚已经提交过申诉，管理员会尽快处理。", message_id)
            return
        # 同时进待复核队列（action='appeal'），与图片告警/人工标记/举报统一呈现
        self.store.log_disposal(None, group, member, target["message_id"],
                               "appeal", True, f"申诉 #{aid}：{reason[:120]}")
        self.store.log_action("appeal", group, member,
                              json.dumps({"appeal_id": aid, "disposal_id": did,
                                          "action": target["action"], "reason": reason[:120]},
                                         ensure_ascii=False),
                              True, f"已受理申诉 #{aid}")
        self._reply(group, f"已收到申诉（编号 #{aid}），管理员会尽快处理并在这里回复结果。", message_id)
        print(f"[appeal] 受理申诉 #{aid} 群={group[:8]}… 成员={member[:8]}… 处置=#{did}", flush=True)
