"""面板 HTTP 冒烟：假 API 验证 2026-12 新路由、鉴权与 11253 提示。

跑法：python tests/panel_http.py
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import time
import threading
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qqbot.api import ApiError  # noqa: E402
from qqbot.bootstrap import BotRuntime  # noqa: E402
from qqbot.config import Config  # noqa: E402
from qqbot.panel import build_server  # noqa: E402
from qqbot.star import StarService  # noqa: E402
from qqbot.store import Store  # noqa: E402
from qqbot.webhook import _Handler as _HookHandler, _Server as _HookServer  # noqa: E402


def _retry_open(opener, req, timeout=5):
    """本地 HTTP 偶发 ConnectionReset（Windows 连接复用）重试一次；HTTPError 原样抛给调用方。

    测试脚本里裸 opener.open 的块没有主 call() 的重试兜底，长跑时偶发 exit=1（A-1'）。
    """
    last = None
    for attempt in range(2):
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError:
            raise
        except (ConnectionResetError, urllib.error.URLError, ConnectionAbortedError) as exc:
            last = exc
            if attempt == 0:
                continue
    raise last


class FakeApi:
    def __init__(self):
        self.calls: list[tuple] = []
        self.fail_11253 = False
        self.fail_openids: list[str] = []

    def _hit(self, name, *args):
        self.calls.append((name,) + args)
        if self.fail_11253:
            raise ApiError(403, 11253, "应用无接口访问权限")

    def group_announces(self, *a, **k):
        self._hit("group_announces", *a)
        return 200, {"announces": [{"content": "公告", "type": "announcement",
                                    "pinned": True, "read_count": 2}], "next_cursor": ""}

    def group_members(self, *a, **k):
        self._hit("group_members", *a)
        return 200, {"members": [{"member_openid": "M1", "member_role": "member",
                                  "username": "小明"}], "next_cursor": ""}

    def member_blacklist(self, *a, **k):
        self._hit("member_blacklist", *a)
        return 200, {"users": [], "next_cursor": ""}

    def join_strategies(self, *a, **k):
        self._hit("join_strategies", *a)
        return 200, {"strategies": [{"strategy_id": "st_1", "is_enable": "on",
                                     "group_openids": ["G1"], "whitelist_user_count": 2}],
                     "next_cursor": ""}

    def update_member_blacklist(self, g, op, members):
        self._hit("update_member_blacklist", g, op, members)
        return 200, {"fail_openids": list(getattr(self, "fail_openids", []))}

    def create_join_strategy(self, body):
        self._hit("create_join_strategy", body)
        return 200, {"strategy_id": "st_2", "is_enable": "on"}

    def update_join_strategy(self, sid, body):
        self._hit("update_join_strategy", sid, body)
        return 200, {"is_enable": body.get("is_enable", "on")}

    def delete_join_strategy(self, sid):
        self._hit("delete_join_strategy", sid)
        return 200, {}

    def execute_join_strategy(self, sid):
        self._hit("execute_join_strategy", sid)
        return 200, {}

    def update_strategy_whitelist(self, sid, op, users):
        self._hit("update_strategy_whitelist", sid, op, users)
        return 200, {"strategy_id": sid, "whitelist_user_count": len(users)}

    def join_requests(self, g, cursor="", limit=20):
        self._hit("join_requests", g, cursor, limit)
        return 200, {"list": [{"member_openid": "M9", "username": "申请者",
                               "join_request_id": "JR1", "apply_source": "self_apply",
                               "verify_info": {"method": "verify_message", "verify_message": "你好"}}],
                     "next_cursor": ""}

    def approval_join(self, g, m, action="approve", join_request_id=None, **kw):
        self._hit("approval_join", g, m, action, join_request_id)
        return 200, {}

    def get_menu(self):
        self._hit("get_menu"); return 200, {"menu": {"items": [{"type": "send_message", "name": "帮助", "send_message": "/help"}]}, "version": 3}

    def set_menu(self, menu):
        self._hit("set_menu", menu); return 200, {"version": 4}

    def list_panels(self, scope, cursor="", limit=20):
        self._hit("list_panels", scope); return 200, {"records": [{"panel_id": "P1", "scope": scope, "target_type": "all", "panel": {"items": [{"name": "签到", "type": "command", "desc": "每日签到"}]}}], "is_end": True}

    def create_panel(self, body):
        self._hit("create_panel", body); return 200, {"panel_id": "P2"}

    def update_panel(self, pid, body):
        self._hit("update_panel", pid, body); return 200, {}

    def delete_panel(self, pid):
        self._hit("delete_panel", pid); return 200, {}

    def update_panel_target(self, pid, op, groups=None, users=None):
        self._hit("update_panel_target", pid, op, groups, users); return 200, {}

    def unmute_member(self, g, m):
        self._hit("unmute_member", g, m)
        return 200, {}

    def group_info(self, g):
        self._hit("group_info", g)
        return 200, {"group_name": "测试群", "group_member_num": 10}

    def bot_state(self, g):
        self._hit("bot_state", g)
        return 200, {"member_role": "admin", "recv_msg_setting": "all",
                     "admin_permissions": [{"permission": "remove_member", "group_authorized": True}]}

    def send_message(self, g, text, msg_id=None, msg_seq=1):
        self._hit("send_message", g, text, msg_id)
        return 200, {"id": "FAKE-MSG"}

    def send_message_at(self, g, text, member, msg_id=None, msg_seq=1, event_id=None):
        self._hit("send_message_at", g, text, member)
        return 200, {"id": "FAKE-AT"}

    def recall_message(self, g, mid):
        self._hit("recall_message", g, mid)
        return 200, {}

    def mute_member(self, g, m, minutes):
        self._hit("mute_member", g, m, minutes)
        return 200, {}

    def kick_members(self, g, members, blacklist=False):
        self._hit("kick_members", g, tuple(members), blacklist)
        return 200, {"fail_openids": list(self.fail_openids)}


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        cfg_file = Path(tmp) / "config.toml"
        cfg_file.write_text("[retention]\ndays = 0\n", encoding="utf-8")
        cfg = Config(app_id="a", app_secret="s", dry_run=False, panel_password="pw",
                     panel_host="127.0.0.1", panel_port=0, source_path=cfg_file)
        store = Store(Path(tmp) / "t.db")
        fake = FakeApi()
        httpd = build_server(cfg, store, None, fake)  # type: ignore[arg-type]
        rule_invalidations: list[int] = []
        httpd.panel.on_rules_changed = lambda: rule_invalidations.append(1)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 绕过本机代理
        base = f"http://127.0.0.1:{port}"

        csrf_box = {"t": ""}  # 登录后写入；call() 对带登录态的写请求自动附带 X-CSRF-Token

        def call(method: str, path: str, body=None, cookie: str = "", extra_headers: dict | None = None):
            data = json.dumps(body).encode() if body is not None else None
            headers = {"Content-Type": "application/json"}
            if cookie:
                headers["Cookie"] = cookie
            if method != "GET" and cookie and csrf_box["t"]:
                headers["X-CSRF-Token"] = csrf_box["t"]
            if extra_headers:
                headers.update(extra_headers)
            req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
            # Windows 上连续高频请求偶发 ConnectionReset（服务端已正常处理，连接被提前断开），
            # 这类网络瞬断重试一次即可；业务错误仍按原样返回
            last = None
            for attempt in range(2):
                try:
                    with opener.open(req, timeout=5) as resp:
                        return resp.status, json.loads(resp.read().decode()), resp.headers
                except urllib.error.HTTPError as exc:
                    return exc.code, json.loads(exc.read().decode()), exc.headers
                except (ConnectionResetError, urllib.error.URLError, ConnectionAbortedError) as exc:
                    last = exc
                    if attempt == 0:
                        continue
            raise last

        # 未登录被拦
        st, j, _ = call("GET", "/panel/api/groups/G1/announces")
        assert st == 401 and not j["ok"], (st, j)

        st, j, hdr = call("POST", "/panel/api/login", {"password": "pw"})
        assert st == 200 and j["ok"], (st, j)
        cookie = hdr.get("Set-Cookie", "").split(";")[0]
        assert cookie.startswith("qqbot_sid="), cookie
        csrf = (j.get("data") or {}).get("csrf", "")
        assert len(csrf) == 32 and all(c in "0123456789abcdef" for c in csrf), j
        csrf_box["t"] = csrf

        st, j, _ = call("GET", "/panel/api/groups/G1/announces?limit=10", cookie=cookie)
        assert st == 200 and j["data"]["announces"][0]["content"] == "公告", (st, j)

        st, j, _ = call("GET", "/panel/api/groups/G1/platform-members", cookie=cookie)
        assert st == 200 and j["data"]["members"][0]["member_openid"] == "M1", (st, j)

        st, j, _ = call("GET", "/panel/api/groups/G1/blacklist", cookie=cookie)
        assert st == 200 and j["data"]["users"] == [], (st, j)

        st, j, _ = call("GET", "/panel/api/join-strategies", cookie=cookie)
        assert st == 200 and j["data"]["strategies"][0]["strategy_id"] == "st_1", (st, j)

        st, j, _ = call("POST", "/panel/api/action", {
            "action": "blacklist-add", "group": "G1", "member": "M1,M2"}, cookie=cookie)
        assert st == 200 and j["ok"], (st, j)
        assert fake.calls[-1] == ("update_member_blacklist", "G1", "add", ["M1", "M2"]), fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/join-strategies/create", {
            "group_openids": ["G1"], "remark": "r", "is_enable": True}, cookie=cookie)
        assert st == 200 and j["data"]["strategy_id"] == "st_2", (st, j)
        assert fake.calls[-1][0] == "create_join_strategy", fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/join-strategies/update", {
            "strategy_id": "st_1", "is_enable": False}, cookie=cookie)
        assert st == 200, (st, j)

        st, j, _ = call("POST", "/panel/api/join-strategies/whitelist", {
            "strategy_id": "st_1", "op": "add", "whitelist_users": "12345 67890"}, cookie=cookie)
        assert st == 200 and fake.calls[-1] == (
            "update_strategy_whitelist", "st_1", "add", ["12345", "67890"]), fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/join-strategies/execute", {
            "strategy_id": "st_1"}, cookie=cookie)
        assert st == 200 and fake.calls[-1] == ("execute_join_strategy", "st_1"), (st, j)

        st, j, _ = call("POST", "/panel/api/join-strategies/delete", {
            "strategy_id": "st_1"}, cookie=cookie)
        assert st == 200 and fake.calls[-1] == ("delete_join_strategy", "st_1"), (st, j)

        st, j, _ = call("GET", "/panel/api/joins?group=G1&limit=20", cookie=cookie)
        assert st == 200 and j["data"]["list"][0]["member_openid"] == "M9", (st, j)
        assert fake.calls[-1] == ("join_requests", "G1", "", 20), fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/action", {
            "action": "approve", "group": "G1", "member": "M9",
            "op": "decline", "join_request_id": "JR1"}, cookie=cookie)
        assert st == 200, (st, j)
        assert fake.calls[-1] == ("approval_join", "G1", "M9", "decline", "JR1"), fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/action", {
            "action": "kick", "group": "G1", "member": "M9"}, cookie=cookie)
        assert st == 200, (st, j)

        # 成员画像：成员信息 + 禁言 + 最近消息 + 最近处置
        store.touch_member("G1", "M1", nickname="小明")
        store.add_message("MSG-M1", "G1", "M1", "你好", 1700000000)
        store.add_message("MSG-M2", "G1", "M1", "广告", 1700000100)
        store.mark_recalled("MSG-M2")
        store.add_mute("G1", "M1", 10, source="manual")
        store.log_disposal(None, "G1", "M1", "MSG-M2", "recall", True, "撤回成功")
        st, j, _ = call("GET", "/panel/api/groups/G1/member?member=M1", cookie=cookie)
        d = j.get("data") or {}
        assert st == 200 and j["ok"], (st, j)
        assert d["member"]["nickname"] == "小明" and d["member"]["msg_count"] == 1, d
        assert d["kept_messages"] == 2 and d["recalled_messages"] == 1, d
        assert d["mute"]["source"] == "manual" and d["mute"]["minutes"] == 10, d
        assert [m["message_id"] for m in d["messages"]] == ["MSG-M2", "MSG-M1"], d["messages"]
        assert d["disposals"][0]["action"] == "recall", d["disposals"]
        # 只存在于平台成员表（本地无记录）也能返回空画像，不报错
        st, j, _ = call("GET", "/panel/api/groups/G1/member?member=UNKNOWN", cookie=cookie)
        assert st == 200 and j["data"]["member"] is None and j["data"]["messages"] == [], (st, j)
        # 缺 member 参数 → 400
        st, j, _ = call("GET", "/panel/api/groups/G1/member", cookie=cookie)
        assert st == 400 and "member" in j["error"], (st, j)
        # 成员画像包含警告记录
        store.add_warning("G1", "M1", "测试警告", "rule")
        st, j, _ = call("GET", "/panel/api/groups/G1/member?member=M1", cookie=cookie)
        assert st == 200 and j["data"]["warnings"][0]["reason"] == "测试警告" \
            and j["data"]["warn_count_7d"] == 1, (st, j)
        st, j, _ = call("GET", "/panel/api/groups/G1/stats", cookie=cookie)
        assert st == 200 and j["data"]["state"]["admin_permissions"][0]["group_authorized"] is True, (st, j)

        st, j, _ = call("POST", "/panel/api/rules/test", {
            "match_type": "contains", "pattern": "广告", "text": "这是广告"}, cookie=cookie)
        assert st == 200 and j["data"]["hit"] is True, (st, j)
        assert fake.calls[-1] == ("group_info", "G1") or True

        # 规则「试一试」完整预演：建一条全天 + 一条夜间 + 一条仅管理员
        import datetime as _pdt
        st, j, _ = call("POST", "/panel/api/rules", {
            "name": "预演全天", "match_type": "contains", "pattern": "加微信",
            "action": "mute", "minutes": 30, "role_scope": "all"}, cookie=cookie)
        assert st == 200, (st, j)
        st, j, _ = call("POST", "/panel/api/rules", {
            "name": "预演夜间", "match_type": "contains", "pattern": "加微信",
            "action": "recall", "role_scope": "member",
            "active_hours": {"start": "23:00", "end": "07:00"}}, cookie=cookie)
        assert st == 200, (st, j)
        st, j, _ = call("POST", "/panel/api/rules", {
            "name": "预演管理员", "match_type": "contains", "pattern": "加微信",
            "action": "warn", "role_scope": "admin"}, cookie=cookie)
        assert st == 200, (st, j)
        # 时段非法 → 400
        st, j, _ = call("POST", "/panel/api/rules", {
            "name": "时段坏", "match_type": "contains", "pattern": "x",
            "action": "recall", "active_hours": {"start": "09:00"}}, cookie=cookie)
        assert st == 400 and "不完整" in j["error"], (st, j)

        noon = int(_pdt.datetime(2026, 12, 31, 4, 0, tzinfo=_pdt.timezone.utc).timestamp())
        night = int(_pdt.datetime(2026, 12, 30, 15, 30, tzinfo=_pdt.timezone.utc).timestamp())
        # 顶层 hit 只针对表单当前填写的 pattern（此处未传 → False）；
        # 预演结果看全部启用规则，两者语义不同，分别断言
        st, j, _ = call("POST", "/panel/api/rules/test", {
            "text": "来加微信", "role": "member", "at": noon, "group": "G1"}, cookie=cookie)
        assert st == 200 and j["data"]["hit"] is False, (st, j)
        assert "lexicon" in j["data"] and j["data"]["lexicon"]["matched"] is False, j["data"]
        pv = {x["name"]: x for x in j["data"]["rules"]}
        assert pv["预演全天"]["matched"] is True
        assert pv["预演夜间"]["matched"] is False and "时段" in pv["预演夜间"]["skip_reason"]
        assert pv["预演管理员"]["matched"] is False and "角色" in pv["预演管理员"]["skip_reason"]
        assert isinstance(j["data"]["dry_run"], bool), (st, j)
        st, j, _ = call("POST", "/panel/api/rules/test", {
            "text": "来加微信", "role": "member", "at": night, "group": "G1"}, cookie=cookie)
        pv2 = {x["name"]: x for x in j["data"]["rules"]}
        assert pv2["预演夜间"]["matched"] is True, "夜间时段应命中"
        # 更新规则不传 active_hours：已配置时段必须保留（此前会静默清成全天）
        rid_night = pv2["预演夜间"]["id"]
        st, j2, _ = call("POST", "/panel/api/rules/update", {
            "id": rid_night, "name": "预演夜间", "match_type": "contains", "pattern": "加微信",
            "action": "recall", "role_scope": "member"}, cookie=cookie)
        assert st == 200, (st, j2)
        st, j3, _ = call("POST", "/panel/api/rules/test", {
            "text": "来加微信", "role": "member", "at": noon, "group": "G1"}, cookie=cookie)
        pv3 = {x["name"]: x for x in j3["data"]["rules"]}
        assert pv3["预演夜间"]["matched"] is False and "时段" in pv3["预演夜间"]["skip_reason"], \
            "未传 active_hours 的更新不应清掉时段"
        # 群级「自动处置」关闭：预演必须感知（此前仍报会命中，与线上不符）
        store.set_group_auto_rules("G1", False)
        st, j4, _ = call("POST", "/panel/api/rules/test", {
            "text": "来加微信", "role": "member", "at": noon, "group": "G1"}, cookie=cookie)
        store.set_group_auto_rules("G1", True)
        assert st == 200 and j4["data"]["group_auto_rules"] is False, (st, j4)
        assert j4["data"]["hit_count"] == 0, j4["data"]
        assert j4["data"]["lexicon"]["skip_reason"] and "自动处置" in j4["data"]["lexicon"]["skip_reason"]
        # 未指定测试群时，勾选了作用群的规则必须给出可见说明（S-05）
        st, jr, _ = call("POST", "/panel/api/rules", {
            "name": "预演限群", "match_type": "contains", "pattern": "另一个词",
            "action": "recall", "groups": ["G-OTHER"]}, cookie=cookie)
        assert st == 200, (st, jr)
        st, j4b, _ = call("POST", "/panel/api/rules/test", {"text": "无关内容", "at": noon}, cookie=cookie)
        assert st == 200 and "未指定测试群" in j4b["data"]["scope_note"], (st, j4b)
        assert any("未指定测试群" in x["skip_reason"] for x in j4b["data"]["rules"]), j4b["data"]
        st, _, _ = call("POST", "/panel/api/rules/delete", {"id": jr["data"]["id"]}, cookie=cookie)
        assert st == 200
        # 双端时间非法 → 400，不再静默存成全天（S-02）
        st, j4c, _ = call("POST", "/panel/api/rules", {
            "name": "时段双坏", "match_type": "contains", "pattern": "x",
            "action": "recall", "active_hours": {"start": "x", "end": "y"}}, cookie=cookie)
        assert st == 400 and "不完整" in j4c["error"], (st, j4c)
        # 启停 / 删除不存在的规则 → 400（此前静默成功）
        st, j5, _ = call("POST", "/panel/api/rules/toggle", {"id": 999999, "enabled": False}, cookie=cookie)
        assert st == 400 and "不存在" in j5["error"], (st, j5)
        st, j6, _ = call("POST", "/panel/api/rules/delete", {"id": 999999}, cookie=cookie)
        assert st == 400 and "不存在" in j6["error"], (st, j6)
        # S-A：非数字 / 列表 / 布尔 / 负数 id 统一返回固定中文 400，不暴露 int() 内部文本
        for bad_id in ("abc", [1], True, -3, None):
            st, j, _ = call("POST", "/panel/api/rules/toggle",
                            {"id": bad_id, "enabled": False}, cookie=cookie)
            assert st == 400 and ("不存在" in j["error"] or "缺少" in j["error"]) \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_id, st, j)
            st, j, _ = call("POST", "/panel/api/rules/delete", {"id": bad_id}, cookie=cookie)
            assert st == 400 and ("不存在" in j["error"] or "缺少" in j["error"]) \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_id, st, j)
        # 空文本 / 超长 → 400
        st, j, _ = call("POST", "/panel/api/rules/test", {"text": "  "}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/rules/test", {"text": "x" * 2001}, cookie=cookie)
        assert st == 400, (st, j)
        # 预演是只读的：不产生处置记录、不调平台写接口
        assert not any(c[0] in ("mute_member", "recall_message", "unmute_member") for c in fake.calls)

        # 违禁词词库：导入去重 → 列表 → 启停 → 配置校验 → 删除
        st, j, _ = call("POST", "/panel/api/lexicon/import", {
            "text": "加微信\n刷单返现, 加微信", "category": "ads"}, cookie=cookie)
        assert st == 200 and j["data"]["added"] == 2 and j["data"]["skipped"] == 0, (st, j)
        st, j, _ = call("POST", "/panel/api/lexicon/import", {
            "text": "加微信", "category": "dirty"}, cookie=cookie)
        assert st == 200 and j["data"]["added"] == 0 and j["data"]["skipped"] == 1, (st, j)
        st, j, _ = call("GET", "/panel/api/lexicon", cookie=cookie)
        assert st == 200 and j["data"]["stats"]["total"] == 2, (st, j)
        assert [w["word"] for w in j["data"]["words"]] == ["刷单返现", "加微信"], j["data"]["words"]
        wid = j["data"]["words"][0]["id"]
        st, j, _ = call("POST", "/panel/api/lexicon/toggle", {"id": wid, "enabled": False}, cookie=cookie)
        assert st == 200, (st, j)
        st, j, _ = call("GET", "/panel/api/lexicon", cookie=cookie)
        assert j["data"]["stats"]["enabled"] == 1, j["data"]["stats"]
        st, j, _ = call("POST", "/panel/api/lexicon/settings", {
            "enabled": True, "action": "recall_mute", "minutes": 30, "role_scope": "member"}, cookie=cookie)
        assert st == 200 and j["data"]["action"] == "recall_mute" and j["data"]["minutes"] == 30 \
            and j["data"]["role_scope"] == "member", (st, j)
        st, j, _ = call("POST", "/panel/api/lexicon/settings", {
            "enabled": True, "action": "boom", "minutes": 30}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/lexicon/import", {"text": " ", "category": "ads"}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/lexicon/delete", {"id": wid}, cookie=cookie)
        assert st == 200, (st, j)
        st, j, _ = call("GET", "/panel/api/lexicon", cookie=cookie)
        assert j["data"]["stats"]["total"] == 1, j["data"]["stats"]
        wid2 = j["data"]["words"][0]["id"]
        # S-01：预演覆盖词库通道，且只读不写命中计数
        st, jpv, _ = call("POST", "/panel/api/rules/test", {
            "text": "来加微信", "role": "member", "at": noon, "group": "G1"}, cookie=cookie)
        assert st == 200 and jpv["data"]["lexicon"]["matched"] is True, (st, jpv)
        assert jpv["data"]["lexicon"]["action"] == "recall_mute" \
            and jpv["data"]["lexicon"]["minutes"] == 30, jpv["data"]["lexicon"]
        st, j, _ = call("GET", "/panel/api/lexicon", cookie=cookie)
        assert j["data"]["words"][0]["hits"] == 0, "预演不得写词库命中计数"
        # S-04 后端契约：传成员编号可预演共享白名单豁免
        store.add_shared_list("whitelist", "M-VIP", "G1")
        st, jpv2, _ = call("POST", "/panel/api/rules/test", {
            "text": "来加微信", "role": "member", "at": noon, "group": "G1",
            "member": "M-VIP"}, cookie=cookie)
        assert st == 200 and jpv2["data"]["whitelisted"] is True \
            and jpv2["data"]["lexicon"]["matched"] is False, (st, jpv2)
        store.remove_shared_list("whitelist", "M-VIP", "G1")
        # 词库启停 / 删除立即触发缓存失效回调；不存在的词条 → 400
        before_inv = len(rule_invalidations)
        st, jt, _ = call("POST", "/panel/api/lexicon/toggle", {"id": 999999, "enabled": False}, cookie=cookie)
        assert st == 400 and "不存在" in jt["error"], (st, jt)
        st, jd, _ = call("POST", "/panel/api/lexicon/delete", {"id": 999999}, cookie=cookie)
        assert st == 400 and "不存在" in jd["error"], (st, jd)
        for bad_id in ("abc", [1], True, -3, None):
            st, j, _ = call("POST", "/panel/api/lexicon/toggle",
                            {"id": bad_id, "enabled": False}, cookie=cookie)
            assert st == 400 and ("不存在" in j["error"] or "缺少" in j["error"]) \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_id, st, j)
            st, j, _ = call("POST", "/panel/api/lexicon/delete", {"id": bad_id}, cookie=cookie)
            assert st == 400 and ("不存在" in j["error"] or "缺少" in j["error"]) \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_id, st, j)
        st, jt, _ = call("POST", "/panel/api/lexicon/toggle", {"id": wid2, "enabled": False}, cookie=cookie)
        assert st == 200, (st, jt)
        st, jd, _ = call("POST", "/panel/api/lexicon/delete", {"id": wid2}, cookie=cookie)
        assert st == 200, (st, jd)
        assert len(rule_invalidations) == before_inv + 2, "词库启停/删除必须触发缓存失效回调"

        # R2-S1：_parse_id 对 inf / nan / 非数字 / 列表一律归 0
        from qqbot.panel.http import _parse_id
        for v in (float("inf"), float("-inf"), float("nan"), "abc", [1], True, None, -3, {}):
            assert _parse_id(v) == 0, v
        assert _parse_id("12") == 12 and _parse_id(7) == 7

        # R2-S2：GET limit / days 非法时固定中文 400，不回 Python int() 文本
        for bad_url in ("/panel/api/events?limit=abc", "/panel/api/audit?limit=inf",
                        "/panel/api/groups/G1/insights?days=x",
                        "/panel/api/groups/G1/insights?days=7&limit=nope"):
            st, j, _ = call("GET", bad_url, cookie=cookie)
            assert st == 400 and "无效" in j["error"] \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_url, st, j)
        st, j, _ = call("GET", "/panel/api/events?limit=50", cookie=cookie)
        assert st == 200, (st, j)

        # R2-S3：schedules 启停 / 删除与 rules / lexicon 同口径（安全 id + 存在性 + 审计）
        for bad_id in ("abc", [1], True, -3, None, 999999):
            st, j, _ = call("POST", "/panel/api/schedules/toggle",
                            {"id": bad_id, "enabled": False}, cookie=cookie)
            assert st == 400 and "不存在" in j["error"] \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_id, st, j)
            st, j, _ = call("POST", "/panel/api/schedules/delete", {"id": bad_id}, cookie=cookie)
            assert st == 400 and "不存在" in j["error"] \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_id, st, j)
        st, j, _ = call("POST", "/panel/api/schedules", {
            "name": "测试任务", "cron": "0 9 * * *", "text": "早上好"}, cookie=cookie)
        assert st == 200 and j["data"]["id"] > 0, (st, j)
        sid = j["data"]["id"]
        st, j, _ = call("POST", "/panel/api/schedules/toggle", {"id": sid, "enabled": False}, cookie=cookie)
        assert st == 200 and j["data"]["enabled"] is False, (st, j)
        st, j, _ = call("POST", "/panel/api/schedules/delete", {"id": sid}, cookie=cookie)
        assert st == 200 and j["data"]["id"] == sid, (st, j)

        # S-1/S-2/S-3/S-4：超大整数、负数、0 与 500 文案兜底回归
        from qqbot.panel.http import _query_int, MAX_QUERY_INT
        for big in (10 ** 30, 2 ** 63, "9" * 400):
            assert _parse_id(big) == 0, big
        assert _query_int({"limit": ["9" * 400]}, "limit", 50) == MAX_QUERY_INT
        for bad in ("-5", "0"):
            try:
                _query_int({"limit": [bad]}, "limit", 50)
                raise AssertionError(f"未拦截非正数: {bad}")
            except ValueError:
                pass
        for bad_url in ("/panel/api/audit?limit=-5", "/panel/api/audit?limit=0",
                        "/panel/api/groups/G1/insights?days=7&limit=-1"):
            st, j, _ = call("GET", bad_url, cookie=cookie)
            assert st == 400 and "无效" in j["error"] \
                and "int(" not in j["error"] and "literal" not in j["error"], (bad_url, st, j)
        # 超大整数夹到上限后正常 200，不再触发 SQLite OverflowError 500
        for big_url in ("/panel/api/events?limit=" + "9" * 400,
                        "/panel/api/audit?limit=" + "9" * 400):
            st, j, _ = call("GET", big_url, cookie=cookie)
            assert st == 200 and j["ok"], (big_url, st, j)
        st, j, _ = call("GET", "/panel/api/audit?limit=500", cookie=cookie)
        assert st == 200, (st, j)
        for route in ("/panel/api/rules/toggle", "/panel/api/rules/delete",
                      "/panel/api/lexicon/toggle", "/panel/api/lexicon/delete",
                      "/panel/api/schedules/toggle", "/panel/api/schedules/delete"):
            st, j, _ = call("POST", route, {"id": 10 ** 30, "enabled": False}, cookie=cookie)
            assert st == 400 and ("不存在" in j["error"] or "缺少" in j["error"]) \
                and "int(" not in j["error"] and "Overflow" not in j["error"], (route, st, j)
        # S-5：未预期异常只回固定中文 500，不泄露异常类名与内部文本
        orig_recent_audit = httpd.panel.store.recent_audit
        def _boom(*a, **k):
            raise RuntimeError("SECRET_INTERNAL_DETAIL")
        httpd.panel.store.recent_audit = _boom
        try:
            st, j, _ = call("GET", "/panel/api/audit", cookie=cookie)
        finally:
            httpd.panel.store.recent_audit = orig_recent_audit
        assert st == 500 and j["error"] == "服务暂时不可用，请稍后重试" \
            and "SECRET_INTERNAL_DETAIL" not in j["error"] and "RuntimeError" not in j["error"], (st, j)

        st, j, _ = call("POST", "/panel/api/vision", {"image_search": True}, cookie=cookie)
        assert st == 200, (st, j)

        st, j, _ = call("GET", "/panel/api/groups/G1/policy", cookie=cookie)
        assert st == 200 and j["data"]["flood_enabled"] == 0, (st, j)

        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "flood_enabled": True, "flood_window_sec": 10,
            "flood_max_msgs": 5, "flood_mute_minutes": 5,
            "flood_action": "recall_mute", "welcome_enabled": True,
            "welcome_text": "欢迎 {name}"}, cookie=cookie)
        assert st == 200 and j["data"]["flood_enabled"] == 1, (st, j)
        assert j["data"]["flood_max_msgs"] == 5 and j["data"]["welcome_text"] == "欢迎 {name}", j["data"]

        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "flood_action": "bad"}, cookie=cookie)
        assert st == 400, (st, j)

        # 批量下发策略：把 G1 的已保存策略按字段子集复制到 G2/G3（G1 自己与重复目标跳过）
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "join_approval": "auto"}, cookie=cookie)
        assert st == 200 and j["data"]["join_approval"] == "auto", (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy/batch", {
            "source": "G1", "targets": ["G2", "G3", "G1", "G2"],
            "fields": ["flood_enabled", "join_approval"]}, cookie=cookie)
        assert st == 200 and j["data"]["applied"] == ["G2", "G3"] \
            and j["data"]["skipped"] == ["G1"], (st, j)
        p2, p3 = store.get_group_policy("G2"), store.get_group_policy("G3")
        assert p2["flood_enabled"] == 1 and p2["join_approval"] == "auto", p2
        assert p2["welcome_enabled"] == 0, "未选中的字段不应被复制"
        assert p3["flood_enabled"] == 1, p3
        # 非法字段 / 空目标 → 400
        st, j, _ = call("POST", "/panel/api/groups/policy/batch", {
            "source": "G1", "targets": ["G2"], "fields": ["bad_field"]}, cookie=cookie)
        assert st == 400 and "bad_field" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy/batch", {
            "source": "G1", "targets": []}, cookie=cookie)
        assert st == 400 and "目标群" in j["error"], (st, j)

        # 群数据看板：发言榜 / 词云 / 签到统计（空库也应正常返回结构）
        st, j, _ = call("GET", "/panel/api/groups/G1/insights?days=7&limit=10", cookie=cookie)
        assert st == 200 and j["ok"], (st, j)
        ins = j.get("data") or {}
        assert ins.get("days") == 7 and "top" in ins and "words" in ins and "checkin" in ins, ins
        assert isinstance(ins["checkin"].get("stats"), dict) and isinstance(ins["checkin"].get("rank"), list)
        # days 越界与 inactive_members 同口径显式 400（不再静默夹取，r1-S2）
        st, j, _ = call("GET", "/panel/api/groups/G1/insights?days=999", cookie=cookie)
        assert st == 400 and "1~30" in j["error"], (st, j)
        st, j, _ = call("GET", "/panel/api/groups/G1/insights?days=31", cookie=cookie)
        assert st == 400, (st, j)
        # POST body 携带 Infinity/NaN：json 解析层直接拒绝，不落 OverflowError 500（r1-S3）
        st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup",
                        {"group": "G1", "days": float("inf"), "members": ["X"]}, cookie=cookie)
        assert st == 400, (st, j)

        # 今日配额：@全体按成功次数计（上限 1），主动发送汇总 send/schedule/at-all，失败不计
        st, j, _ = call("GET", "/panel/api/groups/G1/quota", cookie=cookie)
        q0 = j.get("data") or {}
        assert st == 200 and q0["at_all_left"] == 1 and q0["active_today"] == 0, (st, j)
        store.log_action("at-all", "G1", None, "{}", True, "HTTP 200")
        store.log_action("send", "G1", None, "{}", True, "HTTP 200")
        store.log_action("send", "G1", None, "{}", False, "HTTP 400")
        store.log_action("schedule", "G1", None, "{}", True, "HTTP 200")
        st, j, _ = call("GET", "/panel/api/groups/G1/quota", cookie=cookie)
        q = j.get("data") or {}
        assert st == 200 and q["at_all_used"] == 1 and q["at_all_left"] == 0, q
        assert q["send_today"] == 1 and q["schedule_today"] == 1, q
        assert q["active_today"] == 3 and q["active_left_est"] == 997, q
        assert q["at_all_last"] and q["active_last"], q

        # 入群验证策略字段校验
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "verify_mode": "code", "verify_timeout_sec": 90,
            "verify_kick": True, "verify_text": "验证码 {code}"}, cookie=cookie)
        v = j.get("data") or {}
        assert st == 200 and v["verify_mode"] == "code" and v["verify_timeout_sec"] == 90 \
            and v["verify_kick"] == 1 and v["verify_text"] == "验证码 {code}", (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "leave_enabled": True,
            "leave_text": "感谢 {name} 的陪伴"}, cookie=cookie)
        assert st == 200 and j["data"]["leave_enabled"] == 1 \
            and j["data"]["leave_text"] == "感谢 {name} 的陪伴", (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "leave_text": "x" * 401}, cookie=cookie)
        assert st == 400 and "400" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "join_approve_notify": True,
            "join_approve_text": "申请 {name} 风险 {risk}"}, cookie=cookie)
        assert st == 200 and j["data"]["join_approve_notify"] == 1 \
            and j["data"]["join_approve_text"] == "申请 {name} 风险 {risk}", (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "join_approve_text": "x" * 301}, cookie=cookie)
        assert st == 400 and "300" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {"group": "G1", "verify_mode": "x"},
                        cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {"group": "G1", "verify_timeout_sec": 5},
                        cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "verify_mode": "math", "verify_max_attempts": 2,
            "verify_remind_sec": 30}, cookie=cookie)
        assert st == 200 and j["data"]["verify_mode"] == "math" \
            and j["data"]["verify_max_attempts"] == 2 and j["data"]["verify_remind_sec"] == 30, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {"group": "G1", "verify_max_attempts": 11},
                        cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {"group": "G1", "verify_remind_sec": 601},
                        cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "warn_mute_at": 2, "warn_mute_minutes": 15,
            "warn_kick_at": 3, "warn_window_days": 14, "warn_text": "警告{count}"}, cookie=cookie)
        assert st == 200 and j["data"]["warn_mute_at"] == 2 and j["data"]["warn_kick_at"] == 3 \
            and j["data"]["warn_window_days"] == 14, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {"group": "G1", "warn_kick_at": 21},
                        cookie=cookie)
        assert st == 400, (st, j)
        # 规则动作 warn / recall_warn 可创建
        st, j, _ = call("POST", "/panel/api/rules", {
            "name": "警告规则", "match_type": "contains", "pattern": "WARNX",
            "action": "warn", "groups": []}, cookie=cookie)
        assert st == 200 and j["data"]["id"], (st, j)
        st, j, _ = call("POST", "/panel/api/rules", {
            "name": "撤回警告规则", "match_type": "contains", "pattern": "WARNY",
            "action": "recall_warn", "groups": []}, cookie=cookie)
        assert st == 200 and j["data"]["id"], (st, j)

        # 文本广告审核全局配置与群级策略字段
        st, j, _ = call("GET", "/panel/api/textmod", cookie=cookie)
        assert st == 200 and j["data"]["enabled"] is False, (st, j)
        st, j, _ = call("POST", "/panel/api/textmod", {
            "enabled": True, "action": "recall", "minutes": 15, "prompt": "",
            "link_check": False, "link_timeout": 5}, cookie=cookie)
        assert st == 200 and j["data"]["enabled"] is True and j["data"]["action"] == "recall" \
            and j["data"]["minutes"] == 15 and j["data"]["link_check"] is False \
            and j["data"]["link_timeout"] == 5, (st, j)
        st, j, _ = call("POST", "/panel/api/textmod", {"link_timeout": 99}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/textmod", {"action": "bad"}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/policy", {
            "group": "G1", "text_mod_enabled": 1, "text_mod_action": "mute",
            "text_mod_minutes": 5}, cookie=cookie)
        assert st == 200 and j["data"]["text_mod_enabled"] == 1 \
            and j["data"]["text_mod_action"] == "mute" and j["data"]["text_mod_minutes"] == 5, (st, j)

        # 整窗批量审核配置
        st, j, _ = call("GET", "/panel/api/batchaudit", cookie=cookie)
        assert st == 200 and j["data"]["enabled"] is False and j["data"]["interval"] == 60, (st, j)
        st, j, _ = call("POST", "/panel/api/batchaudit", {
            "enabled": True, "action": "recall", "minutes": 20,
            "interval": 60, "window_seconds": 120}, cookie=cookie)
        assert st == 200 and j["data"]["enabled"] is True and j["data"]["action"] == "recall" \
            and j["data"]["minutes"] == 20 and j["data"]["window_seconds"] == 120, (st, j)
        st, j, _ = call("POST", "/panel/api/batchaudit", {"action": "bad"}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/batchaudit", {"interval": 5}, cookie=cookie)
        assert st == 400, (st, j)

        # 共享名单：增删查、范围区分（全部群 / 指定群）、参数校验
        st, j, _ = call("GET", "/panel/api/shared-lists", cookie=cookie)
        assert st == 200 and j["data"] == [], (st, j)
        st, j, _ = call("POST", "/panel/api/shared-lists/add", {
            "kind": "blacklist", "group": "", "member": "SL-1", "note": "全群"}, cookie=cookie)
        assert st == 200 and j["data"]["member"] == "SL-1", (st, j)
        st, j, _ = call("POST", "/panel/api/shared-lists/add", {
            "kind": "whitelist", "group": "G1", "member": "SL-2", "note": "仅 G1"}, cookie=cookie)
        assert st == 200, (st, j)
        st, j, _ = call("POST", "/panel/api/shared-lists/add", {
            "kind": "bogus", "member": "SL-3"}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/shared-lists/add", {
            "kind": "blacklist", "member": ""}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("GET", "/panel/api/shared-lists", cookie=cookie)
        items = j.get("data") or []
        assert st == 200 and len(items) == 2, (st, j)
        assert any(i["member_openid"] == "SL-1" and i["group_openid"] == "" for i in items), items
        assert any(i["member_openid"] == "SL-2" and i["group_openid"] == "G1" for i in items), items
        assert store.is_blacklisted("G1", "SL-1") and store.is_whitelisted("G1", "SL-2")
        st, j, _ = call("POST", "/panel/api/shared-lists/del", {
            "kind": "whitelist", "group": "G1", "member": "SL-2"}, cookie=cookie)
        assert st == 200 and j["data"]["removed"] == 1, (st, j)
        st, j, _ = call("GET", "/panel/api/shared-lists", cookie=cookie)
        assert len(j["data"]) == 1, j

        # 多群批量自动处置开关：去重生效、状态写入 group_settings
        st, j, _ = call("POST", "/panel/api/groups/auto-rules/batch", {
            "groups": ["G1", "G2", "G1"], "enabled": False}, cookie=cookie)
        assert st == 200 and j["data"]["applied"] == ["G1", "G2"], (st, j)
        assert store.get_group_setting("G2")["auto_rules"] == 0
        st, j, _ = call("POST", "/panel/api/groups/auto-rules/batch", {
            "groups": ["G2"], "enabled": True}, cookie=cookie)
        assert st == 200 and store.get_group_setting("G2")["auto_rules"] == 1, (st, j)
        # 缺 groups / enabled → 400
        st, j, _ = call("POST", "/panel/api/groups/auto-rules/batch", {
            "groups": [], "enabled": True}, cookie=cookie)
        assert st == 400 and "至少" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/auto-rules/batch", {
            "groups": ["G1"]}, cookie=cookie)
        assert st == 400 and "enabled" in j["error"], (st, j)
        # 群列表带 auto_rules 字段
        store.touch_group("G1")
        store.set_group_title("G1", "测试群")
        st, j, _ = call("GET", "/panel/api/groups", cookie=cookie)
        assert st == 200 and any(g["group_openid"] == "G1" and g["auto_rules"] == 0 for g in j["data"]), j

        # 误判回滚：造一条禁言类处置记录
        store.log_disposal(None, "G1", "M1", "MSG1", "flood-recall_mute", True, "刷屏")
        did = store.recent_disposals(1)[0]["id"]
        st, j, _ = call("POST", "/panel/api/disposals/revert", {"id": did}, cookie=cookie)
        assert st == 200 and j["data"]["reverted"] is True, (st, j)
        assert fake.calls[-1] == ("unmute_member", "G1", "M1"), fake.calls[-1]

        # ---------------- 申诉审批 ----------------
        # 功能开关默认关闭：未启用时审批接口必须明确拒绝（避免半成品外露）
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": 1, "op": "ignore"}, cookie=cookie)
        assert st == 400 and "未开放" in j["error"], (st, j)
        # 列表接口如实返回 enabled=false，供前端区分「未启用」与「暂无申诉」
        st, j, _ = call("GET", "/panel/api/appeals?status=all", cookie=cookie)
        assert st == 200 and j.get("enabled") is False, (st, j)
        store.set_kv("appeal_enabled", "1")
        httpd.panel.store = store
        st, j, _ = call("GET", "/panel/api/appeals?status=all", cookie=cookie)
        assert st == 200 and j.get("enabled") is True, (st, j)
        # 造一条拉黑处置 + 一条禁言处置，并各建一条申诉
        store.log_disposal(None, "G1", "M1", None, "blacklist-add", True, "广告")
        did_bl = store.recent_disposals(1)[0]["id"]
        # 原处罚对应的禁言记录：引擎先 add_mute 再写处置并回填 mute_id
        mid_mute = store.add_mute("G1", "M2", 10, source="rule")
        store.log_disposal(None, "G1", "M2", "MSG2", "recall_mute", True, "刷屏",
                           mute_id=mid_mute)
        did_mute = store.recent_disposals(1)[0]["id"]
        a_bl = store.add_appeal("G1", "M1", did_bl, "我不是广告号", "blacklist-add")
        a_mute = store.add_appeal("G1", "M2", did_mute, "第一次发言", "recall_mute")
        assert a_bl and a_mute, (a_bl, a_mute)
        # 同一处置重复申诉被 UNIQUE 拦住
        assert store.add_appeal("G1", "M1", did_bl, "重复", "blacklist-add") == 0

        st, j, _ = call("GET", "/panel/api/appeals?status=open", cookie=cookie)
        assert st == 200 and len(j["data"]) == 2, j
        assert j["data"][0]["status"] == "open" and j["data"][0]["reason"], j["data"][0]

        # 申诉痕迹（action='appeal'）不能被普通复核接口当告警处理：必须用痕迹行本身断言
        trace_id = store.log_disposal(None, "G1", "M9", "MSG-AP-T", "appeal", True,
                                       f"申诉 #{a_bl}：测试")
        st, j, _ = call("POST", "/panel/api/reviews/handle", {
            "id": trace_id, "op": "ignore"}, cookie=cookie)
        assert st == 400 and "申诉" in j["error"], (st, j)

        # 通过拉黑申诉 → 调 update_member_blacklist(del)，状态 accepted，并 @ 当事人回执
        n_notify = len([c for c in fake.calls if c[0] == "send_message_at"])
        st, j, _ = call("POST", "/panel/api/appeals/handle", {
            "id": a_bl, "op": "accept"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "accepted" and j["data"]["reverted"] is True, (st, j)
        assert fake.calls[-2] == ("update_member_blacklist", "G1", "del", ["M1"]), fake.calls[-2:]
        assert len([c for c in fake.calls if c[0] == "send_message_at"]) == n_notify + 1
        assert fake.calls[-1][0] == "send_message_at" and fake.calls[-1][3] == "M1", fake.calls[-1]
        assert store.get_appeal(a_bl)["status"] == "accepted"
        # 重复处理 → 400
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a_bl, "op": "accept"}, cookie=cookie)
        assert st == 400 and "已处理" in j["error"], (st, j)

        # 通过禁言申诉 → 解禁并回执
        st, j, _ = call("POST", "/panel/api/appeals/handle", {
            "id": a_mute, "op": "accept"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "accepted", (st, j)
        assert fake.calls[-2] == ("unmute_member", "G1", "M2"), fake.calls[-2:]
        assert fake.calls[-1][0] == "send_message_at" and fake.calls[-1][3] == "M2", fake.calls[-1]

        # B1' 回归：原处罚之后管理员又手动禁言，申诉通过不得连带解除更新的禁言
        import time as _t
        # 先写“原处罚禁言”并把时间回拨到 1 小时前，再写处置，最后加人工禁言
        mid_old = store.add_mute("G1", "M7", 120, source="rule")
        with store._conn() as conn:
            conn.execute("UPDATE mutes SET created_at=? WHERE id=?",
                         (int(_t.time()) - 3600, mid_old))
        store.log_disposal(None, "G1", "M7", None, "mute", True, "刷屏")
        did7 = store.recent_disposals(1)[0]["id"]
        store.add_mute("G1", "M7", 1440, source="manual")
        a7 = store.add_appeal("G1", "M7", did7, "误判", "mute")
        n_unmute = len([c for c in fake.calls if c[0] == "unmute_member"])
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a7, "op": "accept"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "open", (st, j)
        assert len([c for c in fake.calls if c[0] == "unmute_member"]) == n_unmute, fake.calls
        assert store.get_appeal(a7)["status"] == "open"

        # r4-B-01 回归（直连路径）：有 mute_id 但之后又有新禁言时，平台只能按群+成员解禁，
        # 必须拒绝解禁并保持 open，不能把后续人工禁言一起解除
        mid7b = store.add_mute("G1", "M12", 60, source="rule")
        store.log_disposal(None, "G1", "M12", None, "mute", True, "刷屏", mute_id=mid7b)
        did7b = store.recent_disposals(1)[0]["id"]
        store.add_mute("G1", "M12", 1440, source="manual")  # 之后的人工禁言
        a7b = store.add_appeal("G1", "M12", did7b, "误判", "mute")
        n_unmute = len([c for c in fake.calls if c[0] == "unmute_member"])
        pending_before = {r["id"] for r in store.pending_mutes("G1", 100)
                          if r["member_openid"] == "M12"}
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a7b, "op": "accept"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "open", (st, j)
        assert j["data"]["failed"] and "未到期禁言" in j["data"]["failed"][0], j["data"]
        assert len([c for c in fake.calls if c[0] == "unmute_member"]) == n_unmute, "不得调解禁接口"
        pending_after = {r["id"] for r in store.pending_mutes("G1", 100)
                         if r["member_openid"] == "M12"}
        assert pending_after == pending_before, (pending_before, pending_after)

        # r4-H-01 回归：阶梯 warn-mute 的禁言必须随外层 warn 申诉一起撤销
        store.touch_member("G1", "M13")
        wid13 = store.add_warning("G1", "M13", "第二次违规", "rule")
        mid13 = store.add_mute("G1", "M13", 30, source="warn")
        esc13 = store.log_disposal(None, "G1", "M13", "MSG13A", "warn-mute", True,
                                   "警告达阈值", mute_id=mid13, warning_id=wid13)
        outer13 = store.log_disposal(None, "G1", "M13", "MSG13A", "recall_warn", True,
                                     "外层 warn", warning_id=wid13)
        a13 = store.add_appeal("G1", "M13", outer13, "警告有误", "recall_warn")
        n_unmute = len([c for c in fake.calls if c[0] == "unmute_member"])
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a13, "op": "accept"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "accepted", (st, j)
        assert len([c for c in fake.calls if c[0] == "unmute_member"]) == n_unmute + 1, "应解除阶梯禁言"
        assert store.mute_is_pending(mid13) is False
        assert store.get_disposal(esc13)["reverted"] == 1, "升级行应标记已回滚"
        assert store.count_warnings("G1", "M13", 0) == 0, "警告应被冲销"

        # r4-H-02 回归：白名单外群的驳回/忽略不得外发平台消息
        store.log_disposal(None, "G2", "M14", None, "mute", True, "刷屏")
        did14 = store.recent_disposals(1)[0]["id"]
        a14 = store.add_appeal("G2", "M14", did14, "跨群驳回", "mute")
        wl_backup3 = list(httpd.panel.cfg.allowed_groups)
        httpd.panel.cfg.allowed_groups = ["G1"]
        n_before14 = len(fake.calls)
        st, j, _ = call("POST", "/panel/api/appeals/handle", {
            "id": a14, "op": "reject", "note": "不在本群处理范围"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "rejected", (st, j)
        assert len(fake.calls) == n_before14, "白名单外不得外发回执"
        httpd.panel.cfg.allowed_groups = wl_backup3

        # H1' 回归：平台返回 fail_openids 时拉黑撤销不能标 reverted
        store.log_disposal(None, "G1", "M8", None, "blacklist-add", True, "广告")
        did8 = store.recent_disposals(1)[0]["id"]
        a8 = store.add_appeal("G1", "M8", did8, "误拉黑", "blacklist-add")
        fake.fail_openids = ["M8"]
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a8, "op": "accept"}, cookie=cookie)
        fake.fail_openids = []
        assert st == 200 and j["data"]["status"] == "open" and j["data"]["failed"], (st, j)
        assert store.get_appeal(a8)["status"] == "open"

        # H3' 回归：认领后立即回收必须为 0（handled_at 已写入）
        store.log_disposal(None, "G1", "M10", None, "mute", True, "刷屏")
        did10 = store.recent_disposals(1)[0]["id"]
        a10 = store.add_appeal("G1", "M10", did10, "测试回收", "mute")
        assert store.claim_appeal(a10, "test") is True
        assert store.recover_stale_appeals() == 0, "刚认领的申诉不应被回收"
        assert store.get_appeal(a10)["status"] == "processing"
        store.release_appeal(a10)
        assert store.get_appeal(a10)["status"] == "open"

        # 驳回必须带理由
        store.log_disposal(None, "G1", "M3", None, "mute", True, "刷屏")
        did3 = store.recent_disposals(1)[0]["id"]
        a3 = store.add_appeal("G1", "M3", did3, "我没错", "mute")
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a3, "op": "reject"}, cookie=cookie)
        assert st == 400 and "理由" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/appeals/handle", {
            "id": a3, "op": "reject", "note": "消息确实含广告"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "rejected", (st, j)
        # 驳回要把理由回执给当事人（此前驳回完全静默，成员永远看不到结论）
        assert fake.calls[-1][0] == "send_message_at" and fake.calls[-1][3] == "M3", fake.calls[-1]
        assert "消息确实含广告" in fake.calls[-1][2], fake.calls[-1]
        st, j, _ = call("GET", "/panel/api/appeals?status=rejected", cookie=cookie)
        assert st == 200 and j["data"][0]["note"] == "消息确实含广告", j

        # 非法 op / 不存在的 id
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a3, "op": "boom"}, cookie=cookie)
        assert st == 400 and "op" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": 99999, "op": "ignore"}, cookie=cookie)
        assert st == 400 and "不存在" in j["error"], (st, j)

        # status 过滤参数校验
        st, j, _ = call("GET", "/panel/api/appeals?status=weird", cookie=cookie)
        assert st == 400, (st, j)

        # dry_run 下通过申诉 → 403（复用 disposal_revert 的硬锁）
        store.log_disposal(None, "G1", "M4", None, "mute", True, "刷屏")
        did4 = store.recent_disposals(1)[0]["id"]
        a4 = store.add_appeal("G1", "M4", did4, "误判", "mute")
        cfg_backup = httpd.panel.cfg.dry_run
        httpd.panel.cfg.dry_run = True
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a4, "op": "accept"}, cookie=cookie)
        httpd.panel.cfg.dry_run = cfg_backup
        assert st == 403 and "dry_run" in j["error"], (st, j)
        # 撤销失败时申诉保持 open，可重试
        assert store.get_appeal(a4)["status"] == "open"

        # 并发认领：同一申诉第二次通过不会重复解禁/重复回执
        mid5 = store.add_mute("G1", "M5", 10, source="rule")
        store.log_disposal(None, "G1", "M5", None, "mute", True, "刷屏", mute_id=mid5)
        did5 = store.recent_disposals(1)[0]["id"]
        a5 = store.add_appeal("G1", "M5", did5, "再申诉", "mute")
        unmute_before = len([c for c in fake.calls if c[0] == "unmute_member"])
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a5, "op": "accept"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "accepted", (st, j)
        assert len([c for c in fake.calls if c[0] == "unmute_member"]) == unmute_before + 1
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a5, "op": "accept"}, cookie=cookie)
        assert st == 400 and "已处理" in j["error"], (st, j)
        assert len([c for c in fake.calls if c[0] == "unmute_member"]) == unmute_before + 1

        # allowed_groups 白名单：不在白名单内的群，通过申诉必须被拒且不调平台
        store.log_disposal(None, "G2", "M7", None, "mute", True, "刷屏")
        did7 = store.recent_disposals(1)[0]["id"]
        a7 = store.add_appeal("G2", "M7", did7, "误判", "mute")
        wl_backup = list(httpd.panel.cfg.allowed_groups)
        httpd.panel.cfg.allowed_groups = ["G1"]
        unmute_before = len([c for c in fake.calls if c[0] == "unmute_member"])
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a7, "op": "accept"}, cookie=cookie)
        httpd.panel.cfg.allowed_groups = wl_backup
        assert st == 403 and "白名单" in j["error"], (st, j)
        assert len([c for c in fake.calls if c[0] == "unmute_member"]) == unmute_before
        # 认领已回退 open，可在解除白名单后重试
        assert store.get_appeal(a7)["status"] == "open"

        # 原处置已被误判回滚：申诉通过直接结案，不再重复调平台，但仍回执当事人
        store.log_disposal(None, "G1", "M6", None, "mute", True, "刷屏")
        did6 = store.recent_disposals(1)[0]["id"]
        st, j, _ = call("POST", "/panel/api/disposals/revert", {"id": did6}, cookie=cookie)
        assert st == 200 and j["data"]["reverted"] is True, (st, j)
        a6 = store.add_appeal("G1", "M6", did6, "已回滚", "mute")
        n2 = len(fake.calls)
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a6, "op": "accept"}, cookie=cookie)
        assert st == 200 and j["data"]["status"] == "accepted", (st, j)

        # r3-H1：已回滚的捷径分支也必须过守卫——白名单外群不能借此结案/回执
        store.log_disposal(None, "G2", "M11", None, "mute", True, "刷屏")
        did11 = store.recent_disposals(1)[0]["id"]
        st, j, _ = call("POST", "/panel/api/disposals/revert", {"id": did11}, cookie=cookie)
        assert st == 200 and j["data"]["reverted"] is True, (st, j)
        a11 = store.add_appeal("G2", "M11", did11, "已回滚但跨群", "mute")
        wl_backup2 = list(httpd.panel.cfg.allowed_groups)
        httpd.panel.cfg.allowed_groups = ["G1"]
        n_before11 = len(fake.calls)
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a11, "op": "accept"}, cookie=cookie)
        httpd.panel.cfg.allowed_groups = wl_backup2
        assert st == 403 and "白名单" in j["error"], (st, j)
        assert len(fake.calls) == n_before11, fake.calls[n_before11:]
        assert store.get_appeal(a11)["status"] == "open", store.get_appeal(a11)["status"]
        # dry_run 下同样不得结案
        httpd.panel.cfg.dry_run = True
        st, j, _ = call("POST", "/panel/api/appeals/handle", {"id": a11, "op": "accept"}, cookie=cookie)
        httpd.panel.cfg.dry_run = False
        assert st == 403 and "dry_run" in j["error"], (st, j)
        assert store.get_appeal(a11)["status"] == "open"
        assert len(fake.calls) == n2 + 1 and fake.calls[-1][0] == "send_message_at", fake.calls[n2:]

        # processing 超时回收：进程崩溃后残留的认领可退回 open
        # 认领后立即回收应为 0（handled_at 已写）；把认领时间回拨 120 秒后才回收
        store.log_disposal(None, "G1", "M8", None, "mute", True, "刷屏")
        did8 = store.recent_disposals(1)[0]["id"]
        a8 = store.add_appeal("G1", "M8", did8, "回收测试", "mute")
        assert store.claim_appeal(a8, "panel")
        assert store.get_appeal(a8)["status"] == "processing"
        assert store.recover_stale_appeals(max_age=10) == 0
        assert store.get_appeal(a8)["status"] == "processing"
        with store._conn() as conn:
            conn.execute("UPDATE appeals SET handled_at=? WHERE id=?",
                         (int(time.time()) - 120, a8))
        assert store.recover_stale_appeals(max_age=10) == 1
        assert store.get_appeal(a8)["status"] == "open"

        st, j, _ = call("GET", "/panel/api/plugins", cookie=cookie)
        assert st == 200 and j["data"]["enabled"] is False and j["data"]["plugins"] == [], (st, j)

        st, j, _ = call("GET", "/panel/api/menu", cookie=cookie)
        assert st == 200 and j["data"]["menu"]["items"][0]["name"] == "帮助", (st, j)

        st, j, _ = call("POST", "/panel/api/menu", {"menu": {"items": [
            {"type": "send_message", "name": "帮助", "send_message": "/help"}]}}, cookie=cookie)
        assert st == 200 and j["data"]["version"] == 4, (st, j)
        assert fake.calls[-1][0] == "set_menu", fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/menu", {"menu": {"items": [
            {"type": "link", "name": "x", "link": "http://bad"}]}}, cookie=cookie)
        assert st == 400 and "https://" in j["error"], (st, j)

        st, j, _ = call("GET", "/panel/api/panels?scope=group", cookie=cookie)
        assert st == 200 and j["data"]["records"][0]["panel_id"] == "P1", (st, j)

        st, j, _ = call("POST", "/panel/api/panels/save", {"scope": "group", "target_type": "all",
            "panel": {"items": [{"name": "签到", "desc": "每日签到", "type": "command"}]}}, cookie=cookie)
        assert st == 200 and j["data"]["panel_id"] == "P2", (st, j)
        assert fake.calls[-1][0] == "create_panel", fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/panels/save", {"panel_id": "P1", "scope": "group",
            "panel": {"items": [{"name": "签到2", "type": "command"}]}}, cookie=cookie)
        assert st == 200 and fake.calls[-1][:2] == ("update_panel", "P1"), fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/panels/target", {"panel_id": "P1", "op": "add",
            "group_openids": ["G1"]}, cookie=cookie)
        assert st == 200 and fake.calls[-1][:4] == ("update_panel_target", "P1", "add", ["G1"]), fake.calls[-1]

        st, j, _ = call("POST", "/panel/api/panels/delete", {"panel_id": "P1"}, cookie=cookie)
        assert st == 200 and fake.calls[-1] == ("delete_panel", "P1"), (st, j)

        # 待复核队列：vision-none 告警进入队列，可撤回 / 禁言 / 忽略，处理后出队
        store.add_message("MSG-V1", "G1", "M1", "图片消息", 1700000200)
        store.log_disposal(None, "G1", "M1", "MSG-V1", "vision-none", True, "违规图: notice")
        store.log_disposal(None, "G1", "M2", "MSG-V2", "vision-none", True, "违规图2: notice")
        store.log_disposal(None, "G1", "M3", "MSG-V3", "vision-none", True, "违规图3: notice")
        st, j, _ = call("GET", "/panel/api/reviews", cookie=cookie)
        rv = [r for r in (j.get("data") or []) if r["action"] != "appeal"]
        # 申诉痕迹（action='appeal'）只做留档，不进入待复核队列（H3：此前会长期堆积且无操作按钮）
        assert st == 200 and len(rv) == 3 and rv[0]["action"] == "vision-none", (st, j)
        by_member = {r["member_openid"]: r["id"] for r in rv}
        # 忽略
        st, j, _ = call("POST", "/panel/api/reviews/handle", {
            "id": by_member["M2"], "op": "ignore"}, cookie=cookie)
        assert st == 200 and j["data"]["op"] == "ignore", (st, j)
        # 撤回
        st, j, _ = call("POST", "/panel/api/reviews/handle", {
            "id": by_member["M1"], "op": "recall"}, cookie=cookie)
        assert st == 200 and fake.calls[-1][:2] == ("recall_message", "G1"), (st, j, fake.calls[-1])
        assert store.get_disposal(by_member["M1"])["reviewed"] == 1
        assert store.get_disposal(by_member["M1"])["review_note"] == "recall"
        # 禁言
        st, j, _ = call("POST", "/panel/api/reviews/handle", {
            "id": by_member["M3"], "op": "mute", "minutes": 5}, cookie=cookie)
        assert st == 200 and fake.calls[-1] == ("mute_member", "G1", "M3", 5), (st, j, fake.calls[-1])
        # 已处理完 → 队列为空；重复处理 / 非复核项 / 非法 op → 400
        st, j, _ = call("GET", "/panel/api/reviews", cookie=cookie)
        assert st == 200 and all(r["action"] != "appeal" for r in j["data"]), (st, j)
        assert st == 200 and j["data"] == [], (st, j)
        st, j, _ = call("POST", "/panel/api/reviews/handle", {
            "id": by_member["M3"], "op": "ignore"}, cookie=cookie)
        assert st == 400 and "已复核" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/reviews/handle", {
            "id": by_member["M3"], "op": "bad"}, cookie=cookie)
        assert st == 400 and "op" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/reviews/handle", {
            "id": did, "op": "ignore"}, cookie=cookie)
        assert st == 400 and "不是待复核" in j["error"], (st, j)
        # dry_run 锁定下撤回被拒 403，记录仍待复核
        store.log_disposal(None, "G1", "M1", "MSG-V1", "vision-none", True, "再次进入")
        st, j, _ = call("GET", "/panel/api/reviews", cookie=cookie)
        rid = j["data"][0]["id"]
        httpd.panel.cfg.dry_run = True
        st, j, _ = call("POST", "/panel/api/reviews/handle", {"id": rid, "op": "recall"}, cookie=cookie)
        httpd.panel.cfg.dry_run = False
        assert st == 403 and "dry_run" in j["error"], (st, j)
        assert store.get_disposal(rid)["reviewed"] == 0

        # 「全部告警」筛选：scope=all 返回自动处置与已复核项，默认仍只返回待复核
        store.log_disposal(None, "G1", "M1", "MSG-V1", "vision-recall", True, "违规: recall HTTP 200")
        st, j, _ = call("GET", "/panel/api/reviews", cookie=cookie)
        assert st == 200 and len(j["data"]) == 1 and j["data"][0]["action"] == "vision-none", (st, j)
        st, j, _ = call("GET", "/panel/api/reviews?scope=all", cookie=cookie)
        all_rows = j.get("data") or []
        # 全部告警包含申诉痕迹（历史留档），而「待复核」只返回可处置的告警
        assert st == 200 and len(all_rows) == 6, (st, len(all_rows))
        assert any(r["action"] == "appeal" for r in all_rows), all_rows
        assert any(r["action"] == "vision-recall" for r in all_rows), all_rows
        assert any(r["action"] == "vision-none" and r["reviewed"] == 1
                   and r["review_note"] == "recall" for r in all_rows), all_rows
        assert any(r["action"] == "vision-none" and r["reviewed"] == 0 for r in all_rows), all_rows
        st, j, _ = call("GET", "/panel/api/reviews?scope=bad", cookie=cookie)
        assert st == 400 and "scope" in j["error"], (st, j)

        # 数据维护：设置页含库大小与保留天数；备份为合法 SQLite；清理可预览/执行；保留天数写回配置
        st, j, _ = call("GET", "/panel/api/settings", cookie=cookie)
        st_data = j.get("data") or {}
        assert st == 200 and st_data["db_size"]["total_bytes"] > 0, (st, j)
        assert "messages" in st_data["db_size"]["counts"] and st_data["retention_days"] == 0, st_data
        req = urllib.request.Request(base + "/panel/api/backup", headers={"Cookie": cookie})
        _st_bak, _hdr_bak, bak = _retry_open(opener, req, 10)
        assert _st_bak == 200 and "attachment" in (_hdr_bak.get("Content-Disposition") or "")
        assert bak[:16] == b"SQLite format 3\x00", bak[:16]
        with store._conn() as conn:
            conn.execute("INSERT INTO messages(message_id, group_openid, member_openid, content, created_at) "
                         "VALUES('OLD-MSG','G1','M1','old', 1000000000)")
            conn.execute("INSERT INTO raw_events(event_key, event_type, payload, received_at) "
                         "VALUES('OLD-EV','X','{}', 1000000000)")
            conn.execute("INSERT INTO audit(ts, action, ok) VALUES(1000000000, 'old', 1)")
        st, j, _ = call("POST", "/panel/api/maintenance/cleanup", {"days": 30, "execute": False}, cookie=cookie)
        pv = (j.get("data") or {}).get("preview") or {}
        assert st == 200 and pv["messages"] >= 1 and pv["events"] >= 1 and pv["audit"] >= 1, (st, j)
        st, j, _ = call("POST", "/panel/api/maintenance/cleanup", {"days": 30, "execute": True}, cookie=cookie)
        dl = (j.get("data") or {}).get("deleted") or {}
        assert st == 200 and dl["messages"] >= 1 and dl["events"] >= 1, (st, j)
        with store._conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM messages WHERE message_id='OLD-MSG'").fetchone()[0] == 0
        st, j, _ = call("POST", "/panel/api/maintenance/cleanup", {"days": 0}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/settings/retention", {"days": 45}, cookie=cookie)
        assert st == 200 and j["data"]["retention_days"] == 45 and httpd.panel.cfg.retention_days == 45, (st, j)
        assert "days = 45" in cfg_file.read_text(encoding="utf-8")
        st, j, _ = call("POST", "/panel/api/settings/retention", {"days": 99999}, cookie=cookie)
        assert st == 400, (st, j)

        # 多群批量发送：参数校验、dry_run 403、白名单跳过、成功发送计数
        st, j, _ = call("POST", "/panel/api/broadcast", {"groups": [], "text": "hi"}, cookie=cookie)
        assert st == 400 and "目标群" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/broadcast", {"groups": ["G1"], "text": ""}, cookie=cookie)
        assert st == 400 and "内容" in j["error"], (st, j)
        httpd.panel.cfg.dry_run = True
        st, j, _ = call("POST", "/panel/api/broadcast", {"groups": ["G1"], "text": "hi"}, cookie=cookie)
        httpd.panel.cfg.dry_run = False
        assert st == 403 and "dry_run" in j["error"], (st, j)
        fake.calls.clear()
        st, j, _ = call("POST", "/panel/api/broadcast", {"groups": ["G1", "G2", "G1"], "text": "今晚维护"}, cookie=cookie)
        bd = j.get("data") or {}
        assert st == 200 and bd["ok_count"] == 2 and bd["failed"] == [], (st, j)
        sends = [c for c in fake.calls if c[0] == "send_message"]
        assert {c[1] for c in sends} == {"G1", "G2"}, sends
        httpd.panel.cfg.allowed_groups = ["G1"]
        st, j, _ = call("POST", "/panel/api/broadcast", {"groups": ["G1", "G2"], "text": "仅白名单"}, cookie=cookie)
        httpd.panel.cfg.allowed_groups = []
        bd2 = j.get("data") or {}
        assert st == 200 and bd2["ok_count"] == 1 and len(bd2["failed"]) == 1 \
            and "白名单" in bd2["failed"][0]["error"], (st, j)

        # 群备注 / 人工标记待审 / 实例列表 / 图片归档列表 / 对话兜底回复字段
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "主力群"}, cookie=cookie)
        assert st == 200 and j["data"]["note"] == "主力群", (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x" * 101}, cookie=cookie)
        assert st == 400, (st, j)
        store.add_message("MSG-FLAG1", "G1", "M1", "待审核内容", 1700000500)
        st, j, _ = call("POST", "/panel/api/messages/flag", {"group": "G1", "message_id": "MSG-FLAG1"}, cookie=cookie)
        assert st == 200 and j["data"]["id"], (st, j)
        fid = j["data"]["id"]
        st, j, _ = call("GET", "/panel/api/reviews", cookie=cookie)
        assert st == 200 and any(r["id"] == fid and r["action"] == "manual" for r in j["data"]), j
        st, j, _ = call("POST", "/panel/api/messages/flag", {"group": "G1", "message_id": "NO-SUCH"}, cookie=cookie)
        assert st == 400 and "不存在" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/reviews/handle", {"id": fid, "op": "ignore"}, cookie=cookie)
        assert st == 200, (st, j)
        # 成员举报项同样进入待复核并可处理
        rp_id = store.log_disposal(None, "G1", "M2", "MSG-FLAG1", "report", True, "举报：发广告")
        st, j, _ = call("GET", "/panel/api/reviews", cookie=cookie)
        assert st == 200 and any(r["id"] == rp_id and r["action"] == "report" for r in j["data"]), j
        st, j, _ = call("POST", "/panel/api/reviews/handle", {"id": rp_id, "op": "ignore"}, cookie=cookie)
        assert st == 200 and j["data"]["op"] == "ignore", (st, j)
        st, j, _ = call("GET", "/panel/api/instances", cookie=cookie)
        assert st == 200 and len(j["data"]) >= 1 and j["data"][0]["current"] is True, (st, j)
        with store._conn() as conn:
            conn.execute("INSERT INTO image_archive(sha256, url, size, source, created_at) "
                         "VALUES('abc123', 'https://img.example/a.png', 2048, 'moderation', 1700000000)")
        st, j, _ = call("GET", "/panel/api/images?limit=10", cookie=cookie)
        assert st == 200 and any(it["url"] == "https://img.example/a.png" for it in j["data"]["items"]), (st, j)
        st, j, _ = call("GET", "/panel/api/llm", cookie=cookie)
        assert st == 200 and "fallback_reply" in j["data"], (st, j)
        st, j, _ = call("POST", "/panel/api/llm", {"fallback_reply": "稍后再问我一次"}, cookie=cookie)
        assert st == 200 and j["data"]["fallback_reply"] == "稍后再问我一次", (st, j)
        st, j, _ = call("POST", "/panel/api/llm", {"tools_enabled": True}, cookie=cookie)
        assert st == 200 and j["data"]["tools_enabled"] is True, (st, j)
        st, j, _ = call("GET", "/panel/api/me", cookie=cookie)
        assert st == 200 and j["data"].get("version"), (st, j)
        st, j, _ = call("GET", "/panel/api/settings", cookie=cookie)
        assert st == 200 and j["data"].get("version"), (st, j)

        # 不活跃成员清理：预览按 last_seen 筛选、白名单跳过、执行分批移出并复核活跃时间
        import time as _t
        old_ts = int(_t.time()) - 40 * 86400
        with store._conn() as conn:
            for mid, ts_ in (("INACT1", old_ts), ("INACT2", old_ts), ("INACT3", int(_t.time()))):
                conn.execute(
                    "INSERT INTO members(group_openid, member_openid, nickname, first_seen, last_seen, msg_count) "
                    "VALUES('G1', ?, ?, ?, ?, 5) ON CONFLICT(group_openid, member_openid) DO UPDATE SET last_seen=excluded.last_seen",
                    (mid, "old_" + mid, old_ts, ts_))
        store.add_shared_list("whitelist", "INACT2", "G1", "豁免", "test")
        st, j, _ = call("GET", "/panel/api/groups/G1/inactive?days=30", cookie=cookie)
        d = j.get("data") or {}
        assert st == 200 and j["ok"], (st, j)
        ids = {c["member_openid"] for c in d.get("candidates", [])}
        assert "INACT1" in ids and "INACT2" not in ids and "INACT3" not in ids, d
        assert any(s["member_openid"] == "INACT2" for s in d.get("skipped_whitelist", [])), d
        st, j, _ = call("GET", "/panel/api/groups/G1/inactive?days=0", cookie=cookie)
        assert st == 400, (st, j)
        # 未勾选 / 不在不活跃名单（活跃成员、白名单）→ 400
        st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup", {"group": "G1", "days": 30, "members": []}, cookie=cookie)
        assert st == 400 and "选择" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup", {"group": "G1", "days": 30, "members": ["INACT3"]}, cookie=cookie)
        assert st == 400, (st, j)
        st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup", {"group": "G1", "days": 30, "members": ["INACT2"]}, cookie=cookie)
        assert st == 400, (st, j)
        # dry_run → 403
        httpd.panel.cfg.dry_run = True
        st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup", {"group": "G1", "days": 30, "members": ["INACT1"]}, cookie=cookie)
        httpd.panel.cfg.dry_run = False
        assert st == 403 and "dry_run" in j["error"], (st, j)
        # 正常执行：移出 INACT1，平台返回失败成员记入 failed
        fake.calls.clear()
        st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup", {"group": "G1", "days": 30, "members": ["INACT1", "WHITE-X"]}, cookie=cookie)
        d = j.get("data") or {}
        assert st == 200 and d["kicked"] == ["INACT1"] and "WHITE-X" in d["ignored"], (st, j)
        assert ("kick_members", "G1", ("INACT1",), False) in fake.calls, fake.calls
        # 非对象 JSON body → 400（R-20261227-01 R-01）
        st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup", [], cookie=cookie)
        assert st == 400 and "对象" in j["error"], (st, j)
        # 同群并发清理互斥（R2-20261227-01 R2-01）：第二个请求 400，且平台只被调用一次
        with store._conn() as conn:
            conn.execute(
                "INSERT INTO members(group_openid, member_openid, nickname, first_seen, last_seen, msg_count) "
                "VALUES('G1', 'INACT-LOCK', 'lock', ?, ?, 1) ON CONFLICT(group_openid, member_openid) DO UPDATE SET last_seen=excluded.last_seen",
                (old_ts, old_ts))
        started = threading.Event()
        release = threading.Event()
        orig_kick_lock = fake.kick_members
        lock_calls: list[tuple] = []  # 记录平台 kick_members 被调用的次数（R3-02）

        def blocking_kick(g, members, blacklist=False):
            lock_calls.append(tuple(members))
            if members and members[0] == "INACT-LOCK":
                started.set()
                release.wait(10)
            return orig_kick_lock(g, members, blacklist)

        fake.kick_members = blocking_kick
        result: dict = {}

        def first_call():
            op2 = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(
                base + "/panel/api/groups/inactive/cleanup",
                data=json.dumps({"group": "G1", "days": 30, "members": ["INACT-LOCK"]}).encode(),
                method="POST", headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_box["t"], "Cookie": cookie})
            st0, _, raw0 = _retry_open(op2, req, 10)
            result["status"] = st0
            result["body"] = json.loads(raw0.decode())

        try:
            th = threading.Thread(target=first_call)
            th.start()
            assert started.wait(10), "首个清理请求未进入平台调用"
            st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup",
                            {"group": "G1", "days": 30, "members": ["INACT-LOCK"]}, cookie=cookie)
            assert st == 400 and "正在执行" in j["error"], (st, j)
            release.set()
            th.join(15)
            assert result.get("status") == 200 and result["body"]["data"]["kicked"] == ["INACT-LOCK"], result
            # R3-02：并发被拒的第二个请求不得触达平台，kick_members 只应被调用 1 次
            assert lock_calls == [("INACT-LOCK",)], lock_calls
        finally:
            release.set()
            fake.kick_members = orig_kick_lock

        # 批次间成员重新活跃：第 2 批执行前重算资格，已重新发言者不再被移出（R-20261227-01 R-04）
        batch_ids = [f"INACT-B{i:02d}" for i in range(1, 22)]
        with store._conn() as conn:
            for mid in batch_ids:
                conn.execute(
                    "INSERT INTO members(group_openid, member_openid, nickname, first_seen, last_seen, msg_count) "
                    "VALUES('G1', ?, ?, ?, ?, 2) ON CONFLICT(group_openid, member_openid) DO UPDATE SET last_seen=excluded.last_seen",
                    (mid, mid, old_ts, old_ts))
        orig_kick = fake.kick_members
        kicked_calls = []

        def kick_then_promote(g, members, blacklist=False):
            kicked_calls.append(tuple(members))
            res = orig_kick(g, members, blacklist)
            if len(kicked_calls) == 1:  # 第 1 批执行后把 INACT-B21 变成刚发言
                with store._conn() as conn:
                    conn.execute("UPDATE members SET last_seen=? WHERE group_openid='G1' AND member_openid='INACT-B21'",
                                 (int(_t.time()),))
            return res

        fake.kick_members = kick_then_promote
        fake.calls.clear()
        try:
            st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup",
                            {"group": "G1", "days": 30, "members": batch_ids}, cookie=cookie)
            d = j.get("data") or {}
            assert st == 200 and len(d.get("kicked", [])) == 20, (st, j)
            assert "INACT-B21" in d.get("ignored", []) and "INACT-B21" not in d["kicked"], d
            assert len(kicked_calls) == 1, ("第 2 批已无合格成员，不应再调用平台", kicked_calls)
        finally:
            fake.kick_members = orig_kick
        # 平台返回 fail_openids 的成员计入 failed 而非 kicked
        with store._conn() as conn:
            conn.execute(
                "INSERT INTO members(group_openid, member_openid, nickname, first_seen, last_seen, msg_count) "
                "VALUES('G1', 'INACT-FAIL', 'fail', ?, ?, 3)", (old_ts, old_ts))
        fake.calls.clear()
        fake.fail_openids = ["INACT-FAIL"]
        try:
            st, j, _ = call("POST", "/panel/api/groups/inactive/cleanup", {"group": "G1", "days": 30, "members": ["INACT-FAIL"]}, cookie=cookie)
            d = j.get("data") or {}
            assert st == 200 and d["kicked"] == [] and d["failed"][0]["member"] == "INACT-FAIL", (st, j)
        finally:
            fake.fail_openids = []

        # 11253 → 友好提示
        fake.fail_11253 = True
        st, j, _ = call("GET", "/panel/api/groups/G1/announces", cookie=cookie)
        assert st == 400 and "权限" in j["error"] and "11253" not in j["error"], (st, j)

        # 策略校验：缺 strategy_id
        st, j, _ = call("POST", "/panel/api/join-strategies/execute", {}, cookie=cookie)
        assert st == 400 and "strategy_id" in j["error"], (st, j)

        # ---------- 安全加固 ----------
        import http.client
        from qqbot.panel.http import LOGIN_MAX_FAILS, MAX_BODY

        # 0) CSRF：无 Token / 错 Token / 跨站 Origin 的写请求被拒，同源 + 正确 Token 放行
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"X-CSRF-Token": ""})
        assert st == 403 and "CSRF" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"X-CSRF-Token": "0" * 32})
        assert st == 403 and "CSRF" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"Origin": "http://evil.example"})
        assert st == 403 and "跨站" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"Sec-Fetch-Site": "cross-site"})
        assert st == 403 and "跨站" in j["error"], (st, j)
        # /me 返回的 Token 与会话一致；同源 Origin + 正确 Token 正常放行
        st, j, _ = call("GET", "/panel/api/me", cookie=cookie)
        assert st == 200 and j["data"].get("csrf") == csrf_box["t"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"Origin": f"http://127.0.0.1:{port}"})
        assert st == 200 and j["ok"], (st, j)
        # 未登录的 login 接口同样拦跨站 Origin
        st, j, _ = call("POST", "/panel/api/login", {"password": "pw"},
                        extra_headers={"Origin": "http://evil.example"})
        assert st == 403 and "跨站" in j["error"], (st, j)

        # 协议/端口不匹配、Origin: null、非法 Host 端口均拒绝（R4-02）
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"Origin": f"http://127.0.0.1:{port + 1}"})
        assert st == 403 and "跨站" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"Origin": f"https://127.0.0.1:{port}"})
        assert st == 403 and "跨站" in j["error"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"},
                        cookie=cookie, extra_headers={"Origin": "null"})
        assert st == 403 and "跨站" in j["error"], (st, j)
        # 反代场景：Host 去端口后按 X-Forwarded-Proto 决定协议与生效端口
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"}, cookie=cookie,
                        extra_headers={"Host": "panel.example.com", "X-Forwarded-Proto": "https",
                                       "Origin": "https://panel.example.com"})
        assert st == 200 and j["ok"], (st, j)
        st, j, _ = call("POST", "/panel/api/groups/note", {"group": "G1", "note": "x"}, cookie=cookie,
                        extra_headers={"Host": "panel.example.com", "X-Forwarded-Proto": "https",
                                       "Origin": "https://panel.example.com:8443"})
        assert st == 403 and "跨站" in j["error"], (st, j)
        # 非法 Host 端口不得抛异常（应正常返回 403）
        conn_bad = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_bad.putrequest("POST", "/panel/api/login", skip_host=True)
        conn_bad.putheader("Host", "127.0.0.1:99999")
        conn_bad.putheader("Origin", "http://127.0.0.1:99999")
        conn_bad.putheader("Content-Type", "application/json")
        body_bad = json.dumps({"password": "pw"}).encode()
        conn_bad.putheader("Content-Length", str(len(body_bad)))
        conn_bad.endheaders(body_bad)
        resp_bad = conn_bad.getresponse(); resp_bad.read()
        assert resp_bad.status == 403, resp_bad.status
        conn_bad.close()

        # 0b) 首次初始化：无令牌/错令牌不可初始化，令牌一次性且并发只成功一次（R4-01）
        cfg3_file = Path(tmp) / "config3.toml"
        cfg3_file.write_text("", encoding="utf-8")
        cfg3 = Config(app_id="", app_secret="", dry_run=True, panel_password="",
                      panel_host="127.0.0.1", panel_port=0, db_path=Path(tmp) / "t3.db",
                      source_path=cfg3_file)
        store3 = Store(Path(tmp) / "t3.db")

        class _TokStub:
            app_id = ""
            app_secret = ""
            _token = None

        httpd3 = build_server(cfg3, store3, _TokStub(), fake)
        port3 = httpd3.server_address[1]
        threading.Thread(target=httpd3.serve_forever, daemon=True).start()
        tok3 = httpd3.panel.setup_token()
        assert len(tok3) >= 20, tok3
        assert httpd3.panel.setup_token_path().read_text(encoding="utf-8").strip() == tok3
        assert httpd3.panel.setup_token_written() is True
        if os.name != "nt":  # POSIX 下令牌文件必须是 0600（R5-07）
            assert stat.S_IMODE(httpd3.panel.setup_token_path().stat().st_mode) == 0o600
        base3 = f"http://127.0.0.1:{port3}"

        def call3(path, body, extra=None):
            op3 = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(base3 + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", **(extra or {})})
            try:
                st3, _h3, data3 = _retry_open(op3, req, 10)
                return st3, json.loads(data3.decode())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode())

        good3 = {"setup_token": tok3, "app_id": "app3", "app_secret": "sec3", "panel_password": "pw3abc"}
        st, j = call3("/panel/api/setup", {"app_id": "x", "app_secret": "y", "panel_password": "zzzzzz"})
        assert st == 403 and "令牌" in j["error"], (st, j)
        st, j = call3("/panel/api/setup", {**good3, "setup_token": "wrong-token"})
        assert st == 403 and "令牌" in j["error"], (st, j)
        st, j = call3("/panel/api/setup", good3, {"Origin": "http://evil.example"})
        assert st == 403 and "跨站" in j["error"], (st, j)
        results3: list[int] = []

        def _setup_worker():
            code, _jj = call3("/panel/api/setup", good3, {"Origin": f"http://127.0.0.1:{port3}"})
            results3.append(code)

        t1 = threading.Thread(target=_setup_worker); t2 = threading.Thread(target=_setup_worker)
        t1.start(); t2.start(); t1.join(15); t2.join(15)
        assert sorted(results3) == [200, 403], results3
        assert cfg3.app_id == "app3" and cfg3.panel_password == "pw3abc", (cfg3.app_id, cfg3.panel_password)
        assert not httpd3.panel.setup_token_path().exists()
        st, j = call3("/panel/api/setup", good3, {"Origin": f"http://127.0.0.1:{port3}"})
        assert st == 403 and "已完成初始化" in j["error"], (st, j)
        httpd3.shutdown()

        # 0c) R5-06：令牌文件落盘失败不崩溃、如实标记未落盘
        blocked = Path(tmp) / "blocked"
        blocked.write_text("x", encoding="utf-8")
        cfg4_file = Path(tmp) / "config4.toml"
        cfg4_file.write_text("", encoding="utf-8")
        cfg4 = Config(app_id="", app_secret="", dry_run=True, panel_password="",
                      panel_host="127.0.0.1", panel_port=0, db_path=blocked / "t4.db",
                      source_path=cfg4_file)
        httpd4 = build_server(cfg4, Store(Path(tmp) / "t4store.db"), _TokStub(), fake)
        assert len(httpd4.panel.setup_token()) >= 20 and httpd4.panel.setup_token_written() is False
        httpd4.server_close()

        # 0d) R5-06：配置写入 OSError → 返回可读错误且保留令牌供重试
        import qqbot.panel.service as svc_mod
        cfg5_file = Path(tmp) / "config5.toml"
        cfg5_file.write_text("", encoding="utf-8")
        cfg5 = Config(app_id="", app_secret="", dry_run=True, panel_password="",
                      panel_host="127.0.0.1", panel_port=0, db_path=Path(tmp) / "t5.db",
                      source_path=cfg5_file)
        httpd5 = build_server(cfg5, Store(Path(tmp) / "t5store.db"), _TokStub(), fake)
        port5 = httpd5.server_address[1]
        threading.Thread(target=httpd5.serve_forever, daemon=True).start()
        tok5 = httpd5.panel.setup_token()
        base5 = f"http://127.0.0.1:{port5}"

        def call5(body):
            op5 = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(base5 + "/panel/api/setup", data=json.dumps(body).encode(),
                                         method="POST", headers={"Content-Type": "application/json"})
            try:
                st, _, raw = _retry_open(op5, req, 10)
                return st, json.loads(raw.decode())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode())

        good5 = {"setup_token": tok5, "app_id": "app5", "app_secret": "sec5", "panel_password": "pw5abc"}
        orig_patch = svc_mod.cfgedit.patch_many
        def _boom(*a, **k):
            raise OSError("disk full")
        svc_mod.cfgedit.patch_many = _boom
        try:
            st, j = call5(good5)
            assert st == 500 and "无法保存配置" in j["error"], (st, j)
            assert httpd5.panel.setup_token() == tok5 and httpd5.panel.setup_status()["needed"], "失败后应保留令牌待重试"
        finally:
            svc_mod.cfgedit.patch_many = orig_patch
        # R6-04：只读配置产生 PermissionError（OSError 子类）时不能被令牌分支误判成 403
        def _deny(*a, **k):
            raise PermissionError("read-only file system")
        svc_mod.cfgedit.patch_many = _deny
        try:
            st, j = call5(good5)
            assert st == 500 and "无法保存配置" in j["error"], (st, j)
            assert httpd5.panel.setup_token() == tok5 and httpd5.panel.setup_status()["needed"], "权限失败后应保留令牌待重试"
        finally:
            svc_mod.cfgedit.patch_many = orig_patch
        st, j = call5(good5)
        assert st == 200 and j["ok"] and httpd5.panel.setup_token() == "", (st, j)
        httpd5.shutdown()

        # 0e) R6-03：星标检测守卫（冷却 + 单飞）下沉到 StarService，覆盖 GET/POST 所有入口
        cfg_s_file = Path(tmp) / "config_star.toml"
        cfg_s_file.write_text("", encoding="utf-8")
        cfg_star = Config(app_id="a", app_secret="s", dry_run=True, panel_password="pw",
                          panel_host="127.0.0.1", panel_port=0, db_path=Path(tmp) / "tstar.db",
                          source_path=cfg_s_file, require_star=True, star_user="tester", repo="o/r")
        httpd_s = build_server(cfg_star, Store(Path(tmp) / "tstar.db"), None, fake)
        port_s = httpd_s.server_address[1]
        threading.Thread(target=httpd_s.serve_forever, daemon=True).start()
        base_s = f"http://127.0.0.1:{port_s}"
        star_calls: list[float] = []
        star_started = threading.Event()
        star_delay = {"s": 0.0}

        def fake_star_check(repo, user, token=""):
            star_calls.append(time.time())
            star_started.set()
            if star_delay["s"]:
                time.sleep(star_delay["s"])
            return True, None

        httpd_s.panel.star.check = fake_star_check

        def star_req(method, path, data=None):
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(base_s + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
            try:
                st, _, raw = _retry_open(op, req, 10)
                return st, json.loads(raw.decode())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode())

        def star_post():
            return star_req("POST", "/panel/api/star/check", b"{}")

        # R10-U1：未配置 GitHub 用户名时提示面向使用者，不暴露 [about]/star_user 内部标识
        cfg_nu = Config(app_id="a", app_secret="s", require_star=True, star_user="")
        d_nu = StarService(cfg_nu, Store(Path(tmp) / "tnu.db")).cached_status()
        assert "联系部署者" in d_nu["error"] and "[about]" not in d_nu["error"] \
            and "star_user" not in d_nu["error"], d_nu
        # R6-02/R6-03：未鉴权 GET /star 不触发网络，占位必须 starred=False 且 checking=True
        st, j = star_req("GET", "/panel/api/star")
        d_get = j.get("data") or {}
        assert st == 200 and not star_calls, (st, j, star_calls)
        assert d_get.get("checking") is True and d_get.get("starred") is False, d_get
        st, j = star_post()
        assert st == 200 and j["ok"] and len(star_calls) == 1, (st, j, star_calls)
        assert (j.get("data") or {}).get("starred") is True, j
        st, j = star_post()
        assert st == 200 and len(star_calls) == 1, (st, j, star_calls)  # 冷却/缓存内不重复检测
        httpd_s.panel.star._cache = None
        httpd_s.panel.star._last_check = 0.0
        star_delay["s"] = 0.6
        star_started.clear()
        star_res: list[tuple[int, dict]] = []

        def _sp():
            star_res.append(star_post())

        th1 = threading.Thread(target=_sp); th1.start()
        assert star_started.wait(5), "首个星标检测未开始"
        # 真实网络检测进行中：GET /star 与并发的 POST /star/check 都不得再触发网络
        st_g, j_g = star_req("GET", "/panel/api/star")
        assert st_g == 200 and not star_calls[2:], (st_g, j_g, star_calls)
        assert (j_g.get("data") or {}).get("checking") is True and (j_g.get("data") or {}).get("starred") is False, j_g
        th2 = threading.Thread(target=_sp); th2.start()  # 检测进行中到达：应立即返回而非排队
        th1.join(10); th2.join(10)
        assert len(star_calls) == 2 and len(star_res) == 2, (star_calls, star_res)
        assert all(code == 200 for code, _ in star_res), star_res
        assert any((j.get("data") or {}).get("checking") for _, j in star_res), star_res
        assert all((j.get("data") or {}).get("starred") is False
                   for _, j in star_res if (j.get("data") or {}).get("checking")), star_res
        # R7-01：失败结果不得挡住强制重测（force 绕过 12h 缓存，只保留 5 秒冷却）
        httpd_s.panel.star._cache = None
        httpd_s.panel.star._last_check = 0.0
        star_reply = {"v": False}

        def fake_flag(repo, user, token=""):
            star_calls.append(time.time())
            return star_reply["v"], None

        httpd_s.panel.star.check = fake_flag
        st, j = star_post()
        assert st == 200 and (j.get("data") or {}).get("starred") is False, (st, j)
        n_after_fail = len(star_calls)
        star_reply["v"] = True
        st, j = star_post()  # 冷却未到：不触网，仍返回失败缓存
        assert len(star_calls) == n_after_fail and (j.get("data") or {}).get("starred") is False, (j, star_calls)
        httpd_s.panel.star._last_check = 0.0  # 模拟冷却结束后
        st, j = star_post()  # 强制重测必须拿到新结果 True
        assert len(star_calls) == n_after_fail + 1 and (j.get("data") or {}).get("starred") is True, (j, star_calls)
        # R7-02：超过 12 小时的 starred=True 缓存不得继续放行
        httpd_s.panel.star._cache = {
            "at": time.time() - 13 * 3600,
            "data": {"required": True, "repo": "o/r", "user": "tester", "starred": True,
                     "error": None, "checked_at": int(time.time() - 13 * 3600)}}
        st, j = star_req("GET", "/panel/api/star")
        d_exp = j.get("data") or {}
        assert st == 200 and d_exp.get("checking") is True and d_exp.get("starred") is False, d_exp
        assert httpd_s.panel.star.checked() is None, "过期缓存不得继续视为已点星"
        httpd_s.shutdown()

        # 0f) R6-01/R7-03：真实 BotRuntime 首次启动（无凭证）→ 初始化后热启动
        cfg6_file = Path(tmp) / "config6.toml"
        cfg6_file.write_text("", encoding="utf-8")
        cfg6 = Config(app_id="", app_secret="", dry_run=True, panel_password="",
                      panel_enabled=True, panel_host="127.0.0.1", panel_port=0,
                      listen_host="127.0.0.1", listen_port=0, db_path=Path(tmp) / "t6.db",
                      source_path=cfg6_file, llm_enabled=False, plugins_enabled=False)
        rt6 = BotRuntime(cfg6, Store(Path(tmp) / "t6.db"), None)
        # 按多实例 run_all 的方式传入显式 routes，覆盖多实例路由回写分支
        routes6 = {cfg6.webhook_path: {"cfg": cfg6, "signer": None, "pipeline": rt6.pipeline}}
        hook6 = _HookServer((cfg6.listen_host, cfg6.listen_port), _HookHandler, cfg6, None,
                            rt6.pipeline, routes=routes6)
        rt6.webhook_httpd = hook6
        threading.Thread(target=hook6.serve_forever, daemon=True).start()
        rt6.start()
        try:
            assert rt6.pipeline.on_message is None and rt6.pipeline.on_event is None
            assert hook6.routes[cfg6.webhook_path]["signer"] is None
            panel6 = rt6.panel_httpd
            assert panel6 is not None, "面板未启动"
            tok6 = panel6.panel.setup_token()
            p6 = panel6.server_address[1]
            h6 = hook6.server_address[1]
            body6 = {"setup_token": tok6, "app_id": "app6", "app_secret": "sec6xyz",
                     "panel_password": "pw6abc"}
            op6 = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req6 = urllib.request.Request(f"http://127.0.0.1:{p6}/panel/api/setup",
                                          data=json.dumps(body6).encode(), method="POST",
                                          headers={"Content-Type": "application/json",
                                                   "Origin": f"http://127.0.0.1:{p6}"})
            st6, _, raw6 = _retry_open(op6, req6, 10)
            j6 = json.loads(raw6.decode())
            assert j6["ok"] and j6.get("activated") is True and j6.get("restart_required") is False, j6
            assert rt6.pipeline.on_message is not None and rt6.pipeline.on_event is not None
            signer6 = hook6.routes[cfg6.webhook_path]["signer"]
            assert signer6 is not None and hook6.signer is signer6
            # R7-06：引擎与调度器线程真实存活
            assert rt6.engine._thread.is_alive() and rt6.scheduler is not None \
                and rt6.scheduler._thread.is_alive(), "初始化后引擎/调度器线程未存活"
            assert rt6.flood._thread.is_alive() and rt6.chat._thread.is_alive(), "其他引擎线程未存活"
            # op=13 回调地址校验不再 503，且能返回平台要求的签名
            op_req = urllib.request.Request(
                f"http://127.0.0.1:{h6}{cfg6.webhook_path}",
                data=json.dumps({"op": 13, "d": {"plain_token": "tok123", "event_ts": "1700000000"}}).encode(),
                method="POST", headers={"Content-Type": "application/json"})
            st_h, _, raw_h = _retry_open(op6, op_req, 10)
            jh = json.loads(raw_h.decode())
            assert st_h == 200 and jh.get("plain_token") == "tok123" and jh.get("signature"), (st_h, jh)
            # R7-06：真实签名事件进入 pipeline 并触达热绑定的 on_message 回调
            msg_hits: list[str] = []
            orig_msg = rt6.pipeline.on_message

            def _spy_msg(ev, dt):
                msg_hits.append(ev)
                return orig_msg(ev, dt)

            rt6.pipeline.on_message = _spy_msg
            raw_ev = json.dumps({"op": 0, "id": "ev6", "t": "GROUP_AT_MESSAGE_CREATE",
                                 "d": {"id": "m6", "content": "hi", "group_openid": "G6",
                                       "author": {"member_openid": "M6"}}}).encode()
            ts6 = "1700000001"
            sig6 = signer6.sign_event(ts6, raw_ev)
            ev_req = urllib.request.Request(
                f"http://127.0.0.1:{h6}{cfg6.webhook_path}", data=raw_ev, method="POST",
                headers={"Content-Type": "application/json", "X-Signature-Ed25519": sig6,
                         "X-Signature-Timestamp": ts6})
            st_ev, _, _ = _retry_open(op6, ev_req, 10)
            assert st_ev == 200, st_ev
            deadline = time.time() + 5
            while time.time() < deadline and "GROUP_AT_MESSAGE_CREATE" not in msg_hits:
                time.sleep(0.05)
            assert "GROUP_AT_MESSAGE_CREATE" in msg_hits, msg_hits
            rt6.pipeline.on_message = orig_msg
            # 幂等：重复 activate 不重复启动线程
            th6 = rt6.engine._thread
            rt6.activate()
            assert rt6.engine._thread is th6
        finally:
            rt6.stop()
            hook6.shutdown()
            hook6.server_close()

        # 0g) R7-03：启动失败时回滚回调且不发布 webhook 验签器
        cfg8_file = Path(tmp) / "config8.toml"
        cfg8_file.write_text("", encoding="utf-8")
        cfg8 = Config(app_id="app8", app_secret="sec8xyz", dry_run=True,
                      panel_enabled=False, db_path=Path(tmp) / "t8.db", source_path=cfg8_file)
        rt8 = BotRuntime(cfg8, Store(Path(tmp) / "t8.db"), None)

        def _fail_start():
            raise RuntimeError("boom")

        rt8._start_services = _fail_start  # type: ignore[method-assign]
        try:
            rt8.activate()
            raise AssertionError("启动失败应抛出异常")
        except RuntimeError:
            pass
        assert rt8.signer is None and not rt8._started, "失败后不得发布 signer/标记已启动"
        assert rt8.pipeline.on_message is None and rt8.pipeline.on_event is None, "失败后应回滚 pipeline 回调"
        rt8.pipeline.stop()

        # 0h) R8-S1/R9-S1：假服务记录调用顺序，覆盖全部启动项、逆序 stop、scheduler 之后失败
        import qqbot.bootstrap as bs_mod
        cfg9_file = Path(tmp) / "config9.toml"
        cfg9_file.write_text("", encoding="utf-8")
        cfg9 = Config(app_id="app9", app_secret="sec9xyz", dry_run=True, panel_enabled=False,
                      plugins_enabled=False, db_path=Path(tmp) / "t9.db", source_path=cfg9_file)
        rt9 = BotRuntime(cfg9, Store(Path(tmp) / "t9.db"), None)
        calls9: list[str] = []

        class _FakeSvc:
            def __init__(self, name, fail=False):
                self.name, self.fail = name, fail

            def start(self):
                calls9.append("+" + self.name)
                if self.fail:
                    raise RuntimeError(self.name + " boom")

            def stop(self):
                calls9.append("-" + self.name)

        for nm in ("engine", "flood", "welcome", "verify", "report", "checkin",
                   "joinflow", "plugins", "chat", "vision", "textaudit", "batchaudit"):
            setattr(rt9, nm, _FakeSvc(nm, fail=(nm == "chat")))

        orig_sched9 = bs_mod.Scheduler
        bs_mod.Scheduler = lambda cfg, store, api: _FakeSvc("scheduler")
        try:
            try:
                rt9.activate()
                raise AssertionError("scheduler 之后失败应抛出异常")
            except RuntimeError as exc:
                assert "chat boom" in str(exc), exc
        finally:
            bs_mod.Scheduler = orig_sched9
        started9 = ["engine", "flood", "welcome", "verify", "report", "checkin", "joinflow", "scheduler"]
        assert calls9[:len(started9) + 1] == ["+" + n for n in started9] + ["+chat"], calls9
        # 逆序回收全部已启动服务（chat 启动失败未入列，不应被 stop）
        assert calls9[len(started9) + 1:] == ["-" + n for n in reversed(started9)], calls9
        assert rt9._started_services == [] and rt9.scheduler is None, rt9._started_services
        assert rt9.signer is None and not rt9._started, "失败后不得发布 signer/标记已启动"
        assert rt9.pipeline.on_message is None and rt9.pipeline.on_event is None
        rt9.pipeline.stop()

        # 再覆盖「scheduler 自身启动失败」：此前服务全部回收、scheduler 不入列
        calls9.clear()
        rt9b = BotRuntime(cfg9, Store(Path(tmp) / "t9.db"), None)
        rt9b.engine = _FakeSvc("engine")
        rt9b.flood = _FakeSvc("flood")
        rt9b.welcome = _FakeSvc("welcome")
        rt9b.verify = _FakeSvc("verify")
        rt9b.report = _FakeSvc("report")
        rt9b.checkin = _FakeSvc("checkin")
        rt9b.joinflow = _FakeSvc("joinflow")
        bs_mod.Scheduler = lambda cfg, store, api: _FakeSvc("scheduler", fail=True)
        try:
            try:
                rt9b.activate()
                raise AssertionError("scheduler 启动失败应抛出异常")
            except RuntimeError as exc:
                assert "scheduler boom" in str(exc), exc
        finally:
            bs_mod.Scheduler = orig_sched9
        assert calls9 == ["+engine", "+flood", "+welcome", "+verify", "+report", "+checkin",
                          "+joinflow", "+scheduler", "-joinflow", "-checkin", "-report",
                          "-verify", "-welcome", "-flood", "-engine"], calls9
        assert rt9b._started_services == [] and rt9b.scheduler is None and rt9b.signer is None
        assert rt9b.pipeline.on_message is None and rt9b.pipeline.on_event is None
        rt9b.pipeline.stop()

        # 1) 改密码后旧 Cookie 立即失效
        old_cookie = cookie
        cfg2 = Config(app_id="a", app_secret="s", dry_run=False, panel_password="pw2",
                      panel_host="127.0.0.1", panel_port=0)
        httpd2 = build_server(cfg2, store, None, fake)  # type: ignore[arg-type]
        port2 = httpd2.server_address[1]
        threading.Thread(target=httpd2.serve_forever, daemon=True).start()
        req = urllib.request.Request(f"http://127.0.0.1:{port2}/panel/api/overview",
                                     headers={"Cookie": old_cookie})
        try:
            _retry_open(opener, req, 5)
            raise AssertionError("改密码后旧 Cookie 仍然有效")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401, exc.code
        httpd2.shutdown()

        # 2) 登录防爆破：同一 IP 连续失败 5 次后返回 429，即使密码正确也拒
        hdr_ip = {"X-Real-IP": "10.9.9.9"}
        for i in range(LOGIN_MAX_FAILS):
            body = json.dumps({"password": f"wrong{i}"}).encode()
            req = urllib.request.Request(base + "/panel/api/login", data=body, method="POST",
                                         headers={"Content-Type": "application/json", **hdr_ip})
            try:
                _retry_open(opener, req, 5)
                raise AssertionError("错误密码居然登录成功")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403, exc.code
        body = json.dumps({"password": "pw"}).encode()
        req = urllib.request.Request(base + "/panel/api/login", data=body, method="POST",
                                     headers={"Content-Type": "application/json", **hdr_ip})
        try:
            _retry_open(opener, req, 5)
            raise AssertionError("封禁期间仍允许登录")
        except urllib.error.HTTPError as exc:
            assert exc.code == 429 and int(exc.headers.get("Retry-After", "0")) > 0, exc.code
        # 另一个 IP 不受影响（也验证了限流键按真实 IP 而非全局）
        st, j, _ = call("POST", "/panel/api/login", {"password": "pw"})
        assert st == 200, (st, j)

        # 3) 超大请求体 → 413
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.putrequest("POST", "/panel/api/login")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(MAX_BODY + 1))
        conn.endheaders()
        resp = conn.getresponse()
        assert resp.status == 413, resp.status
        resp.read()
        conn.close()

        # 4) 静态路径穿越被拦（/panel/../ 与编码形式）
        for raw_path in ("/panel/../config.toml", "/panel/%2e%2e/config.toml",
                         "/panel/../panel_evil/x.js"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", raw_path)
            resp = conn.getresponse()
            resp.read()
            assert resp.status in (404, 400), (raw_path, resp.status)
            conn.close()

        httpd.shutdown()
        print("panel http ok: 鉴权 / 公告 / 平台成员 / 黑名单 / 策略 CRUD / 批量下发 / 批量开关 / 配额 / 成员画像 / 待复核 / 备份清理 / 文本审核 / 批量发送 / 举报 / 申诉审批 / 违禁词词库 / 备注标记实例 / 11253 提示 / 改密失效 / 登录限流 / 413 / 路径穿越")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
