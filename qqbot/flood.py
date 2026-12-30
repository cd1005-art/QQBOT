"""刷屏 / 复读检测引擎：时间窗统计 + 连续重复检测 → 禁言 / 撤回+禁言。

设计要点：
1. 每群独立策略：group_settings.policy 里的 flood_* 字段；未开启（flood_enabled=0）直接跳过。
2. 判定两种模式，任一命中即处置：
   - 刷屏：同一成员在 flood_window_sec 秒内发言数 > flood_max_msgs；
   - 复读：同一成员连续 flood_repeat 条内容相同（忽略大小写与首尾空白）。
3. 处置动作：flood_action = mute / recall_mute；禁言时长 flood_mute_minutes。
4. 同一 (group, member, 触发时刻) 只处置一次；处置期间对该成员冷却一个窗口，避免连环禁。
5. dry_run 生效：命中只记 disposals，不调接口。
6. 禁言登记到 mutes 表，由 scheduler 到点自动解禁（重启不丢）。
"""

from __future__ import annotations

import queue
import re
import threading
import time
from collections import defaultdict, deque

from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store

_TRIM = re.compile(r"\s+")


class FloodEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI, async_apply: bool = True):
        self.cfg = cfg
        self.store = store
        self.api = api
        self._lock = threading.Lock()
        # group -> member -> deque[(ts, normalized_text)]
        self._msgs: dict[str, dict[str, deque]] = defaultdict(lambda: defaultdict(deque))
        self._cooldown: dict[tuple[str, str], float] = {}
        self.async_apply = async_apply
        self.q: queue.Queue = queue.Queue(maxsize=500)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="flood", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                group, member, message_id, policy, reason = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._apply(group, member, message_id, policy, reason)
            except Exception as exc:  # 单条失败不能拖垮线程
                print(f"[flood] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    def invalidate(self):
        """策略重载（面板改策略后无需重启）。本引擎每次直接读 store，无缓存。"""

    def submit(self, group: str, member: str, message_id: str, content: str):
        if not group or not member:
            return
        policy = self.store.get_group_policy(group)
        if not policy.get("flood_enabled"):
            return
        window = max(3, int(policy.get("flood_window_sec") or 10))
        max_msgs = int(policy.get("flood_max_msgs") or 0)
        repeat = int(policy.get("flood_repeat") or 0)
        if max_msgs <= 0 and repeat <= 0:
            return

        now = time.time()
        key = (group, member)
        if self._cooldown.get(key, 0) > now:
            return
        norm = _TRIM.sub("", (content or "").strip().lower())[:200]
        with self._lock:
            buf = self._msgs[group][member]
            buf.append((now, norm))
            while buf and now - buf[0][0] > window:
                buf.popleft()

        reason = ""
        if max_msgs > 0 and len(buf) > max_msgs:
            reason = f"刷屏：{window}s 内 {len(buf)} 条（阈值 {max_msgs}）"
        elif repeat > 0:
            tail = [t for _, t in list(buf)[-repeat:]]
            if len(tail) == repeat and tail[0] and all(t == tail[0] for t in tail):
                reason = f"复读：连续 {repeat} 条重复内容"

        if not reason:
            return

        with self._lock:
            self._msgs[group][member].clear()
        self._cooldown[key] = now + window
        if not self.async_apply:
            self._apply(group, member, message_id, policy, reason)
            return
        try:
            self.q.put_nowait((group, member, message_id, policy, reason))
        except queue.Full:
            print("[flood] 队列已满，丢弃一次处置", flush=True)

    def _apply(self, group: str, member: str, message_id: str, policy: dict, reason: str):
        action = policy.get("flood_action") or "mute"
        minutes = max(1, int(policy.get("flood_mute_minutes") or 10))
        if self.cfg.dry_run:
            self.store.log_disposal(None, group, member, message_id, f"flood-{action}", False,
                                    f"{reason}（dry_run 锁定，未执行）")
            return

        results = []
        ok_all = True
        if action == "recall_mute" and message_id:
            try:
                st, _ = self.api.recall_message(group, message_id)
                self.store.mark_recalled(message_id)
                results.append(f"recall HTTP {st}")
            except ApiError as exc:
                ok_all = False
                results.append(f"recall 失败: {exc.code} {exc.message}")
        mute_id = None
        try:
            st, _ = self.api.mute_member(group, member, minutes)
            results.append(f"mute {minutes}min HTTP {st}")
            mute_id = self.store.add_mute(group, member, minutes, source="flood")
        except ApiError as exc:
            ok_all = False
            results.append(f"mute 失败: {exc.code} {exc.message}")

        result = f"{reason}: " + "; ".join(results)
        self.store.log_disposal(None, group, member, message_id, f"flood-{action}", ok_all, result,
                                mute_id=mute_id)
        print(f"[flood] {reason} 群={group[:8]}… 成员={member[:8]}… {result}", flush=True)
