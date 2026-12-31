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
from .appeal import AppealEngine
from .auth import TokenManager
from .batchaudit import BatchAuditEngine
from .chat import ChatEngine
from .checkin import CheckinEngine
from .config import Config
from .flood import FloodEngine
from .joinflow import JoinEngine
from .moderation import TextAuditEngine, VisionEngine
from .panel import build_server as build_panel
from .plugins import PluginManager
from .report import ReportEngine
from .rules import Engine
from .scheduler import Scheduler
from .sign import Signer
from .store import Store
from .webhook import _Pipeline, _Server, _Handler
from .verify import VerifyEngine
from .welcome import WelcomeEngine


def bind_engines(cfg: Config, store: Store, api: QQOpenAPI):
    """构造事件引擎与分发回调（不启动线程）。"""
    engine = Engine(cfg, store, api)
    chat = ChatEngine(cfg, store, api)
    vision = VisionEngine(cfg, store, api)
    textaudit = TextAuditEngine(cfg, store, api)
    batchaudit = BatchAuditEngine(cfg, store, api)
    flood = FloodEngine(cfg, store, api)
    welcome = WelcomeEngine(cfg, store, api)
    verify = VerifyEngine(cfg, store, api)
    joinflow = JoinEngine(cfg, store, api)
    plugins = PluginManager(cfg, store, api)
    report = ReportEngine(cfg, store, api)
    checkin = CheckinEngine(cfg, store, api)
    appeal = AppealEngine(cfg, store, api)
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
            # 待验证成员：消息只交给验证引擎核对验证码，不进入规则/审核/刷屏/对话
            if verify.has_pending(group, member):
                verify.submit_message(data)
                return
            # 举报指令单独受理，不再进入规则/审核/对话
            if report.is_command(data.get("content") or ""):
                report.submit(data)
                return
            # 签到 / 打卡指令同理，单独受理
            if checkin.is_command(data.get("content") or ""):
                checkin.submit(data)
                return
            # 申诉指令：单独受理，不进规则/审核/对话（否则「申诉」二字会被关键词规则处置）。
            # 但申诉理由本身可能夹带链接/广告，故仍投文本审核（引擎内部预筛，不命中不送模型）；
            # 审核结论写处置记录，不会干预申诉本身
            if appeal.is_command(data.get("content") or ""):
                appeal.submit(data)
                textaudit.submit(group, member, data.get("id") or "", data.get("content") or "")
                return
            author_role = (data.get("author") or {}).get("member_role") or ""
            engine.submit(group, member, data.get("id") or "", data.get("content") or "", author_role)
            vision.submit(group, member, data.get("id") or "", data.get("attachments") or [])
            textaudit.submit(group, member, data.get("id") or "", data.get("content") or "")
            flood.submit(group, member, data.get("id") or "", data.get("content") or "")
        chat.submit(event, data)

    def on_event(event: str, data: dict):
        if event == "GROUP_MEMBER_ADD":
            welcome.submit(data)
            verify.submit_member_add(data)
        elif event == "GROUP_MEMBER_REMOVE":
            # 退群播报：与入群欢迎共用 welcome 引擎队列（异步，不阻塞 webhook）
            welcome.submit_leave(data)
        elif event == "GROUP_JOIN_REQUEST":
            joinflow.submit(data)
        elif event == "INTERACTION_CREATE":
            # 按钮 token 前缀区分归属：vf:=入群验证、ja:=入群申请审批；两边收到非本类 token 会自行忽略
            verify.submit_interaction(data)
            joinflow.submit_interaction(data)
        plugins.dispatch(event, data)

    return (engine, chat, vision, textaudit, batchaudit, flood, welcome, joinflow, verify, plugins,
            report, checkin, appeal, on_message, on_event)


