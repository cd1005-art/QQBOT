"""规则引擎：关键词 / 正则命中 → 自动撤回、禁言。

设计要点：
1. 事件已经落库，处置在独立线程做，不阻塞 Webhook 的 3 秒响应。
2. 规则表 5 秒缓存，改规则不必重启。
3. 同一 (message_id, rule_id) 只处置一次，平台重推不会重复禁言。
4. dry_run 生效：命中只记 skipped，不调接口。
"""

from __future__ import annotations

import json
import queue
import threading
import time

from . import matching
from .lexicon import match_word
from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store
from .warnings import WarningService

CACHE_TTL = 2.0


class Engine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=5000)
        self._rules: list[dict] = []
        self._rules_at = 0.0
        self._lex: dict = {"on": False, "action": "recall", "minutes": 10,
                           "role_scope": "all", "entries": []}
        self._lex_at = 0.0
        self._seen: dict[str, float] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="rules", daemon=True)
        self.warnings = WarningService(cfg, store, api)

    # ---------------- 生命周期 ----------------

    def start(self):
        self._thread.start()

    def invalidate(self):
        """规则变更后立即失效缓存（面板新建规则时调用）。"""
        self._rules_at = 0.0
        self._lex_at = 0.0

    def stop(self):
        self._stop.set()

    def submit(self, group_openid: str, member_openid: str, message_id: str, content: str,
               role: str = ""):
        if not group_openid or not content:
            return
        try:
            self.q.put_nowait((group_openid, member_openid, message_id, content, role or ""))
        except queue.Full:
            print("[rules] 队列已满，丢弃一条", flush=True)

    # ---------------- 内部 ----------------

    def _load_rules(self) -> list[dict]:
        now = time.time()
        if now - self._rules_at < CACHE_TTL:
            return self._rules
        self._rules_at = now
        out = []
        for r in self.store.list_rules(enabled_only=True):
            d = dict(r)
            try:
                d["params_obj"] = json.loads(d.get("params") or "{}")
            except json.JSONDecodeError:
                d["params_obj"] = {}
            try:
                d["groups_obj"] = json.loads(d.get("groups") or "[]")
            except json.JSONDecodeError:
                d["groups_obj"] = []
            out.append(d)
        self._rules = out
        return out

    def _load_lexicon(self) -> dict:
        """词库缓存（同一 TTL）：启用开关、动作、时长、适用角色与词条列表。"""
        now = time.time()
        if now - self._lex_at < CACHE_TTL:
            return self._lex
        self._lex_at = now
        on = self.store.get_kv("lexicon_on", "1") not in ("0", "false", "False", "")
        action = self.store.get_kv("lexicon_action", "recall") or "recall"
        if action not in ("recall", "mute", "recall_mute", "warn", "recall_warn"):
            action = "recall"
        try:
            minutes = int(self.store.get_kv("lexicon_minutes", "10") or 10)
        except ValueError:
            minutes = 10
        if not 1 <= minutes <= 43200:
            minutes = 10
        scope = self.store.get_kv("lexicon_role_scope", "all") or "all"
        if scope not in ("all", "member", "admin"):
            scope = "all"
        entries = [dict(r) for r in self.store.list_lexicon(enabled_only=True)] if on else []
        self._lex = {"on": on, "action": action, "minutes": minutes,
                     "role_scope": scope, "entries": entries}
        return self._lex

    def _eval_lexicon(self, group: str, member: str, message_id: str, content: str, role: str):
        """词库命中：按词库统一动作处置，同一条消息只处置第一个命中的词。"""
        lex = self._load_lexicon()
        if not lex["on"] or not lex["entries"]:
            return
        if not self.role_allowed(role, lex["role_scope"]):
            return
        for e in lex["entries"]:
            if not match_word(e.get("word") or "", content):
                continue
            if not self._dedup(f"lx{e['id']}:{message_id}"):
                continue
            self._apply({"id": None, "lexicon_id": e["id"],
                         "name": f"违禁词「{e['word']}」",
                         "action": lex["action"],
                         "params_obj": {"minutes": lex["minutes"]}},
                        group, member, message_id, content)
            return

    @staticmethod
    def matches(rule: dict, text: str) -> bool:
        return matching.matches(rule, text)

    def _dedup(self, key: str) -> bool:
        now = time.time()
        # 顺手清理 10 分钟前的键，避免无限增长
        if len(self._seen) > 4000:
            self._seen = {k: v for k, v in self._seen.items() if now - v < 600}
        if key in self._seen:
            return False
        self._seen[key] = now
        return True

    def _run(self):
        while not self._stop.is_set():
            try:
                group, member, message_id, content, role = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._evaluate(group, member, message_id, content, role)
            except Exception as exc:  # 单条失败不能拖垮线程
                print(f"[rules] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    @staticmethod
    def role_allowed(role: str, scope: str) -> bool:
        """规则适用角色：all 全部 / member 仅普通成员（跳过管理员与群主）/ admin 仅管理员与群主。"""
        if scope in ("", "all", None):
            return True
        is_admin = (role or "").lower() in ("admin", "owner")
        if scope == "member":
            return not is_admin
        if scope == "admin":
            return is_admin
        return True

    def _evaluate(self, group: str, member: str, message_id: str, content: str, role: str = ""):
        if self.store.get_group_setting(group).get("auto_rules", 1) == 0:
            return
        # 白名单豁免：跳过全部规则（撤回 / 禁言 / 警告 / 回复）
        if self.store.is_whitelisted(group, member):
            return
        for rule in self._load_rules():
            scope = rule.get("groups_obj") or []
            if scope and group not in scope:
                continue
            # 生效时段：不在时段内的规则本轮跳过（配置为空 = 全天）
            if not matching.active_in_window(rule.get("active_hours")):
                continue
            role_scope = (rule.get("params_obj") or {}).get("role_scope") or "all"
            if not self.role_allowed(role, role_scope):
                continue
            if not self.matches(rule, content):
                continue
            if not self._dedup(f"{rule['id']}:{message_id}"):
                continue
            self._apply(rule, group, member, message_id, content)
        self._eval_lexicon(group, member, message_id, content, role)

    def _apply(self, rule: dict, group: str, member: str, message_id: str, content: str):
        action = rule.get("action") or "recall"
        params = rule.get("params_obj") or {}
        minutes = int(params.get("minutes") or 10)
        reply_text = (params.get("reply") or "").strip()
        if rule.get("lexicon_id"):
            self.store.bump_lexicon(rule["lexicon_id"])
        else:
            self.store.bump_rule(rule["id"])

        if self.cfg.dry_run:
            self.store.log_disposal(rule.get("id"), group, member, message_id, action, False,
                                    "dry_run 锁定，未执行")
            print(f"[rules] 命中「{rule['name']}」但 dry_run 锁定", flush=True)
            return

        results = []
        ok_all = True
        if action in ("recall", "recall_mute", "recall_reply", "recall_warn") and message_id:
            try:
                st, _ = self.api.recall_message(group, message_id)
                self.store.mark_recalled(message_id)
                results.append(f"recall HTTP {st}")
            except ApiError as exc:
                ok_all = False
                results.append(f"recall 失败: {exc.code} {exc.message}")
        mute_id = None
        if action in ("mute", "recall_mute") and member:
            try:
                st, _ = self.api.mute_member(group, member, minutes)
                mute_id = self.store.add_mute(group, member, minutes, source="rule")
                results.append(f"mute {minutes}min HTTP {st}")
            except ApiError as exc:
                ok_all = False
                results.append(f"mute 失败: {exc.code} {exc.message}")
        replied = False
        if action in ("reply", "recall_reply") and reply_text and message_id:
            sent = False
            if self.cfg.reply_at_user and member:
                try:
                    st, _ = self.api.send_message_at(group, reply_text, member, msg_id=message_id)
                    results.append(f"reply HTTP {st}（@ 提问者）")
                    sent = True
                except ApiError as exc:
                    results.append(f"at 失败 {exc.code}，改用纯文本")
            if not sent:
                try:
                    st, _ = self.api.send_message(group, reply_text, msg_id=message_id)
                    results.append(f"reply HTTP {st}")
                    replied = True
                except ApiError as exc:
                    ok_all = False
                    results.append(f"reply 失败: {exc.code} {exc.message}")

        warn_id = None
        if action in ("warn", "recall_warn") and member:
            try:
                wres = self.warnings.warn(group, member, rule.get("name") or f"规则#{rule.get('id')}",
                                          source="rule", message_id=message_id or None,
                                          rule_id=rule.get("id"))
                warn_id = int(wres["id"])
                note = f"warn #{wres['id']} count={wres['count']}"
                if wres.get("escalations"):
                    note += "; " + "; ".join(wres["escalations"])
                results.append(note)
                if not wres.get("notice_ok", True):
                    ok_all = False
            except Exception as exc:
                ok_all = False
                results.append(f"warn 失败: {type(exc).__name__}: {exc}")

        if replied:
            label = f"规则：{rule.get('name') or rule.get('id')}"
            try:
                self.store.add_chat(group, member, "user", content[:200], label, "rule")
                self.store.add_chat(group, member, "assistant", reply_text, label, "rule")
            except Exception as exc:  # 留档失败不能影响处置结果
                print(f"[rules] 写对话历史失败: {exc}", flush=True)

        result = "; ".join(results) or "无动作"
        did = self.store.log_disposal(rule.get("id"), group, member, message_id, action, ok_all, result,
                                      mute_id=mute_id)
        # warn 阶梯处罚（含 mute/kick 升级）由 warnings 写自己的处置行；
        # 这里用本次 warn 返回的 id 回填，避免并发时 latest_warning_id 取到别人的警告
        if warn_id:
            try:
                self.store.link_disposal(did, warning_id=warn_id)
            except Exception:
                pass
        print(f"[rules] 「{rule['name']}」命中 群={group[:8]}… {result}", flush=True)
