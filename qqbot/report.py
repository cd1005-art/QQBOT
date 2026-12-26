"""群内成员举报：群友用「/举报 原因」举报违规消息/成员，进入待复核队列由管理员处理。

触发方式（任意一种）：
1. 引用/回复一条消息，发送「/举报 原因」——直接以被引用消息为证据；
2. 发送「/举报 @某人 原因」——取该成员最近一条消息作为证据（含 <@!openid> 提及或 mentions 字段）。

设计要点：
1. 入队异步执行，不阻塞 webhook 3 秒响应；举报指令本身不再进入规则/审核/对话（bootstrap 拦截）。
2. 写入 disposals(action='report', reviewed=0)，与图片「只提示」告警、人工标记共用待复核队列；
   同一目标在待处理期间重复举报会被去重。
3. 处理（撤回/禁言/忽略）由待复核页完成，复用 actions 守卫与审计；本模块只负责受理与回执。
4. 普通成员即可举报；不能举报自己；同一举报人 10 秒内最多提交一次。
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

# 「/举报」「／举报」或以 举报 + 空白/@/< 开头；单独的“举报一下”之类不算指令
REPORT_RE = re.compile(r"^\s*(?:[/／]\s*举报|举报(?=[\s@<:：]))\s*[:：,，]?\s*(.*)$", re.S)
MENTION_RE = re.compile(r"<@!?([A-Za-z0-9_\-]{6,})>")
MIN_REPORT_INTERVAL = 10  # 秒，同一举报人防刷


def parse_report_command(content: str) -> str | None:
    """是举报指令返回原因文本（可能为空串），否则返回 None。"""
    m = REPORT_RE.match(content or "")
    if not m:
        return None
    return m.group(1).strip()


def _quoted_message_id(data: dict) -> str:
    for key in ("message_reference", "reference", "quoted_message", "reply"):
        ref = data.get(key)
        if isinstance(ref, dict):
            mid = ref.get("message_id") or ref.get("id")
            if mid:
                return str(mid)
        elif isinstance(ref, str) and key == "quoted_message_id":
            return ref
    for key in ("message_reference_id", "quoted_message_id", "ref_msg_id"):
        if data.get(key):
            return str(data[key])
    return ""


class ReportEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=500)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="report", daemon=True)
        self._last: dict[tuple[str, str], float] = {}

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    @staticmethod
    def is_command(content: str) -> bool:
        return parse_report_command(content) is not None

    def submit(self, data: dict):
        try:
            self.q.put_nowait(dict(data))
        except queue.Full:
            print("[report] 队列已满，丢弃一条举报", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.handle(data)
            except Exception as exc:
                print(f"[report] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    # ---------------- 业务 ----------------

    def _reply_reporter(self, group: str, reporter: str, text: str, msg_id: str):
        if self.cfg.dry_run:
            return
        try:
            self.api.send_message(group, text, msg_id=msg_id)
        except ApiError as exc:
            print(f"[report] 回执发送失败 群={group[:8]}…: {exc}", flush=True)

    def _target_from_mentions(self, group: str, reporter: str, data: dict) -> str:
        raw = data.get("content") or ""
        bot_ids = {str(m.get("id")) for m in (data.get("mentions") or [])
                   if isinstance(m, dict) and m.get("bot") and m.get("id")}
        cands: list[str] = []
        for m in MENTION_RE.findall(raw):
            if m not in bot_ids and m != reporter:
                cands.append(m)
        for m in (data.get("mentions") or []):
            if not isinstance(m, dict) or m.get("bot"):
                continue
            oid = m.get("member_openid") or m.get("id") or ""
            if oid and oid != reporter and oid not in cands:
                # mentions 里可能包含“全体成员”等无 member_openid 的项
                cands.append(str(oid))
        return cands[0] if cands else ""

    def handle(self, data: dict) -> None:
        group = data.get("group_openid") or ""
        author = data.get("author") or {}
        reporter = author.get("member_openid") or author.get("id") or ""
        message_id = data.get("id") or ""
        content = data.get("content") or ""
        if not group or not reporter or author.get("bot"):
            return
        reason = parse_report_command(content)
        if reason is None:
            return

        now = time.time()
        if len(self._last) > 500:
            self._last = {k: v for k, v in self._last.items() if now - v < 60}
        last = self._last.get((group, reporter), 0)
        if now - last < MIN_REPORT_INTERVAL:
            return
        self._last[(group, reporter)] = now

        # 证据：优先被引用消息；否则按 @成员 取最近一条消息
        target = ""
        evidence_id = ""
        quoted = _quoted_message_id(data)
        if quoted:
            row = self.store.message_row(group, quoted)
            if row:
                target = row["member_openid"] or ""
                evidence_id = quoted
        if not target:
            t = self._target_from_mentions(group, reporter, data)
            if t:
                target = t
                row = self.store.latest_message_by_member(group, t)
                if row:
                    evidence_id = row["message_id"]
        if not target:
            self._reply_reporter(group, reporter,
                                 "举报格式：引用对方消息后发送「/举报 原因」，或发送「/举报 @对方 原因」。",
                                 message_id)
            self.store.log_action("report", group, reporter,
                                  json.dumps({"reason": reason[:80]}, ensure_ascii=False),
                                  False, "未找到被举报成员")
            return
        if target == reporter:
            self._reply_reporter(group, reporter, "不能举报自己。", message_id)
            return
        if self.store.pending_report_exists(group, target):
            self._reply_reporter(group, reporter, "该成员已有待处理的举报，管理员会尽快查看。", message_id)
            return

        note = f"举报：{reason or '未填写原因'}"
        did = self.store.log_disposal(None, group, target, evidence_id or None, "report", True, note)
        self.store.log_action("report", group, target,
                              json.dumps({"id": did, "message_id": evidence_id or "",
                                          "reporter": reporter, "reason": reason[:120]},
                                         ensure_ascii=False),
                              True, f"已受理进入待复核 #{did}")
        self._reply_reporter(group, reporter,
                             f"已收到举报（编号 #{did}），管理员会尽快处理，结果可在待复核队列查看。",
                             message_id)
        print(f"[report] 受理举报 #{did} 群={group[:8]}… 目标={target[:8]}… 原因={reason[:30]}", flush=True)