class BotRuntime:
    """单台机器人的运行时：tokens/api/引擎/调度器/面板。"""

    def __init__(self, cfg: Config, store: Store, signer: "Signer | None"):
        self.cfg = cfg
        self.store = store
        self.signer = signer
        self.tokens = TokenManager(cfg.app_id, cfg.app_secret, cfg.timeout)
        self.api = QQOpenAPI(cfg, self.tokens)
        (self.engine, self.chat, self.vision, self.textaudit, self.batchaudit, self.flood,
         self.welcome, self.joinflow, self.verify, self.plugins, self.report, self.checkin,
         self.appeal, self.on_message, self.on_event) = bind_engines(cfg, store, self.api)
        self.pipeline = _Pipeline(
            store, verbose=cfg.log_events,
            on_message=self.on_message if cfg.has_credentials() else None,
            on_event=self.on_event if cfg.has_credentials() else None)
        self.scheduler = None
        self.panel_httpd = None
        self.webhook_httpd = None
        self._started = False
        self._start_lock = threading.Lock()
        self._started_services: list = []

    def _start_services(self):
        """启动引擎与调度器（调用前需已有凭证；start/activate 共用，靠 _start_lock 保证只跑一次）。"""
        cfg = self.cfg
        started: list = []
        self._started_services = started

        def _up(svc):
            svc.start()
            started.append(svc)  # 记录已启动项，失败时逐个回收（R8-S1）

        _up(self.engine)
        _up(self.flood)
        _up(self.welcome)
        _up(self.verify)
        _up(self.report)
        _up(self.checkin)
        _up(self.appeal)
        _up(self.joinflow)
        if cfg.plugins_enabled:
            _up(self.plugins)
        self.scheduler = Scheduler(cfg, self.store, self.api)
        _up(self.scheduler)
        _up(self.chat)
        _up(self.vision)
        _up(self.textaudit)
        _up(self.batchaudit)
        if cfg.batch_audit_enabled:
            print(f"[batchaudit] 整窗批量 AI 审核已启用 interval={cfg.batch_audit_interval}s "
                  f"window={cfg.batch_audit_window}s action={cfg.batch_audit_action}", flush=True)
        if cfg.vision_enabled:
            print(f"[vision] 图片审核已启用 model={cfg.vision_model or cfg.llm_model}", flush=True)
        if cfg.llm_enabled:
            print(f"[chat] 对话已启用 model={cfg.llm_model} trigger={cfg.llm_trigger}", flush=True)

    def _rollback_services(self):
        """回收本轮已启动的服务线程（R8-S1）；stop 均为幂等置位。"""
        for svc in reversed(self._started_services):
            try:
                svc.stop()
            except Exception as exc:
                print(f"[serve] 回滚停止服务失败: {type(exc).__name__}: {exc}", flush=True)
        self._started_services = []
        self.scheduler = None

    def activate(self) -> None:
        """首次初始化成功后热启动（R6-01）：先绑定回调并启动引擎，最后才开放 webhook 验签（R7-03）。"""
        with self._start_lock:
            if self._started:
                return
            cfg = self.cfg
            if not cfg.has_credentials():
                raise RuntimeError("凭证尚未配置，无法启动")
            signer = Signer(cfg.app_secret)
            # 回调原本因无凭证为 None，热绑定后入队事件才会进入规则/对话等引擎
            self.pipeline.on_message = self.on_message
            self.pipeline.on_event = self.on_event
            try:
                self._start_services()
            except Exception:
                # 启动失败：回收已启动线程、回滚回调，且不发布 signer，平台侧不会收到 200 吞掉事件
                self._rollback_services()
                self.pipeline.on_message = None
                self.pipeline.on_event = None
                raise
            # 引擎就绪后才发布验签器，避免「验签通过但无处理者」的窗口
            self.signer = signer
            httpd = self.webhook_httpd
            if httpd is not None:
                httpd.signer = signer
                route = httpd.routes.get(cfg.webhook_path)
                if route is not None:
                    route["signer"] = signer
            self._started = True
            print(f"[serve] 实例 {cfg.bot_key or cfg.app_id} 初始化后已热启动", flush=True)

    def start(self):
        cfg, store = self.cfg, self.store
        try:
            store.set_kv("bot_name", cfg.bot_name or "机器人")
        except Exception:
            pass
        if cfg.has_credentials():
            with self._start_lock:
                if not self._started:
                    self._start_services()
                    self._started = True
        if cfg.panel_enabled:
            self.panel_httpd = build_panel(cfg, store, self.tokens, self.api, plugins=self.plugins,
                                           on_initialized=self.activate,
                                           on_rules_changed=(self.engine.invalidate
                                                             if self.engine else None))
            threading.Thread(target=self.panel_httpd.serve_forever, kwargs={"poll_interval": 0.5},
                             daemon=True).start()
            print(f"[panel] 管理面板 http://{cfg.panel_host}:{cfg.panel_port}/panel/"
                  + (f"（实例 {cfg.bot_key}）" if cfg.bot_key else ""), flush=True)
            if self.panel_httpd.panel.setup_token():
                pv = self.panel_httpd.panel
                where = (f"已写入 {pv.setup_token_path()}" if pv.setup_token_written()
                         else "令牌文件落盘失败，请以本日志为准")
                print(f"[panel] 首次初始化令牌：{pv.setup_token()}（{where}）", flush=True)

    def stop(self):
        self.chat.stop()
        self.vision.stop()
        self.textaudit.stop()
        self.batchaudit.stop()
        self.flood.stop()
        self.welcome.stop()
        self.verify.stop()
        self.report.stop()
        self.checkin.stop()
        self.appeal.stop()
        self.joinflow.stop()
        self.plugins.stop()
        if self.engine:
            self.engine.stop()
        if self.scheduler:
            self.scheduler.stop()
        self.pipeline.stop()
        if self.panel_httpd:
            self.panel_httpd.shutdown()
            self.panel_httpd.server_close()


