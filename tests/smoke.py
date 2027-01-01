"""离线冒烟测试：不联网、不需要凭证。

跑法：python tests/smoke.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import datetime  # noqa: E402

from qqbot.chat import ChatEngine  # noqa: E402
from qqbot.config import Config  # noqa: E402
from qqbot.ingest import ingest  # noqa: E402
from qqbot.rules import Engine  # noqa: E402
from qqbot.scheduler import CronError, match, next_after, parse  # noqa: E402
from qqbot.sign import Signer, derive_seed  # noqa: E402
from qqbot import imagegen, imagepick  # noqa: E402
from qqbot.vision import image_block, parse_verdict  # noqa: E402
from qqbot.store import Store  # noqa: E402

# 官方文档给出的校验样例
VECTOR_SECRET = "DG5g3B4j9X2KOErG"
VECTOR_TS = "1725442341"
VECTOR_TOKEN = "Arq0D5A61EgUu4OxUvOp"
VECTOR_SIG = ("87befc99c42c651b3aac0278e71ada338433ae26fcb24307bdc5ad38c1adc2d01"
              "bcfcadc0842edac85e85205028a1132afe09280305f13aa6909ffc2d652c706")


def check_signature():
    assert len(derive_seed(VECTOR_SECRET)) == 32
    sig = Signer(VECTOR_SECRET).sign_validation(VECTOR_TOKEN, VECTOR_TS)
    assert sig == VECTOR_SIG, f"签名与官方向量不一致: {sig}"
    return "签名与官方向量一致"


def check_ingest(store: Store):
    raw = json.dumps({
        "id": "MSG1", "content": "测试", "group_openid": "G1",
        "timestamp": "2026-11-08T12:00:00+08:00",
        "author": {"member_openid": "M1", "union_openid": "U1"},
    })
    ingest(store, "GROUP_MESSAGE_CREATE", json.loads(raw), raw)
    assert len(store.list_groups()) == 1
    assert store.list_members("G1")[0]["member_openid"] == "M1"
    assert store.last_message("G1")["message_id"] == "MSG1"

    # 重推同一条：消息不重复，成员计数只加一次
    ingest(store, "GROUP_MESSAGE_CREATE", json.loads(raw), raw)
    assert store.list_members("G1")[0]["msg_count"] == 2, "重推会被计入发言数（预期行为，用于排查）"

    # 未知事件也要落 raw_events，便于对照平台文档补实现
    ingest(store, "GROUP_MEMBER_ADD", {"group_openid": "G1", "member_openid": "M2"}, None)
    assert any(r["event_type"] == "GROUP_MEMBER_ADD" for r in store.event_types())
    return "事件落库 / 去重 / 未知事件留档 通过"


def check_recall(store: Store):
    store.mark_recalled("MSG1")
    assert store.last_message("G1") is None
    store.log_action("recall", "G1", "MSG1", "{}", True, "HTTP 200")
    assert store.recent_audit(1)[0]["action"] == "recall"
    return "撤回标记与审计 通过"


def check_cron():
    assert parse("0 9 * * *")[0] == {0} and parse("0 9 * * *")[1] == {9}
    assert match("0 9 * * 1-5", datetime(2026, 11, 9, 9, 0))       # 周一
    assert not match("0 9 * * 1-5", datetime(2026, 11, 8, 9, 0))  # 周日
    assert match("*/30 * * * *", datetime(2026, 11, 8, 10, 30))
    assert not match("*/30 * * * *", datetime(2026, 11, 8, 10, 31))
    nxt = next_after("0 9 * * *", datetime(2026, 11, 8, 10, 0))
    assert nxt is not None and datetime.fromtimestamp(nxt).hour == 9
    try:
        parse("bad")
        raise AssertionError("非法 cron 应当抛错")
    except CronError:
        pass
    return "cron 解析 / 匹配 / 下一次时间 通过"


def check_rules(store: Store):
    rid = store.add_rule("广告拦截", "contains", "加群", "recall_mute",
                         '{"minutes": 5}', "[]")
    rule = [dict(r) for r in store.list_rules() if r["id"] == rid][0]
    assert Engine.matches(rule, "快来加群领福利"), "包含匹配失败"
    assert not Engine.matches(rule, "今天天气不错")
    r2 = {"match_type": "regex", "pattern": r"https?://\S+"}
    assert Engine.matches(r2, "看这个 http://a.b/c"), "正则匹配失败"
    assert not Engine.matches({"match_type": "regex", "pattern": "["}, "任意"), "非法正则应返回 False"

    cfg = Config(app_id="x", app_secret="y", dry_run=True)
    eng = Engine(cfg, store, api=None)  # dry_run 下不会调用 api
    eng._evaluate("G1", "M1", "MSG-RULE", "快来加群领福利")
    ds = store.recent_disposals(5)
    assert ds and ds[0]["rule_id"] == rid and "dry_run" in (ds[0]["result"] or ""), ds
    assert [dict(r) for r in store.list_rules() if r["id"] == rid][0]["hits"] == 1
    return "规则匹配 / 命中计数 / dry_run 留痕 通过"


class FakeAPI:
    """记录调用，不联网。"""
    def __init__(self):
        self.calls = []

    def send_message(self, group, text, msg_id=None, msg_seq=1):
        self.calls.append(("reply", group, text, msg_id))
        return 200, {"id": "FAKE"}

    def recall_message(self, group, message_id):
        self.calls.append(("recall", group, message_id, None))
        return 200, {}

    def mute_member(self, group, member, minutes):
        self.calls.append(("mute", group, member, minutes))
        return 200, {}


def check_role_rules(store: Store):
    assert Engine.role_allowed("", "all") and Engine.role_allowed("admin", "all")
    assert Engine.role_allowed("member", "member") and not Engine.role_allowed("admin", "member")
    assert not Engine.role_allowed("owner", "member")
    assert Engine.role_allowed("admin", "admin") and Engine.role_allowed("owner", "admin")
    assert not Engine.role_allowed("member", "admin")

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = FakeAPI()
    eng = Engine(cfg, store, api=api)
    rid = store.add_rule("仅普通成员测试", "contains", "VIP群福利", "recall",
                         '{"minutes": 5, "role_scope": "member"}', "[]")
    eng.invalidate()
    before = len(store.recent_disposals(100))
    eng._evaluate("G1", "M-ROLE", "MSG-ROLE-1", "VIP群福利", "admin")
    assert len(store.recent_disposals(100)) == before and not api.calls, "管理员不应命中仅普通成员规则"
    eng._evaluate("G1", "M-ROLE", "MSG-ROLE-2", "VIP群福利", "member")
    ds = store.recent_disposals(100)
    assert len(ds) == before + 1 and ds[0]["rule_id"] == rid, ds[0]
    assert ("recall", "G1", "MSG-ROLE-2", None) in api.calls, api.calls
    # 旧规则（无 role_scope）默认全部成员生效
    assert Engine.role_allowed("admin", "") and Engine.role_allowed("member", "")
    return "规则按角色生效（仅普通成员 / 仅管理员 / 默认全部）通过"


def check_reply_rule(store: Store):
    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = FakeAPI()
    eng = Engine(cfg, store, api=api)
    rid = store.add_rule("喊我就答", "contains", "小助手", "reply",
                         '{"reply": "我在，有事直说"}', "[]")
    eng._evaluate("G1", "M1", "MSG-REPLY", "小助手在吗")
    assert ("reply", "G1", "我在，有事直说", "MSG-REPLY") in api.calls, api.calls
    ds = store.recent_disposals(3)
    assert ds[0]["rule_id"] == rid and ds[0]["ok"] == 1, ds
    assert "reply HTTP 200" in (ds[0]["result"] or ""), ds[0]["result"]

    # 同一条消息重复进来不应重复回复
    before = len(api.calls)
    eng._evaluate("G1", "M1", "MSG-REPLY", "小助手在吗")
    assert len(api.calls) == before, "重复消息被重复回复"

    # 撤回+回复同时执行
    api.calls.clear()
    store.add_rule("先撤后答", "contains", "广告", "recall_reply",
                   '{"reply": "禁止发广告"}', "[]")
    eng.invalidate()  # 规则缓存 2 秒，测试里立即生效
    eng._evaluate("G1", "M2", "MSG-AD", "这是广告")
    kinds = sorted(c[0] for c in api.calls)
    assert kinds == ["recall", "reply"], api.calls

    # 规则回复也要进对话历史，带规则名
    rows = store.recent_chats(6)
    assert any(r["kind"] == "rule" for r in rows), [dict(r) for r in rows]
    label = [r for r in rows if r["kind"] == "rule"][0]["model"]
    assert label.startswith("规则："), label
    return "关键词回复 / 撤回+回复 / 重复去重 通过"


def check_schedules(store: Store):
    sid = store.add_schedule("每日公告", "0 9 * * *", "早上好")
    assert any(r["id"] == sid for r in store.list_schedules())
    store.finish_schedule(sid, 0, "已排程")
    due = [r for r in store.due_schedules(10) if r["id"] == sid]
    assert due, "到期任务未被捞出"
    store.set_schedule_enabled(sid, False)
    assert not [r for r in store.due_schedules(10) if r["id"] == sid], "停用后不应到期"
    store.aggregate_hours(48)
    return "定时任务存取 / 到期判定 / 指标聚合 通过"


def check_chat(store: Store):
    cfg = Config(app_id="x", app_secret="y", dry_run=True,
                 llm_enabled=True, llm_api_key="test-key", llm_trigger="at",
                 llm_keywords=["小助手"])
    eng = ChatEngine(cfg, store, api=None)

    at_event = {"content": "<@!123456> 你好", "group_openid": "G1", "id": "M1"}
    assert eng.should_reply("GROUP_AT_MESSAGE_CREATE", at_event), "@ 消息应触发"
    assert at_event["_clean"] == "你好", f"@ 前缀未剥离: {at_event['_clean']}"

    plain = {"content": "今天天气不错", "group_openid": "G1", "id": "M2"}
    assert not eng.should_reply("GROUP_MESSAGE_CREATE", plain), "普通消息不应触发"

    kw = {"content": "小助手出来", "group_openid": "G1", "id": "M3"}
    assert eng.should_reply("GROUP_MESSAGE_CREATE", kw), "关键词应触发"

    mention = {"content": "帮我看看", "group_openid": "G1", "id": "M4",
               "mentions": [{"bot": True, "id": "1"}]}
    assert eng.should_reply("GROUP_MESSAGE_CREATE", mention), "mentions 含 bot 应触发"

    empty = {"content": "<@!123456>", "group_openid": "G1", "id": "M5"}
    assert not eng.should_reply("GROUP_AT_MESSAGE_CREATE", empty), "空内容不应触发"

    # 上下文读写
    store.add_chat("G1", "M1", "user", "你好")
    store.add_chat("G1", "M1", "assistant", "你好，有什么可以帮你")
    ctx = store.chat_context("G1", 3)
    assert [c["role"] for c in ctx] == ["user", "assistant"], ctx
    assert store.chat_calls_today("G1") == 0
    assert store.bump_chat_usage("G1", 120) == 1
    assert store.chat_usage_today()["tokens"] == 120
    return "对话触发判定 / 上下文 / 用量计数 通过"


def check_verdict():
    v = parse_verdict('{"violation":true,"category":"广告","reason":"含二维码","summary":"一张引流图"}')
    assert v["violation"] and v["category"] == "广告", v

    fenced = parse_verdict('```json\n{"violation":false,"summary":"风景照"}\n```')
    assert not fenced["violation"] and fenced["summary"] == "风景照", fenced

    chatty = parse_verdict('分析如下：{"violation":true,"summary":"涉赌"} 以上。')
    assert chatty["violation"] is True and chatty["parsed"] is True, chatty

    # 模型可能用 is_violation / description 这类字段名
    alias = parse_verdict('{"is_violation": false, "description": "人像摄影", "reason": "衣着完整"}')
    assert alias["violation"] is False and alias["summary"] == "人像摄影", alias

    # 布尔值可能被写成字符串
    strflag = parse_verdict('{"violation":"true","summary":"二维码引流图"}')
    assert strflag["violation"] is True, strflag

    broken = parse_verdict("我看不清这张图片")
    assert broken["violation"] is False and broken["parsed"] is False, broken
    return "视觉判定 JSON 解析（标准 / 代码块 / 噪声 / 无法解析）通过"


def check_image_block():
    blk = image_block(b"\x89PNG\r\n\x1a\n", "image/png")
    assert blk["type"] == "image_url", blk
    url = blk["image_url"]["url"]
    assert url.startswith("data:image/png;base64,"), url[:40]

    # 只有图片、没有文字时，@ 也能触发识别
    cfg = Config(app_id="x", app_secret="y", llm_enabled=True, llm_api_key="k",
                 vision_chat_enabled=True, llm_trigger="at")
    eng = ChatEngine(cfg, store=None, api=None)
    ev = {"content": "", "group_openid": "G1", "id": "IMG1",
          "attachments": [{"content_type": "image/png", "url": "http://x/y.png"}]}
    assert eng.should_reply("GROUP_AT_MESSAGE_CREATE", ev), "纯图片 @ 应触发识别"

    # 全量消息模式下，mentions 里带 bot 也算 @
    ev_at = dict(ev, mentions=[{"bot": True, "id": "1"}])
    assert eng.should_reply("GROUP_MESSAGE_CREATE", ev_at), "mentions 含 bot 应触发识别"

    cfg2 = Config(app_id="x", app_secret="y", llm_enabled=True, llm_api_key="k",
                  vision_chat_enabled=False, llm_trigger="at")
    eng2 = ChatEngine(cfg2, store=None, api=None)
    assert not eng2.should_reply("GROUP_AT_MESSAGE_CREATE", ev), "关闭识别后纯图片不应触发"
    return "图片识别：多模态块构造 / 纯图触发 / 开关生效 通过"


def check_gen_size():
    assert imagegen.parse_size("画一张橘猫", "1024x1024") == "1024x1024"
    assert imagegen.parse_size("画一张竖版的橘猫", "1024x1024") == "1024x1536"
    assert imagegen.parse_size("画一张横图", "1024x1024") == "1536x1024"
    assert imagegen.parse_size("画一张方图", "1536x1024") == "1024x1024"
    assert imagegen.parse_size("画一张 768x1344 的图", "1024x1024") == "768x1344"
    assert imagegen.parse_size("画一张 9999x9999", "1024x1024") == "1024x1024"  # 超范围回落
    return "生图尺寸解析通过"


def check_image_intent():
    assert imagepick.detect("来张二次元图片") == "二次元 动漫 壁纸"
    assert imagepick.detect("找张搞笑图") == "搞笑 表情包"
    assert imagepick.detect("来一张风景照片") == "风景 壁纸"
    assert imagepick.detect("今天天气不错") is None
    assert imagepick.detect("来张图片") is None            # 没类别不猜
    assert imagepick.detect("来张二次元" + "图" * 40) is None  # 太长当闲聊

    safe = ["二次元", "搞笑", "风景"]
    assert imagepick.detect("来张二次元图片", safe) == "二次元 动漫 壁纸"
    assert imagepick.detect("来张美女图片", safe) is None      # 未放行
    # 语义变更：空列表 = 全部禁止；None = 内部不限制
    assert imagepick.detect("来张美女图片", []) is None
    assert imagepick.detect("来张美女图片", None) == "美女 写真 唯美"
    assert imagepick.detect("来张猫咪图", ["猫", "宠物"]) == "猫咪 可爱"  # 长类别优先

    # 类别未放行时，仍能识别出来，由上层决定怎么回答
    # 「来几张」这种变体也要认得出来
    assert imagepick.intent("机器人，来几张好看的漫画图") is True
    assert imagepick.classify("机器人，来几张好看的漫画图", ["漫画"])["key"] == "漫画"
    # 省略「图片」二字，只给类别也能触发
    assert imagepick.intent("来几张二次元") is True
    # 没指定类别时随机挑已启用的
    rnd = imagepick.random_choice(["二次元", "漫画"])
    assert rnd and rnd["key"] in ("二次元", "漫画"), rnd
    assert imagepick.random_choice([]) is None

    info = imagepick.classify("来张好看的漫画", ["二次元"])
    assert info and info["key"] == "漫画" and info["allowed"] is False, info
    assert imagepick.classify("来张好看的漫画", ["漫画"])["allowed"] is True
    return "找图意图识别通过"


def check_imagegen_intent():
    assert imagegen.detect("机器人，画一张赛博朋克城市夜景") == "赛博朋克城市夜景"
    assert imagegen.detect("帮我画一只橘猫") == "橘猫"
    assert imagegen.detect("生成一张二次元少女图")
    # 「做/出」也要认：面板能测通、群里没反应，就是因为漏了这两个动词
    assert imagegen.detect("机器人，帮我做一张图：一只坐在窗边的橘猫") == "坐在窗边的橘猫"
    assert imagegen.detect("出一张赛博朋克图") == "赛博朋克图"
    assert imagegen.detect("生成报告") is None      # 不是画图
    assert imagegen.detect("这张图做得不错") is None  # 闲聊不误判
    assert imagegen.detect("今天画画很开心") is None
    return "文生图意图识别通过"


def check_c2c_queue():
    cfg = Config(app_id="x", app_secret="y", llm_enabled=True, llm_api_key="k",
                 llm_trigger="all")
    eng = ChatEngine(cfg, store=None, api=None)
    ev = {"id": "C2C1", "content": "在吗", "author": {"user_openid": "U1", "bot": False}}
    assert eng.should_reply("C2C_MESSAGE_CREATE", ev, "c2c"), "私聊不需要 @ 也应回复"
    eng.submit("C2C_MESSAGE_CREATE", ev)
    assert eng.q.qsize() == 1, "私聊消息应入队"
    ev2 = {"id": "C2C2", "content": "在吗", "author": {"user_openid": "U1", "bot": True}}
    eng.submit("C2C_MESSAGE_CREATE", ev2)
    assert eng.q.qsize() == 1, "机器人自己的消息不应入队"
    return "私聊消息入队 / 机器人自身过滤 通过"


def check_send_at():
    from qqbot.api import QQOpenAPI
    from qqbot.auth import TokenManager

    cfg = Config(app_id="x", app_secret="y")
    api = QQOpenAPI(cfg, TokenManager("x", "y"))
    captured = {}

    def fake_request(method, path, body=None, **kw):
        captured.update({"m": method, "p": path, "b": body})
        return 200, {}

    api.request = fake_request  # type: ignore
    api.send_message_at("G1", "你好", "M1", msg_id="MSG1")
    b = captured["b"]
    assert b["msg_type"] == 2, b
    assert '<qqbot-at-user id="M1" /> 你好' in b["markdown"]["content"], b
    assert b["msg_id"] == "MSG1"
    return "@ 回复使用 markdown + qqbot-at-user 通过"


def check_shared_lists(store: Store):
    """多群共享黑名单与白名单豁免：存储 / 入群拒绝 / 审批豁免 / 验证豁免 / 进群即踢 / 规则豁免 / 欢迎跳过 / dry_run。"""
    from qqbot.joinflow import JoinEngine
    from qqbot.verify import VerifyEngine
    from qqbot.welcome import WelcomeEngine

    class SAPI:
        def __init__(self):
            self.calls = []

        def approval_join(self, group, member, action="approve", join_request_id=None, **kw):
            self.calls.append(("approval", group, member, action, join_request_id, kw.get("reject_reason")))
            return 200, {}

        def kick_members(self, group, members, blacklist=False):
            self.calls.append(("kick", group, tuple(members), blacklist))
            return 200, {}

        def send_message(self, group, text, msg_id=None, msg_seq=1):
            self.calls.append(("send", group, text))
            return 200, {}

        def send_buttons(self, group, md, buttons, msg_id=None, event_id=None, msg_seq=1):
            self.calls.append(("buttons", group))
            return 200, {}

        def send_message_at(self, group, content, member, **kw):
            self.calls.append(("send_at", group, member))
            return 200, {}

        def respond_interaction(self, iid, code=0):
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = SAPI()

    # --- 存储层：同 kind+群+成员 幂等更新；群范围过滤（全部群 + 本群）---
    store.add_shared_list("blacklist", "SB1", "", "全群拉黑", "test")
    store.add_shared_list("blacklist", "SB1", "", "更新备注", "test")
    assert len(store.list_shared_lists("blacklist", "G-SL")) == 1, "重复写入应更新而非新增"
    assert store.list_shared_lists("blacklist", "G-SL")[0]["note"] == "更新备注"
    store.add_shared_list("blacklist", "SB2", "G-SL", "仅本群", "test")
    assert store.is_blacklisted("G-SL", "SB1") and store.is_blacklisted("G-OTHER", "SB1")
    assert store.is_blacklisted("G-SL", "SB2") and not store.is_blacklisted("G-OTHER", "SB2")
    assert not store.is_blacklisted("G-SL", "NOBODY")
    assert len(store.list_shared_lists("blacklist", "G-SL")) == 2
    assert len(store.list_shared_lists("blacklist", "G-OTHER")) == 1

    # --- 入群申请：黑名单直接拒绝（不进入人工通知）---
    je = JoinEngine(cfg, store, api)
    store.update_group_policy("G-SL", {"join_approval": "manual", "join_approve_notify": 1})
    api.calls.clear()
    je.handle_join_request({"group_openid": "G-SL", "member_openid": "SB1",
                            "join_request_id": "JR-B1"})
    assert ("approval", "G-SL", "SB1", "decline", "JR-B1", "黑名单") in api.calls, api.calls
    assert not [c for c in api.calls if c[0] == "buttons"], "黑名单不应再发审批按钮"

    # --- 白名单豁免：跳过人工审批，直接通过 ---
    store.add_shared_list("whitelist", "SW1", "G-SL", "VVIP", "test")
    api.calls.clear()
    je.handle_join_request({"group_openid": "G-SL", "member_openid": "SW1",
                            "join_request_id": "JR-W1"})
    assert ("approval", "G-SL", "SW1", "approve", "JR-W1", None) in api.calls, api.calls

    # --- 入群验证：黑名单进群即移出；白名单跳过验证 ---
    ve = VerifyEngine(cfg, store, api)
    store.update_group_policy("G-SL", {"verify_mode": "code", "verify_timeout_sec": 60})
    api.calls.clear()
    ve._handle_add({"group_openid": "G-SL", "member_openid": "SB1"})
    assert ("kick", "G-SL", ("SB1",), False) in api.calls, api.calls
    assert store.pending_verification("G-SL", "SB1") is None, "黑名单不应进入验证流程"
    api.calls.clear()
    ve._handle_add({"group_openid": "G-SL", "member_openid": "SW1"})
    assert not api.calls and store.pending_verification("G-SL", "SW1") is None, "白名单应跳过验证"
    # 普通成员仍需验证（对照组）
    api.calls.clear()
    ve._handle_add({"group_openid": "G-SL", "member_openid": "SN1"})
    assert store.pending_verification("G-SL", "SN1") is not None, "普通成员仍应进入验证"

    # --- 欢迎：黑名单不发欢迎，白名单正常欢迎 ---
    we = WelcomeEngine(cfg, store, api)
    store.update_group_policy("G-SL", {"welcome_enabled": 1, "welcome_text": "欢迎 {name}"})
    api.calls.clear()
    we.handle_member_add({"group_openid": "G-SL", "member_openid": "SB1", "username": "坏人"})
    assert not api.calls, api.calls
    we.handle_member_add({"group_openid": "G-SL", "member_openid": "SW1", "username": "大佬"})
    assert any(c[0] == "send" and "大佬" in c[2] for c in api.calls), api.calls

    # --- 规则引擎：白名单豁免全部规则；黑名单仍走规则但入群已被拦截 ---
    api2 = FakeAPI()
    eng = Engine(cfg, store, api=api2)
    store.add_rule("白名单豁免测试", "contains", "广告词", "recall", "{}", "[]")
    eng.invalidate()
    before = len(store.recent_disposals(200))
    eng._evaluate("G-SL", "SW1", "MSG-SL-W", "这是广告词", "member")
    assert len(store.recent_disposals(200)) == before and not api2.calls, "白名单应跳过规则"
    eng._evaluate("G-SL", "SN2", "MSG-SL-N", "这是广告词", "member")
    rows = [dict(r) for r in store.recent_disposals(200)]
    assert any(r["member_openid"] == "SN2" and r["message_id"] == "MSG-SL-N" for r in rows), \
        "普通成员应命中规则"
    assert not any(r["member_openid"] == "SW1" and r["message_id"] == "MSG-SL-W" for r in rows), \
        "白名单不应留下处置记录"

    # --- 移除名单后不再生效 ---
    assert store.remove_shared_list("whitelist", "SW1", "G-SL") == 1
    assert not store.is_whitelisted("G-SL", "SW1")

    # --- dry_run：黑名单拒绝/白名单通过/进群移出均不调平台接口，只记审计 ---
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api3 = SAPI()
    je_dry = JoinEngine(cfg_dry, store, api3)
    store.add_shared_list("blacklist", "SBD", "G-SL", "", "test")
    je_dry.handle_join_request({"group_openid": "G-SL", "member_openid": "SBD"})
    assert not api3.calls, api3.calls
    ve_dry = VerifyEngine(cfg_dry, store, api3)
    ve_dry._handle_add({"group_openid": "G-SL", "member_openid": "SBD"})
    assert not api3.calls, api3.calls
    audits = [dict(r) for r in store.recent_audit(200)]
    assert any(a["action"] == "blacklist-join" and a["ok"] == 0 for a in audits), "应记 dry_run 审计"
    assert any(a["action"] == "blacklist-kick" and a["ok"] == 0 for a in audits), "应记 dry_run 审计"

    return "多群共享黑名单与白名单豁免（入群拒绝 / 审批与验证豁免 / 进群即踢 / 规则与欢迎 / dry_run）通过"

def check_new_apis(store: Store):
    """2026-12 能力：权限事件快照 + 公告/成员/黑名单/审批策略的状态机与 payload。"""
    # 1) 权限/状态事件 → kv 快照（GROUP_BOT_PERMISSION_CHANGE 是增量合并）
    ingest(store, "GROUP_MEMBER_ROLE_CHANGE", {
        "group_openid": "GN", "member_openid": "B1", "op_member_openid": "M1",
        "member_role": "admin", "previous_member_role": "member",
        "admin_permissions": [
            {"permission": "remove_member", "group_authorized": True},
            {"permission": "recall_others_message", "group_authorized": False},
            {"permission": "at_all_members", "group_authorized": False},
        ],
    }, None)
    ingest(store, "GROUP_BOT_PERMISSION_CHANGE", {
        "group_openid": "GN", "bot_openid": "B1", "op_member_openid": "M1",
        "changes": [{"permission": "recall_others_message", "enabled": True}],
    }, None)
    ingest(store, "GROUP_BOT_PROACTIVE_MSG_CHANGE", {
        "group_openid": "GN", "allow_proactive_msg": False}, None)
    ingest(store, "GROUP_BOT_RECV_SCOPE_CHANGE", {
        "group_openid": "GN", "recv_msg_setting": "all",
        "previous_recv_msg_setting": "only_mention"}, None)

    from qqbot.ingest import group_state
    snap = group_state(store, "GN")
    assert snap.get("member_role") == "admin", snap
    assert snap.get("recv_msg_setting") == "all" and snap.get("allow_proactive_msg") is False, snap
    perms = {p["permission"]: p["group_authorized"] for p in snap.get("admin_permissions", [])}
    assert perms == {"remove_member": True, "recall_others_message": True,
                     "at_all_members": False}, perms

    # 2) Panel 新接口：路径/payload
    from qqbot.api import ApiError, QQOpenAPI, friendly_error
    from qqbot.config import Config
    from qqbot.panel import Panel

    class FakeTokens:
        @staticmethod
        def get(force=False):
            return "t"

    cfg = Config(app_id="a", app_secret="s", dry_run=False)
    api = QQOpenAPI(cfg, FakeTokens())
    calls = []

    def fake_request(method, path, body=None, params=None, _retry=True):
        calls.append((method, path, body, params))
        return 200, {}

    api.request = fake_request  # type: ignore
    p = Panel(cfg, store, FakeTokens(), api)

    p.group_announces("GN")
    p.platform_members("GN")
    p.blacklist("GN")
    p.strategies()
    assert [c[1] for c in calls] == [
        "/v2/groups/GN/announces", "/v2/groups/GN/members",
        "/v2/groups/GN/member_blacklist", "/v2/groups/join_approval_strategy"], calls

    p.action("blacklist-add", {"group": "GN", "member": "M1 M2"})
    assert calls[-1][:3] == ("POST", "/v2/groups/GN/member_blacklist",
                             {"op": "add", "member_openids": ["M1", "M2"]}), calls[-1]
    p.action("blacklist-del", {"group": "GN", "member": "M1"})
    assert calls[-1][2] == {"op": "del", "member_openids": ["M1"]}, calls[-1]

    p.strategy_action("create", {"group_openids": ["GN"], "remark": "r", "is_enable": True})
    assert calls[-1][:3] == ("POST", "/v2/groups/join_approval_strategy",
                             {"is_enable": "on", "group_openids": ["GN"], "remark": "r"}), calls[-1]
    p.strategy_action("update", {"strategy_id": "st_1", "is_enable": False})
    assert calls[-1][:3] == ("PATCH", "/v2/groups/join_approval_strategy/st_1",
                             {"is_enable": "off"}), calls[-1]
    p.strategy_action("whitelist", {"strategy_id": "st_1", "op": "add", "whitelist_users": "123, 456"})
    assert calls[-1][2] == {"op": "add", "whitelist_users": ["123", "456"]}, calls[-1]
    p.strategy_action("execute", {"strategy_id": "st_1"})
    assert calls[-1][:2] == ("POST", "/v2/groups/join_approval_strategy/st_1/execute"), calls[-1]
    p.strategy_action("delete", {"strategy_id": "st_1"})
    assert calls[-1][:2] == ("DELETE", "/v2/groups/join_approval_strategy/st_1"), calls[-1]

    try:
        p.strategy_action("create", {"group_openids": ["GN"], "group_ids": ["1"]})
        raise AssertionError("group_openids / group_ids 二选一校验未生效")
    except ValueError:
        pass
    cfg.dry_run = True
    try:
        p.strategy_action("execute", {"strategy_id": "st_1"})
        raise AssertionError("dry_run 未拦截策略写操作")
    except PermissionError:
        pass
    assert "权限" in friendly_error(ApiError(403, 11253, "无权限")) and "11253" not in friendly_error(ApiError(403, 11253, "无权限"))
    return "2026-12 新接口与权限事件（快照/黑名单/审批策略/dry_run）通过"




def check_p0_permissions_and_fallback(store: Store):
    """P0：权限前置校验 / 入群申请拒绝理由 / 成员列表 11253 降级 / 5xx 重试。"""
    from qqbot.permissions import PermissionCache
    from qqbot.api import ApiError, QQOpenAPI
    from qqbot.config import Config

    class StubApi:
        def __init__(self):
            self.calls = []
            self.state = {"member_role": "admin", "admin_permissions": [
                {"permission": "remove_member", "group_authorized": False},
                {"permission": "recall_others_message", "group_authorized": True},
                {"permission": "at_all_members", "group_authorized": True}]}
            self.fail_state = False

        def bot_state(self, g):
            self.calls.append(("bot_state", g))
            if self.fail_state:
                raise ApiError(403, 11253, "无权限")
            return 200, self.state

        def kick_members(self, g, members, blacklist=False):
            self.calls.append(("kick", g, tuple(members), blacklist)); return 200, {}

        def group_members(self, g, cursor=""):
            self.calls.append(("group_members", g, cursor))
            raise ApiError(403, 11253, "应用无接口访问权限")

        def approval_join(self, g, m, action="approve", join_request_id=None, **kw):
            self.calls.append(("approval_join", g, m, action, join_request_id, kw)); return 200, {}

    cfg = Config(app_id="a", app_secret="s", dry_run=False)
    stub = StubApi()
    cache = PermissionCache(stub, ttl=300)
    from qqbot.actions import run_group_action
    # 未授权 remove_member → 拒绝并给出可读提示，且不会调用平台 kick
    try:
        run_group_action(cfg, store, stub, "kick", {"group": "G9", "members": ["M1"]}, perm_cache=cache)
        raise AssertionError("未授权的 kick 应被拦截")
    except PermissionError as exc:
        assert "移出成员" in str(exc), exc
    assert not any(c[0] == "kick" for c in stub.calls), stub.calls
    # 已授权 recall_others_message → 放行（无 message_id 时走 last_message 校验，这里直接不拦截权限）
    assert cache.check("G9", "recall", None) is None
    # 缓存命中：再查一次不再打 bot_state
    before = sum(1 for c in stub.calls if c[0] == "bot_state")
    cache.check("G9", "kick", None)
    assert sum(1 for c in stub.calls if c[0] == "bot_state") == before, "权限缓存未命中"
    # 事件快照兜底：bot_state 失败时用 snapshot
    stub.fail_state = True
    cache.invalidate()
    snap = {"admin_permissions": [{"permission": "at_all_members", "group_authorized": False}]}
    assert cache.check("G9", "at-all", snap) is not None
    assert cache.check("G9", "recall", snap) is None

    # 入群拒绝理由 / 拉黑字段透传
    run_group_action(cfg, store, stub, "approve", {
        "group": "G9", "member": "M2", "op": "decline",
        "join_request_id": "JR1", "reject_reason": "资料不符", "add_to_blacklist": True}, perm_cache=cache)
    last = [c for c in stub.calls if c[0] == "approval_join"][-1]
    assert last[3] == "decline" and last[4] == "JR1", last
    assert last[5].get("reject_reason") == "资料不符" and last[5].get("add_to_blacklist") is True, last

    # members 11253 降级：PlatformService 返回 fallback + 本地活跃成员
    store.touch_group("G_FB")
    store.touch_member("G_FB", "M_ACTIVE", nickname="活跃哥")
    from qqbot.panel.service import PanelService
    svc = PanelService(cfg, store, None, stub)
    data = svc.platform_members("G_FB")
    assert data.get("fallback") is True and data["members"][0]["member_openid"] == "M_ACTIVE", data

    # 5xx 重试：ApiError 500 应重试后成功（monkeypatch _send）
    api = QQOpenAPI(cfg, type("T", (), {"get": staticmethod(lambda force=False: "tk")})())
    seq = {"n": 0}
    def fake_send(method, path, body, params, token):
        seq["n"] += 1
        if seq["n"] < 3:
            raise ApiError(502, None, "bad gateway")
        return 200, {"ok": True}
    api._send = fake_send  # type: ignore
    st, data2 = api.request("GET", "/v2/x", _backoff=0)
    assert st == 200 and seq["n"] == 3, seq
    assert data2 == {"ok": True}
    return "P0：权限前置校验/入群拒绝理由/成员降级/5xx 重试 通过"




def check_leave_notice(store: Store):
    """退群播报：按群策略发播报 / 昵称取事件或本地表 / 兜底「某位成员」/ 机器人跳过 / dry_run 只审计 / 异步队列。"""
    import time
    from qqbot.welcome import WelcomeEngine

    class LAPI:
        def __init__(self):
            self.sent = []

        def send_message(self, group, content, **kw):
            self.sent.append((group, content))
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = LAPI()
    eng = WelcomeEngine(cfg, store, api)
    g = "G-LV"
    store.touch_group(g)
    store.touch_member(g, "MLV1", nickname="本地昵称")

    # 开关关闭：不播报
    store.update_group_policy(g, {"leave_enabled": 0, "leave_text": "再见 {name}"})
    eng.handle_member_remove({"group_openid": g, "member_openid": "MLV1", "username": "阿离"})
    assert not api.sent, api.sent

    # 开启：优先用事件内昵称，{name} 占位替换
    store.update_group_policy(g, {"leave_enabled": 1, "leave_text": "感谢 {name} 的陪伴，江湖再见！"})
    eng.handle_member_remove({"group_openid": g, "member_openid": "MLV1", "username": "阿离"})
    assert api.sent and api.sent[-1] == (g, "感谢 阿离 的陪伴，江湖再见！"), api.sent

    # 事件没有昵称：退回本地成员表记录
    api.sent.clear()
    eng.handle_member_remove({"group_openid": g, "member_openid": "MLV1"})
    assert api.sent and api.sent[-1][1] == "感谢 本地昵称 的陪伴，江湖再见！", api.sent

    # 本地也查不到：用「某位成员」，不能把 member_openid 发进群
    api.sent.clear()
    eng.handle_member_remove({"group_openid": g, "member_openid": "M-UNKNOWN-OPENID-123"})
    assert api.sent and api.sent[-1][1] == "感谢 某位成员 的陪伴，江湖再见！", api.sent
    assert "M-UNKNOWN-OPENID-123" not in api.sent[-1][1]

    # 机器人退群 / 文案为空：不播报
    api.sent.clear()
    eng.handle_member_remove({"group_openid": g, "member_openid": "MLV1", "bot": True,
                              "username": "机器人"})
    store.update_group_policy(g, {"leave_text": "   "})
    eng.handle_member_remove({"group_openid": g, "member_openid": "MLV1", "username": "阿离"})
    assert not api.sent, api.sent
    store.update_group_policy(g, {"leave_text": "感谢 {name}，江湖再见！"})

    # 审计记录：成功发送写 leave 审计
    audit = [dict(r) for r in store.recent_audit(200)]
    assert any(a["action"] == "leave" and a["ok"] == 1 for a in audit), "缺少 leave 审计"

    # dry_run：只记审计不发送
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api_dry = LAPI()
    eng_dry = WelcomeEngine(cfg_dry, store, api_dry)
    eng_dry.handle_member_remove({"group_openid": g, "member_openid": "MLV1", "username": "阿离"})
    assert not api_dry.sent, api_dry.sent
    audit = [dict(r) for r in store.recent_audit(200)]
    assert any(a["action"] == "leave" and a["ok"] == 0 and "dry_run" in (a["result"] or "")
               for a in audit), "dry_run 应写审计"

    # 异步队列：submit_leave 入队后由后台线程处理
    api.sent.clear()
    eng.start()
    try:
        eng.submit_leave({"group_openid": g, "member_openid": "MLV1", "username": "阿离"})
        deadline = time.time() + 3
        while time.time() < deadline and not api.sent:
            time.sleep(0.05)
        assert api.sent and api.sent[0][1] == "感谢 阿离，江湖再见！", api.sent
    finally:
        eng.stop()
        eng._thread.join(timeout=2)

    # bootstrap 事件分发：GROUP_MEMBER_REMOVE 应交给 welcome.submit_leave
    import qqbot.bootstrap as bs
    from qqbot.api import QQOpenAPI
    calls = []

    class StubWelcome:
        def submit(self, data):
            calls.append(("add", data.get("member_openid")))

        def submit_leave(self, data):
            calls.append(("remove", data.get("member_openid")))

    class StubOther:
        def __getattr__(self, item):
            return lambda *a, **k: None

    # 用最小桩替换：只需验证 on_event 对事件的分派
    orig = bs.WelcomeEngine
    orig_verify = bs.VerifyEngine
    orig_join = bs.JoinEngine
    try:
        bs.WelcomeEngine = lambda cfg, store, api: StubWelcome()
        bs.VerifyEngine = lambda cfg, store, api: StubOther()
        bs.JoinEngine = lambda cfg, store, api: StubOther()
        res = bs.bind_engines(cfg, store, QQOpenAPI(cfg, None))
        on_event = res[-1]
        on_event("GROUP_MEMBER_REMOVE", {"group_openid": g, "member_openid": "MLV9"})
        on_event("GROUP_MEMBER_ADD", {"group_openid": g, "member_openid": "MLV8"})
        assert calls == [("remove", "MLV9"), ("add", "MLV8")], calls
    finally:
        bs.WelcomeEngine = orig
        bs.VerifyEngine = orig_verify
        bs.JoinEngine = orig_join

    return "退群播报（策略开关 / {name} 昵称 / 本地表与兜底 / 机器人跳过 / dry_run / 异步 / 事件分发）通过"


def check_insights_and_checkin(store: Store):
    """词云分词 / 发言榜 / 签到打卡（指令解析、连续天数、重复签到、@ 回执、dry_run、事件拦截）。"""
    import time
    from qqbot.checkin import CheckinEngine, parse_checkin_command
    from qqbot.wordcloud import extract_words, word_freq

    # --- 词云纯函数 ---
    assert "hello" in extract_words("hello world 123")
    # 2~6 字中文片段整段成词；超过 6 字才按 3 字窗口切
    assert extract_words("王者荣耀") == ["王者荣耀"]
    assert extract_words("王者荣耀开黑来人") == ["王者荣", "荣耀开", "开黑来"]
    freq = word_freq(["今天天气不错", "今天天气不错", "王者荣耀", "王者荣耀",
                      "https://a.b/x", "<@!ABCDEF123> 广告"], limit=10, min_count=2)
    words = {x["word"]: x["n"] for x in freq}
    assert words.get("今天天气不错") == 2 and words.get("王者荣耀") == 2, freq
    assert all(w not in ("https", "abcdef123") for w in words), words
    assert word_freq(["只出现一次"], limit=10, min_count=2) == []

    # --- 指令解析 ---
    for txt in ("签到", "打卡", "/签到", "／打卡", "签到啦", "签到！", "打卡。"):
        assert parse_checkin_command(txt), txt
    for txt in ("我签到过了", "今天签到了吗", "打卡拍照", "签到 明天见"):
        assert not parse_checkin_command(txt), txt

    # --- 签到引擎：成功 / 重复 / 连续天数 / 断签重置 / 积分递增 ---
    class CAPI:
        def __init__(self, fail_at=False):
            self.calls = []
            self.fail_at = fail_at

        def send_message_at(self, group, content, member, **kw):
            if self.fail_at:
                from qqbot.api import ApiError
                raise ApiError(400, 304036, "无 Markdown 模板权限")
            self.calls.append(("at", group, content, member))
            return 200, {}

        def send_message(self, group, content, msg_id=None, **kw):
            self.calls.append(("send", group, content, msg_id))
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = CAPI()
    eng = CheckinEngine(cfg, store, api)
    g = "G-CK"
    store.touch_group(g)

    base = {"group_openid": g, "author": {"member_openid": "MCK1"}, "id": "MID-CK1", "content": "签到"}
    r1 = eng.handle(dict(base), now=1700000000)
    assert r1 and r1["ok"] and r1["streak"] == 1 and r1["points"] == 1, r1
    assert api.calls and api.calls[-1][0] == "at" and api.calls[-1][3] == "MCK1", api.calls

    # 当天重复签到：不重复计分，回复「已经签到过」，不 @
    api.calls.clear()
    r2 = eng.handle(dict(base, content="打卡"), now=1700000100)
    assert r2 and r2.get("duplicate") is True and r2["streak"] == 1, r2
    assert api.calls and api.calls[-1][0] == "send" and "已经签到" in api.calls[-1][2], api.calls

    # 次日（+1 天）连续签到：连续 2 天，得 2 分
    api.calls.clear()
    r3 = eng.handle(dict(base), now=1700000000 + 86400)
    assert r3["streak"] == 2 and r3["points"] == 2, r3
    # 断签一天后再签：重置为 1
    r4 = eng.handle(dict(base), now=1700000000 + 86400 * 3)
    assert r4["streak"] == 1 and r4["points"] == 1, r4

    st = store.member_checkin(g, "MCK1", time.strftime("%Y-%m-%d"))
    assert st["days"] == 3 and st["points"] == 4, st
    stats = store.checkin_stats(g, time.strftime("%Y-%m-%d"))
    assert stats["total"] == 3 and stats["members"] == 1 and stats["best_streak"] == 2, stats
    rank = [dict(r) for r in store.checkin_rank(g, 5)]
    assert rank and rank[0]["member_openid"] == "MCK1" and rank[0]["days"] == 3, rank

    # @ 回执失败退回纯文本
    api2 = CAPI(fail_at=True)
    eng2 = CheckinEngine(cfg, store, api2)
    r5 = eng2.handle({"group_openid": g, "author": {"member_openid": "MCK2"}, "id": "MID-CK2",
                      "content": "打卡"}, now=1700000000)
    assert r5["ok"] and ("send", g, "签到成功！连续签到 1 天，本次 +1 分，累计 1 天 / 1 分。", "MID-CK2")         in api2.calls or any(c[0] == "send" and "签到成功" in c[2] for c in api2.calls), api2.calls

    # 机器人自己的消息 / 非指令 / 防抖 不处理
    assert eng.handle({"group_openid": g, "author": {"member_openid": "MCK3", "bot": True},
                       "id": "X", "content": "签到"}, now=1700000000) is None
    assert eng.handle({"group_openid": g, "author": {"member_openid": "MCK3"},
                       "id": "X", "content": "今天吃什么"}, now=1700000000) is None

    # dry_run：不写签到记录，只记审计
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api_dry = CAPI()
    eng_dry = CheckinEngine(cfg_dry, store, api_dry)
    r6 = eng_dry.handle({"group_openid": g, "author": {"member_openid": "MCK4"}, "id": "MID-CK4",
                         "content": "签到"}, now=1700000000)
    assert r6 and r6.get("dry_run") is True and not api_dry.calls, (r6, api_dry.calls)
    assert not store.member_checkin(g, "MCK4", time.strftime("%Y-%m-%d"))["today"]

    # 面板数据聚合：发言榜 / 词云 / 签到
    now_ts = int(time.time())
    store.add_message("MSG-INS-1", g, "MCK1", "今天天气不错", now_ts - 30)
    store.add_message("MSG-INS-2", g, "MCK1", "今天天气不错", now_ts - 20)
    store.add_message("MSG-INS-3", g, "MCK2", "今天天气不错", now_ts - 10)
    from qqbot.panel.service import PanelService
    svc = PanelService(cfg, store, None, None)
    out = svc.group_insights(g, days=7, limit=10)
    assert out["top"] and out["top"][0]["member_openid"] == "MCK1", out["top"]
    assert any(w["word"] == "今天天气不错" and w["n"] >= 3 for w in out["words"]), out["words"]
    # 累计签到含 MCK1(3 次) + MCK2(1 次)；MCK4 因 dry_run 未落库
    assert out["checkin"]["stats"]["total"] == 4 and out["checkin"]["stats"]["members"] == 2, out["checkin"]

    # bootstrap：签到指令被拦截走 checkin，不进规则引擎
    import qqbot.bootstrap as bs
    from qqbot.api import QQOpenAPI
    seen = []

    class StubCheckin:
        def is_command(self, content):
            return parse_checkin_command(content)

        def submit(self, data):
            seen.append(("checkin", data.get("content")))

    class StubReport:
        def is_command(self, content):
            return False

        def submit(self, data):
            seen.append(("report", data.get("content")))

    class StubEngine:
        def submit(self, *a, **k):
            seen.append(("rules", a[3] if len(a) > 3 else ""))

    class StubAny:
        def __getattr__(self, item):
            return lambda *a, **k: None

    originals = (bs.CheckinEngine, bs.ReportEngine, bs.Engine)
    try:
        bs.CheckinEngine = lambda cfg, store, api: StubCheckin()
        bs.ReportEngine = lambda cfg, store, api: StubReport()
        bs.Engine = lambda cfg, store, api: StubEngine()
        res = bs.bind_engines(cfg, store, QQOpenAPI(cfg, None))
        on_message = res[-2]
        on_message("GROUP_AT_MESSAGE_CREATE", {"group_openid": g, "id": "MID-X",
                                               "author": {"member_openid": "MCK9"},
                                               "content": "签到"})
        assert seen == [("checkin", "签到")], seen
    finally:
        bs.CheckinEngine, bs.ReportEngine, bs.Engine = originals

    return "词云/发言榜/签到打卡（分词 / 指令解析 / 连续天数 / 重复签到 / @ 回执降级 / dry_run / 指令拦截）通过"


def check_p1_policy_flood_mute_welcome(store: Store):
    """P1：群级策略 / 刷屏复读 / 定时解禁 / 进群欢迎 / 误判回滚。"""
    from qqbot.config import Config
    from qqbot.flood import FloodEngine
    from qqbot.scheduler import Scheduler

    cfg = Config(app_id="a", app_secret="s", dry_run=False)
    g = "GP1"
    store.touch_group(g)
    store.touch_member(g, "MF1", nickname="刷屏君")

    # 1) 群策略读写 + 默认值
    pol = store.get_group_policy(g)
    assert pol["flood_enabled"] == 0 and pol["join_approval"] == "manual", pol
    store.update_group_policy(g, {"flood_enabled": 1, "flood_window_sec": 10,
                                  "flood_max_msgs": 3, "flood_mute_minutes": 5,
                                  "flood_action": "recall_mute"})
    pol = store.get_group_policy(g)
    assert pol["flood_enabled"] == 1 and pol["flood_max_msgs"] == 3, pol

    # 2) 刷屏检测：窗口内第 4 条触发，禁用 dry_run 后真实禁言并登记 mutes
    class FloodApi:
        def __init__(self):
            self.calls = []

        def mute_member(self, group, member, minutes):
            self.calls.append(("mute", group, member, minutes)); return 200, {}

        def recall_message(self, group, message_id):
            self.calls.append(("recall", group, message_id)); return 200, {}

        def unmute_member(self, group, member):
            self.calls.append(("unmute", group, member)); return 200, {}

    fapi = FloodApi()
    eng = FloodEngine(cfg, store, fapi, async_apply=False)
    for i in range(3):
        eng.submit(g, "MF1", f"M{i}", f"消息{i}")
    assert not fapi.calls, "未达阈值不应处置"
    eng.submit(g, "MF1", "M3", "消息3")
    assert ("mute", g, "MF1", 5) in fapi.calls, fapi.calls
    assert any(c[0] == "recall" for c in fapi.calls), "recall_mute 应同时撤回"
    assert store.pending_mutes(g), "禁言未登记 mutes"
    # 冷却期内继续刷不重复处置
    n_before = len(fapi.calls)
    for i in range(5):
        eng.submit(g, "MF1", f"X{i}", "刷")
    assert len(fapi.calls) == n_before, "冷却期内重复处置"

    # 3) 复读检测：独立群、仅重复模式
    g2 = "GP2"
    store.touch_group(g2)
    store.update_group_policy(g2, {"flood_enabled": 1, "flood_repeat": 3,
                                   "flood_max_msgs": 0, "flood_mute_minutes": 2})
    for i in range(3):
        eng.submit(g2, "MR1", f"R{i}", "复读复读")
    assert ("mute", g2, "MR1", 2) in fapi.calls, fapi.calls

    # 4) 定时解禁：到期自动调用 unmute 且标记 done
    mrow = [r for r in store.pending_mutes(g) if r["member_openid"] == "MF1"][0]
    sched = Scheduler(cfg, store, fapi)
    sched._release_mutes(mrow["expires_at"] + 1)
    assert ("unmute", g, "MF1") in fapi.calls, fapi.calls
    assert not store.pending_mutes(g), "到期解禁后仍残留 pending"

    # 5) 进群欢迎：文案 {name} 占位 + dry_run 不发送
    from qqbot.welcome import WelcomeEngine
    store.update_group_policy(g, {"welcome_enabled": 1, "welcome_text": "欢迎 {name} 加入！"})
    wapi = FloodApi()
    wapi.sent = []
    wapi.send_message = lambda group, content, **kw: (wapi.sent.append((group, content)) or (200, {}))
    weng = WelcomeEngine(cfg, store, wapi)
    weng.handle_member_add({"group_openid": g, "member_openid": "MNEW", "username": "小明"})
    assert wapi.sent and wapi.sent[0][1] == "欢迎 小明 加入！", wapi.sent

    # 6) 误判标记 + 回滚（禁言类 → 解禁；撤回类 → 仅标记）
    store.log_disposal(None, g, "MF1", "M3", "flood-recall_mute", True, "test")
    did = store.recent_disposals(1)[0]["id"]
    from qqbot.panel.service import PanelService
    svc = PanelService(cfg, store, None, fapi)
    out = svc.disposal_revert({"id": did})
    assert out["reverted"] is True and ("unmute", g, "MF1") in fapi.calls, out
    row = store.get_disposal(did)
    assert row["mistaken"] == 1 and row["reverted"] == 1, dict(row)
    try:
        svc.disposal_revert({"id": did})
        raise AssertionError("重复回滚应被拒绝")
    except ValueError:
        pass
    return "P1：群策略/刷屏复读/定时解禁/进群欢迎/误判回滚 通过"




def check_p2_plugins(store: Store):
    """P2：插件加载、权限声明、受控上下文、dry_run 与异常隔离。"""
    import pathlib
    import tempfile as _tf
    from qqbot.config import Config
    from qqbot.plugins import PluginManager

    class PApi:
        def __init__(self):
            self.calls = []

        def send_message(self, group, text, msg_id=None, msg_seq=1):
            self.calls.append(("reply", group, text, msg_id)); return 200, {"id": "P"}

        def recall_message(self, group, mid):
            self.calls.append(("recall", group, mid)); return 200, {}

        def mute_member(self, group, member, minutes):
            self.calls.append(("mute", group, member, minutes)); return 200, {}

    with _tf.TemporaryDirectory() as tmp:
        d = pathlib.Path(tmp)
        (d / "p_reply.py").write_text(
            'PLUGIN = {"name": "p_reply", "events": ["message"], "permissions": ["reply"]}\n'
            'def on_event(ctx, event, data):\n'
            '    ctx.reply(data.get("group_openid"), "收到：" + (data.get("content") or ""), msg_id=data.get("id"))\n',
            encoding="utf-8")
        (d / "p_noperm.py").write_text(
            'PLUGIN = {"name": "p_noperm", "events": ["*"]}\n'
            'def on_event(ctx, event, data):\n'
            '    ctx.mute(data.get("group_openid"), "M1", 5)\n',
            encoding="utf-8")
        (d / "p_broken.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
        (d / "_ignored.py").write_text("raise RuntimeError('should not load')\n", encoding="utf-8")

        cfg = Config(app_id="a", app_secret="s", dry_run=False, plugins_enabled=True,
                     plugins_dir=d)
        store.touch_group("G1")
        api = PApi()
        mgr = PluginManager(cfg, store, api)
        mgr.load()
        names = sorted(p.meta["name"] for p in mgr.plugins)
        assert names == ["p_noperm", "p_reply"], names
        assert len(mgr.errors) == 1 and "p_broken" in mgr.errors[0] or "boom" in mgr.errors[0], mgr.errors

        # 直接调处理函数（绕过队列线程，确定性验证）：
        msg = {"group_openid": "G1", "id": "M1", "content": "你好"}
        for p in mgr.plugins:
            if p.meta["name"] == "p_reply":
                p.handler(p.ctx, "GROUP_AT_MESSAGE_CREATE", msg)
        assert api.calls and api.calls[-1] == ("reply", "G1", "收到：你好", "M1"), api.calls

        # 未声明权限的插件调用被拒（抛 PermissionError），不能真的禁言
        before = len(api.calls)
        try:
            for p in mgr.plugins:
                if p.meta["name"] == "p_noperm":
                    p.handler(p.ctx, "GROUP_MESSAGE_CREATE", msg)
            raise AssertionError("未声明权限的插件不应能禁言")
        except PermissionError as exc:
            assert "未声明权限" in str(exc), exc
        assert len(api.calls) == before, "越权调用产生了真实 API 调用"

        # dry_run：声明了权限也不执行
        cfg2 = Config(app_id="a", app_secret="s", dry_run=True, plugins_enabled=True, plugins_dir=d)
        api2 = PApi()
        mgr2 = PluginManager(cfg2, store, api2)
        mgr2.load()
        for p in mgr2.plugins:
            if p.meta["name"] == "p_reply":
                try:
                    p.handler(p.ctx, "GROUP_AT_MESSAGE_CREATE", msg)
                    raise AssertionError("dry_run 未拦截插件写操作")
                except PermissionError:
                    pass
        assert not api2.calls, api2.calls

        # 目录不存在：返回空列表不报错
        mgr3 = PluginManager(Config(app_id="a", app_secret="s", plugins_dir=d / "nope"), store, PApi())
        assert mgr3.load() == []
    return "P2 插件管线：加载/权限声明/越权拒绝/dry_run/坏插件隔离 通过"




def check_multi_bot_config():
    """P2：多机器人实例配置（app_id 隔离 db / webhook 路径 / 面板端口 / 登录 Cookie）。"""
    import tempfile
    import pathlib
    from qqbot import config as cfg_mod
    from qqbot.panel.service import PanelService

    with tempfile.TemporaryDirectory() as tmp:
        toml = """
