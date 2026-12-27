"""入群申请处理：自动审批（join_approval=auto）+ 群内按钮审批通知（join_approve_notify=1）。

行为：
- join_approval == "auto"：低风险申请（平台无 risk_tips、非机器人账号）自动通过，回传
  join_request_id；命中 risk_tips 或机器人账号的申请不自动处理，写一条审计标记「转人工」；
- join_approve_notify == 1：需要人工处理的申请（manual 模式全部；auto 模式仅转人工的）在群内发一条
  带「同意 / 拒绝」按钮的通知。按钮权限按官方枚举 permission.type=1（仅管理员可操作），
  点击后平台推送 INTERACTION_CREATE（button_data=ja:<token>:approve|decline）；
- 点击处理：先做 TTL 与重复点击校验，再尽量校验点击者角色（群成员详情接口不可用时依赖平台按钮
  权限，fail-open），最后复用 actions.run_group_action("approve") —— dry_run 硬锁、allowed_groups、
  审计口径与面板审批完全一致；
- dry_run 生效：只记审计不调接口；异常记审计不抛出。
"""

from __future__ import annotations

import json
import queue
import secrets
import threading
import time

from .actions import run_group_action
from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store

# 审批按钮有效期（秒）：超时后点击回应「重复操作」，避免陈旧申请被误批
JOIN_APPROVAL_TTL = 86400

DEFAULT_NOTICE_MD = ("**入群申请**\n\n{name} 申请加入本群，请管理员点击下方按钮处理。\n\n"
                     "提示：{risk}")

# 官方文档：action.permission.type 0=指定用户 1=仅管理员 2=所有人
ADMIN_ONLY = 1


