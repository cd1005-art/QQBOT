"""事件归一处理：Webhook 收到的原始事件 → 落库 + 一行日志。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .store import Store
from .textutil import clean

# 群消息（含全量模式与 @ 模式，字段结构一致）
MESSAGE_EVENTS = {"GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE", "C2C_MESSAGE_CREATE"}
GROUP_LIFECYCLE = {"GROUP_ADD_ROBOT", "GROUP_DEL_ROBOT"}
MEMBER_EVENTS = {"GROUP_MEMBER_ADD", "GROUP_MEMBER_REMOVE"}
JOIN_EVENTS = {"GROUP_JOIN_REQUEST"}
# 按钮/菜单交互：群里点了机器人的按钮会推，payload 里带 group_openid 但不带消息体
INTERACTION_EVENTS = {"INTERACTION_CREATE"}
# 20261211 新增的群内状态/权限事件（替代已下线的 GROUP_MSG_RECEIVE / GROUP_MSG_REJECT）
PERMISSION_EVENTS = {
    "GROUP_BOT_PERMISSION_CHANGE",
    "GROUP_MEMBER_ROLE_CHANGE",
    "GROUP_BOT_PROACTIVE_MSG_CHANGE",
    "GROUP_BOT_RECV_SCOPE_CHANGE",
}

HANDLED = (MESSAGE_EVENTS | GROUP_LIFECYCLE | MEMBER_EVENTS | JOIN_EVENTS
           | INTERACTION_EVENTS | PERMISSION_EVENTS)

# 官方 bot_state 的三项管理员权限与展示名
PERM_LABELS = {
    "remove_member": "移出成员",
    "recall_others_message": "撤回他人消息",
    "at_all_members": "@全体成员",
}
ROLE_LABELS = {"member": "普通成员", "admin": "管理员", "owner": "群主"}
SCOPE_LABELS = {"all": "全部消息", "only_mention": "仅 @", "mention_and_context": "@ 及上下文"}


def group_state_key(group_openid: str) -> str:
    return f"group_state:{group_openid}"


def group_state(store: Store, group_openid: str) -> dict:
    """权限/状态快照：bot_state 不可用时的兜底，来源是事件回调。"""
    try:
        return json.loads(store.get_kv(group_state_key(group_openid), "{}") or "{}")
    except json.JSONDecodeError:
        return {}


def merge_group_state(store: Store, group_openid: str, **fields):
    state = group_state(store, group_openid)
    state.update(fields)
    state["updated_at"] = int(datetime.now().timestamp())
    store.set_kv(group_state_key(group_openid), json.dumps(state, ensure_ascii=False))


def _perm_summary(items, key_enabled: str = "group_authorized") -> str:
    out = []
    for it in items or []:
        name = PERM_LABELS.get(it.get("permission"), it.get("permission") or "?")
        out.append(f"{name}{'✓' if it.get(key_enabled) else '✗'}")
    return " ".join(out) or "-"


def to_epoch(ts: str | None) -> int:
    if not ts:
        return 0
    try:
        return int(datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def event_key(event: str, data: dict, raw: str) -> str:
    ident = data.get("id") or data.get("message_id")
    if ident:
        return f"{event}:{ident}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]
    return f"{event}:{digest}"


def cfg_name(store: Store) -> str:
    """机器人自称，用于把 <@bot> 显示成名字而不是尾号。"""
    return store.get_kv("bot_name", "") or "机器人"


def ingest(store: Store, event: str, data: dict, raw: str | None = None) -> str | None:
    """写库并返回可打印日志；未知事件也落 raw_events，返回 None 表示不处理。"""
    raw = raw or json.dumps(data, ensure_ascii=False)
    group_openid = data.get("group_openid") or ""
    key = event_key(event, data, raw)

    if event not in HANDLED:
        store.record_event(key, event, group_openid, raw)
        return None

    first = store.record_event(key, event, group_openid, raw)
    if group_openid:
        store.touch_group(group_openid)

    if event in MESSAGE_EVENTS:
        author = data.get("author") or {}
        member_openid = author.get("member_openid") or author.get("id") or ""
        if member_openid and group_openid:
            store.touch_member(group_openid, member_openid,
                               author.get("union_openid"), author.get("username"))
        if data.get("id") and group_openid:
            bots = {m.get("id"): (m.get("username") or "")
                    for m in (data.get("mentions") or []) if m.get("bot") and m.get("id")}
            if bots:
                try:
                    known = json.loads(store.get_kv("bot_names", "{}") or "{}")
                except Exception:
                    known = {}
                for k, v in bots.items():
                    known.setdefault(k, v or "机器人")
                store.set_kv("bot_names", json.dumps(known, ensure_ascii=False))
            text = clean(data.get("content") or "",
                         lambda oid: store.member_nickname(group_openid, oid),
                         bot_ids=json.loads(store.get_kv("bot_names", "{}") or "{}"),
                         bot_name=cfg_name(store))
            store.add_message(data["id"], group_openid, member_openid,
                              text, to_epoch(data.get("timestamp")))
        tag = "新" if first else "重复"
        return (f"[{tag}消息] {event} 群={group_openid} 成员={member_openid} "
                f"内容={(data.get('content') or '')[:60]}")

    if event in MEMBER_EVENTS:
        member_openid = (data.get("member_openid") or data.get("op_member_openid")
                         or (data.get("member") or {}).get("member_openid") or "")
        if member_openid and group_openid:
            store.touch_member(group_openid, member_openid)
        return f"[成员变动] {event} 群={group_openid} 成员={member_openid}"

    if event in JOIN_EVENTS:
        member_openid = (data.get("member_openid") or data.get("applicant_openid")
                         or (data.get("member") or {}).get("member_openid") or "")
        return f"[入群申请] 群={group_openid} 申请人={member_openid}"

    if event in INTERACTION_EVENTS:
        member_openid = (data.get("group_member_openid") or data.get("member_openid")
                         or (data.get("author") or {}).get("member_openid") or "")
        if member_openid and group_openid:
            store.touch_member(group_openid, member_openid)
        return (f"[交互] 群={group_openid} 成员={member_openid or '-'} "
                f"type={data.get('type')} scene={data.get('scene')}")

    if event in PERMISSION_EVENTS:
        return _ingest_permission(store, event, data, group_openid)

    return f"[群事件] {event} 群={group_openid} 首次={first}"


def _ingest_permission(store: Store, event: str, data: dict, group_openid: str) -> str:
    """权限/状态事件：写快照 + 返回一行可读日志。未知字段原样保留在 raw_events。"""
    if event == "GROUP_BOT_PERMISSION_CHANGE":
        changes = data.get("changes") or []
        text = " ".join(
            f"{PERM_LABELS.get(c.get('permission'), c.get('permission'))}={'开' if c.get('enabled') else '关'}"
            for c in changes) or "-"
        if group_openid:
            state = group_state(store, group_openid)
            perms = list(state.get("admin_permissions") or [])
            for c in changes:
                hit = False
                for item in perms:
                    if item.get("permission") == c.get("permission"):
                        item["group_authorized"] = bool(c.get("enabled"))
                        hit = True
                if not hit:
                    perms.append({"permission": c.get("permission"),
                                  "group_authorized": bool(c.get("enabled"))})
            merge_group_state(store, group_openid, admin_permissions=perms,
                              perm_changed_by=data.get("op_member_openid") or "")
        return f"[权限变更] 群={group_openid} {text}"

    if event == "GROUP_MEMBER_ROLE_CHANGE":
        role = data.get("member_role") or ""
        prev = data.get("previous_member_role") or ""
        perms = data.get("admin_permissions") or []
        if group_openid:
            fields = {"member_role": role, "member_role_at": data.get("timestamp") or 0}
            if perms:
                fields["admin_permissions"] = perms
            merge_group_state(store, group_openid, **fields)
        snap = f" 权限快照 {_perm_summary(perms)}" if perms else ""
        return (f"[角色变更] 群={group_openid} 成员={data.get('member_openid') or '-'} "
                f"角色 {ROLE_LABELS.get(prev, prev or '-')}→{ROLE_LABELS.get(role, role or '-')}{snap}")

    if event == "GROUP_BOT_PROACTIVE_MSG_CHANGE":
        allow = bool(data.get("allow_proactive_msg"))
        if group_openid:
            merge_group_state(store, group_openid, allow_proactive_msg=allow)
        return (f"[主动消息] 群={group_openid} "
                f"{'允许' if allow else '关闭'}（原 {bool(data.get('previous_allow_proactive_msg'))}）")

    if event == "GROUP_BOT_RECV_SCOPE_CHANGE":
        scope = data.get("recv_msg_setting") or ""
        prev = data.get("previous_recv_msg_setting") or ""
        if group_openid:
            merge_group_state(store, group_openid, recv_msg_setting=scope)
        return (f"[消息范围] 群={group_openid} "
                f"{SCOPE_LABELS.get(prev, prev or '-')}→{SCOPE_LABELS.get(scope, scope or '-')}")

    return f"[群事件] {event} 群={group_openid}"