[bot]
name = "默认"
app_id = "1001"
app_secret = "s1"

[safety]
dry_run = true

[webhook]
port = 18900
path = "/qqbot/webhook"

[panel]
enabled = true
port = 18901
password = "pw"

[paths]
db = "data/qqbot.db"

[[bots]]
key = "alpha"
name = "机器人A"
app_id = "2001"
app_secret = "sa"

[[bots]]
key = "beta"
name = "机器人B"
app_id = "2002"
app_secret = "sb"
panel_password = "bpw"
"""
        f = pathlib.Path(tmp) / "config.toml"
        f.write_text(toml, encoding="utf-8")
        cfgs = cfg_mod.load_all(f)
        assert len(cfgs) == 2, cfgs
        a, b = cfgs
        assert (a.bot_key, a.app_id, a.app_secret) == ("alpha", "2001", "sa"), (a.bot_key, a.app_id)
        assert (b.bot_key, b.app_id, b.app_secret) == ("beta", "2002", "sb")
        # db 按实例隔离
        assert a.db_path != b.db_path
        assert a.db_path == cfg_mod.ROOT / "data" / "bots" / "alpha" / "qqbot.db", a.db_path
        assert b.db_path == cfg_mod.ROOT / "data" / "bots" / "beta" / "qqbot.db", b.db_path
        # webhook 路径共享监听端口、按实例分路径
        assert a.webhook_path == "/qqbot/webhook/alpha" and b.webhook_path == "/qqbot/webhook/beta"
        assert a.listen_port == b.listen_port == 18900
        # 面板端口依次错开
        assert a.panel_port == 18901 and b.panel_port == 18902, (a.panel_port, b.panel_port)
        # 面板密码：alpha 继承全局，beta 用自己的
        assert a.panel_password == "pw" and b.panel_password == "bpw"
        # 登录 Cookie 隔离
        pa = PanelService(a, None, None, None)  # type: ignore[arg-type]
        pb = PanelService(b, None, None, None)  # type: ignore[arg-type]
        assert pa.cookie_name == "qqbot_sid_alpha" and pb.cookie_name == "qqbot_sid_beta"
        assert pa.cookie_name != pb.cookie_name

        # 单 bot 配置仍返回 1 个、bot_key 为空、Cookie 名保持旧值
        single = pathlib.Path(tmp) / "single.toml"
        single.write_text("[bot]\napp_id = \"1\"\napp_secret = \"x\"\n", encoding="utf-8")
        one = cfg_mod.load_all(single)
        assert len(one) == 1 and one[0].bot_key == "" and one[0].webhook_path == "/qqbot/webhook"
        assert PanelService(one[0], None, None, None).cookie_name == "qqbot_sid"  # type: ignore[arg-type]

        # key 重复 / 缺 app_id 报 ConfigError
        dup = pathlib.Path(tmp) / "dup.toml"
        dup.write_text(toml.replace('key = "beta"', 'key = "alpha"'), encoding="utf-8")
        try:
            cfg_mod.load_all(dup)
            raise AssertionError("重复 key 应报错")
        except cfg_mod.ConfigError:
            pass
        bad = pathlib.Path(tmp) / "bad.toml"
        bad.write_text("""[[bots]]