class JoinEngine:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.q: queue.Queue = queue.Queue(maxsize=1000)
        self._stop = threading.Event()
        self._last_sweep = 0.0
        self._thread = threading.Thread(target=self._run, name="joinflow", daemon=True)

    # ---------------- 生命周期 ----------------

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def submit(self, data: dict):
        """入队即返回：审批 API 调用不阻塞 webhook 写入线程。"""
        try:
            self.q.put_nowait(("join", dict(data)))
        except queue.Full:
            print("[join] 队列已满，丢弃一条入群申请", flush=True)

    def submit_interaction(self, data: dict):
        """群内审批按钮点击（INTERACTION_CREATE，button_data 以 ja: 开头）。"""
        try:
            self.q.put_nowait(("interaction", dict(data)))
        except queue.Full:
            print("[join] 队列已满，丢弃一条审批按钮点击", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                kind, data = self.q.get(timeout=0.5)
            except queue.Empty:
                self._sweep()
                continue
            try:
                if kind == "interaction":
                    self.handle_interaction(data)
                else:
                    self.handle_join_request(data)
            except Exception as exc:
                print(f"[join] 处理失败: {type(exc).__name__}: {exc}", flush=True)

    def _sweep(self):
        """定期（60 秒一次）把超过有效期的待审批按钮标记为 expired。"""
        now = time.time()
        if now - self._last_sweep < 60:
            return
        self._last_sweep = now
        try:
            n = self.store.expire_join_approvals(int(now) - JOIN_APPROVAL_TTL)
            if n:
                print(f"[join] {n} 条群内审批按钮已过期", flush=True)
        except Exception:
            pass

    # ---------------- 入群申请 ----------------

    def handle_join_request(self, data: dict) -> None:
        group = data.get("group_openid") or ""
        member = data.get("member_openid") or ""
        if not group or not member:
            return
        jr = data.get("join_request_id") or ""

        # 共享黑名单优先于任何群策略：命中直接拒绝申请（白名单豁免则不在此列）
        if self.store.is_blacklisted(group, member):
            self._auto_act(group, member, jr, "decline", "共享黑名单",
                           "blacklist-join", "已自动拒绝（共享黑名单）", reject_reason="黑名单")
            return
        # 白名单豁免：跳过人工审批/风险提示，直接通过
        if self.store.is_whitelisted(group, member):
            self._auto_act(group, member, jr, "approve", "白名单豁免",
                           "join-whitelist", "白名单豁免，自动通过")
            return

        policy = self.store.get_group_policy(group)
        approval = policy.get("join_approval") or "manual"
        notify = bool(int(policy.get("join_approve_notify") or 0))
        if approval != "auto" and not notify:
            return

        risk = (str(data.get("risk_tips") or "")).strip()
        is_bot = bool(data.get("bot"))
        payload = json.dumps({"join_request_id": jr, "risk_tips": risk, "bot": is_bot},
                             ensure_ascii=False)

        if approval == "auto" and not (is_bot or risk):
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
            return

        if approval == "auto":
            reason = "机器人账号" if is_bot else f"平台风险提示：{risk[:60]}"
            self.store.log_action("join-review", group, member, payload, True,
                                  f"转人工（{reason}）")
            print(f"[join] 转人工 群={group[:8]}… 成员={member[:8]}… {reason}", flush=True)

        if notify:
            self._send_notice(group, member, jr, risk, is_bot,
                              name=str(data.get("username") or "").strip(), policy=policy)

    def _auto_act(self, group: str, member: str, jr: str, op: str, reason: str,
                  audit_action: str, note: str, reject_reason: str | None = None):
        """按名单自动审批（approve/decline）：复用 actions 守卫（dry_run / allowed_groups / 审计）。"""
        payload = json.dumps({"join_request_id": jr, "op": op, "reason": reason},
                             ensure_ascii=False)
        if self.cfg.dry_run:
            self.store.log_action(audit_action, group, member, payload, False,
                                  "dry_run 锁定，未自动处理")
            return
        params: dict = {"group": group, "member": member, "op": op,
                        "join_request_id": jr or None}
        if reject_reason:
            params["reject_reason"] = reject_reason
        try:
            run_group_action(self.cfg, self.store, self.api, "approve", params)
            self.store.log_action(audit_action, group, member, payload, True, note)
            print(f"[join] {note} 群={group[:8]}… 成员={member[:8]}…", flush=True)
        except (ApiError, PermissionError, ValueError) as exc:
            self.store.log_action(audit_action, group, member, payload, False,
                                  f"{type(exc).__name__}: {exc}")
            print(f"[join] {note}失败 群={group[:8]}…: {exc}", flush=True)

    def _send_notice(self, group: str, member: str, jr: str, risk: str, is_bot: bool,
                     name: str, policy: dict):
        """在群内发带「同意/拒绝」按钮的审批通知（仅管理员可点）。"""
        if self.store.join_approval_exists(group, member, jr):
            return
        payload = json.dumps({"join_request_id": jr, "risk_tips": risk, "bot": is_bot},
                             ensure_ascii=False)
        if self.cfg.dry_run:
            self.store.log_action("join-notify", group, member, payload, False,
                                  "dry_run 锁定，未发送群内审批通知")
            return

        token = secrets.token_hex(6)
        tpl = (policy.get("join_approve_text") or "").strip() or DEFAULT_NOTICE_MD
        risk_label = "机器人账号" if is_bot else (risk or "无")
        md = tpl.replace("{name}", name or "新成员").replace("{risk}", risk_label)
        buttons = [
            {"id": "ja_approve",
             "render_data": {"label": "同意", "visited_label": "已同意", "style": 1},
             "action": {"type": 1,
                        "permission": {"type": ADMIN_ONLY, "specify_user_ids": [],
                                       "specify_role_ids": []},
                        "data": f"ja:{token}:approve",
                        "unsupport_tips": "请升级 QQ 客户端后点击按钮审批"}},
            {"id": "ja_decline",
             "render_data": {"label": "拒绝", "visited_label": "已拒绝", "style": 0},
             "action": {"type": 1,
                        "permission": {"type": ADMIN_ONLY, "specify_user_ids": [],
                                       "specify_role_ids": []},
                        "data": f"ja:{token}:decline",
                        "unsupport_tips": "请升级 QQ 客户端后点击按钮审批"}},
        ]
        ja_id = self.store.add_join_approval(token, group, member, jr or None,
                                             risk_label, is_bot)
        try:
            st, _ = self.api.send_buttons(group, md, buttons)
            self.store.log_action("join-notify", group, member,
                                  json.dumps({"join_request_id": jr, "token": token[:8],
                                              "via": "buttons"}, ensure_ascii=False),
                                  True, f"HTTP {st}")
            print(f"[join] 已发群内审批通知 群={group[:8]}… 成员={member[:8]}… HTTP {st}",
                  flush=True)
        except ApiError as exc:
            # 无 Markdown/按钮权限：作废按钮记录，退回纯文本提醒管理员到面板处理
            self.store.mark_join_approval(ja_id, "send_failed")
            self.store.log_action("join-notify", group, member,
                                  json.dumps({"join_request_id": jr, "error": f"{exc.code}"},
                                             ensure_ascii=False),
                                  False, f"按钮通知失败 {exc.code}，退回纯文本")
            try:
                st, _ = self.api.send_message(
                    group, "【入群申请】有新的入群申请待处理，请在管理面板「入群申请」中审批。")
                self.store.log_action("join-notify", group, member, payload, True,
                                      f"HTTP {st} (fallback-text)")
            except ApiError as exc2:
                self.store.log_action("join-notify", group, member, payload, False,
                                      f"{exc2.code} {exc2.message}")

    # ---------------- 群内按钮点击 ----------------

    def _role_of(self, group: str, member: str) -> str:
        """查询点击者群内角色；接口不可用（11253 白名单/测试桩缺失）返回空串。"""
        try:
            _, info = self.api.group_member(group, member)
            return str((info or {}).get("member_role") or "").lower()
        except Exception:
            return ""

    def _respond(self, iid: str, code: int):
        if not iid:
            return
        try:
            self.api.respond_interaction(iid, code)
        except Exception:
            pass

    def handle_interaction(self, data: dict):
        typ = data.get("type")
        resolved = (data.get("data") or {}).get("resolved") or {}
        raw = str(resolved.get("button_data") or "")
        if typ != 11 or not raw.startswith("ja:"):
            return
        parts = raw.split(":")
        if len(parts) != 3 or parts[2] not in ("approve", "decline"):
            return
        token, op = parts[1], parts[2]
        group = data.get("group_openid") or ""
        clicker = data.get("group_member_openid") or ""
        iid = data.get("id") or ""
        ja = self.store.pending_join_approval(token) if group else None
        if not ja or ja["group_openid"] != group:
            # 已处理 / 过期 / 作废：回应「重复操作」，让客户端结束 loading
            self._respond(iid, 3)
            return
        if int(ja["created_at"]) + JOIN_APPROVAL_TTL < int(time.time()):
            self.store.mark_join_approval(ja["id"], "expired")
            self._respond(iid, 3)
            return

        role = self._role_of(group, clicker)
        if role and role not in ("admin", "owner"):
            self._respond(iid, 5)  # 官方响应码：5=仅管理员操作
            self.store.log_action("join-approve-denied", group, clicker,
                                  json.dumps({"token": token[:8], "role": role}),
                                  False, "非管理员点击审批按钮，已拒绝")
            return

        if self.cfg.dry_run:
            self.store.mark_join_approval(ja["id"], "dry_run", clicker)
            self.store.log_action("join-approve", group, ja["member_openid"],
                                  json.dumps({"token": token[:8], "op": op,
                                              "acted_by": clicker}, ensure_ascii=False),
                                  False, "dry_run 锁定，未执行")
            self._respond(iid, 0)
            return

        try:
            run_group_action(self.cfg, self.store, self.api, "approve", {
                "group": group, "member": ja["member_openid"], "op": op,
                "join_request_id": ja["join_request_id"] or None})
        except (ApiError, ValueError, PermissionError) as exc:
            self._respond(iid, 1)  # 操作失败
            self.store.log_action("join-approve", group, ja["member_openid"],
                                  json.dumps({"token": token[:8], "op": op,
                                              "acted_by": clicker}, ensure_ascii=False),
                                  False, f"{type(exc).__name__}: {exc}")
            return

        status = "approved" if op == "approve" else "declined"
        self.store.mark_join_approval(ja["id"], status, clicker)
        self._respond(iid, 0)
        self.store.log_action("join-approve", group, ja["member_openid"],
                              json.dumps({"token": token[:8], "op": op,
                                          "acted_by": clicker, "role": role or "-"},
                                         ensure_ascii=False),
                              True, f"群内按钮 {op} by {clicker[:8]}…")
        self._send_result_notice(group, clicker, op)

    def _send_result_notice(self, group: str, clicker: str, op: str):
        """在群内 @点击的管理员 回执处理结果；失败退回纯文本，再失败只记审计。"""
        text = "已同意该入群申请" if op == "approve" else "已拒绝该入群申请"
        try:
            st, _ = self.api.send_message_at(group, text, clicker)
            self.store.log_action("join-approve-notice", group, clicker, "{}", True,
                                  f"HTTP {st} (at)")
            return
        except Exception:
            pass
        try:
            st, _ = self.api.send_message(group, text)
            self.store.log_action("join-approve-notice", group, clicker, "{}", True,
                                  f"HTTP {st} (text)")
        except Exception as exc:
            self.store.log_action("join-approve-notice", group, clicker, "{}", False,
                                  f"{type(exc).__name__}: {exc}")