def _make_signer(cfg: Config) -> "Signer | None":
    try:
        return Signer(cfg.app_secret)
    except ValueError:
        return None


def run_server(cfg: Config, store: Store, signer: "Signer | None"):
    """单机器人主进程入口：webhook + 面板双端口。"""
    rt = BotRuntime(cfg, store, signer)
    httpd = _Server((cfg.listen_host, cfg.listen_port), _Handler, cfg, signer, rt.pipeline)
    rt.webhook_httpd = httpd  # 首次初始化时热启动需要回写 webhook 验签器与回调
    rt.start()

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
        httpd.server_close()
        rt.stop()
        print("[serve] 已退出", flush=True)


def run_all(configs: list[Config]):
    """多机器人入口：共享一个 webhook 监听（按路径路由），每台独立引擎 + 独立面板端口。"""
    if len(configs) == 1:
        cfg = configs[0]
        return run_server(cfg, Store(cfg.db_path), _make_signer(cfg))
    runtimes: list[BotRuntime] = []
    routes: dict = {}
    for cfg in configs:
        signer = _make_signer(cfg)
        rt = BotRuntime(cfg, Store(cfg.db_path), signer)
        runtimes.append(rt)
        routes[cfg.webhook_path] = {"cfg": cfg, "signer": signer, "pipeline": rt.pipeline}
    first = configs[0]
    httpd = _Server((first.listen_host, first.listen_port), _Handler, first, None, None,
                    routes=routes)
    for rt in runtimes:
        rt.webhook_httpd = httpd

    def _shutdown(signum, frame):
        print(f"\n[serve] 收到信号 {signum}，停止监听", flush=True)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    for cfg, rt in zip(configs, runtimes):
        rt.start()
        print(f"[serve] 实例 {cfg.bot_key or cfg.app_id} 监听 "
              f"http://{cfg.listen_host}:{cfg.listen_port}{cfg.webhook_path}  db={cfg.db_path}",
              flush=True)
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        httpd.server_close()
        for rt in runtimes:
            rt.stop()
        print("[serve] 已退出", flush=True)
