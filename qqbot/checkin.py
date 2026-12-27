"""群内签到打卡：群友发送「签到」「打卡」完成每日签到，连续签到有积分奖励。

设计要点：
1. 入队异步执行，不阻塞 webhook 3 秒响应；签到指令不再进入规则/审核/对话（bootstrap 拦截）。
2. 去重键 (group, member, day)：当天重复签到只回「今天已经签到过了」，不重复计分。
3. 连续天数按上一次签到日期差 1 天判定；断签重新从 1 开始。积分 = min(连续天数, 7)。
4. dry_run 生效：只记审计不发送回执，也不写签到记录（避免测试数据污染积分）。
5. 失败不抛出：回执发送失败只打日志，签到记录已经落库。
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

# 「签到」「打卡」「/签到」「/打卡」；「签到一下」之类也算，但「我签到过了」不算
CHECKIN_RE = re.compile(r"^\s*[/／]?\s*(签到|打卡)(?:一下|了|啦)?\s*[!！。.~～]*\s*$")
MIN_INTERVAL = 3  # 秒，同一成员刷指令的防抖


def parse_checkin_command(content: str) -> bool:
    return bool(CHECKIN_RE.match(content or ""))


def today_str(now: float | None = None) -> str:
    """本地日期 YYYY-MM-DD（容器 TZ=Asia/Shanghai）。"""
    return time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))


class CheckinEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=500)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="checkin", daemon=True)
        self._last: dict[tuple[str, str], float] = {}

    # ---------------- 生命周期 ----------------

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    @staticmethod
    def is_command(content: str) -> bool:
        return parse_checkin_command(content)

    def submit(self, data: dict):
        try:
            self.q.put_nowait(dict(data))
        except queue.Full:
            print("[checkin] 队列已满，丢弃一条签到指令", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.handle(data)
            except Exception as exc:
                print(f"[checkin] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    # ---------------- 业务 ----------------

    def _reply(self, group: str, text: str, msg_id: str):
        if self.cfg.dry_run or not msg_id:
            return
        try:
            self.api.send_message(group, text, msg_id=msg_id)
        except ApiError as exc:
            print(f"[checkin] 回执发送失败 群={group[:8]}…: {exc}", flush=True)

    def handle(self, data: dict, now: float | None = None) -> dict | None:
        group = data.get("group_openid") or ""
        author = data.get("author") or {}
        member = author.get("member_openid") or author.get("id") or ""
        message_id = data.get("id") or ""
        if not group or not member or author.get("bot"):
            return None
        if not parse_checkin_command(data.get("content") or ""):
            return None

        now_ts = time.time() if now is None else float(now)
        if len(self._last) > 500:
            self._last = {k: v for k, v in self._last.items() if now_ts - v < 60}
        last = self._last.get((group, member), 0)
        if now_ts - last < MIN_INTERVAL:
            return None
        self._last[(group, member)] = now_ts

        day = today_str(now_ts)
        if self.cfg.dry_run:
            # dry_run：不写签到记录，只回审计，避免测试数据混进真实积分榜
            self.store.log_action("checkin", group, member,
                                  json.dumps({"day": day}), False, "dry_run 锁定，未签到")
            return {"ok": False, "dry_run": True}

        res = self.store.add_checkin(group, member, day, int(now_ts))
        if res.get("existing"):
            st = self.store.member_checkin(group, member, day)
            self._reply(group, f"你今天已经签到过了（连续 {st['streak']} 天，累计 {st['points']} 分），明天再来吧。",
                        message_id)
            self.store.log_action("checkin", group, member,
                                  json.dumps({"day": day, "duplicate": True}), True, "今日已签到")
            return {"ok": True, "duplicate": True, "streak": st["streak"]}

        streak, points = int(res["streak"]), int(res["points"])
        st = self.store.member_checkin(group, member, day)
        # 回执用 @ 成员本人（失败退回纯文本）
        text = (f"签到成功！连续签到 {streak} 天，本次 +{points} 分，"
                f"累计 {st['days']} 天 / {st['points']} 分。")
        sent_at = False
        if not self.cfg.dry_run and message_id:
            try:
                self.api.send_message_at(group, text, member, msg_id=message_id)
                sent_at = True
            except ApiError as exc:
                print(f"[checkin] @ 回执失败({exc.code})，退回纯文本: {exc}", flush=True)
        if not sent_at:
            self._reply(group, text, message_id)
        self.store.log_action("checkin", group, member,
                              json.dumps({"day": day, "streak": streak, "points": points}),
                              True, f"签到成功 streak={streak} +{points}")
        print(f"[checkin] 签到 群={group[:8]}… 成员={member[:8]}… 连续 {streak} 天 +{points} 分", flush=True)
        return {"ok": True, "streak": streak, "points": points, "days": st["days"]}
