"""群内权限查询与缓存：写操作前的管理员权限前置校验。

官方 2026-12-11 起 bot_state 返回 admin_permissions（remove_member /
recall_others_message / at_all_members 三项及群主授权状态）。本模块负责：
1. 带 TTL 的缓存查询，避免每次写操作都打平台接口；
2. 把"需要哪项权限"映射到可读提示；
3. 平台失败时 fail-open（不阻断），只在明确 group_authorized=false 时拒绝。

权限事件（GROUP_BOT_PERMISSION_CHANGE 等）到达时由 ingest 更新 kv 快照，
写操作校验优先用实时 bot_state 缓存，拿不到时退回事件快照。
"""

from __future__ import annotations

import time

from .api import QQOpenAPI

CACHE_TTL = 300.0  # 5 分钟

# 写操作 → 需要的权限项（官方 bot_state.admin_permissions 的 permission 枚举）
ACTION_PERMISSION = {
    "recall": "recall_others_message",
    "kick": "remove_member",
    "at-all": "at_all_members",
    "blacklist-add": "remove_member",
    "blacklist-del": "remove_member",
}

PERMISSION_LABEL = {
    "remove_member": "移出成员",
    "recall_others_message": "撤回他人消息",
    "at_all_members": "@全体成员",
}


class PermissionCache:
    def __init__(self, api: QQOpenAPI, ttl: float = CACHE_TTL):
        self.api = api
        self.ttl = ttl
        self._data: dict[str, tuple[float, dict]] = {}

    def invalidate(self, group: str | None = None):
        if group:
            self._data.pop(group, None)
        else:
            self._data.clear()

    def _fetch(self, group: str) -> dict:
        _, state = self.api.bot_state(group)
        perms = {p.get("permission"): bool(p.get("group_authorized"))
                 for p in (state.get("admin_permissions") or []) if p.get("permission")}
        return {"member_role": state.get("member_role") or "",
                "admin_permissions": perms}

    def get(self, group: str) -> dict | None:
        """返回 {member_role, admin_permissions}；平台失败返回 None（调用方 fail-open）。"""
        now = time.time()
        hit = self._data.get(group)
        if hit and now - hit[0] < self.ttl:
            return hit[1]
        try:
            data = self._fetch(group)
        except Exception:  # 接口不可用/测试桩缺失 → fail-open，交给平台或调用方兜底
            return None
        self._data[group] = (now, data)
        return data

    def check(self, group: str, action: str, snapshot: dict | None = None) -> str | None:
        """返回 None 表示允许；返回字符串表示拒绝原因（可读提示）。

        判定顺序：
        1. 实时 bot_state 有数据 → 用实时；
        2. 实时拿不到（接口报错/未授权 11253）→ 用事件快照（snapshot）；
        3. 两者都没有 → fail-open（不做前置拒绝，交给平台报错）。
        """
        perm = ACTION_PERMISSION.get(action)
        if not perm:
            return None
        live = self.get(group)
        state = live or snapshot or {}
        perms = state.get("admin_permissions")
        if perms is None:
            return None
        if isinstance(perms, list):  # 事件快照格式：[{permission, group_authorized}]
            perms = {p.get("permission"): bool(p.get("group_authorized"))
                     for p in perms if p.get("permission")}
        if perm not in perms:
            return None
        if perms.get(perm):
            return None
        label = PERMISSION_LABEL.get(perm, perm)
        return (f"机器人缺少「{label}」管理员权限（群主未授权）。"
                f"请群主在手机 QQ 群成员列表中点击机器人开启对应权限后再试")
