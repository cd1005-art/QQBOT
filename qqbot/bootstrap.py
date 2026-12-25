"""进程装配层：把 webhook / 面板 / 引擎 / 调度器组装起来。

放这里的目的是让 webhook.py 只负责"验签 + 入队"，不反向依赖 chat / moderation /
rules / scheduler / panel。依赖方向统一为：

    入口（cli / bootstrap） → 适配层（webhook / panel） → 业务层（引擎 / actions / star）
                            → 基础层（api / store / config / auth / sign）
                            → 纯函数（matching / textutil / imagesink / llm / vision / imagegen / imagepick）
"""

from __future__ import annotations

import signal
import threading

from .api import QQOpenAPI
from .auth import TokenManager
from .chat import ChatEngine
from .config import Config
from .flood import FloodEngine
from .moderation import VisionEngine
from .panel import build_server as build_panel
from .plugins import PluginManager
from .rules import Engine
from .scheduler import Scheduler
from .sign import Signer
from .store import Store
from .webhook import _Pipeline, _Server, _Handler
from .welcome import WelcomeEngine


def bind_engines(cfg: Config, store: Store, api: QQOpenAPI):
    """构造事件引擎与分发回调（不启动线程）。"""
    engine = Engine(cfg, store, api)
    chat = ChatEngine(cfg, store, api)
    vision = VisionEngine(cfg, store, api)
    flood = FloodEngine(cfg, store, api)
    welcome = WelcomeEngine(cfg, store, api)
    plugins = PluginManager(cfg, store, api)
    if cfg.plugins_enabled:
        plugins.load()
        print(f"[plugin] 已启用插件 {len(plugins.plugins)} 个" +
              (f"，失败 {len(plugins.errors)} 个" if plugins.errors else ""), flush=True)

    def on_message(event: str, data: dict):
        group = data.get("group_openid") or ""
        member = ((data.get("author") or {}).get("member_openid")
                  or (data.get("author") or {}).get("id") or "")
        # 规则、图片审核、刷屏检测只针对群聊；对话引擎群聊私聊都处理
        if group:
            engine.submit(group, member, data.get("id") or "", data.get("content") or "")
            vision.submit(group, member, data.get("id") or "", data.get("attachments") or [])
            flood.submit(group, member, data.get("id") or "", data.get("content") or "")
        chat.submit(event, data)

    def on_event(event: str, data: dict):
        if event == "GROUP_MEMBER_ADD":
            welcome.handle_member_add(data)
        plugins.dispatch(event, data)

    return engine, chat, vision, flood, welcome, plugins, on_message, on_event


def run_server(cfg: Config, store: Store, signer: "Signer | None"):
    """主进程入口：webhook + 面板双端口，按配置启动各引擎。"""
    tokens = TokenManager(cfg.app_id, cfg.app_secret, cfg.timeout)
    api = QQOpenAPI(cfg, tokens)

    engine, chat, vision, flood, welcome, plugins, on_message, on_event = bind_engines(cfg, store, api)

    pipeline = _Pipeline(store, verbose=cfg.log_events,
                         on_message=on_message if cfg.has_credentials() else None,
                         on_event=on_event if cfg.has_credentials() else None)
    httpd = _Server((cfg.listen_host, cfg.listen_port), _Handler, cfg, signer, pipeline)
    scheduler = None
    try:
        store.set_kv("bot_name", cfg.bot_name or "机器人")
    except Exception:
        pass

    if cfg.has_credentials():
        engine.start()
        flood.start()
        if cfg.plugins_enabled:
            plugins.start()
        scheduler = Scheduler(cfg, store, api)
        scheduler.start()
        chat.start()
        vision.start()
        if cfg.vision_enabled:
            print(f"[vision] 图片审核已启用 model={cfg.vision_model or cfg.llm_model}", flush=True)
        if cfg.llm_enabled:
            print(f"[chat] 对话已启用 model={cfg.llm_model} trigger={cfg.llm_trigger}", flush=True)

    panel_httpd = None
    if cfg.panel_enabled:
        panel_httpd = build_panel(cfg, store, tokens, api, plugins=plugins)
        threading.Thread(target=panel_httpd.serve_forever, kwargs={"poll_interval": 0.5},
                         daemon=True).start()
        print(f"[panel] 管理面板 http://{cfg.panel_host}:{cfg.panel_port}/panel/", flush=True)

    def _shutdown(signum, frame):
        print(f"\n[serve] 收到信号 {signum}，停止监听", flush=True)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    print(f"[serve] 监听 http://{cfg.listen_host}:{cfg.listen_port}{cfg.webhook_path}", flush=True)
    print(f"[serve] 环境={'沙箱' if cfg.sandbox else '正式'} db={cfg.db_path}", flush=True)
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        chat.stop()
        vision.stop()
        flood.stop()
        plugins.stop()
        if engine:
            engine.stop()
        if scheduler:
            scheduler.stop()
        pipeline.stop()
        httpd.server_close()
        if panel_httpd:
            panel_httpd.shutdown()
            panel_httpd.server_close()
        print("[serve] 已退出", flush=True)
