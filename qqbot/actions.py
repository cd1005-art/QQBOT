"""群管理写操作与应用服务层（群操作 / 审批策略）。

这是面板、CLI 之外的统一"写操作"入口，收敛了三件事：
1. 守卫：dry_run 硬锁与 qqbot.allowed_groups 白名单在这里统一判断；
2. 编排：参数校验 → 调 OpenAPI → 写审计；
3. 返回：纯 dict，不依赖 HTTP。

规则引擎 / 审核引擎的执行路径（rules.py / moderation.py）直接调用 QQOpenAPI，
不经过这里：它们自己的 dry_run 判定与去重在引擎内完成，避免重复审计口径。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from .api import CST, MAX_MUTE_MINUTES, ApiError, QQOpenAPI, rfc3339
from .config import Config
from .permissions import PermissionCache
from .store import Store


def _guard_dry_run(cfg: Config):
    if cfg.dry_run:
        raise PermissionError("dry_run 硬锁开启，写操作被拒绝。到「设置 → 安全」点「解除锁定」即可，无需改文件")


def _guard_group(cfg: Config, group: str):
    if not group:
        raise ValueError("缺少 group")
    if cfg.allowed_groups and group not in cfg.allowed_groups:
        raise PermissionError(f"群 {group} 不在 allowed_groups 白名单")


def guard_group_action(cfg: Config, group: str) -> None:
    """写操作的公共前置：dry_run 硬锁 + allowed_groups 白名单。

    与 run_group_action 的前两道守卫同源，供不走 run_group_action 的回滚路径
    （如面板处置回滚）复用，避免同一套规则在不同入口各自实现出现分歧。
    """
    _guard_dry_run(cfg)
    _guard_group(cfg, group)


_perm_caches: dict[int, PermissionCache] = {}


def _perm_cache(api: QQOpenAPI) -> PermissionCache:
    key = id(api)
    cache = _perm_caches.get(key)
    if cache is None:
        cache = PermissionCache(api)
        _perm_caches[key] = cache
    return cache


def run_group_action(cfg: Config, store: Store, api: QQOpenAPI,
                     name: str, p: dict, perm_cache: PermissionCache | None = None) -> dict:
    """单个群内的管理写操作。"""
    _guard_dry_run(cfg)
    g = p.get("group") or ""
    _guard_group(cfg, g)

    # 权限前置校验：有明确 bot_state 数据且未授权时，直接给出可读提示，不等平台报错
    cache = perm_cache or _perm_cache(api)
    from .ingest import group_state as _group_state
    denied = cache.check(g, name, snapshot=_group_state(store, g))
    if denied:
        raise PermissionError(denied)

    if name == "recall":
        mid = p.get("message_id") or ""
        if not mid:
            row = store.last_message(g)
            if not row:
                raise ValueError("该群没有可撤回消息")
            mid = row["message_id"]
        st, _ = api.recall_message(g, mid)
        store.mark_recalled(mid)
        store.log_action("recall", g, mid, "{}", True, f"HTTP {st}")
        return {"status": st, "message_id": mid}

    if name in ("mute", "unmute"):
        m = p.get("member") or ""
        if not m:
            raise ValueError("请填写成员编号")
        if name == "mute":
            minutes = int(p.get("minutes") or 60)
            if not 1 <= minutes <= MAX_MUTE_MINUTES:
                raise ValueError(f"minutes 取值 1~{MAX_MUTE_MINUTES}")
            st, _ = api.mute_member(g, m, minutes)
            mid = store.add_mute(g, m, minutes, source="manual")
            # 手工禁言也写处置记录并关联禁言行，否则成员无法对人工处罚申诉
            store.log_disposal(None, g, m, None, "mute", True,
                               f"管理员手工禁言 {minutes} 分钟 HTTP {st}", mute_id=mid)
            body = {"members": [{"op": "add", "member_openid": m,
                                 "mute_expire_at": rfc3339(datetime.now(CST) + timedelta(minutes=minutes))}]}
        else:
            st, _ = api.unmute_member(g, m)
            store.clear_mutes(g, m)
            body = {"members": [{"op": "del", "member_openid": m, "mute_expire_at": ""}]}
        store.log_action(name, g, m, json.dumps(body, ensure_ascii=False), True, f"HTTP {st}")
        return {"status": st}

    if name == "mute-all":
        enable = bool(p.get("enable"))
        st, _ = api.mute_all(g, enable)
        store.log_action("mute-all", g, None,
                         json.dumps({"global_rule": {"mode": "always" if enable else "none"}}),
                         True, f"HTTP {st}")
        return {"status": st, "enabled": enable}

    if name == "send":
        text = (p.get("text") or "").strip()
        if not text:
            raise ValueError("内容为空")
        try:
            st, data = api.send_message(g, text, p.get("message_id"))
        except ApiError as exc:
            if exc.code == 40034105:
                raise ValueError("该群未开启「允许机器人主动在群聊内发言」，"
                                 "请到手机 QQ 群设置里打开后再试") from None
            raise
        store.log_action("send", g, None, json.dumps({"content": text}, ensure_ascii=False),
                         True, f"HTTP {st}")
        return {"status": st, "id": data.get("id")}

    if name == "at-all":
        text = (p.get("text") or "").strip()
        content = f"{cfg.at_all_template} {text}".strip()
        try:
            st, data = api.send_message(g, content)
        except ApiError as exc:
            if exc.code == 40034105:
                raise ValueError("该群未开启「允许机器人主动在群聊内发言」，请先到群设置打开") from None
            if exc.code == 40034142:
                raise ValueError("该群今日 @全体成员 配额已用完（每群每天 1 次），明天再试") from None
            raise
        store.log_action("at-all", g, None, json.dumps({"content": content}, ensure_ascii=False),
                         True, f"HTTP {st}")
        return {"status": st, "id": data.get("id")}

    if name == "approve":
        m = p.get("member") or ""
        act = p.get("op") or "approve"
        if not m:
            raise ValueError("请填写成员编号")
        if act not in ("approve", "decline"):
            raise ValueError("op 只能是 approve 或 decline")
        join_request_id = p.get("join_request_id") or None
        reject_reason = (p.get("reject_reason") or "").strip() or None
        add_black = bool(p.get("add_to_blacklist"))
        st, _ = api.approval_join(g, m, act, join_request_id=join_request_id,
                                  reject_reason=reject_reason, add_to_blacklist=add_black)
        store.log_action("approve", g, m,
                         json.dumps({"op": act, "reason": reject_reason or "",
                                     "blacklist": add_black}, ensure_ascii=False),
                         True, f"HTTP {st}")
        return {"status": st}

    if name == "kick":
        members = p.get("members") or ([p["member"]] if p.get("member") else [])
        members = [str(x).strip() for x in members if str(x).strip()]
        if not members:
            raise ValueError("请填写成员编号")
        st, data = api.kick_members(g, members, bool(p.get("blacklist")))
        store.log_action("kick", g, ",".join(members),
                         json.dumps({"blacklist": bool(p.get("blacklist"))}),
                         True, f"HTTP {st}")
        return {"status": st, "data": data}

    if name in ("blacklist-add", "blacklist-del"):
        raw = p.get("members") or p.get("member") or []
        if isinstance(raw, str):
            raw = re.split(r"[\s,，;；]+", raw)
        members = [str(m).strip() for m in raw if str(m).strip()]
        if not members:
            raise ValueError("请填写成员编号")
        if len(members) > 20:
            raise ValueError("单次最多 20 个成员")
        op = "add" if name == "blacklist-add" else "del"
        st, data = api.update_member_blacklist(g, op, members)
        store.log_action(name, g, ",".join(members),
                         json.dumps({"op": op, "member_openids": members}, ensure_ascii=False),
                         True, f"HTTP {st}")
        return {"status": st, "data": data}

    raise ValueError(f"未知操作 {name}")


def run_strategy_action(cfg: Config, store: Store, api: QQOpenAPI,
                        name: str, p: dict) -> dict:
    """入群自动审批策略写操作（全局配置，不绑定单个群，因此不走 allowed_groups）。"""
    _guard_dry_run(cfg)

    if name == "create":
        groups = [str(x).strip() for x in (p.get("group_openids") or []) if str(x).strip()]
        gids = [str(x).strip() for x in (p.get("group_ids") or []) if str(x).strip()]
        if bool(groups) == bool(gids):
            raise ValueError("group_openids 与 group_ids 必须二选一")
        if len(groups) > 100 or len(gids) > 100:
            raise ValueError("关联群最多 100 个")
        body: dict = {"is_enable": "on" if p.get("is_enable", True) else "off"}
        if groups:
            body["group_openids"] = groups
        else:
            body["group_ids"] = gids
        if p.get("expire_at"):
            body["expire_at"] = str(p["expire_at"]).strip()
        if p.get("remark"):
            body["remark"] = str(p["remark"]).strip()[:255]
        st, data = api.create_join_strategy(body)
        store.log_action("strategy-create", None, None,
                         json.dumps(body, ensure_ascii=False), True, f"HTTP {st}")
        return data or {}

    sid = str(p.get("strategy_id") or "").strip()
    if not sid:
        raise ValueError("缺少 strategy_id")

    if name == "update":
        patch: dict = {}
        if p.get("is_enable") is not None:
            patch["is_enable"] = "on" if p.get("is_enable") else "off"
        if p.get("expire_at"):
            patch["expire_at"] = str(p["expire_at"]).strip()
        if p.get("remark") is not None:
            patch["remark"] = str(p["remark"]).strip()[:255]
        ga = p.get("group_action")
        if isinstance(ga, dict) and ga.get("op") in ("add", "del"):
            groups = [str(x).strip() for x in (ga.get("group_openids") or []) if str(x).strip()]
            gids = [str(x).strip() for x in (ga.get("group_ids") or []) if str(x).strip()]
            if bool(groups) == bool(gids):
                raise ValueError("group_action 的 group_openids 与 group_ids 必须二选一")
            patch["group_action"] = ({"op": ga["op"], "group_openids": groups} if groups
                                     else {"op": ga["op"], "group_ids": gids})
        if not patch:
            raise ValueError("没有可修改的字段")
        st, data = api.update_join_strategy(sid, patch)
        store.log_action("strategy-update", None, sid,
                         json.dumps({"strategy_id": sid, **patch}, ensure_ascii=False),
                         True, f"HTTP {st}")
        return data or {}

    if name == "delete":
        st, data = api.delete_join_strategy(sid)
        store.log_action("strategy-delete", None, sid, "{}", True, f"HTTP {st}")
        return data or {}

    if name == "execute":
        st, data = api.execute_join_strategy(sid)
        store.log_action("strategy-execute", None, sid, "{}", True, f"HTTP {st}")
        return data or {}

    if name == "whitelist":
        op = p.get("op") or "add"
        raw = p.get("whitelist_users") or p.get("users") or []
        if isinstance(raw, str):
            raw = re.split(r"[\s,，;；]+", raw)
        users = [str(u).strip() for u in raw if str(u).strip()]
        if not users:
            raise ValueError("白名单号码不能为空")
        if len(users) > 10000:
            raise ValueError("单次最多 10000 个号码")
        st, data = api.update_strategy_whitelist(sid, op, users)
        store.log_action("strategy-whitelist", None, sid,
                         json.dumps({"op": op, "count": len(users)}, ensure_ascii=False),
                         True, f"HTTP {st}")
        return data or {}

    raise ValueError(f"未知策略操作 {name}")
