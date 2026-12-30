"""群内成员申诉：被处置的当事人可以在群里发起申诉，管理员在面板审批。

触发方式：`/申诉 理由`（也接受「／申诉」「申诉 理由」）。理由可为空，为空时提示补一句原因。

设计要点：
1. 申诉只能针对**本人**最近 7 天内的可申诉处置（见 `appealable`），不允许替他人申诉；
   取窗口内最近 5 条候选，逐条按 `appealable` 过滤，命中第一条可申诉的即受理。
2. 申诉写入 `appeals` 表，并以 action='appeal' 写一条待复核痕迹；管理员通过后调用
   面板既有的 `disposal_revert()` 完成撤销（解禁 / 移出黑名单 / 标记误判），
   该函数先过 `actions.guard_group_action()`，dry_run、群白名单与审计由此复用，
   本模块不直接调平台写接口。申诉痕迹结案时 `mark_reviewed`，不留在待复核队列。
3. 受理与处理结果（通过 / 驳回 / 忽略）都由面板回执给当事人（见 `notify_appeal_result`）；
   dry_run 下只留审计，不发群消息。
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

# 群内 @ 机器人的标记会出现在 content 开头（<@!openid>），解析前必须剥离
AT_TAG = re.compile(r"<@!?[0-9A-Za-z_\-]+>")
LEADING_AT = re.compile(r"^\s*@\S+\s*")
# 「/申诉」「／申诉」「申诉 xxx」；单独的“申诉一下”不带理由也算指令
APPEAL_RE = re.compile(r"^\s*(?:[/／]\s*申诉|申诉(?=[\s@<:：]|$))\s*[:：,，]?\s*(.*)$", re.S)
MIN_APPEAL_INTERVAL = 10  # 秒，同一成员防刷

# 功能开关的「开」值：只有 0 / false / 空 视为关闭，其余一律视为开启。
# 引擎、面板与列表接口共用这一份判定，避免同一 kv 出现语义分叉。
def feature_on(value: str | None) -> bool:
    return str(value if value is not None else "").strip().lower() not in (
        "0", "false", "off", "no", "")


APPEALABLE_WINDOW = 7 * 86400  # 只允许申诉最近 7 天内的处置
MAX_REASON = 200
MAX_CANDIDATES = 5  # 窗口内最多查最近几条处置，逐条按 appealable 过滤

# 可以申诉的处置动作（report 是举报、join-* 是审批，vision/textai/batchaudit 的 *-none 只是
# 记录告警不是处罚，都不属于可申诉的处罚）
APPEALABLE_ACTIONS = ("mute", "recall_mute", "recall", "warn", "recall_warn",
                      "blacklist-add", "kick",
                      "vision-recall", "vision-mute", "vision-recall_mute",
                      "textai-recall", "textai-mute", "textai-recall_mute",
                      "batchaudit-recall", "batchaudit-mute", "batchaudit-recall_mute",
                      "flood-mute", "flood-recall_mute", "warn-mute", "warn-kick")


def strip_mentions(content: str) -> str:
    """只剥离开头的 @ 标记 / @昵称，正文中的提及按普通文本保留。

    之前用 AT_TAG 全局替换，会把理由里合法提及他人的 `<@!openid>` 删掉，
    与 `@昵称` 只剥离开头的策略不一致；现统一只处理前导部分。
    """
    text = (content or "").lstrip()
    while True:
        m = AT_TAG.match(text)
        if m:
            text = text[m.end():].lstrip()
            continue
        m = LEADING_AT.match(text)
        if m:
            text = text[m.end():].lstrip()
            continue
        break
    return text


def parse_appeal_command(content: str) -> str | None:
    """是申诉指令返回理由文本（可能为空串），否则返回 None。

    先剥离 @ 标记：群里 @ 机器人时 content 开头就是 `<@!openid>`，若不剥离则解析直接失败。
    """
    m = APPEAL_RE.match(strip_mentions(content))
    if not m:
        return None
    return (m.group(1) or "").strip()


def appealable(action: str) -> bool:
    """该处置动作是否允许申诉。

    判定顺序：精确白名单优先，其次按语义子串兜底；但 `-none` / `-record` / `-only`
    结尾的「只记录」类（vision-none、textai-none）不算处罚，一律排除。
    """
    a = (action or "").strip()
    if not a:
        return False
    if a in APPEALABLE_ACTIONS:
        return True
    if a.endswith(("-none", "-record", "-only")):
        return False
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
        self._enabled_at = 0.0
        self._enabled = False

    def enabled(self) -> bool:
        """功能开关（kv: appeal_enabled，默认关闭）。

        审批路径存在平台侧未闭环的风险（自动解禁会连带解除后续禁言、
        禁言/解禁存在并发竞态），在架构级重构完成前默认不对外开放，
        避免把半成品暴露给群成员。每 5 秒刷新一次缓存。
        """
        now = time.time()
        if now - self._enabled_at < 5:
            return self._enabled
        self._enabled_at = now
        self._enabled = feature_on(self.store.get_kv("appeal_enabled", "0"))
        return self._enabled

    def start(self):
        # 启动自愈：上一轮进程在认领后崩溃时，processing 的申诉退回 open 供重试
        try:
            n = self.store.recover_stale_appeals()
            if n:
                print(f"[appeal] 启动回收 {n} 条超时 processing 申诉，退回 open", flush=True)
        except Exception as exc:
            print(f"[appeal] 启动回收申诉失败: {type(exc).__name__}: {exc}", flush=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def is_command(self, content: str) -> bool:
        """功能关闭时不认指令，消息走正常流程（不会被误当成申诉吞掉）。"""
        if not self.enabled():
            return False
        return parse_appeal_command(content) is not None

    def submit(self, data: dict):
        if not self.enabled():
            return
        try:
            self.q.put_nowait(dict(data))
        except queue.Full:
            print("[appeal] 队列已满，丢弃一条申诉", flush=True)

    def _run(self):
        last_sweep = 0.0
        while not self._stop.is_set():
            # 周期回收与队列消费解耦：每轮都检查间隔，持续有申诉时也能按时回收
            now = time.time()
            if now - last_sweep >= 60:
                last_sweep = now
                try:
                    n = self.store.recover_stale_appeals()
                    if n:
                        print(f"[appeal] 周期回收 {n} 条超时 processing 申诉，退回 open", flush=True)
                except Exception as exc:
                    print(f"[appeal] 周期回收申诉失败: {type(exc).__name__}: {exc}", flush=True)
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
        # 功能关闭时不受理：即使被直接调用也不入库，保证「默认关闭」是真的关闭
        if not self.enabled():
            return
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

        # 白名单过滤：allowed_groups 非空且该群不在其中时，申诉不会进入审批出口，
        # 受理阶段就拒绝并说明，避免「入口开放、出口全 403」把成员晾住
        if self.cfg.allowed_groups and group not in self.cfg.allowed_groups:
            self._reply(group, "本群未开通处罚申诉处理，请联系群管理员。", message_id)
            return

        if not reason:
            self._reply(group, "申诉格式：「/申诉 理由」，例如「/申诉 我是新群友，发的是自己店铺链接」。",
                        message_id)
            return

        # 候选上限 5 条：窗口内先取最近几条，再按 appealable 过滤，
        # 避免一条只提示/只记录的处置挡住更早的真实处罚
        target = None
        for row in self.store.recent_disposals_for_member(group, member,
                                                          int(now) - APPEALABLE_WINDOW,
                                                          MAX_CANDIDATES):
            if appealable(row["action"] or "") and not row["reverted"]:
                target = row
                break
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
        # 同步写一条申诉痕迹（action='appeal'），只在「全部告警」留档、不进待复核队列；
        # 痕迹写入失败不能阻断受理：已入库的申诉照常回执，trace_id 留空由结案时跳过
        try:
            trace_id = self.store.log_disposal(None, group, member, target["message_id"],
                                               "appeal", True, f"申诉 #{aid}：{reason[:120]}")
            self.store.set_appeal_trace(aid, trace_id)
        except Exception as exc:
            print(f"[appeal] 写申诉痕迹失败 #{aid}: {type(exc).__name__}: {exc}", flush=True)
        self.store.log_action("appeal", group, member,
                              json.dumps({"appeal_id": aid, "disposal_id": did,
                                          "action": target["action"], "reason": reason[:120]},
                                         ensure_ascii=False),
                              True, f"已受理申诉 #{aid}")
        self._reply(group, f"已收到申诉（编号 #{aid}），管理员会尽快处理并在这里回复结果。", message_id)
        print(f"[appeal] 受理申诉 #{aid} 群={group[:8]}… 成员={member[:8]}… 处置=#{did}", flush=True)


def notify_appeal_result(cfg: Config, api: QQOpenAPI, group: str, member: str,
                         status: str, note: str = "", detail: str = "") -> bool:
    """审批结果回执给当事人：优先 @ 触发 markdown（失败退回纯文本）。

    返回是否真的发送：dry_run 不发消息返回 False（调用方负责写审计），
    两种发送方式都失败时返回 False——回执失败不影响申诉结案。
    """
    if not group or not member or not status:
        return False
    label = {"accepted": "申诉已通过，处罚已撤销",
             "rejected": "申诉未通过，处罚维持不变",
             "ignored": "申诉已忽略，处罚维持不变"}.get(status)
    if not label:
        return False
    text = label
    if status == "rejected" and note:
        text += f"：{note[:120]}"
    if status == "accepted" and detail:
        text += f"（{detail[:80]}）"
    if cfg.dry_run:
        return False
    try:
        api.send_message_at(group, text, member)
        return True
    except ApiError:
        try:
            api.send_message(group, text)
            return True
        except ApiError as exc2:
            print(f"[appeal] 结果回执失败 群={group[:8]}…: {exc2}", flush=True)
            return False
