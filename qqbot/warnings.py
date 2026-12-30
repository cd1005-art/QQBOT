"""警告（warn）与阶梯处罚：累计警告次数达到阈值后自动禁言 / 移出。

- 警告记录写入 warnings 表（理由、来源、消息 ID、操作人），成员画像可查。
- 群策略控制阶梯：warn_mute_at（默认 2 次，禁言 warn_mute_minutes 分钟；0 关闭）、
  warn_kick_at（默认 3 次自动移出；0 关闭）、warn_window_days（统计窗口，默认 7 天）。
- 规则动作 `warn` / `recall_warn` 调用本服务；警告消息默认 @成员本人，失败退回纯文本。
- 阶梯处罚同时写 disposals（warn-mute / warn-kick）与审计，便于追溯与审计页查看。
"""

from __future__ import annotations

import json
import time

from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store

DEFAULT_WARN_TEXT = (
    "【警告】你的消息违反了群规：{reason}（近 {window_days} 天第 {count} 次警告）{hint}"
)


class WarningService:
    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api

    def _send_warning(self, group: str, member: str, text: str) -> tuple[bool, str]:
        if self.cfg.dry_run:
            return True, "dry_run"
        try:
            st, _ = self.api.send_message_at(group, text, member)
            return True, f"HTTP {st}"
        except ApiError as exc:
            try:
                st, _ = self.api.send_message(group, text)
                return True, f"HTTP {st} (plain)"
            except ApiError as exc2:
                return False, f"{exc.code}/{exc2.code} {exc2.message}"

    def warn(self, group: str, member: str, reason: str, source: str = "rule",
             message_id: str | None = None, rule_id: int | None = None,
             created_by: str = "") -> dict:
        """记一次警告并执行阶梯处罚。返回 {id, count, escalations, notice_ok}。"""
        now = int(time.time())
        if not group or not member:
            raise ValueError("缺少群或成员")
        policy = self.store.get_group_policy(group)
        wid = self.store.add_warning(group, member, reason or "违反群规", source, message_id, created_by)
        days = max(1, min(30, int(policy.get("warn_window_days") or 7)))
        count = self.store.count_warnings(group, member, now - days * 86400)
        mute_at = max(0, int(policy.get("warn_mute_at") or 0))
        kick_at = max(0, int(policy.get("warn_kick_at") or 0))
        mute_minutes = max(1, int(policy.get("warn_mute_minutes") or 10))

        hints = []
        if mute_at:
            hints.append(f"达到 {mute_at} 次将禁言")
        if kick_at:
            hints.append(f"达到 {kick_at} 次将移出")
        hint = ("；" + "，".join(hints)) if hints else ""
        tpl = (policy.get("warn_text") or "").strip() or DEFAULT_WARN_TEXT
        text = (tpl.replace("{reason}", reason or "违反群规")
                   .replace("{count}", str(count))
                   .replace("{mute_at}", str(mute_at))
                   .replace("{kick_at}", str(kick_at))
                   .replace("{window_days}", str(days))
                   .replace("{hint}", hint))
        ok, res = self._send_warning(group, member, text)

        escalations: list[str] = []
        # 达到移出阈值优先于禁言
        if kick_at > 0 and count >= kick_at:
            if self.cfg.dry_run:
                escalations.append("dry_run_skip_kick")
            else:
                try:
                    st, _ = self.api.kick_members(group, [member], blacklist=False)
                    self.store.log_disposal(rule_id, group, member, message_id, "warn-kick", True,
                                            f"警告达 {count} 次（阈值 {kick_at}），HTTP {st} 已移出",
                                            warning_id=wid)
                    self.store.log_action("warn-kick", group, member,
                                          json.dumps({"warning_id": wid, "count": count, "threshold": kick_at}),
                                          True, f"警告达阈值，HTTP {st} 已移出")
                    escalations.append(f"kick HTTP {st}")
                except ApiError as exc:
                    self.store.log_disposal(rule_id, group, member, message_id, "warn-kick", False,
                                            f"警告达 {count} 次，移出失败: {exc.code} {exc.message}",
                                            warning_id=wid)
                    self.store.log_action("warn-kick", group, member,
                                          json.dumps({"warning_id": wid, "count": count}),
                                          False, f"{exc.code} {exc.message}")
                    escalations.append(f"kick 失败: {exc.code}")
        elif mute_at > 0 and count == mute_at:
            if self.cfg.dry_run:
                escalations.append("dry_run_skip_mute")
            else:
                try:
                    st, _ = self.api.mute_member(group, member, mute_minutes)
                    mid = self.store.add_mute(group, member, mute_minutes, source="warn")
                    self.store.log_disposal(rule_id, group, member, message_id, "warn-mute", True,
                                            f"警告达 {count} 次（阈值 {mute_at}），禁言 {mute_minutes} 分钟 HTTP {st}",
                                            mute_id=mid, warning_id=wid)
                    self.store.log_action("warn-mute", group, member,
                                          json.dumps({"warning_id": wid, "count": count,
                                                      "minutes": mute_minutes}),
                                          True, f"警告达阈值，禁言 {mute_minutes} 分钟 HTTP {st}")
                    escalations.append(f"mute {mute_minutes}min HTTP {st}")
                except ApiError as exc:
                    self.store.log_disposal(rule_id, group, member, message_id, "warn-mute", False,
                                            f"警告达 {count} 次，禁言失败: {exc.code} {exc.message}",
                                            warning_id=wid)
                    self.store.log_action("warn-mute", group, member,
                                          json.dumps({"warning_id": wid, "count": count}),
                                          False, f"{exc.code} {exc.message}")
                    escalations.append(f"mute 失败: {exc.code}")

        result = f"warning #{wid} count={count}"
        if escalations:
            result += "; " + "; ".join(escalations)
        if not ok:
            result += f"; 警告消息失败: {res}"
        self.store.log_action("warn", group, member,
                              json.dumps({"id": wid, "reason": (reason or "")[:120],
                                          "source": source, "count": count},
                                         ensure_ascii=False),
                              ok, result)
        return {"id": wid, "count": count, "escalations": escalations, "notice_ok": ok}
