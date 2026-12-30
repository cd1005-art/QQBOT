"""整窗批量 AI 审核：每隔 interval 秒汇总窗口内新消息，一次送模型判断并批量处置。

与实时审核的区别：
- 不逐条调用模型，而是把所有新消息打包成 JSON 数组一次判定（省 token，可覆盖文件/长文本类消息）；
- 默认 60 秒一轮、回看 90 秒，落在平台 2 分钟撤回窗口内，可批量撤回；
- 已处置过的消息（规则/图片审核/文本审核留下的 disposals）自动跳过，避免重复处罚；
- 同批同一成员只禁言一次；超过撤回窗口的消息跳过撤回但仍可禁言/审计。

默认关闭（[batch_audit] enabled=false）；也需配置 [llm] 模型 key。dry_run 只记审计不调用平台接口。
"""

from __future__ import annotations

import json
import re
import threading
import time

from .api import ApiError, QQOpenAPI
from .config import Config
from .llm import LLMClient, LLMError
from .store import Store

BATCH_SYSTEM_PROMPT = (
    "你是 QQ 群聊批量内容审核员。下面会给你一组消息（JSON 数组，字段 id/content/member）。"
    "请逐条判断是否违规：广告引流（加群/群号/QQ号/微信号/二维码/外部链接）、兼职刷单/代练代充/低价出售、"
    "色情低俗、赌博诈骗、辱骂攻击、违法违规等；正常聊天、游戏讨论、提问不要判违规。\n"
    "只输出一行 JSON 数组，不要 markdown，不要解释：\n"
    '[{"id":"消息id","violation":true,"category":"类别","reason":"判断依据"}]\n'
    "只输出违规的消息；没有违规则输出 []。"
)

RECALL_WINDOW_SEC = 115  # 平台撤回窗口 2 分钟，留 5 秒余量


def parse_batch_verdict(raw: str, valid_ids: set[str] | None = None) -> list[dict]:
    """解析批量审核模型输出，仅保留合法且判定违规的消息。解析失败返回 []（宁可漏判不误伤）。"""
    if not raw:
        return []
    txt = raw.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", txt, re.S)
    if m:
        txt = m.group(1).strip()
    if not txt.startswith("["):
        # 容忍 {"items": [...]} 或前后噪声
        i, j = txt.find("["), txt.rfind("]")
        if i >= 0 and j > i:
            txt = txt[i:j + 1]
        else:
            # 单个对象也接受
            i, j = txt.find("{"), txt.rfind("}")
            if i >= 0 and j > i:
                txt = "[" + txt[i:j + 1] + "]"
            else:
                return []
    try:
        data = json.loads(txt)
    except (json.JSONDecodeError, TypeError):
        return []
    if isinstance(data, dict):
        data = data.get("items") or data.get("messages") or [data]
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for it in data:
        if not isinstance(it, dict):
            continue
        mid = str(it.get("id") or it.get("message_id") or "").strip()
        if not mid or mid in seen:
            continue
        if valid_ids is not None and mid not in valid_ids:
            continue
        v = it.get("violation", it.get("advertisement", it.get("is_violation", False)))
        if isinstance(v, str):
            v = v.strip().lower() in ("true", "1", "yes")
        if not v:
            continue
        seen.add(mid)
        out.append({"id": mid, "violation": True,
                    "category": str(it.get("category") or "违规")[:40],
                    "reason": str(it.get("reason") or "")[:200]})
    return out


class BatchAuditEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="batchaudit", daemon=True)
        self._last_run = 0.0
        self._seen: dict[str, float] = {}

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            self._stop.wait(5)
            if self._stop.is_set():
                break
            if not self.cfg.batch_audit_enabled:
                continue
            now = time.time()
            if now - self._last_run < max(10, int(self.cfg.batch_audit_interval or 60)):
                continue
            self._last_run = now
            try:
                self.tick(int(now))
            except Exception as exc:
                print(f"[batchaudit] tick 失败: {type(exc).__name__}: {exc}", flush=True)

    def _classify(self, items: list[dict]) -> str:
        client = LLMClient(self.cfg.llm_base_url, self.cfg.llm_api_key, self.cfg.llm_model,
                           max_tokens=600, temperature=0.0, timeout=40)
        system = self.cfg.batch_audit_prompt or BATCH_SYSTEM_PROMPT
        payload = [{"id": m["message_id"], "member": m.get("member_openid") or "",
                    "content": (m.get("content") or "")[:400]} for m in items]
        text, _tokens = client.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ])
        return text

    def tick(self, now: int | None = None) -> dict:
        """执行一轮整窗审核（测试可直接调用）。返回统计 {groups, messages, flagged, actions}。"""
        if not self.cfg.batch_audit_enabled or not self.cfg.llm_api_key:
            return {"groups": 0, "messages": 0, "flagged": 0, "actions": 0}
        now = int(time.time()) if now is None else int(now)
        window = max(10, int(self.cfg.batch_audit_window or 90))
        # 清理过旧的去重表
        if len(self._seen) > 2000:
            self._seen = {k: v for k, v in self._seen.items() if now - v < 3600}
        stats = {"groups": 0, "messages": 0, "flagged": 0, "actions": 0}
        for g_row in self.store.list_groups():
            group = g_row["group_openid"]
            rows = self.store.messages_between(group, now - window, now,
                                               limit=self.cfg.batch_audit_max_messages or 20)
            batch = []
            for r in rows:
                mid = r["message_id"]
                content = (r["content"] or "").strip()
                if not mid or len(content) < 2 or mid in self._seen:
                    continue
                if self.store.message_handled(group, mid):
                    self._seen[mid] = now
                    continue
                batch.append(dict(r))
            if not batch:
                continue
            stats["groups"] += 1
            stats["messages"] += len(batch)
            for m in batch:
                self._seen[m["message_id"]] = now
            try:
                raw = self._classify(batch)
            except LLMError as exc:
                # 失败不标记 seen，下一轮窗口内可重试
                for m in batch:
                    self._seen.pop(m["message_id"], None)
                self.store.log_action("batchaudit", group, None,
                                      json.dumps({"n": len(batch)}), False, f"模型调用失败: {exc}")
                continue
            valid_ids = {m["message_id"] for m in batch}
            flagged = parse_batch_verdict(raw, valid_ids)
            stats["flagged"] += len(flagged)
            by_id = {m["message_id"]: m for m in batch}
            muted_members: dict[str, int] = {}
            for item in flagged:
                m = by_id.get(item["id"])
                if not m:
                    continue
                stats["actions"] += 1
                self._apply(group, m, item, now, muted_members)
        return stats

    def _apply(self, group: str, msg: dict, verdict: dict, now: int, muted_members: dict[str, int]):
        member = msg.get("member_openid") or ""
        mid = msg["message_id"]
        content = msg.get("content") or ""
        action = self.cfg.batch_audit_action or "recall_mute"
        minutes = int(self.cfg.batch_audit_minutes or 10)
        category = verdict.get("category") or "违规"
        if self.cfg.dry_run:
            self.store.log_action("batchaudit", group, member, content[:100], False,
                                  f"dry_run 锁定，未执行 | {category}: {verdict.get('reason','')[:80]}")
            return
        results = []
        ok_all = True
        if action in ("recall", "recall_mute"):
            age = now - int(msg.get("created_at") or now)
            if age <= RECALL_WINDOW_SEC:
                try:
                    st, _ = self.api.recall_message(group, mid)
                    self.store.mark_recalled(mid)
                    results.append(f"recall HTTP {st}")
                except ApiError as exc:
                    ok_all = False
                    results.append(f"recall 失败: {exc.code} {exc.message}")
            else:
                results.append(f"recall 跳过（已超 2 分钟窗口 age={age}s）")
        mute_id = None
        if action in ("mute", "recall_mute") and member:
            if member in muted_members:
                # 本批已对该成员禁言：复用同一条 mute_id，避免后续行成为无关联的可申诉记录
                mute_id = muted_members[member]
                results.append("mute 跳过（本批已禁言）")
            else:
                try:
                    st, _ = self.api.mute_member(group, member, minutes)
                    mute_id = self.store.add_mute(group, member, minutes, source="batchaudit")
                    muted_members[member] = mute_id
                    results.append(f"mute {minutes}min HTTP {st}")
                except ApiError as exc:
                    ok_all = False
                    results.append(f"mute 失败: {exc.code} {exc.message}")
        result = f"{category}: " + ("; ".join(results) or "仅记录")
        self.store.log_disposal(None, group, member, mid, f"batchaudit-{action}", ok_all, result,
                                mute_id=mute_id)
        self.store.log_action("batchaudit", group, member, content[:120], ok_all, result)
        print(f"[batchaudit] 命中 {category} 群={group[:8]}… {result}", flush=True)
