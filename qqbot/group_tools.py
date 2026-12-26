"""自然语言群管工具：群主/管理员 @机器人 用日常语言指挥群管操作。

协议：模型被要求只输出一行 JSON：
    {"tool":"mute|unmute|recall|warn","target":"昵称或 @openid（可空）","minutes":10,"reason":"原因"}
解析与执行都在本地完成，权限、dry_run、白名单、审计全部复用现有守卫：
    mute / unmute / recall → actions.run_group_action
    warn                   → warnings.WarningService.warn（累计阈值自动禁言/移出）
仅群主/管理员（事件 author.member_role 为 owner/admin）可触发；普通成员请求不会执行。
"""

from __future__ import annotations

import json
import re

from .actions import run_group_action
from .api import ApiError, QQOpenAPI
from .config import Config
from .store import Store
from .warnings import WarningService

TOOL_NAMES = ("mute", "unmute", "recall", "warn")
MENTION_RE = re.compile(r"<@!?([A-Za-z0-9_\-]{6,})>")
OPENID_RE = re.compile(r"^[A-Za-z0-9_\-]{16,}$")

TOOL_SYSTEM_PROMPT = (
    "【群管指令】你是群管理助手。只有当对方（群主/管理员）明确要求执行群管操作（禁言、解禁、撤回消息、警告成员）时，"
    "你只输出一行 JSON，不要输出其他任何文字：\n"
    '{"tool":"mute|unmute|recall|warn","target":"被操作成员的昵称或 @openid，可空","minutes":10,"reason":"原因"}\n'
    "规则：mute 需给 minutes（1~43200）；unmute 解禁；recall 撤回该成员最近一条消息（target 为空则撤回群里最近一条）；"
    "warn 记一次警告（累计达阈值会自动禁言/移出）。普通聊天、提问、玩笑不要输出这个 JSON，正常回答即可。\n"
    "如果对方没有权限或只是问你能做什么，用自然语言说明即可，不要输出 JSON。"
)


def parse_tool_call(text: str) -> dict | None:
    """从模型回复中解析群管工具调用；不是合法工具调用返回 None。"""
    if not text or "tool" not in text:
        return None
    txt = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", txt, re.S)
    if m:
        txt = m.group(1).strip()
    if not txt.startswith("{"):
        i, j = txt.find("{"), txt.rfind("}")
        if i < 0 or j <= i:
            return None
        txt = txt[i:j + 1]
    try:
        data = json.loads(txt)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    tool = str(data.get("tool") or "").strip().lower()
    if tool not in TOOL_NAMES:
        return None
    try:
        minutes = int(data.get("minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0
    return {
        "tool": tool,
        "target": str(data.get("target") or "").strip()[:64],
        "minutes": minutes,
        "reason": str(data.get("reason") or "").strip()[:120],
    }


def resolve_target(store: Store, group: str, target: str, raw_content: str = "",
                   bot_ids: set[str] | None = None) -> str:
    """定位被操作成员：原始消息中的 <@!openid> 优先，其次 target 为 openid，再按昵称精确匹配（唯一）。"""
    bots = bot_ids or set()
    for oid in MENTION_RE.findall(raw_content or ""):
        if oid not in bots:
            return oid
    t = (target or "").strip().lstrip("@")
    if not t:
        return ""
    if OPENID_RE.match(t):
        return t
    rows = store.find_members_by_nickname(group, t)
    if len(rows) == 1:
        return rows[0]["member_openid"]
    return ""


def _who(store: Store, group: str, openid: str) -> str:
    nick = ""
    try:
        nick = store.member_nickname(group, openid)
    except Exception:
        pass
    return f"{nick}（{openid[-6:]}）" if nick else f"成员 {openid[-6:]}"


def execute_tool(cfg: Config, store: Store, api: QQOpenAPI, group: str, actor: str,
                 role: str, admin_message_id: str, call: dict, data: dict | None = None,
                 warnings: WarningService | None = None) -> dict:
    """执行解析出的群管工具调用；返回 {ok, action, target, reply}。"""
    tool = call.get("tool") or ""
    target_text = call.get("target") or ""
    data = data or {}
    role_l = (role or "").lower()
    if role_l not in ("admin", "owner"):
        return {"ok": False, "action": tool, "target": "",
                "reply": "只有群主或管理员可以使用群管指令。"}
    if not group:
        return {"ok": False, "action": tool, "target": "", "reply": "群管指令只能在群聊中使用。"}
    bot_ids = {str(m.get("id")) for m in (data.get("mentions") or [])
               if isinstance(m, dict) and m.get("bot") and m.get("id")}
    raw = data.get("content") or data.get("_clean") or ""
    target = resolve_target(store, group, target_text, raw, bot_ids)
    payload = json.dumps({"tool": tool, "target": target_text, "target_openid": target,
                          "minutes": call.get("minutes"), "reason": call.get("reason"),
                          "actor": actor}, ensure_ascii=False)

    ok, reply = False, ""
    try:
        if tool == "mute":
            if not target:
                raise ValueError("没找到要禁言的成员，请 @对方 或使用对方昵称")
            minutes = int(call.get("minutes") or 0)
            if not 1 <= minutes <= 43200:
                raise ValueError("禁言时长需在 1~43200 分钟之间")
            run_group_action(cfg, store, api, "mute",
                             {"group": group, "member": target, "minutes": minutes})
            ok, reply = True, f"已禁言 {_who(store, group, target)} {minutes} 分钟。"
        elif tool == "unmute":
            if not target:
                raise ValueError("没找到要解禁的成员，请 @对方 或使用对方昵称")
            run_group_action(cfg, store, api, "unmute", {"group": group, "member": target})
            ok, reply = True, f"已解除 {_who(store, group, target)} 的禁言。"
        elif tool == "recall":
            mid = ""
            if target:
                row = store.latest_message_by_member(group, target)
                if not row:
                    raise ValueError(f"没有找到 {_who(store, group, target)} 最近的消息")
                mid = row["message_id"]
            p = {"group": group, "message_id": mid} if mid else {"group": group}
            run_group_action(cfg, store, api, "recall", p)
            ok, reply = True, ("已撤回该成员最近一条消息。" if target else "已撤回群里最近一条消息。")
        elif tool == "warn":
            if not target:
                raise ValueError("没找到要警告的成员，请 @对方 或使用对方昵称")
            svc = warnings or WarningService(cfg, store, api)
            res = svc.warn(group, target, call.get("reason") or "管理员警告",
                           source="manual", created_by=actor)
            ok = True
            reply = f"已警告 {_who(store, group, target)}（近期第 {res['count']} 次）。"
            if res.get("escalations"):
                reply += " 阶梯处罚：" + "；".join(res["escalations"])
        else:
            raise ValueError(f"不支持的操作 {tool}")
    except PermissionError as exc:
        reply = f"执行失败：{exc}"
    except ValueError as exc:
        reply = f"执行失败：{exc}"
    except ApiError as exc:
        reply = f"执行失败：平台返回 {exc.code} {exc.message}"
    store.log_action("llm-tool", group, target or actor, payload, ok, reply[:180])
    return {"ok": ok, "action": tool, "target": target, "reply": reply}