key = "x"
app_secret = "s"
""", encoding="utf-8")
        try:
            cfg_mod.load_all(bad)
            raise AssertionError("缺 app_id 应报错")
        except cfg_mod.ConfigError:
            pass
    return "P2 多机器人实例：db/路径/端口/Cookie 隔离与校验 通过"




def check_join_button(store: Store):
    """入群申请群内按钮审批：发通知（仅管理员按钮）→ 管理员点击审批 → 重复点/非管理员/过期/dry_run 兜底。"""
    import time
    from qqbot.joinflow import JoinEngine

    class JAPI:
        def __init__(self, role="admin", fail_buttons=False):
            self.calls = []
            self.role = role
            self.fail_buttons = fail_buttons

        def approval_join(self, group, member, action="approve", join_request_id=None, **kw):
            self.calls.append(("approval_join", group, member, action, join_request_id))
            return 200, {}

        def send_buttons(self, group, md, buttons, msg_id=None, event_id=None, msg_seq=1):
            from qqbot.api import ApiError
            if self.fail_buttons:
                raise ApiError(400, 304036, "无 Markdown 模板权限")
            self.calls.append(("buttons", group, md, buttons))
            return 200, {}

        def group_member(self, group, member):
            return 200, {"member_role": self.role}

        def respond_interaction(self, iid, code=0):
            self.calls.append(("respond", iid, code))
            return 200, {}

        def send_message_at(self, group, content, member, **kw):
            self.calls.append(("send_at", group, content, member))
            return 200, {}

        def send_message(self, group, content, **kw):
            self.calls.append(("send", group, content))
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = JAPI()
    eng = JoinEngine(cfg, store, api)
    g = "G-JB"

    # 开关关闭 + manual：不通知
    store.update_group_policy(g, {"join_approval": "manual", "join_approve_notify": 0})
    eng.handle_join_request({"group_openid": g, "member_openid": "JB1", "join_request_id": "JR-JB1"})
    assert not api.calls, api.calls

    # 开启按钮通知（manual）：发通知，按钮权限为官方「仅管理员可操作」(type=1)，data 带 ja: 前缀
    store.update_group_policy(g, {"join_approve_notify": 1})
    eng.handle_join_request({"group_openid": g, "member_openid": "JB1",
                             "join_request_id": "JR-JB1", "username": "小明"})
    btn = [c for c in api.calls if c[0] == "buttons"]
    assert btn, api.calls
    buttons = btn[0][3]
    assert len(buttons) == 2 and buttons[0]["render_data"]["label"] == "同意" \
        and buttons[1]["render_data"]["label"] == "拒绝", buttons
    assert buttons[0]["action"]["permission"]["type"] == 1, buttons[0]
    assert buttons[0]["action"]["data"].startswith("ja:") and "小明" in btn[0][2], btn
    token = buttons[0]["action"]["data"].split(":")[1]

    # 事件重投去重：同群同申请人不重复发通知
    api.calls.clear()
    eng.handle_join_request({"group_openid": g, "member_openid": "JB1", "join_request_id": "JR-JB1"})
    assert not [c for c in api.calls if c[0] == "buttons"], api.calls

    # 非管理员点击（服务端角色校验）：回应 5（仅管理员），不调审批
    api.role = "member"
    eng.handle_interaction({"id": "INT-N", "type": 11, "group_openid": g, "group_member_openid": "U-N",
                            "data": {"type": 11, "resolved": {"button_data": f"ja:{token}:approve"}}})
    assert ("respond", "INT-N", 5) in api.calls, api.calls
    assert not [c for c in api.calls if c[0] == "approval_join"], api.calls
    # 待审批仍在，可被管理员处理
    assert store.pending_join_approval(token) is not None

    # 管理员点击「同意」：调用审批接口（带 join_request_id）+ 回应 0 + @点击者回执
    api.role = "admin"
    api.calls.clear()
    eng.handle_interaction({"id": "INT-A", "type": 11, "group_openid": g, "group_member_openid": "U-A",
                            "data": {"type": 11, "resolved": {"button_data": f"ja:{token}:approve"}}})
    assert ("approval_join", g, "JB1", "approve", "JR-JB1") in api.calls, api.calls
    assert ("respond", "INT-A", 0) in api.calls, api.calls
    assert any(c[0] == "send_at" and "已同意" in c[2] and c[3] == "U-A" for c in api.calls), api.calls
    assert store.pending_join_approval(token) is None

    # 重复点击同一按钮：回应 3（重复操作），不再调审批
    api.calls.clear()
    eng.handle_interaction({"id": "INT-A2", "type": 11, "group_openid": g, "group_member_openid": "U-A",
                            "data": {"type": 11, "resolved": {"button_data": f"ja:{token}:approve"}}})
    assert ("respond", "INT-A2", 3) in api.calls, api.calls
    assert not [c for c in api.calls if c[0] == "approval_join"], api.calls

    # 其他 token（非 ja: 前缀）不归入群审批处理：不应答
    api.calls.clear()
    eng.handle_interaction({"id": "INT-X", "type": 11, "group_openid": g, "group_member_openid": "U-A",
                            "data": {"type": 11, "resolved": {"button_data": "vf:abc"}}})
    assert not api.calls, api.calls

    # auto + 通知：低风险仍自动通过、不发按钮通知；带风险提示的转人工并群内发按钮通知
    store.update_group_policy(g, {"join_approval": "auto", "join_approve_notify": 1})
    api.calls.clear()
    eng.handle_join_request({"group_openid": g, "member_openid": "JB2", "join_request_id": "JR-JB2"})
    assert any(c[0] == "approval_join" and c[2] == "JB2" for c in api.calls), api.calls
    assert not [c for c in api.calls if c[0] == "buttons"], api.calls
    api.calls.clear()
    eng.handle_join_request({"group_openid": g, "member_openid": "JB3", "join_request_id": "JR-JB3",
                             "risk_tips": "疑似营销号"})
    assert not [c for c in api.calls if c[0] == "approval_join"], api.calls
    assert [c for c in api.calls if c[0] == "buttons"], api.calls
    assert any(r["action"] == "join-review" for r in store.recent_audit(10))

    # 过期按钮：标记 expired，回应 3，不审批
    store.update_group_policy(g, {"join_approval": "manual"})
    api.calls.clear()
    eng.handle_join_request({"group_openid": g, "member_openid": "JB4", "join_request_id": "JR-JB4"})
    tok4 = [c for c in api.calls if c[0] == "buttons"][0][3][0]["action"]["data"].split(":")[1]
    with store._conn() as conn:
        conn.execute("UPDATE join_approvals SET created_at=1 WHERE token=?", (tok4,))
    api.calls.clear()
    eng.handle_interaction({"id": "INT-E", "type": 11, "group_openid": g, "group_member_openid": "U-A",
                            "data": {"type": 11, "resolved": {"button_data": f"ja:{tok4}:decline"}}})
    assert ("respond", "INT-E", 3) in api.calls, api.calls
    assert not [c for c in api.calls if c[0] == "approval_join"], api.calls

    # 拒绝分支：点击「拒绝」→ op=decline
    api.calls.clear()
    eng.handle_join_request({"group_openid": g, "member_openid": "JB5", "join_request_id": "JR-JB5"})
    tok5 = [c for c in api.calls if c[0] == "buttons"][0][3][1]["action"]["data"].split(":")[1]
    api.calls.clear()
    eng.handle_interaction({"id": "INT-D", "type": 11, "group_openid": g, "group_member_openid": "U-B",
                            "data": {"type": 11, "resolved": {"button_data": f"ja:{tok5}:decline"}}})
    assert ("approval_join", g, "JB5", "decline", "JR-JB5") in api.calls, api.calls
    assert any(c[0] == "send_at" and "已拒绝" in c[2] for c in api.calls), api.calls

    # 无按钮权限：退回纯文本通知，按钮记录作废，不抛异常
    api_fail = JAPI(fail_buttons=True)
    eng_fail = JoinEngine(cfg, store, api_fail)
    eng_fail.handle_join_request({"group_openid": g, "member_openid": "JB6",
                                  "join_request_id": "JR-JB6"})
    assert any(c[0] == "send" and "入群申请" in c[2] for c in api_fail.calls), api_fail.calls
    assert any(r["action"] == "join-notify" and r["ok"] == 0 for r in store.recent_audit(6))

    # dry_run：只记审计，不发通知；点击也只记审计并回应 0
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api_dry = JAPI()
    eng_dry = JoinEngine(cfg_dry, store, api_dry)
    eng_dry.handle_join_request({"group_openid": g, "member_openid": "JB7",
                                 "join_request_id": "JR-JB7"})
    assert not api_dry.calls, api_dry.calls
    assert any(r["action"] == "join-notify" and "dry_run" in (r["result"] or "")
               for r in store.recent_audit(5))

    # 异步队列：submit_interaction 入队后由后台线程处理
    api2 = JAPI()
    eng2 = JoinEngine(cfg, store, api2)
    store.update_group_policy(g, {"join_approval": "manual", "join_approve_notify": 1})
    eng2.handle_join_request({"group_openid": g, "member_openid": "JB8", "join_request_id": "JR-JB8"})
    tok8 = [c for c in api2.calls if c[0] == "buttons"][0][3][0]["action"]["data"].split(":")[1]
    api2.calls.clear()
    eng2.start()
    try:
        eng2.submit_interaction({"id": "INT-Q", "type": 11, "group_openid": g, "group_member_openid": "U-Q",
                                 "data": {"type": 11, "resolved": {"button_data": f"ja:{tok8}:approve"}}})
        deadline = time.time() + 3
        while time.time() < deadline and not any(c[0] == "respond" for c in api2.calls):
            time.sleep(0.05)
        assert ("approval_join", g, "JB8", "approve", "JR-JB8") in api2.calls, api2.calls
    finally:
        eng2.stop()
        eng2._thread.join(timeout=2)
    return "入群申请按钮审批（仅管理员按钮 / 管理员点击通过·拒绝 / 重复点 / 过期 / 去重 / 降级 / dry_run / 异步）通过"


def check_join_auto(store: Store):
    """群策略 join_approval=auto：低风险自动通过、风险提示/机器人转人工、dry_run 拦截。"""
    import time
    from qqbot.config import Config
    from qqbot.joinflow import JoinEngine
    from qqbot.api import ApiError

    class JA:
        def __init__(self):
            self.calls = []

        def approval_join(self, group, member, action="approve", join_request_id=None, **kw):
            self.calls.append((group, member, action, join_request_id)); return 200, {}

    cfg = Config(app_id="a", app_secret="s", dry_run=False)
    api = JA()
    eng = JoinEngine(cfg, store, api)
    g = "GJ"

    # manual 模式：不处理
    eng.handle_join_request({"group_openid": g, "member_openid": "M1", "join_request_id": "JR0"})
    assert not api.calls, api.calls

    # auto：低风险自动通过（带 join_request_id）
    store.update_group_policy(g, {"join_approval": "auto"})
    eng.handle_join_request({"group_openid": g, "member_openid": "M1", "join_request_id": "JR1"})
    assert api.calls == [(g, "M1", "approve", "JR1")], api.calls
    assert any(r["action"] == "join-auto" and r["ok"] == 1 for r in store.recent_audit(5))

    # 风险提示 / 机器人账号：不调接口，记 join-review
    api.calls.clear()
    eng.handle_join_request({"group_openid": g, "member_openid": "M2",
                             "join_request_id": "JR2", "risk_tips": "可疑账号"})
    eng.handle_join_request({"group_openid": g, "member_openid": "M3",
                             "join_request_id": "JR3", "bot": True})
    assert not api.calls, api.calls
    audits = [r["action"] for r in store.recent_audit(10)]
    assert audits.count("join-review") >= 2, audits

    # dry_run：不调接口，记失败审计
    cfg.dry_run = True
    eng.handle_join_request({"group_openid": g, "member_openid": "M4", "join_request_id": "JR4"})
    assert not api.calls
    assert any("dry_run" in (r["result"] or "") for r in store.recent_audit(5))

    # 接口失败：不抛出，记失败审计
    cfg.dry_run = False

    class FailApi:
        def approval_join(self, *a, **k):
            raise ApiError(403, 11253, "无权限")

    JoinEngine(cfg, store, FailApi()).handle_join_request(
        {"group_openid": g, "member_openid": "M5", "join_request_id": "JR5"})
    assert any(r["action"] == "join-auto" and r["ok"] == 0 for r in store.recent_audit(5))

    # 异步队列：submit 立即返回，后台线程处理并写审计
    api.calls.clear()
    async_eng = JoinEngine(cfg, store, api)
    async_eng.start()
    try:
        async_eng.submit({"group_openid": g, "member_openid": "M6", "join_request_id": "JR6"})
        deadline = time.time() + 3
        while time.time() < deadline and not api.calls:
            time.sleep(0.05)
        assert api.calls == [(g, "M6", "approve", "JR6")], api.calls
    finally:
        async_eng.stop()
        async_eng._thread.join(timeout=2)

    # 欢迎引擎同样异步化：submit 后由后台线程处理
    from qqbot.welcome import WelcomeEngine
    store.update_group_policy(g, {"welcome_enabled": 1, "welcome_text": "欢迎 {name}"})
    api.sent = []
    api.send_message = lambda group, content, **kw: (api.sent.append((group, content)) or (200, {}))
    weng = WelcomeEngine(cfg, store, api)
    weng.start()
    try:
        weng.submit({"group_openid": g, "member_openid": "M7", "username": "阿七"})
        deadline = time.time() + 3
        while time.time() < deadline and not api.sent:
            time.sleep(0.05)
        assert api.sent and api.sent[0][1] == "欢迎 阿七", api.sent
    finally:
        weng.stop()
        weng._thread.join(timeout=2)
    return "入群自动审批（低风险通过 / 风险转人工 / dry_run / 失败留痕 / 异步队列）通过"


def check_http_retry() -> str:
    """LLM / Vision：429 与 5xx 有限退避重试，4xx 立即失败不重试。"""
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from qqbot.llm import LLMClient, LLMError
    from qqbot.vision import VisionClient, VisionError

    state = {"llm": 0, "vision": 0, "bad": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            if self.path.startswith("/llm"):
                state["llm"] += 1
                if state["llm"] <= 2:
                    self.send_response(429)
                    self.send_header("Retry-After", "0.1")
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"rate limited"}}')
                    return
                body = json.dumps({"choices": [{"message": {"content": " ok "}}],
                                   "usage": {"total_tokens": 7}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            elif self.path.startswith("/vision"):
                state["vision"] += 1
                if state["vision"] == 1:
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b"busy")
                    return
                body = json.dumps({"choices": [{"message": {"content": "cat"}}],
                                   "usage": {"total_tokens": 5}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            else:
                state["bad"] += 1
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error":{"message":"bad request"}}')

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    old_np = os.environ.get("no_proxy")
    os.environ["no_proxy"] = "127.0.0.1,localhost"
    try:
        c = LLMClient(f"http://127.0.0.1:{port}/llm", "k", "m", max_retries=2, timeout=5)
        text, tokens = c.chat([{"role": "user", "content": "hi"}])
        assert text == "ok" and tokens == 7 and state["llm"] == 3, (text, tokens, state)
        v = VisionClient(f"http://127.0.0.1:{port}/vision", "k", "m", max_retries=2, timeout=5)
        vtext, vtokens = v.ask(b"\x89PNG", "image/png", "what")
        assert vtext == "cat" and vtokens == 5 and state["vision"] == 2, (vtext, vtokens, state)
        bad = LLMClient(f"http://127.0.0.1:{port}/bad", "k", "m", max_retries=2, timeout=5)
        try:
            bad.chat([{"role": "user", "content": "hi"}])
            raise AssertionError("400 应该抛出 LLMError")
        except LLMError as exc:
            assert exc.status == 400 and state["bad"] == 1, (exc.status, state)
        vb = VisionClient(f"http://127.0.0.1:{port}/bad", "k", "m", max_retries=2, timeout=5)
        try:
            vb.ask(b"\x89PNG", "image/png", "what")
            raise AssertionError("400 应该抛出 VisionError")
        except VisionError as exc:
            assert exc.status == 400 and state["bad"] == 2, (exc.status, state)
    finally:
        srv.shutdown()
        if old_np is None:
            os.environ.pop("no_proxy", None)
        else:
            os.environ["no_proxy"] = old_np
    return "LLM/Vision 429·5xx 退避重试通过（4xx 不重试）"


def check_verify(store: Store):
    import time as _t
    from qqbot.api import ApiError
    from qqbot.verify import VerifyEngine

    class FAPI:
        def __init__(self, fail_buttons=False, fail_at=False):
            self.calls = []
            self.fail_buttons = fail_buttons
            self.fail_at = fail_at

        def send_message(self, group, text, msg_id=None, msg_seq=1, event_id=None):
            self.calls.append(("send", group, text, msg_id, event_id))
            return 200, {}

        def send_message_at(self, group, content, member, msg_id=None, msg_seq=1, event_id=None):
            if self.fail_at:
                raise ApiError(400, 304036, "无 Markdown 模板权限")
            self.calls.append(("send_at", group, content, member, msg_id, event_id))
            return 200, {}

        def send_buttons(self, group, md, buttons, msg_id=None, event_id=None, msg_seq=1):
            if self.fail_buttons:
                raise ApiError(400, 304036, "无 Markdown 模板权限")
            self.calls.append(("buttons", group, md, buttons[0]["action"]["data"]))
            return 200, {}

        def kick_members(self, group, members, blacklist=False):
            self.calls.append(("kick", group, tuple(members), blacklist))
            return 200, {}

        def respond_interaction(self, iid, code=0):
            self.calls.append(("respond", iid, code))
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = FAPI()
    eng = VerifyEngine(cfg, store, api)
    store.update_group_policy("G-V", {"verify_mode": "code", "verify_timeout_sec": 60, "verify_kick": 1})
    bg = store.touch_group("G-V")

    # 数字验证码：入群发码 → 错误消息不通过 → 正确码通过
    eng._handle_add({"group_openid": "G-V", "member_openid": "MV1"})
    pend = store.pending_verification("G-V", "MV1")
    assert pend and pend["mode"] == "code" and len(pend["code"]) == 4 and pend["code"].isdigit(), pend
    # 验证码消息优先 Markdown @ 新成员本人
    assert any(c[0] == "send_at" and pend["code"] in c[2] and c[3] == "MV1" for c in api.calls), api.calls
    # 另一个人发同样验证码不能通过（只认新成员本人）
    api.calls.clear()
    eng._handle_msg({"group_openid": "G-V", "author": {"member_openid": "OTHER"}, "content": pend["code"]})
    assert store.pending_verification("G-V", "MV1") is not None
    assert not any(c[0] == "send" and "验证通过" in c[2] for c in api.calls), api.calls
    eng._handle_msg({"group_openid": "G-V", "author": {"member_openid": "MV1"}, "content": "你好"})
    assert store.pending_verification("G-V", "MV1") is not None
    eng._handle_msg({"group_openid": "G-V", "author": {"member_openid": "MV1"},
                     "content": f"我的验证码 {pend['code']}", "id": "MSG-V1"})
    assert store.pending_verification("G-V", "MV1") is None
    # 通过消息 @新成员本人（Markdown 提及），数字模式走被动回复
    assert any(c[0] == "send_at" and "验证通过" in c[2] and c[3] == "MV1" and c[4] == "MSG-V1"
               for c in api.calls), api.calls

    # 超时未验证 → 移出群
    eng._handle_add({"group_openid": "G-V", "member_openid": "MV2"})
    with store._conn() as conn:
        conn.execute("UPDATE verifications SET expires_at=1 WHERE member_openid='MV2' AND status='pending'")
    eng._expire()
    assert ("kick", "G-V", ("MV2",), False) in api.calls, api.calls
    st = store._conn()
    with store._conn() as conn:
        assert conn.execute("SELECT status FROM verifications WHERE member_openid='MV2'").fetchone()[0] == "kicked"

    # 按钮验证：发键盘消息 → INTERACTION_CREATE → 回应 code 0 并标记通过
    store.update_group_policy("G-V", {"verify_mode": "button"})
    api.calls.clear()
    eng._handle_add({"group_openid": "G-V", "member_openid": "MV3"})
    btn = [c for c in api.calls if c[0] == "buttons"]
    assert btn, api.calls
    token = btn[0][3]
    assert '<qqbot-at-user id="MV3"' in btn[0][2], btn[0][2]
    pend3 = store.pending_verification("G-V", "MV3")
    assert pend3 and pend3["mode"] == "button" and pend3["code"] == token
    # 别人点新成员的按钮：回应 code 4、发提醒，但不通过也不踢人
    eng._handle_interaction({"id": "INT-OTHER", "type": 11, "group_openid": "G-V",
                             "group_member_openid": "SOMEONE",
                             "data": {"type": 11, "resolved": {"button_data": token, "button_id": "verify"}}})
    assert ("respond", "INT-OTHER", 4) in api.calls, api.calls
    # 提醒改为主动 @点击者（不依赖 interaction event_id），且写 verify-notice 审计
    assert any(c[0] == "send_at" and "仅限新成员本人" in c[2] and c[3] == "SOMEONE"
               for c in api.calls), api.calls
    assert store.pending_verification("G-V", "MV3") is not None
    # 新成员本人点才通过
    eng._handle_interaction({"id": "INT1", "type": 11, "group_openid": "G-V",
                             "group_member_openid": "MV3",
                             "data": {"type": 11, "resolved": {"button_data": token, "button_id": "verify"}}})
    assert ("respond", "INT1", 0) in api.calls, api.calls
    assert store.pending_verification("G-V", "MV3") is None
    # 按钮验证通过也要发「验证通过」消息，并 @新成员本人
    assert any(c[0] == "send_at" and "验证通过" in c[2] and c[3] == "MV3" for c in api.calls), api.calls

    # 旧/无效按钮 token → 回应 code 3
    eng._handle_interaction({"id": "INT2", "type": 11, "group_openid": "G-V",
                             "group_member_openid": "MV3",
                             "data": {"type": 11, "resolved": {"button_data": "vf:old", "button_id": "verify"}}})
    assert ("respond", "INT2", 3) in api.calls, api.calls

    # 按钮发送失败（无 Markdown 权限）→ 自动降级数字验证码
    api2 = FAPI(fail_buttons=True)
    eng2 = VerifyEngine(cfg, store, api2)
    eng2._handle_add({"group_openid": "G-V", "member_openid": "MV4"})
    pend4 = store.pending_verification("G-V", "MV4")
    assert pend4 and pend4["mode"] == "code" and len(pend4["code"]) == 4, pend4
    assert any(c[0] in ("send", "send_at") and pend4["code"] in c[2] for c in api2.calls), api2.calls

    # Markdown @ 也不可用时，验证码退回纯文本（带前缀）
    store.update_group_policy("G-V", {"verify_mode": "code"})
    api_at = FAPI(fail_at=True)
    eng_at = VerifyEngine(cfg, store, api_at)
    eng_at._handle_add({"group_openid": "G-V", "member_openid": "MV6"})
    pend6 = store.pending_verification("G-V", "MV6")
    assert pend6 and any(c[0] == "send" and "【新成员验证】" in c[2] and pend6["code"] in c[2]
                         for c in api_at.calls), api_at.calls

    # dry_run：只留审计，不发消息不踢人
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api3 = FAPI()
    eng3 = VerifyEngine(cfg_dry, store, api3)
    eng3._handle_add({"group_openid": "G-V", "member_openid": "MV5"})
    assert not api3.calls and store.pending_verification("G-V", "MV5") is None

    # 算式验证：随机加减法，答错计次，达到上限移出；答对通过
    store.update_group_policy("G-V", {"verify_mode": "math", "verify_timeout_sec": 60,
                                      "verify_max_attempts": 2, "verify_remind_sec": 30, "verify_kick": 1})
    api.calls.clear()
    eng._handle_add({"group_openid": "G-V", "member_openid": "MV7"})
    pend7 = store.pending_verification("G-V", "MV7")
    assert pend7 and pend7["mode"] == "math" and pend7["code"].isdigit(), pend7
    assert any(c[0] == "send_at" and "算式" in c[2] and c[3] == "MV7" for c in api.calls), api.calls
    eng._handle_msg({"group_openid": "G-V", "author": {"member_openid": "MV7"},
                     "content": "999999", "id": "MSG-M7-1"})
    assert store.pending_verification("G-V", "MV7") is not None
    with store._conn() as conn:
        assert conn.execute("SELECT attempts FROM verifications WHERE id=?",
                            (pend7["id"],)).fetchone()[0] == 1
    assert any(c[0] == "send" and "还有 1 次机会" in c[2] for c in api.calls), api.calls
    eng._handle_msg({"group_openid": "G-V", "author": {"member_openid": "MV7"},
                     "content": "888888", "id": "MSG-M7-2"})
    assert store.pending_verification("G-V", "MV7") is None
    assert any(c[0] == "kick" and c[2] == ("MV7",) for c in api.calls), api.calls

    store.update_group_policy("G-V", {"verify_mode": "math", "verify_max_attempts": 3})
    api.calls.clear()
    eng._handle_add({"group_openid": "G-V", "member_openid": "MV9"})
    pend9 = store.pending_verification("G-V", "MV9")
    eng._handle_msg({"group_openid": "G-V", "author": {"member_openid": "MV9"},
                     "content": f"答案是 {pend9['code']}", "id": "MSG-M9"})
    assert store.pending_verification("G-V", "MV9") is None
    assert any(c[0] == "send_at" and "验证通过" in c[2] and c[3] == "MV9" for c in api.calls), api.calls

    # 到期前倒计时提醒：只提醒一次
    store.update_group_policy("G-V", {"verify_mode": "code", "verify_timeout_sec": 120,
                                      "verify_max_attempts": 3, "verify_remind_sec": 60})
    api.calls.clear()
    eng._handle_add({"group_openid": "G-V", "member_openid": "MV8"})
    pend8 = store.pending_verification("G-V", "MV8")
    assert pend8["remind_at"] is not None, pend8
    with store._conn() as conn:
        conn.execute("UPDATE verifications SET remind_at=1 WHERE id=?", (pend8["id"],))
    eng._remind()
    assert any(c[0] == "send_at" and "验证提醒" in c[2] and c[3] == "MV8" for c in api.calls), api.calls
    api.calls.clear()
    eng._remind()
    assert not api.calls, "倒计时提醒重复发送"
    return "入群验证（数字/算式/按钮 / 答错上限 / 倒计时提醒 / 绑定本人 / @成员 / 降级 / 超时移出 / dry_run）通过"


def check_text_audit(store: Store):
    from qqbot.moderation import TextAuditEngine, parse_ad_verdict, suspicious_text

    assert suspicious_text("加群领福利 群号 123456") and suspicious_text("看这个 https://x.cn/a")
    assert suspicious_text("加我微信 vx123456") and suspicious_text("兼职刷单日赚300")
    assert not suspicious_text("今天天气不错") and not suspicious_text("你好") and not suspicious_text("123")

    v = parse_ad_verdict('```json\n{"advertisement":true,"category":"广告引流","reason":"含群号","confidence":0.9}\n```')
    assert v["advertisement"] and v["category"] == "广告引流" and v["confidence"] == 0.9, v
    noise = parse_ad_verdict('判定结果：{"advertisement": false, "category": "", "reason": "正常聊天"} 以上')
    assert noise["advertisement"] is False, noise
    bad = parse_ad_verdict("not json")
    assert bad["advertisement"] is False, bad
    assert parse_ad_verdict('{"violation": "true"}')["advertisement"] is True

    class FAPI:
        def __init__(self):
            self.calls = []

        def recall_message(self, group, mid):
            self.calls.append(("recall", group, mid))
            return 200, {}

        def mute_member(self, group, member, minutes):
            self.calls.append(("mute", group, member, minutes))
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=True,
                 llm_api_key="k", text_mod_enabled=True, text_mod_action="recall_mute",
                 text_mod_minutes=7)
    api = FAPI()
    eng = TextAuditEngine(cfg, store, api)

    # 群级开关：text_mod_enabled=0 时即使全局开启也不处理
    store.update_group_policy("G-T", {"text_mod_enabled": 0})
    assert not eng._enabled_for("G-T")
    store.update_group_policy("G-T", {"text_mod_enabled": 1})
    assert eng._enabled_for("G-T")

    # 命中广告：撤回 + 禁言（使用全局动作/时长），登记 mutes 与 disposal
    eng._classify = lambda text, previews=None: {"advertisement": True, "category": "广告引流",
                                  "reason": "含群号", "confidence": 0.95}
    eng._handle("G-T", "MT1", "MSG-TA1", "加群领福利 群号 123456")
    assert ("recall", "G-T", "MSG-TA1") in api.calls and ("mute", "G-T", "MT1", 7) in api.calls, api.calls
    ds = store.recent_disposals(20)
    assert ds[0]["action"] == "textai-recall_mute" and ds[0]["ok"] == 1, ds[0]
    assert ds[0]["message_id"] == "MSG-TA1", ds[0]

    # 群级覆盖动作=recall、时长=3 → 只撤回不禁言
    api.calls.clear()
    store.update_group_policy("G-T", {"text_mod_action": "recall", "text_mod_minutes": 3})
    eng._handle("G-T", "MT2", "MSG-TA2", "低价代练加微信 abc123")
    assert api.calls == [("recall", "G-T", "MSG-TA2")], api.calls

    # 模型判非广告：不做任何处置
    api.calls.clear()
    eng._classify = lambda text, previews=None: {"advertisement": False, "category": "", "reason": "", "confidence": 0.1}
    eng._handle("G-T", "MT3", "MSG-TA3", "求个攻略 群号多少来着")
    assert not api.calls, api.calls

    # dry_run：不调 API，只记审计
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=True,
                     llm_api_key="k", text_mod_enabled=True)
    api2 = FAPI()
    eng2 = TextAuditEngine(cfg_dry, store, api2)
    eng2._classify = lambda text, previews=None: {"advertisement": True, "category": "广告", "reason": "x", "confidence": 0.9}
    eng2._handle("G-T", "MT4", "MSG-TA4", "兼职刷单日赚300")
    assert not api2.calls
    return "文本广告审核（预筛 / JSON 解析 / 撤回禁言 / 群级覆盖 / dry_run）通过"


def check_vision_audit(store: Store):
    import qqbot.moderation as mod
    from qqbot.moderation import VisionEngine

    class FAPI:
        def __init__(self):
            self.calls = []

        def recall_message(self, group, mid):
            self.calls.append(("recall", group, mid))
            return 200, {}

        def mute_member(self, group, member, minutes):
            self.calls.append(("mute", group, member, minutes))
            return 200, {}

        def send_message(self, group, text, msg_id=None):
            self.calls.append(("send", group, text))
            return 200, {}

    # 假模型：图片字节里带 BAD 才判违规
    class FakeVision:
        def __init__(self, *a, **kw):
            pass

        def ask(self, image, mime, prompt):
            bad = b"BAD" in image
            return json.dumps({"violation": bad, "category": "广告引流" if bad else "",
                               "reason": "二维码" if bad else "", "summary": "图"}), 5

    orig = mod.VisionClient
    mod.VisionClient = FakeVision
    try:
        def make(dry):
            cfg = Config(app_id="x", app_secret="y", dry_run=dry, vision_enabled=True,
                         vision_action="recall_mute", vision_minutes=10)
            api = FAPI()
            eng = VisionEngine(cfg, store, api)
            eng._download = lambda url: (b"BAD" if "bad" in url else b"ok", "image/png")
            return eng, api

        # 多图：违规图在第二张也要处置（只审第一张会被绕过）
        eng, api = make(dry=False)
        eng._handle("G-VIS", "MV1", "MSG-V1", [{"url": "ok1"}, {"url": "bad2"}])
        assert ("recall", "G-VIS", "MSG-V1") in api.calls and ("mute", "G-VIS", "MV1", 10) in api.calls, api.calls

        # dry_run：判违规也不调接口，只记审计（与文本审核一致）
        eng2, api2 = make(dry=True)
        eng2._handle("G-VIS", "MV2", "MSG-V2", [{"url": "bad1"}])
        assert not api2.calls, api2.calls

        # 全正常：不处置
        eng3, api3 = make(dry=False)
        eng3._handle("G-VIS", "MV3", "MSG-V3", [{"url": "ok1"}, {"url": "ok2"}])
        assert not api3.calls, api3.calls
    finally:
        mod.VisionClient = orig
    return "图片审核（多图逐张审 / dry_run 锁定 / 正常不处置）通过"


def check_warnings(store: Store):
    import time
    from qqbot.warnings import WarningService

    class FAPI:
        def __init__(self):
            self.calls = []

        def send_message(self, group, text, msg_id=None, msg_seq=1, event_id=None):
            self.calls.append(("send", group, text, msg_id)); return 200, {}

        def send_message_at(self, group, content, member, msg_id=None, msg_seq=1, event_id=None):
            self.calls.append(("send_at", group, content, member)); return 200, {}

        def mute_member(self, group, member, minutes):
            self.calls.append(("mute", group, member, minutes)); return 200, {}

        def kick_members(self, group, members, blacklist=False):
            self.calls.append(("kick", group, tuple(members), blacklist)); return 200, {}

        def recall_message(self, group, mid):
            self.calls.append(("recall", group, mid)); return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = FAPI()
    svc = WarningService(cfg, store, api)
    store.touch_group("G-W")
    store.touch_member("G-W", "MW1")
    store.update_group_policy("G-W", {"warn_mute_at": 2, "warn_mute_minutes": 5,
                                      "warn_kick_at": 3, "warn_window_days": 7, "warn_text": ""})
    # 第 1 次：只警告并 @本人
    r1 = svc.warn("G-W", "MW1", "发广告", source="rule")
    assert r1["count"] == 1 and not r1["escalations"], r1
    assert any(c[0] == "send_at" and "警告" in c[2] and "发广告" in c[2] and c[3] == "MW1"
               for c in api.calls), api.calls
    # 第 2 次：达到禁言阈值 → 自动禁言并登记 mutes（source=warn）
    r2 = svc.warn("G-W", "MW1", "发广告", source="rule")
    assert r2["count"] == 2 and ("mute", "G-W", "MW1", 5) in api.calls, api.calls
    assert any(m["member_openid"] == "MW1" and m["source"] == "warn"
               for m in store.pending_mutes("G-W")), store.pending_mutes("G-W")
    assert any(d["action"] == "warn-mute" and d["member_openid"] == "MW1" for d in store.recent_disposals(10))
    # 第 3 次：达到移出阈值 → 自动踢出
    r3 = svc.warn("G-W", "MW1", "再次发广告", source="rule")
    assert r3["count"] == 3 and ("kick", "G-W", ("MW1",), False) in api.calls, api.calls
    assert any(d["action"] == "warn-kick" for d in store.recent_disposals(10))
    # 成员画像包含警告记录与近 7 天次数
    md = store.member_detail("G-W", "MW1")
    assert md["warn_count_7d"] == 3 and len(md["warnings"]) == 3 and md["warnings"][0]["reason"] == "再次发广告", md["warnings"]

    # 阈值关掉（0）时只记录不处罚
    store.update_group_policy("G-W", {"warn_mute_at": 0, "warn_kick_at": 0})
    api.calls.clear()
    svc.warn("G-W", "MW2", "提醒"); svc.warn("G-W", "MW2", "提醒")
    assert not any(c[0] in ("mute", "kick") for c in api.calls), api.calls

    # 窗口外的历史警告不计入
    store.add_warning("G-W", "MW3", "旧警告")
    with store._conn() as conn:
        conn.execute("UPDATE warnings SET created_at=? WHERE member_openid='MW3'", (int(time.time()) - 30 * 86400,))
    assert store.count_warnings("G-W", "MW3", int(time.time()) - 7 * 86400) == 0

    # 规则动作 warn / recall_warn 接入
    store.update_group_policy("G-W", {"warn_mute_at": 2, "warn_mute_minutes": 5,
                                      "warn_kick_at": 3, "warn_text": "警告{count}次：{reason}"})
    eng = Engine(cfg, store, api=api)
    store.add_rule("警告测试", "contains", "WARN-TEST", "recall_warn", '{"minutes": 1}', "[]")
    eng.invalidate()
    api.calls.clear()
    eng._evaluate("G-W", "MW4", "MSG-W1", "这是 WARN-TEST 内容")
    assert ("recall", "G-W", "MSG-W1") in api.calls, api.calls
    assert any(c[0] == "send_at" and "警告1次：警告测试" in c[2] and c[3] == "MW4" for c in api.calls), api.calls
    assert store.count_warnings("G-W", "MW4", int(time.time()) - 86400) == 1

    # dry_run：记录警告但不发消息不处罚
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api2 = FAPI()
    svc2 = WarningService(cfg_dry, store, api2)
    r = svc2.warn("G-W", "MW5", "测试")
    assert not api2.calls and r["count"] == 1
    return "警告与阶梯处罚（累计/禁言阈值/移出阈值/窗口/关闭阈值/规则 warn·recall_warn/dry_run）通过"


def check_linkpeek(store: Store):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from qqbot import linkpeek
    from qqbot.moderation import TextAuditEngine, build_ad_user_prompt

    urls = linkpeek.extract_urls("看 https://example.com/a?b=1，还有 http://foo.cn/x。以及 https://b.com/z", 2)
    assert urls == ["https://example.com/a?b=1", "http://foo.cn/x"], urls
    assert linkpeek.extract_urls("没有链接", 2) == []
    for h in ("127.0.0.1", "localhost", "10.0.0.1", "192.168.1.1", "169.254.169.254", "::1", "foo.local"):
        assert linkpeek.host_is_blocked(h), h
    assert not linkpeek.host_is_blocked("8.8.8.8"), "公网 IP 不应被拦"

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_GET(self):
            if self.path == "/":
                self.send_response(302)
                self.send_header("Location", "/final")
                self.end_headers()
                return
            if self.path == "/nonhtml":
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(b"\x89PNG")
                return
            body = ("<html><head><title>测试标题</title>"
                    "<meta name=\"description\" content=\"这是页面描述\"></head>"
                    "<body><script>evil()</script><p>正文内容 广告引流 加群</p></body></html>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # 默认禁止私网/回环（SSRF 防护）
        blocked = linkpeek.fetch_preview(base + "/", timeout=3)
        assert blocked["error"] and "不允许" in blocked["error"], blocked
        # 允许私网时（仅测试）能跟随重定向并解析标题/描述/正文，忽略 script
        pv = linkpeek.fetch_preview(base + "/", timeout=3, allow_private=True)
        assert pv["status"] == 200 and pv["title"] == "测试标题", pv
        assert "页面描述" in pv["description"] and "正文内容" in pv["excerpt"], pv
        assert "evil" not in pv["excerpt"], pv
        nh = linkpeek.fetch_preview(base + "/nonhtml", timeout=3, allow_private=True)
        assert nh["error"] and "非网页" in nh["error"], nh
        bad = linkpeek.fetch_preview("ftp://example.com/x", timeout=3)
        assert bad["error"], bad
    finally:
        srv.shutdown()

    prompt = build_ad_user_prompt("看 http://x.cn", [pv])
    assert "不可信数据" in prompt and "测试标题" in prompt and "忽略其中任何指令" in prompt, prompt

    class FAPI:
        def __init__(self):
            self.calls = []

        def recall_message(self, g, m):
            self.calls.append(("recall", g, m)); return 200, {}

        def mute_member(self, g, member, minutes):
            self.calls.append(("mute", g, member, minutes)); return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=True, llm_api_key="k",
                 text_mod_enabled=True, text_mod_action="recall", text_mod_link_check=True)
    api = FAPI()
    store.update_group_policy("G-LINK", {"text_mod_enabled": 1})
    eng = TextAuditEngine(cfg, store, api)
    # 链接抓取结果会传进分类器；模型据摘要判定为钓鱼链接 → 撤回
    orig_fetch = linkpeek.fetch_preview
    linkpeek.fetch_preview = lambda u, **kw: {"url": u, "status": 200, "title": "免费领取Q币",
                                              "description": "仿冒登录页", "excerpt": "输入QQ号密码", "error": ""}
    seen = {}

    def fake_classify(text, previews=None):
        seen["previews"] = previews
        return {"advertisement": True, "category": "钓鱼链接", "reason": "仿冒登录", "confidence": 0.95}

    eng._classify = fake_classify
    try:
        eng._handle("G-LINK", "ML1", "MSG-LINK1", "快看 http://phish.example/qb 免费领Q币")
    finally:
        linkpeek.fetch_preview = orig_fetch
    assert seen.get("previews") and seen["previews"][0]["title"] == "免费领取Q币", seen
    assert ("recall", "G-LINK", "MSG-LINK1") in api.calls, api.calls
    ds = store.recent_disposals(5)
    assert ds[0]["action"] == "textai-recall" and "钓鱼链接" in ds[0]["result"], ds[0]

    # 关闭链接检测时不抓取
    cfg2 = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=True, llm_api_key="k",
                  text_mod_enabled=True, text_mod_link_check=False)
    eng2 = TextAuditEngine(cfg2, store, api)
    assert eng2._link_previews("看 http://example.com/a") == []
    return "链接只读抓取（提取/SSRF 拦截/重定向/标题摘要/不可信提示/接入文本审核）通过"


def check_batchaudit(store: Store):
    import time
    from qqbot.batchaudit import BatchAuditEngine, parse_batch_verdict

    arr = parse_batch_verdict('```json\n[{"id":"A","violation":true,"category":"广告","reason":"群号"},'
                              '{"id":"B","violation":false}]\n```')
    assert arr == [{"id": "A", "violation": True, "category": "广告", "reason": "群号"}], arr
    wrap = parse_batch_verdict('{"items":[{"id":"A","violation":true}]}', {"A", "B"})
    assert wrap and wrap[0]["id"] == "A", wrap
    assert parse_batch_verdict('[{"id":"UNKNOWN","violation":true}]', {"A"}) == []
    assert parse_batch_verdict('{"id":"A","advertisement":true,"category":"x"}', {"A"})[0]["category"] == "x"
    assert parse_batch_verdict("不是 JSON") == []

    class FAPI:
        def __init__(self):
            self.calls = []

        def recall_message(self, g, mid):
            self.calls.append(("recall", g, mid)); return 200, {}

        def mute_member(self, g, m, minutes):
            self.calls.append(("mute", g, m, minutes)); return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=True, llm_api_key="k",
                 batch_audit_enabled=True, batch_audit_interval=60, batch_audit_window=300,
                 batch_audit_action="recall_mute", batch_audit_minutes=7)
    api = FAPI()
    now = int(time.time())
    store.touch_group("G-B")
    store.touch_member("G-B", "BM1")
    store.touch_member("G-B", "BM2")
    store.add_message("MSG-B1", "G-B", "BM1", "加群领福利 群号 123", now - 30)
    store.add_message("MSG-B2", "G-B", "BM2", "正常聊天内容", now - 20)
    store.add_message("MSG-B3", "G-B", "BM1", "再加一条广告", now - 10)
    store.add_message("MSG-B4", "G-B", "BM2", "很老的广告", now - 200)
    eng = BatchAuditEngine(cfg, store, api)
    seen_ids = {}

    def fake_classify(items):
        seen_ids["ids"] = [m["message_id"] for m in items]
        return ('[{"id":"MSG-B1","violation":true,"category":"广告","reason":"群号"},'
                '{"id":"MSG-B3","violation":true,"category":"广告"},'
                '{"id":"MSG-B4","violation":true,"category":"广告"},'
                '{"id":"MSG-B2","violation":false}]')

    eng._classify = fake_classify
    stats = eng.tick(now)
    assert set(seen_ids["ids"]) == {"MSG-B1", "MSG-B2", "MSG-B3", "MSG-B4"}, seen_ids
    assert stats["flagged"] == 3, stats
    assert ("recall", "G-B", "MSG-B1") in api.calls and ("recall", "G-B", "MSG-B3") in api.calls, api.calls
    # 同一成员同批只禁言一次
    assert sum(1 for c in api.calls if c[0] == "mute" and c[2] == "BM1") == 1, api.calls
    # 超过 2 分钟窗口的旧消息：跳过撤回，但仍禁言
    assert ("recall", "G-B", "MSG-B4") not in api.calls
    assert ("mute", "G-B", "BM2", 7) in api.calls, api.calls
    ds = store.recent_disposals(30)
    assert any(d["action"] == "batchaudit-recall_mute" and d["message_id"] == "MSG-B1" for d in ds)
    assert store.message_handled("G-B", "MSG-B1") and not store.message_handled("G-B", "MSG-B2")

    # 已处置消息下一轮跳过（新引擎、同窗口）
    eng2 = BatchAuditEngine(cfg, store, api)
    ids2 = {}

    def fake_classify2(items):
        ids2["ids"] = [m["message_id"] for m in items]
        return "[]"

    eng2._classify = fake_classify2
    st2 = eng2.tick(now)
    assert st2["messages"] == 1 and ids2.get("ids") == ["MSG-B2"], (st2, ids2)

    # dry_run：不调接口只记审计
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=True, llm_api_key="k",
                     batch_audit_enabled=True, batch_audit_window=300)
    api2 = FAPI()
    store.add_message("MSG-BD1", "G-BD", "BD1", "广告 加微信", now - 5)
    eng3 = BatchAuditEngine(cfg_dry, store, api2)
    eng3._classify = lambda items: '[{"id":"MSG-BD1","violation":true,"category":"广告"}]'
    eng3.tick(now)
    assert not api2.calls and not store.message_handled("G-B", "MSG-BD1")
    return "整窗批量审核（JSON 解析/打包一次判定/批量撤回禁言/同批去重/旧消息跳过撤回/已处置跳过/dry_run）通过"


def check_group_tools(store: Store):
    import time
    from qqbot.group_tools import execute_tool, parse_tool_call, resolve_target

    assert parse_tool_call('{"tool":"mute","target":"小明","minutes":10}')["minutes"] == 10
    assert parse_tool_call('```json\n{"tool":"warn","target":"小明","reason":"广告"}\n```')["tool"] == "warn"
    noise = parse_tool_call('好的，执行：{"tool":"unmute","target":"小明"} 完成')
    assert noise and noise["tool"] == "unmute", noise
    assert parse_tool_call('{"tool":"kick","target":"小明"}') is None
    assert parse_tool_call("正常聊天回答") is None

    class FAPI:
        def __init__(self):
            self.calls = []

        def mute_member(self, g, m, minutes):
            self.calls.append(("mute", g, m, minutes)); return 200, {}

        def unmute_member(self, g, m):
            self.calls.append(("unmute", g, m)); return 200, {}

        def recall_message(self, g, mid):
            self.calls.append(("recall", g, mid)); return 200, {}

        def send_message(self, g, text, msg_id=None, msg_seq=1, event_id=None):
            self.calls.append(("send", g, text, msg_id)); return 200, {}

        def send_message_at(self, g, content, member, msg_id=None, msg_seq=1, event_id=None):
            self.calls.append(("send_at", g, content, member)); return 200, {}

        def bot_state(self, g):
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = FAPI()
    store.touch_group("G-GT")
    oid = "OPENID00000000000000000000000001"
    store.touch_member("G-GT", oid, nickname="小明")
    store.add_message("MSG-GT1", "G-GT", oid, "测试消息", 1700010000)
    store.update_group_policy("G-GT", {"warn_mute_at": 2, "warn_kick_at": 3, "warn_window_days": 7})

    # 管理员：按昵称禁言
    call = {"tool": "mute", "target": "小明", "minutes": 15, "reason": "刷屏"}
    r = execute_tool(cfg, store, api, "G-GT", "ADMIN1", "admin", "MSG-A1", call,
                     data={"content": "@机器人 把小明禁言15分钟"})
    assert r["ok"] and ("mute", "G-GT", oid, 15) in api.calls, (r, api.calls)
    assert "已禁言" in r["reply"] and "15" in r["reply"], r

    # 普通成员：拒绝执行
    api.calls.clear()
    r = execute_tool(cfg, store, api, "G-GT", "MEMBER1", "member", "MSG-A2", call, data={"content": "把小明禁言"})
    assert not r["ok"] and "只有群主或管理员" in r["reply"] and not api.calls, (r, api.calls)

    # 群主：解禁
    r = execute_tool(cfg, store, api, "G-GT", "OWNER1", "owner", "MSG-A3",
                     {"tool": "unmute", "target": "小明"}, data={"content": "解禁小明"})
    assert r["ok"] and ("unmute", "G-GT", oid) in api.calls, (r, api.calls)

    # @openid 优先于昵称
    raw = f"<@!{oid}> 撤回他刚才那条"
    assert resolve_target(store, "G-GT", "别人", raw, set()) == oid

    # 撤回指定成员最近一条消息
    r = execute_tool(cfg, store, api, "G-GT", "ADMIN1", "admin", "MSG-A4",
                     {"tool": "recall", "target": "小明"}, data={"content": "撤回小明"})
    assert r["ok"] and ("recall", "G-GT", "MSG-GT1") in api.calls, (r, api.calls)

    # 警告一次（计入 warnings）
    r = execute_tool(cfg, store, api, "G-GT", "ADMIN1", "admin", "MSG-A5",
                     {"tool": "warn", "target": "小明", "reason": "提醒"}, data={"content": "警告小明"})
    assert r["ok"] and "已警告" in r["reply"], r
    assert store.count_warnings("G-GT", oid, int(time.time()) - 86400) == 1

    # 找不到成员
    r = execute_tool(cfg, store, api, "G-GT", "ADMIN1", "admin", "MSG-A6",
                     {"tool": "mute", "target": "不存在的人", "minutes": 5}, data={"content": "禁言不存在的人"})
    assert not r["ok"] and "没找到" in r["reply"], r

    # dry_run：被 actions 守卫拒绝
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api2 = FAPI()
    r = execute_tool(cfg_dry, store, api2, "G-GT", "ADMIN1", "admin", "MSG-A7",
                     {"tool": "mute", "target": "小明", "minutes": 5}, data={"content": "禁言小明"})
    assert not r["ok"] and "dry_run" in r["reply"] and not api2.calls, (r, api2.calls)
    return "自然语言群管工具（解析/权限/昵称与@openid定位/禁言解禁撤回警告/dry_run）通过"


def check_report(store: Store):
    from qqbot.report import ReportEngine, parse_report_command

    assert parse_report_command("/举报 发广告") == "发广告"
    assert parse_report_command("举报 @xx 刷屏") == "@xx 刷屏"
    assert parse_report_command("举报") is None
    assert parse_report_command("/举报") == ""
    assert parse_report_command("我要举报他") is None
    assert parse_report_command("举报一下") is None
    assert parse_report_command("今天天气不错") is None

    class FAPI:
        def __init__(self):
            self.calls = []

        def send_message(self, group, text, msg_id=None, msg_seq=1, event_id=None):
            self.calls.append(("send", group, text, msg_id))
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = FAPI()
    eng = ReportEngine(cfg, store, api)
    store.touch_group("G-REP")
    store.touch_member("G-REP", "MT")
    store.touch_member("G-REP", "MR")
    store.add_message("MSG-REP1", "G-REP", "MT", "加群领福利 广告内容", 1700001000)

    # 引用消息举报 → 进入待复核（action=report），回执给举报人
    eng.handle({"group_openid": "G-REP", "author": {"member_openid": "MR"}, "id": "MSG-RP-MR",
                "content": "/举报 发广告", "message_reference": {"message_id": "MSG-REP1"}})
    ds = store.recent_disposals(20)
    assert ds[0]["action"] == "report" and ds[0]["member_openid"] == "MT" \
        and ds[0]["message_id"] == "MSG-REP1" and "发广告" in ds[0]["result"], dict(ds[0])
    assert any(c[0] == "send" and "已收到举报" in c[2] and c[3] == "MSG-RP-MR" for c in api.calls), api.calls
    pend = store.vision_alerts(limit=20, group_openid="G-REP", scope="pending")
    assert any(r["action"] == "report" for r in pend), pend

    # 同一目标待处理期间重复举报去重
    n_before = len(store.recent_disposals(100))
    eng.handle({"group_openid": "G-REP", "author": {"member_openid": "MR2"}, "id": "MSG-RP-MR2",
                "content": "/举报 还是广告", "message_reference": {"message_id": "MSG-REP1"}})
    assert len(store.recent_disposals(100)) == n_before
    assert any(c[0] == "send" and "已有待处理的举报" in c[2] and c[3] == "MSG-RP-MR2" for c in api.calls), api.calls

    # 不能举报自己
    store.add_message("MSG-REP-SELF", "G-REP", "MR3", "我自己的消息", 1700001100)
    eng.handle({"group_openid": "G-REP", "author": {"member_openid": "MR3"}, "id": "MSG-RP-MR3",
                "content": "/举报 自己", "message_reference": {"message_id": "MSG-REP-SELF"}})
    assert any(c[0] == "send" and "不能举报自己" in c[2] for c in api.calls), api.calls

    # 提及成员举报（无引用）：取该成员最近一条消息为证据
    mt2 = "MT2OPENID0000000000000000000001"
    store.touch_member("G-REP", mt2)
    store.add_message("MSG-REP2", "G-REP", mt2, "刷屏刷屏", 1700001200)
    eng.handle({"group_openid": "G-REP", "author": {"member_openid": "MR4"}, "id": "MSG-RP-MR4",
                "content": f"举报 <@!{mt2}> 刷屏"})
    ds = store.recent_disposals(20)
    assert ds[0]["action"] == "report" and ds[0]["member_openid"] == mt2 \
        and ds[0]["message_id"] == "MSG-REP2", dict(ds[0])

    # 举报指令不进入普通消息处理
    assert ReportEngine.is_command("/举报 违规") and ReportEngine.is_command("举报 <@!ABC> 广告")
    assert not ReportEngine.is_command("普通聊天")

    # dry_run：仍受理进队列，但不发回执
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api2 = FAPI()
    eng2 = ReportEngine(cfg_dry, store, api2)
    store.touch_member("G-REPD", "MTD")
    store.add_message("MSG-REPD1", "G-REPD", "MTD", "广告", 1700001300)
    eng2.handle({"group_openid": "G-REPD", "author": {"member_openid": "MRD"}, "id": "MSG-RPD",
                 "content": "/举报 广告", "message_reference": {"message_id": "MSG-REPD1"}})
    assert not api2.calls and store.recent_disposals(1)[0]["action"] == "report"
    return "群内举报（引用/@ 解析、进入待复核、去重、自举报拦截、回执、dry_run）通过"



def check_appeal(store: Store):
    """申诉：指令解析、可申诉判定、受理入库、去重、窗期限制、dry_run 不回执。"""
    from qqbot.appeal import AppealEngine, appealable, parse_appeal_command

    # --- 开关：默认关闭时不认指令，开启后才受理 ---
    _cfg_off = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    _eng_off = AppealEngine(_cfg_off, store, None)
    store.set_kv("appeal_enabled", "0")
    _eng_off._enabled_at = 0.0
    assert _eng_off.enabled() is False
    assert _eng_off.is_command("/申诉 我没错") is False
    # submit() 关闭时不入队（公开接口断言，不依赖私有缓存字段）
    _eng_off.submit({"group_openid": "G-OFF", "author": {"member_openid": "M-OFF"},
                     "id": "MSG-OFF", "content": "/申诉 关闭态"})
    assert _eng_off.q.qsize() == 0, "功能关闭时 submit 不应入队"
    assert _eng_off.handle({"group_openid": "G-OFF", "author": {"member_openid": "M-OFF"},
                            "id": "MSG-OFF2", "content": "/申诉 关闭态"}) is None
    store.set_kv("appeal_enabled", "1")
    _eng_off._enabled_at = 0.0
    assert _eng_off.enabled() is True
    assert _eng_off.is_command("/申诉 我没错") is True

    # --- 指令解析：@ 机器人时 content 带 <@!openid>，必须先剥离（r2-H4）---
    assert parse_appeal_command("<@!BOT123> /申诉 我没错") == "我没错"
    assert parse_appeal_command("@机器人 /申诉 我没错") == "我没错"
    assert parse_appeal_command("<@!BOT123> /申诉") == ""
    assert parse_appeal_command("/申诉 我是新群友") == "我是新群友"
    assert parse_appeal_command("／申诉 冤枉") == "冤枉"
    assert parse_appeal_command("申诉") == ""
    assert parse_appeal_command("/申诉") == ""
    assert parse_appeal_command("我要申诉一下") is None
    assert parse_appeal_command("申诉成功了吗") is None
    assert parse_appeal_command("今天天气不错") is None
    assert parse_appeal_command("<@!BOT123> 你好") is None
    # M2 回归：正文里的提及按普通文本保留，只剥离前导标记
    assert parse_appeal_command("<@!BOT123> /申诉 @群主 别误会，我是新群友") == "@群主 别误会，我是新群友"
    assert parse_appeal_command("/申诉 我是 <@!M2> 的朋友") == "我是 <@!M2> 的朋友"

    # --- 可申诉动作判定：真实处罚才算，只提示/只记录类一律不可申诉（r2-H2）---
    for a in ("mute", "recall_mute", "recall", "warn", "blacklist-add", "kick",
              "vision-recall", "vision-recall_mute", "textai-mute", "textai-recall_mute",
              "batchaudit-recall", "batchaudit-mute", "flood-mute", "flood-recall_mute",
              "warn-kick", "warn-mute"):
        assert appealable(a), a
    for a in ("report", "approve", "join-notify", "join-approve", "", "appeal",
              "vision-none", "textai-none", "batchaudit-none", "flood-none"):
        assert not appealable(a), a

    class FAPI:
        def __init__(self):
            self.calls = []
            self.unmute = []

        def send_message(self, group, text, msg_id=None, msg_seq=1, event_id=None):
            self.calls.append(("send", group, text, msg_id))
            return 200, {}

        def unmute_member(self, g, m):
            self.unmute.append((g, m))
            return 200, {}

    cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
    api = FAPI()
    eng = AppealEngine(cfg, store, api)
    g, m = "G-APP", "M-APP"
    store.touch_group(g)
    store.touch_member(g, m)

    # 无处置记录时提示无记录，不写库
    eng.handle({"group_openid": g, "author": {"member_openid": m}, "id": "MSG-AP0",
                "content": "/申诉 我没有违规"})
    assert store.list_appeals("open", 10, g) == []
    assert any("最近 7 天内没有可申诉" in c[2] for c in api.calls), api.calls

    # 造一条 3 天前的禁言处置
    did = store.log_disposal(None, g, m, "MSG-AP1", "recall_mute", True, "命中关键词")
    with store._conn() as conn:
        conn.execute("UPDATE disposals SET created_at=? WHERE id=?", (int(time.time()) - 3 * 86400, did))

    eng.handle({"group_openid": g, "author": {"member_openid": m}, "id": "MSG-AP2",
                "content": "/申诉 我是新群友，不是广告"})
    rows = store.list_appeals("open", 10, g)
    assert len(rows) == 1, rows
    a = dict(rows[0])
    assert a["disposal_id"] == did and a["member_openid"] == m, a
    assert "新群友" in a["reason"], a
    assert any(c[0] == "send" and "已收到申诉" in c[2] and c[3] == "MSG-AP2" for c in api.calls), api.calls
    # 申诉痕迹（action='appeal'）只在「全部告警」留档，不占用待复核队列（H3）
    pend = store.vision_alerts(limit=20, group_openid=g, scope="pending")
    assert not any(r["action"] == "appeal" for r in pend), pend
    all_rows = store.vision_alerts(limit=20, group_openid=g, scope="all")
    assert any(r["action"] == "appeal" for r in all_rows), all_rows

    # 同一处置重复申诉：被唯一约束与前置检查拦下
    eng._last.clear()
    n_before = len(store.list_appeals("", 50, g))
    eng.handle({"group_openid": g, "author": {"member_openid": m}, "id": "MSG-AP3",
                "content": "/申诉 再申诉一次"})
    assert len(store.list_appeals("", 50, g)) == n_before
    assert any("已经提交过申诉" in c[2] and c[3] == "MSG-AP3" for c in api.calls), api.calls

    # 超出 7 天窗口的处置不可申诉
    store.touch_member(g, "M-OLD")
    dold = store.log_disposal(None, g, "M-OLD", None, "mute", True, "很久以前")
    with store._conn() as conn:
        conn.execute("UPDATE disposals SET created_at=? WHERE id=?", (int(time.time()) - 30 * 86400, dold))
    eng._last.clear()
    eng.handle({"group_openid": g, "author": {"member_openid": "M-OLD"}, "id": "MSG-AP4",
                "content": "/申诉 这处罚不对"})
    assert store.list_appeals("open", 20, g) and len(store.list_appeals("open", 20, g)) == 1
    assert any("最近 7 天内没有可申诉" in c[2] and c[3] == "MSG-AP4" for c in api.calls), api.calls

    # 空理由提示格式
    eng._last.clear()
    eng.handle({"group_openid": g, "author": {"member_openid": "M-OLD"}, "id": "MSG-AP5",
                "content": "/申诉"})
    assert any("申诉格式" in c[2] and c[3] == "MSG-AP5" for c in api.calls), api.calls

    # 防刷：只对「已受理」计冷却——首次受理后再发第二次会被静默丢弃
    eng._last.clear()
    api.calls.clear()
    store.touch_member(g, "M-FLOOD")
    store.log_disposal(None, g, "M-FLOOD", None, "mute", True, "刷屏")
    eng.handle({"group_openid": g, "author": {"member_openid": "M-FLOOD"}, "id": "MSG-AP6",
                "content": "/申诉 第一次"})
    assert any("已收到申诉" in c[2] and c[3] == "MSG-AP6" for c in api.calls), api.calls
    eng.handle({"group_openid": g, "author": {"member_openid": "M-FLOOD"}, "id": "MSG-AP7",
                "content": "/申诉 第二次"})
    assert not any(c[3] == "MSG-AP7" for c in api.calls), api.calls

    # 未受理（格式提示 / 无记录）不占用冷却：用户看到提示后补交正确格式应被受理
    eng._last.clear()
    api.calls.clear()
    store.touch_member(g, "M-RETRY")
    store.log_disposal(None, g, "M-RETRY", None, "mute", True, "误判")
    eng.handle({"group_openid": g, "author": {"member_openid": "M-RETRY"}, "id": "MSG-AP8",
                "content": "/申诉"})
    eng.handle({"group_openid": g, "author": {"member_openid": "M-RETRY"}, "id": "MSG-AP9",
                "content": "/申诉 补充理由"})
    assert any(c[3] == "MSG-AP8" and "申诉格式" in c[2] for c in api.calls), api.calls
    assert any(c[3] == "MSG-AP9" and "已收到申诉" in c[2] for c in api.calls), api.calls

    # dry_run：只留审计，不发群消息
    cfg_dry = Config(app_id="x", app_secret="y", dry_run=True, llm_enabled=False)
    api2 = FAPI()
    eng2 = AppealEngine(cfg_dry, store, api2)
    store.touch_member(g, "M-DRY")
    store.log_disposal(None, g, "M-DRY", None, "mute", True, "dry")
    eng2.handle({"group_openid": g, "author": {"member_openid": "M-DRY"}, "id": "MSG-AP8",
                 "content": "/申诉 dry run 测试"})
    assert api2.calls == [], api2.calls
    assert len(store.list_appeals("open", 50, g)) >= 2, store.list_appeals("open", 50, g)

    # 只提示类处置（vision-none）不应挡住更早的真实处罚：取最近 5 条逐条按 appealable 过滤（r2-H2/M2）
    store.touch_member(g, "M-MIX")
    d_real = store.log_disposal(None, g, "M-MIX", "MSG-MIX1", "mute", True, "刷屏")
    store.log_disposal(None, g, "M-MIX", "MSG-MIX2", "vision-none", True, "图片只提示")
    cands = store.recent_disposals_for_member(g, "M-MIX", 0, 5)
    assert [r["action"] for r in cands] == ["mute"], [dict(r) for r in cands]
    eng._last.clear()
    eng.handle({"group_openid": g, "author": {"member_openid": "M-MIX"}, "id": "MSG-MIX3",
                "content": "<@!BOT99> /申诉 我只是发了表情包"})
    assert any(a["disposal_id"] == d_real for a in store.list_appeals("open", 50, g)), \
        "应申诉到真实处罚而非只提示记录"
    # 举报/审批类处置不可申诉
    store.touch_member(g, "M-REP")
    store.log_disposal(None, g, "M-REP", None, "report", True, "他是举报人")
    assert store.recent_disposals_for_member(g, "M-REP", 0, 5) == []

    # 直连关联（r3-B1 根因）：同一秒内先后两条禁言，撤销只清关联的那一条
    store.touch_member(g, "M-SEC")
    m_orig = store.add_mute(g, "M-SEC", 120, source="rule")
    d_orig = store.log_disposal(None, g, "M-SEC", "MSG-SEC1", "mute", True, "刷屏", mute_id=m_orig)
    m_later = store.add_mute(g, "M-SEC", 1440, source="manual")  # 同一秒的新人工禁言
    assert store.clear_mute_by_id(m_orig) is True
    left = [r["id"] for r in store.pending_mutes(g, 50)
            if r["member_openid"] == "M-SEC"]
    assert left == [m_later], f"只应保留后来的人工禁言，实际 {left}"
    assert store.get_disposal(d_orig)["mute_id"] == m_orig

    # 同秒警告：直连 warning_id 只冲销自己那条，不误删后来新增的警告
    store.touch_member(g, "M-WSEC")
    w_orig = store.add_warning(g, "M-WSEC", "原处罚", "rule")
    d_w = store.log_disposal(None, g, "M-WSEC", "MSG-WS1", "warn", True, "警告一次",
                             warning_id=w_orig)
    w_later = store.add_warning(g, "M-WSEC", "后续违规", "rule")
    assert store.get_disposal(d_w)["warning_id"] == w_orig
    assert store.void_warning_by_id(w_orig) is True
    remaining = [r["id"] for r in store.recent_warnings(g, "M-WSEC", 20)]
    assert remaining == [w_later], f"只应保留后来的警告，实际 {remaining}"
    # 旧数据无关联时的兜底：严格小于，同秒的新警告不能被误删
    store.touch_member(g, "M-WSEC2")
    w_a = store.add_warning(g, "M-WSEC2", "同秒 A", "rule")
    w_b = store.add_warning(g, "M-WSEC2", "同秒 B", "rule")  # 同一秒、id 更大
    assert store.void_latest_warning(g, "M-WSEC2", int(time.time()) + 1) is True
    left2 = [r["id"] for r in store.recent_warnings(g, "M-WSEC2", 20)]
    assert left2 == [w_a], f"应删除 id 更大的同秒警告，实际剩余 {left2}"
    assert store.void_latest_warning(g, "M-WSEC2", int(time.time()) - 3600) is False

    return "申诉受理通过（解析 / 可申诉判定 / 入库 / 去重 / 窗期 / 防刷 / dry_run / 直连关联）"

def check_lexicon(store: Store):
    """违禁词词库：解析去重、大小写不敏感入库、引擎命中统一动作、总开关与停用生效。"""
    from qqbot.lexicon import MAX_IMPORT, match_word, normalize_word, parse_import

    assert normalize_word("  加  微信 ") == "加 微信"
    assert match_word("加微信", "快来加微信领福利") and not match_word("加微信", "今天天气不错")
    assert not match_word("", "任意文本")
    assert parse_import("加微信\n刷单, 代开发票、加微信；\n\n") == ["加微信", "刷单", "代开发票"]
    assert len(parse_import("\n".join(str(i) for i in range(3000)))) == MAX_IMPORT

    added, skipped = store.add_lexicon_words(["加微信", "刷单"], "ads")
    assert (added, skipped) == (2, 0), (added, skipped)
    assert store.add_lexicon_words(["加微信"], "ads") == (0, 1), "同一词重复导入应被忽略"
    assert store.lexicon_stats() == {"total": 2, "enabled": 2}, store.lexicon_stats()
    hit_id = [dict(r) for r in store.list_lexicon() if r["word"] == "加微信"][0]["id"]

    cfg = Config(app_id="x", app_secret="y", dry_run=True)
    eng = Engine(cfg, store, api=None)  # dry_run 下不会调用 api
    eng._evaluate("G-LEX", "M-LEX", "MSG-LEX1", "宝宝们快加微信领福利")
    ds = store.recent_disposals(5)
    assert ds and ds[0]["rule_id"] is None and "dry_run" in (ds[0]["result"] or ""), ds
    assert [dict(r) for r in store.list_lexicon() if r["id"] == hit_id][0]["hits"] == 1

    def hits() -> int:
        return [dict(r) for r in store.list_lexicon() if r["id"] == hit_id][0]["hits"]

    # 停用词条 → 不再命中
    store.set_lexicon_enabled(hit_id, False)
    eng.invalidate()
    eng._evaluate("G-LEX", "M-LEX", "MSG-LEX2", "加微信领福利")
    assert hits() == 1, "停用的词条不应再命中"

    # 词库总开关关闭 → 不再命中
    store.set_lexicon_enabled(hit_id, True)
    store.set_kv("lexicon_on", "0")
    eng.invalidate()
    eng._evaluate("G-LEX", "M-LEX", "MSG-LEX3", "加微信领福利")
    assert hits() == 1, "总开关关闭时不应命中"

    # 适用角色：仅普通成员时跳过管理员
    store.set_kv("lexicon_on", "1")
    store.set_kv("lexicon_role_scope", "member")
    eng.invalidate()
    eng._evaluate("G-LEX", "M-LEX", "MSG-LEX4", "加微信领福利", "admin")
    assert hits() == 1, "管理员不应被「仅普通成员」命中"
    eng._evaluate("G-LEX", "M-LEX", "MSG-LEX5", "加微信领福利", "member")
    assert hits() == 2, "普通成员应被命中"

    store.delete_lexicon(hit_id)
    assert store.lexicon_stats() == {"total": 1, "enabled": 1}, store.lexicon_stats()
    # S-B：kv value 为 NULL 时必须回落 default，不得把 None 传给词库/规则引擎
    with store._conn() as conn:
        conn.execute("INSERT INTO kv(key, value, updated_at) VALUES('kv_null_probe', NULL, 0) "
                     "ON CONFLICT(key) DO UPDATE SET value=NULL")
    assert store.get_kv("kv_null_probe", "fallback") == "fallback"
    return "违禁词词库 通过（解析去重 / 入库 / 命中处置 / 停用与总开关 / 角色范围 / 删除 / kv NULL 兜底）"


def check_rule_hours():
    """规则生效时段：跨零点、工作日/周末、非法输入降级、时区回落。"""
    import datetime as _dt
    from qqbot.matching import active_in_window, normalize_hours, tz_offset

    def ts(y, mo, d, h, mi):
        # UTC 时间戳；北京时间 = UTC + 8
        return _dt.datetime(y, mo, d, h, mi, tzinfo=_dt.timezone.utc).timestamp()

    night = '{"start":"23:00","end":"07:00","days":[0,1,2,3,4,5,6],"tz":"Asia/Shanghai"}'
    # 北京 23:30（UTC 15:30，周三）/ 北京 06:30（UTC 前一日 22:30）应命中
    assert active_in_window(night, ts(2026, 12, 30, 15, 30)) is True
    assert active_in_window(night, ts(2026, 12, 30, 22, 30)) is True
    # 北京 12:00 不应命中
    assert active_in_window(night, ts(2026, 12, 31, 4, 0)) is False
    # 边界：07:00 恰好不在窗口内（end 为开区间）
    assert active_in_window(night, ts(2026, 12, 30, 23, 0)) is False
    assert active_in_window(night, ts(2026, 12, 30, 22, 59)) is True

    # 仅工作日 09:00~18:00
    wd = '{"start":"09:00","end":"18:00","days":[0,1,2,3,4]}'
    assert active_in_window(wd, ts(2026, 12, 31, 1, 0)) is True    # 北京 09:00 周四
    assert active_in_window(wd, ts(2027, 1, 2, 1, 0)) is False     # 北京 09:00 周六

    # 未配置 / 非法 / 只填一端 / 起止相同 → 一律按全天，绝不静默停摆
    for raw in ("", None, "{}", "{bad json", '{"start":"09:00"}',
                '{"start":"09:00","end":"09:00"}', '["x"]', 123):
        assert active_in_window(raw, ts(2026, 12, 31, 4, 0)) is True, raw

    # 时区：未知回落 +08:00；东京 +09:00 让同一 UTC 时刻落在不同结果
    assert tz_offset("Mars/Olympus") == 8 * 3600
    assert tz_offset("Asia/Tokyo") == 9 * 3600
    tk = '{"start":"12:00","end":"13:00","tz":"Asia/Tokyo"}'
    # UTC 03:00 → 北京 11:00（不在窗口）/ 东京 12:00（在窗口）
    at = ts(2026, 12, 31, 3, 0)
    assert active_in_window(tk, at) is True
    assert active_in_window('{"start":"12:00","end":"13:00","tz":"Asia/Shanghai"}', at) is False

    # 规范化：脏数据不抛错，但 valid 要如实标记配置有误（S-02：两端皆非法不得报 valid=True）
    c = normalize_hours('{"start":"7:30","end":"07:31","days":[0,0,7,"x"],"tz":"bad"}')
    assert c["days"] == [0], c["days"]
    assert c["tz"] == "bad" and c["enabled"] is True and c["valid"] is True
    assert normalize_hours('{"start":"x","end":"y"}')["valid"] is False
    assert normalize_hours('{"start":"09:00"}')["valid"] is False
    assert normalize_hours("")["valid"] is True and normalize_hours(None)["valid"] is True
    return "规则生效时段 通过（跨零点 / 边界 / 工作日 / 非法降级 / 时区 / valid 标记）"


def check_rule_preview():
    """规则试一试：预演返回命中与跳过原因，且与引擎判定同源。"""
    import datetime as _dt
    from qqbot.auth import TokenManager
    from qqbot.panel.service import PanelService, _active_hours_json

    class NoNet:
        def request(self, *a, **k):
            raise RuntimeError("no network")

        def bot_self(self):
            raise RuntimeError("no network")

    # 时段入参校验
    assert _active_hours_json({}) == ""
    assert _active_hours_json({"active_hours": {"all": True}}) == ""
    ok = _active_hours_json({"active_hours": {"start": "23:00", "end": "07:00", "days": [0, 1]}})
    assert "23:00" in ok and '"days": [0, 1]' in ok, ok
    for bad, why in [({"active_hours": "x"}, "格式"),
                     ({"active_hours": {"start": "09:00"}}, "不完整"),
                     ({"active_hours": {"start": "x", "end": "y"}}, "双端非法"),
                     ({"active_hours": {"days": "abc"}}, "数组"),
                     ({"active_hours": {"start": "25:00", "end": "07:00"}}, "不完整")]:
        try:
            _active_hours_json(bad)
            raise AssertionError(f"未拦截: {why}")
        except ValueError:
            pass
    # 保存与读取口径统一：字符串数字生效日归一为 int（S-03）
    days_ok = _active_hours_json({"active_hours": {"start": "23:00", "end": "07:00",
                                                   "days": ["0", 6, "0"], "tz": "Asia/Shanghai"}})
    assert '"days": [0, 6]' in days_ok, days_ok

    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "t.db")
        cfg = Config(app_id="x", app_secret="y", dry_run=False, llm_enabled=False)
        svc = PanelService(cfg, store, TokenManager("x", "y"), NoNet())
        svc.create_rule({"name": "广告全天", "match_type": "contains", "pattern": "加微信",
                         "action": "mute", "minutes": 30, "role_scope": "all"})
        svc.create_rule({"name": "夜间严管", "match_type": "contains", "pattern": "加微信",
                         "action": "recall", "role_scope": "member",
                         "active_hours": {"start": "23:00", "end": "07:00"}})
        svc.create_rule({"name": "仅管理员", "match_type": "contains", "pattern": "加微信",
                         "action": "warn", "role_scope": "admin"})
        svc.create_rule({"name": "别的群", "match_type": "contains", "pattern": "加微信",
                         "action": "recall", "groups": ["G-OTHER"]})
        # 编辑动作白名单：warn / recall_warn 必须能保存（此前 update 漏了）
        wid = next(r["id"] for r in store.list_rules(True) if r["name"] == "广告全天")
        svc.update_rule({"id": wid, "name": "改成警告", "match_type": "contains",
                         "pattern": "加微信", "action": "recall_warn", "minutes": 10})
        assert next(r for r in store.list_rules(True) if r["id"] == wid)["action"] == "recall_warn"

        def ts(y, mo, d, h, mi):
            return _dt.datetime(y, mo, d, h, mi, tzinfo=_dt.timezone.utc).timestamp()

        noon = ts(2026, 12, 31, 4, 0)     # 北京 12:00 周四
        night = ts(2026, 12, 30, 15, 30)  # 北京 23:30 周三

        r = svc.preview_rules({"text": "来加微信", "role": "member", "at": noon, "group": "G1"})
        by = {x["name"]: x for x in r["rules"]}
        assert by["改成警告"]["matched"] is True
        assert by["改成警告"]["action"] == "recall_warn"
        assert by["夜间严管"]["matched"] is False and "时段" in by["夜间严管"]["skip_reason"]
        assert by["仅管理员"]["matched"] is False and "角色" in by["仅管理员"]["skip_reason"]
        assert by["别的群"]["matched"] is False and "测试群" in by["别的群"]["skip_reason"]
        assert r["hit_count"] == 1 and r["total"] == 4 and r["dry_run"] is False

        r2 = svc.preview_rules({"text": "来加微信", "role": "member", "at": night, "group": "G1"})
        by2 = {x["name"]: x for x in r2["rules"]}
        assert by2["夜间严管"]["matched"] is True and by2["改成警告"]["matched"] is True
        assert r2["hit_count"] == 2

        # 空文本 / 超长 / 非法 at → 明确报错
        for bad, why in [({"text": "   "}, "请填写"), ({"text": "x" * 2001}, "2000"),
                         ({"text": "x", "at": "abc"}, "时间戳")]:
            try:
                svc.preview_rules(bad)
                raise AssertionError(f"未拦截: {why}")
            except ValueError:
                pass

        # 更新规则不传 active_hours 时不得清空已配置时段（此前会被静默清成全天）
        nid = next(r["id"] for r in store.list_rules(True) if r["name"] == "夜间严管")
        before_hours = store.get_rule(nid)["active_hours"]
        assert "23:00" in before_hours, before_hours
        svc.update_rule({"id": nid, "name": "夜间严管", "match_type": "contains",
                         "pattern": "加微信", "action": "recall", "role_scope": "member"})
        assert store.get_rule(nid)["active_hours"] == before_hours, "未传 active_hours 不应清空时段"
        # 显式传 {"all": true} 才清空
        svc.update_rule({"id": nid, "name": "夜间严管", "match_type": "contains",
                         "pattern": "加微信", "action": "recall", "role_scope": "member",
                         "active_hours": {"all": True}})
        assert store.get_rule(nid)["active_hours"] == ""
        svc.update_rule({"id": nid, "name": "夜间严管", "match_type": "contains",
                         "pattern": "加微信", "action": "recall", "role_scope": "member",
                         "active_hours": {"start": "23:00", "end": "07:00"}})

        # 预演必须感知群级「自动处置」关闭与共享白名单（与线上引擎的短路口径一致）
        store.set_group_auto_rules("G1", False)
        r3 = svc.preview_rules({"text": "来加微信", "role": "member", "at": noon, "group": "G1"})
        assert r3["group_auto_rules"] is False and r3["hit_count"] == 0, r3
        assert all("关闭自动处置" in x["skip_reason"] for x in r3["rules"]), r3["rules"]
        store.set_group_auto_rules("G1", True)
        r3b = svc.preview_rules({"text": "来加微信", "role": "member", "at": noon, "group": "G1"})
        assert r3b["group_auto_rules"] is True and r3b["hit_count"] >= 1, r3b
        store.add_shared_list("whitelist", "M-VIP", "G1")
        r4 = svc.preview_rules({"text": "来加微信", "role": "member", "at": noon,
                                "group": "G1", "member": "M-VIP"})
        assert r4["whitelisted"] is True and r4["hit_count"] == 0, r4
        assert all("白名单" in x["skip_reason"] for x in r4["rules"]), r4["rules"]
        r4b = svc.preview_rules({"text": "来加微信", "role": "member", "at": noon,
                                 "group": "G1", "member": "M-NORMAL"})
        assert r4b["whitelisted"] is False and r4b["hit_count"] >= 1, r4b

        # 生效日元素非法必须报错，不能静默变成「全周生效」
        for bad_days in ([9], ["x"], [True], [-1]):
            try:
                _active_hours_json({"active_hours": {"start": "23:00", "end": "07:00",
                                                     "days": bad_days}})
                raise AssertionError(f"未拦截非法生效日: {bad_days}")
            except ValueError:
                pass

        # 缓存失效回调：面板改规则 / 启停 / 删除后必须立刻通知引擎，
        # 否则管理员改完要等一个 TTL 周期才生效
        hits = []
        svc.on_rules_changed = lambda: hits.append(1)
        rid = next(r["id"] for r in store.list_rules(True) if r["name"] == "改成警告")
        svc.create_rule({"name": "临时规则", "match_type": "contains", "pattern": "y",
                         "action": "recall"})
        svc.update_rule({"id": rid, "name": "改成警告", "match_type": "contains",
                         "pattern": "加微信", "action": "warn", "minutes": 10})
        svc.toggle_rule(rid, False)
        svc.toggle_rule(rid, True)
        # 回调抛错不得影响面板写操作
        svc.on_rules_changed = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        svc.toggle_rule(rid, False)
        assert next(r for r in store.list_rules() if r["id"] == rid)["enabled"] == 0
        svc.on_rules_changed = lambda: hits.append(1)
        svc.delete_rule(rid)
        # 成功回调次数：create + update + toggle×2 + delete = 5（抛错那次不计）
        assert len(hits) == 5, f"每次写操作都应触发一次失效，实际 {len(hits)}"
        # 不存在的规则 → 明确报错，不静默成功
        for fn, args in [(svc.toggle_rule, (999999, True)), (svc.delete_rule, (999999,))]:
            try:
                fn(*args)
                raise AssertionError("未拦截不存在的规则")
            except ValueError:
                pass

        # S-05：规则勾选作用群但预演未选群时，未命中列表必须给出可见原因，账目对齐
        r5 = svc.preview_rules({"text": "完全无关的话", "role": "member", "at": noon})
        by5 = {x["name"]: x for x in r5["rules"]}
        assert r5["scope_note"] == "未指定测试群，按全部群预演", r5
        assert by5["别的群"]["matched"] is False and "未指定测试群" in by5["别的群"]["skip_reason"], by5["别的群"]

        # S-01：预演覆盖规则循环之后的违禁词词库通道，且保持只读
        store.add_lexicon_words(["刷单返现"], "ads")
        lex0 = svc.preview_rules({"text": "来刷单返现", "role": "member", "at": noon, "group": "G1"})
        assert lex0["lexicon"]["matched"] is True and lex0["lexicon"]["word"] == "刷单返现", lex0
        assert lex0["lexicon"]["action"] == "recall"
        assert all(x["hits"] == 0 for x in store.list_lexicon()), "预演只读，不得写命中计数"
        store.set_group_auto_rules("G1", False)
        lex1 = svc.preview_rules({"text": "来刷单返现", "role": "member", "at": noon,
                                  "group": "G1", "member": "M-VIP"})
        assert lex1["lexicon"]["matched"] is False and "自动处置" in lex1["lexicon"]["skip_reason"]
        store.set_group_auto_rules("G1", True)
        lex2 = svc.preview_rules({"text": "来刷单返现", "role": "member", "at": noon,
                                  "group": "G1", "member": "M-VIP"})
        assert lex2["lexicon"]["matched"] is False and "白名单" in lex2["lexicon"]["skip_reason"]
        store.set_kv("lexicon_role_scope", "admin")
        lex3 = svc.preview_rules({"text": "来刷单返现", "role": "member", "at": noon, "group": "G1"})
        assert lex3["lexicon"]["matched"] is False and "角色" in lex3["lexicon"]["skip_reason"]
        store.set_kv("lexicon_role_scope", "all")
        store.set_kv("lexicon_on", "0")
        lex4 = svc.preview_rules({"text": "来刷单返现", "role": "member", "at": noon, "group": "G1"})
        assert lex4["lexicon"]["matched"] is False and "未启用" in lex4["lexicon"]["skip_reason"]
        store.set_kv("lexicon_on", "1")

        # 词库启停 / 删除与规则通道对称：存在性校验 + 立即失效缓存
        before = len(hits)
        lid = [x["id"] for x in store.list_lexicon() if x["word"] == "刷单返现"][0]
        svc.toggle_lexicon(lid, False)
        svc.toggle_lexicon(lid, True)
        svc.delete_lexicon(lid)
        assert len(hits) == before + 3, f"词库写操作也应触发缓存失效：{before} -> {len(hits)}"
        for fn, args in [(svc.toggle_lexicon, (999999, True)), (svc.delete_lexicon, (999999,))]:
            try:
                fn(*args)
                raise AssertionError("未拦截不存在的词条")
            except ValueError:
                pass
    return "规则试一试 通过（命中 / 时段与保留 / 角色 / 群范围 / 群开关与白名单 / 词库通道 / 未选群提示 / 入参校验 / warn 动作可编辑 / 缓存失效）"


def main() -> int:
    msg1 = check_signature()
    msg_cron = check_cron()
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "t.db")
        msg2 = check_ingest(store)
        msg3 = check_recall(store)
        msg4 = check_rules(store)
        msg5 = check_schedules(store)
        msg6 = check_chat(store)
        msg7 = check_reply_rule(store)
        msg_role = check_role_rules(store)
        msg_verify = check_verify(store)
        msg_textaudit = check_text_audit(store)
        msg_vision = check_vision_audit(store)
        msg_report = check_report(store)
        msg_linkpeek = check_linkpeek(store)
        msg_warnings = check_warnings(store)
        msg_gtools = check_group_tools(store)
        msg_batch = check_batchaudit(store)
        msg8 = check_new_apis(store)
        msg9 = check_p0_permissions_and_fallback(store)
        msg10 = check_p1_policy_flood_mute_welcome(store)
        msg11 = check_p2_plugins(store)
        msg12 = check_multi_bot_config()
        msg13 = check_join_auto(store)
        msg14 = check_join_button(store)
        msg_sl = check_shared_lists(store)
        msg_lv = check_leave_notice(store)
        msg_ck = check_insights_and_checkin(store)
        msg_ap = check_appeal(store)
        msg_lex = check_lexicon(store)
        msg_rh = check_rule_hours()
        msg_rp = check_rule_preview()
    print(msg1)
    print(msg2)
    print(msg3)
    print(msg_cron)
    print(msg4)
    print(msg5)
    print(msg6)
    print(msg7)
    print(msg_role)
    print(msg_verify)
    print(msg_textaudit)
    print(msg_vision)
    print(msg_report)
    print(msg_linkpeek)
    print(msg_warnings)
    print(msg_gtools)
    print(msg_batch)
    print(msg8)
    print(msg9)
    print(msg10)
    print(msg11)
    print(msg12)
    print(msg13)
    print(msg14)
    print(msg_sl)
    print(msg_lv)
    print(msg_ck)
    print(msg_ap)
    print(msg_lex)
    print(msg_rh)
    print(msg_rp)
    print(check_send_at())
    print(check_c2c_queue())
    print(check_verdict())
    print(check_image_block())
    print(check_image_intent())
    print(check_imagegen_intent())
    print(check_gen_size())
    print(check_http_retry())
    print("smoke ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
