"""插件化事件管线：目录扫描加载 + 声明式权限 + 受控上下文。

定位：给高级用户 / 第三方写"群管小功能"的扩展点，不做插件市场、不做热更新。

约定（插件文件放在 [plugins] dir 目录下，`_` 开头忽略）：

    # plugins/hello.py
    PLUGIN = {
        "name": "hello",
        "version": "0.1.0",
        "description": "有人 @ 我就回个招呼",
        "events": ["message"],            # "*" / "message" / 具体事件名
        "permissions": ["reply"],         # reply | recall | mute
    }

    def on_event(ctx, event, data):
        if event == "GROUP_AT_MESSAGE_CREATE":
            ctx.reply(data["group_openid"], "你好！", msg_id=data.get("id"))

安全模型：
1. 插件只能通过 ctx 调用 reply / recall / mute，且必须在 PLUGIN.permissions 里声明；
   未声明的权限调用直接抛 PermissionError（被管理器捕获记日志，不影响其他插件）。
2. dry_run 硬锁与 allowed_groups 白名单对插件同样生效。
3. 每个插件的上下文只暴露受控方法，不直接给 api / store 对象。
"""

from __future__ import annotations

import importlib.util
import json
import queue
import threading
from pathlib import Path

from .api import QQOpenAPI
from .config import Config
from .ingest import MESSAGE_EVENTS
from .store import Store

ALLOWED_PERMISSIONS = ("reply", "recall", "mute")


class PluginError(RuntimeError):
    pass


class PluginContext:
    """受控上下文：只暴露权限内的写操作，统一守卫与审计。"""

    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI,
                 plugin_name: str, permissions: set[str]):
        self._cfg = cfg
        self._store = store
        self._api = api
        self.name = plugin_name
        self.permissions = permissions

    def _guard(self, perm: str, group: str):
        if perm not in self.permissions:
            raise PermissionError(f"插件 {self.name} 未声明权限 {perm}")
        if not group:
            raise ValueError("缺少 group_openid")
        if self._cfg.dry_run:
            raise PermissionError("dry_run 硬锁开启，插件写操作被拒绝")
        if self._cfg.allowed_groups and group not in self._cfg.allowed_groups:
            raise PermissionError(f"群 {group} 不在 allowed_groups 白名单")

    def _audit(self, action: str, group: str | None, target: str | None,
               payload: dict, st: int):
        self._store.log_action(f"plugin:{self.name}:{action}", group, target,
                               json.dumps(payload, ensure_ascii=False), True, f"HTTP {st}")

    def reply(self, group_openid: str, content: str, msg_id: str | None = None):
        """发消息（带 msg_id 为被动回复，不带为主动消息，受平台配额限制）。"""
        self._guard("reply", group_openid)
        text = (content or "").strip()
        if not text:
            raise ValueError("内容为空")
        st, data = self._api.send_message(group_openid, text, msg_id)
        self._audit("reply", group_openid, None, {"content": text[:100]}, st)
        return st, data

    def recall(self, group_openid: str, message_id: str):
        self._guard("recall", group_openid)
        if not message_id:
            raise ValueError("缺少 message_id")
        st, data = self._api.recall_message(group_openid, message_id)
        self._store.mark_recalled(message_id)
        self._audit("recall", group_openid, message_id, {}, st)
        return st, data

    def mute(self, group_openid: str, member_openid: str, minutes: int = 10):
        self._guard("mute", group_openid)
        if not member_openid:
            raise ValueError("缺少 member_openid")
        m = max(1, min(int(minutes), 43200))
        st, data = self._api.mute_member(group_openid, member_openid, m)
        mid = self._store.add_mute(group_openid, member_openid, m, source=f"plugin:{self.name}")
        # 插件禁言同样留处置记录并关联禁言行，保证成员可对插件处罚申诉
        self._store.log_disposal(None, group_openid, member_openid, None, "mute", True,
                                 f"插件 {self.name} 禁言 {m} 分钟 HTTP {st}", mute_id=mid)
        self._audit("mute", group_openid, member_openid, {"minutes": m}, st)
        return st, data


class _LoadedPlugin:
    def __init__(self, meta: dict, handler, ctx: PluginContext, path: Path):
        self.meta = meta
        self.handler = handler
        self.ctx = ctx
        self.path = path

    def subscribes(self, event: str) -> bool:
        events = self.meta.get("events") or []
        if "*" in events or event in events:
            return True
        return "message" in events and event in MESSAGE_EVENTS


class PluginManager:
    """插件加载 + 异步事件分发。dispatch 只入队，不阻塞事件写线程。"""

    def __init__(self, cfg: Config, store: Store, api: QQOpenAPI):
        self.cfg = cfg
        self.store = store
        self.api = api
        self.plugins: list[_LoadedPlugin] = []
        self.errors: list[str] = []
        self.q: queue.Queue = queue.Queue(maxsize=2000)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="plugins", daemon=True)

    # ---------------- 生命周期 ----------------

    def load(self):
        plugins_dir = Path(self.cfg.plugins_dir)
        self.plugins.clear()
        self.errors.clear()
        if not plugins_dir.is_dir():
            return self.plugins
        for path in sorted(plugins_dir.iterdir()):
            if not path.is_file() or path.suffix != ".py" or path.name.startswith("_"):
                continue
            try:
                self._load_one(path)
            except Exception as exc:
                self.errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
                print(f"[plugin] 加载失败 {path.name}: {type(exc).__name__}: {exc}", flush=True)
        return self.plugins

    def _load_one(self, path: Path):
        mod_name = f"qqbot_plugin_{path.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, str(path))
        if spec is None or spec.loader is None:
            raise PluginError("无法创建模块 spec")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        meta = getattr(mod, "PLUGIN", None)
        handler = getattr(mod, "on_event", None)
        if not isinstance(meta, dict) or not callable(handler):
            raise PluginError("缺少 PLUGIN 字典或 on_event 函数")
        name = str(meta.get("name") or path.stem)
        if any(p.meta.get("name") == name for p in self.plugins):
            raise PluginError(f"插件名重复: {name}")
        perms = set(str(x) for x in (meta.get("permissions") or []))
        bad = perms - set(ALLOWED_PERMISSIONS)
        if bad:
            raise PluginError(f"不支持的权限: {sorted(bad)}")
        ctx = PluginContext(self.cfg, self.store, self.api, name, perms)
        self.plugins.append(_LoadedPlugin(dict(meta, name=name), handler, ctx, path))

    def start(self):
        if self.plugins:
            self._thread.start()

    def stop(self):
        self._stop.set()

    # ---------------- 分发 ----------------

    def dispatch(self, event: str, data: dict):
        if not self.plugins:
            return
        targets = [p for p in self.plugins if p.subscribes(event)]
        if not targets:
            return
        try:
            self.q.put_nowait((event, dict(data), targets))
        except queue.Full:
            print("[plugin] 队列已满，丢弃一个事件", flush=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                event, data, targets = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            for p in targets:
                try:
                    p.handler(p.ctx, event, data)
                except Exception as exc:
                    print(f"[plugin] {p.meta.get('name')} 处理 {event} 失败: "
                          f"{type(exc).__name__}: {exc}", flush=True)

    # ---------------- 面板展示 ----------------

    def describe(self) -> list[dict]:
        out = []
        for p in self.plugins:
            out.append({
                "name": p.meta.get("name"),
                "version": p.meta.get("version") or "",
                "description": p.meta.get("description") or "",
                "events": p.meta.get("events") or [],
                "permissions": sorted(p.ctx.permissions),
                "file": p.path.name,
            })
        return out
