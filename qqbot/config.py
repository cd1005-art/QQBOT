"""配置加载：config.toml + 环境变量覆盖。

Python 3.11+ 用标准库 tomllib；3.9/3.10 回落到 tomli（requirements 已带）。
"""

from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

try:  # 3.11+
    import tomllib as _toml
except ModuleNotFoundError:  # 3.9 / 3.10
    import tomli as _toml  # type: ignore

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(RuntimeError):
    pass


@dataclass
class Config:
    app_id: str
    app_secret: str
    sandbox: bool = False
    dry_run: bool = True
    allowed_groups: list[str] = field(default_factory=list)
    timeout: int = 15
    db_path: Path = ROOT / "data" / "qqbot.db"
    source_path: Path = ROOT / "config.toml"
    at_all_template: str = "<qqbot-at-everyone />"
    listen_host: str = "127.0.0.1"
    listen_port: int = 18900
    webhook_path: str = "/qqbot/webhook"
    max_body: int = 1 << 20
    log_events: bool = True
    panel_enabled: bool = True
    panel_host: str = "127.0.0.1"
    panel_port: int = 18901
    panel_password: str = ""
    # 机器人在 @ 文本里的显示名（群昵称），用于清洗历史消息
    bot_name: str = "机器人"
    # 大模型对话
    llm_enabled: bool = False
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_system: str = "你是 QQ 群里的助手，回答简洁，控制在 80 字以内，不要使用 markdown。"
    llm_max_tokens: int = 300
    llm_temperature: float = 0.7
    llm_context_turns: int = 6
    llm_cooldown: int = 3
    llm_daily_limit: int = 200
    llm_trigger: str = "at"          # at | all
    llm_keywords: list[str] = field(default_factory=list)
    llm_tools_enabled: bool = False   # 允许群主/管理员用自然语言指挥群管（禁言/解禁/撤回/警告）
    # 回复时是否 @ 提问者（仅 markdown 消息支持）
    reply_at_user: bool = False
    # 模型持续限流/故障时的兜底回复（留空=不回复）
    llm_fallback_reply: str = "（AI 有点忙，稍后再问我一次吧）"
    # 图片审核（视觉模型）
    vision_enabled: bool = False
    vision_chat_enabled: bool = False
    vision_model: str = ""
    vision_base_url: str = ""
    vision_api_key: str = ""
    vision_prompt: str = ""
    vision_action: str = "recall_mute"
    vision_minutes: int = 10
    vision_notice: str = ""
    vision_max_bytes: int = 8 * 1024 * 1024
    vision_max_tokens: int = 800
    # 开源项目信息 / Star 门槛
    repo: str = "cd1005-art/QQBOT"
    require_star: bool = False
    star_user: str = ""
    github_token: str = ""
    soft_prompt: bool = True
    soft_interval_hours: int = 24
    # 图片归档（图床）
    storage_enabled: bool = True
    storage_base_url: str = "https://img.oddpp.com/api/v1"
    storage_token: str = ""
    storage_timeout: int = 30
    storage_resolve_ip: str = ""
    # 文生图（与对话模型是两套接口，可共存）
    imagegen_enabled: bool = False
    imagegen_base_url: str = ""
    imagegen_api_key: str = ""
    imagegen_model: str = ""
    imagegen_size: str = "1024x1024"
    imagegen_prefix: str = ""
    # 网络找图
    image_search_enabled: bool = False
    image_max_bytes: int = 5 * 1024 * 1024
    image_categories: list[str] = field(
        default_factory=lambda: ['二次元', '动漫', '漫画', '插画', '壁纸', '搞笑', '风景', '宠物', '游戏', '表情包'])
    ssh_host: str = ""
    ssh_port: int = 22
    ssh_user: str = "root"
    ssh_pass: str = ""
    # 插件目录扫描（默认关闭；启用后加载 dir 下的 *.py）
    plugins_enabled: bool = False
    plugins_dir: Path = ROOT / "plugins"
    # 多机器人实例标识（[bots] 模式下为实例 key；单 bot 为空）
    bot_key: str = ""
    # 数据保留：自动清理超过 N 天的消息/事件/审计/处置/对话记录（0=关闭自动清理）
    retention_days: int = 0
    # 文本广告 AI 审核（复用对话模型配置）
    text_mod_enabled: bool = False
    text_mod_action: str = "recall_mute"   # none | recall | mute | recall_mute
    text_mod_minutes: int = 10
    text_mod_prompt: str = ""
    # 整窗批量 AI 审核（每 interval 秒汇总窗口内新消息一次送模型判断，落在 2 分钟撤回窗口内处置）
    batch_audit_enabled: bool = False
    batch_audit_interval: int = 60
    batch_audit_window: int = 90
    batch_audit_action: str = "recall_mute"   # none | recall | mute | recall_mute
    batch_audit_minutes: int = 10
    batch_audit_max_messages: int = 20
    batch_audit_prompt: str = ""
    # 消息链接只读抓取（供文本广告审核判断钓鱼/诈骗/色情等）
    text_mod_link_check: bool = True
    text_mod_link_timeout: int = 8
    text_mod_link_max: int = 2
    text_mod_preview_chars: int = 600

    def has_credentials(self) -> bool:
        return bool(self.app_id and self.app_secret)


def _cfg_path(path: str | Path | None) -> Path:
    cfg_path = Path(path or os.getenv("QQBOT_CONFIG") or ROOT / "config.toml")
    if not cfg_path.exists():
        raise ConfigError(
            f"缺少配置文件：{cfg_path}\n复制 config.example.toml 为 config.toml 后填写"
        )
    return cfg_path


def _read_toml(cfg_path: Path) -> dict:
    with cfg_path.open("rb") as fh:
        return _toml.load(fh)


def _from_raw(raw: dict, cfg_path: Path, env: bool = True) -> Config:
    """由已解析的 TOML dict 构造 Config。env=False 用于 [bots] 多实例（避免全局环境变量串号）。"""
    getenv = os.getenv if env else (lambda _k, _d=None: None)
    bot = raw.get("bot", {})
    safety = raw.get("safety", {})
    hook = raw.get("webhook", {})
    paths = raw.get("paths", {})
    msg = raw.get("message", {})
    srv = raw.get("server", {})
    panel = raw.get("panel", {})
    llm = raw.get("llm", {})
    reply = raw.get("reply", {})
    vision = raw.get("vision", {})
    image = raw.get("image", {})
    imagegen = raw.get("imagegen", {})
    storage = raw.get("storage", {})
    retention = raw.get("retention", {})
    text_mod = raw.get("text_mod", {})
    batch_audit = raw.get("batch_audit", {})
    about = raw.get("about", {})
    plugins = raw.get("plugins", {})

    app_id = getenv("QQBOT_APP_ID") or bot.get("app_id", "")
    app_secret = getenv("QQBOT_APP_SECRET") or bot.get("app_secret", "")
    env_sandbox = getenv("QQBOT_SANDBOX") if env else None
    if env_sandbox is not None:
        sandbox = env_sandbox.strip().lower() in ("1", "true", "yes", "on")
    else:
        sandbox = bool(bot.get("sandbox", False))

    bind = os.getenv("QQBOT_BIND")  # 容器内需要 0.0.0.0
    db_rel = paths.get("db", "data/qqbot.db")
    db_path = Path(db_rel) if Path(db_rel).is_absolute() else ROOT / db_rel

    return Config(
        app_id=app_id,
        app_secret=app_secret,
        sandbox=sandbox,
        dry_run=bool(safety.get("dry_run", True)),
        allowed_groups=[str(x) for x in safety.get("allowed_groups", [])],
        timeout=int(safety.get("timeout", 15)),
        db_path=db_path,
        source_path=cfg_path,
        at_all_template=str(msg.get("at_all_template", "<qqbot-at-everyone />")),
        listen_host=bind or str(hook.get("host", "127.0.0.1")),
        listen_port=int(hook.get("port", 18900)),
        webhook_path=str(hook.get("path", "/qqbot/webhook")),
        max_body=int(hook.get("max_body", 1 << 20)),
        log_events=bool(hook.get("log_events", True)),
        panel_enabled=bool(panel.get("enabled", True)),
        panel_host=bind or str(panel.get("host", "127.0.0.1")),
        panel_port=int(panel.get("port", 18901)),
        panel_password=getenv("QQBOT_PANEL_PASSWORD") or str(panel.get("password", "")),
        bot_name=str((raw.get("bot", {}) or {}).get("name", "机器人")),
        llm_enabled=bool(llm.get("enabled", False)),
        llm_base_url=str(llm.get("base_url", "https://api.openai.com/v1")),
        llm_api_key=os.getenv("QQBOT_LLM_KEY") or str(llm.get("api_key", "")),
        llm_model=str(llm.get("model", "gpt-4o-mini")),
        llm_system=str(llm.get("system", "你是 QQ 群里的助手，回答简洁，控制在 80 字以内，不要使用 markdown。")),
        llm_max_tokens=int(llm.get("max_tokens", 300)),
        llm_temperature=float(llm.get("temperature", 0.7)),
        llm_context_turns=int(llm.get("context_turns", 6)),
        llm_cooldown=int(llm.get("cooldown", 3)),
        llm_daily_limit=int(llm.get("daily_limit", 200)),
        llm_trigger=str(llm.get("trigger", "at")),
        llm_keywords=[str(x) for x in llm.get("keywords", [])],
        llm_tools_enabled=bool(llm.get("tools_enabled", False)),
        reply_at_user=bool(reply.get("at_user", False)),
        llm_fallback_reply=str(llm.get("fallback_reply", "（AI 有点忙，稍后再问我一次吧）")),
        vision_enabled=bool(vision.get("enabled", False)),
        vision_chat_enabled=bool(vision.get("chat_enabled", False)),
        vision_model=str(vision.get("model", "")),
        vision_base_url=str(vision.get("base_url", "")),
        vision_api_key=str(vision.get("api_key", "")),
        vision_prompt=str(vision.get("prompt", "")),
        vision_action=str(vision.get("action", "recall_mute")),
        vision_minutes=int(vision.get("minutes", 10)),
        vision_notice=str(vision.get("notice", "")),
        vision_max_bytes=int(vision.get("max_bytes", 8 * 1024 * 1024)),
        vision_max_tokens=int(vision.get("max_tokens", 800)),
        repo=str(about.get("repo", "cd1005-art/QQBOT")),
        require_star=bool(about.get("require_star", False)),
        star_user=str(about.get("star_user", "")).strip(),
        github_token=str(about.get("github_token", "")).strip(),
        soft_prompt=bool(about.get("soft_prompt", True)),
        soft_interval_hours=int(about.get("soft_interval_hours", 24)),
        storage_enabled=bool(storage.get("enabled", True)),
        storage_base_url=str(storage.get("base_url", "https://img.oddpp.com/api/v1")),
        storage_token=str(storage.get("token", "")),
        storage_timeout=int(storage.get("timeout", 30)),
        storage_resolve_ip=str(storage.get("resolve_ip", "")),
        imagegen_enabled=bool(imagegen.get("enabled", False)),
        imagegen_base_url=str(imagegen.get("base_url", "")),
        imagegen_api_key=str(imagegen.get("api_key", "")),
        imagegen_model=str(imagegen.get("model", "")),
        imagegen_size=str(imagegen.get("size", "1024x1024")),
        imagegen_prefix=str(imagegen.get("prefix", "")),
        image_search_enabled=bool(image.get("search_enabled", False)),
        image_max_bytes=int(image.get("max_bytes", 5 * 1024 * 1024)),
        image_categories=[str(x) for x in image.get("categories", ['二次元', '动漫', '漫画', '插画', '壁纸', '搞笑', '风景', '宠物', '游戏', '表情包'])],
        ssh_host=os.getenv("QQBOT_SSH_HOST") or str(srv.get("host", "")),
        ssh_port=int(srv.get("port", 22)),
        ssh_user=os.getenv("QQBOT_SSH_USER") or str(srv.get("user", "root")),
        ssh_pass=os.getenv("QQBOT_SSH_PASS") or str(srv.get("password", "")),
        retention_days=int(retention.get("days", 0) or 0),
        text_mod_enabled=bool(text_mod.get("enabled", False)),
        text_mod_action=str(text_mod.get("action", "recall_mute")),
        text_mod_minutes=int(text_mod.get("minutes", 10) or 10),
        text_mod_prompt=str(text_mod.get("prompt", "")),
        batch_audit_enabled=bool(batch_audit.get("enabled", False)),
        batch_audit_interval=max(10, int(batch_audit.get("interval", 60) or 60)),
        batch_audit_window=max(10, int(batch_audit.get("window_seconds", 90) or 90)),
        batch_audit_action=str(batch_audit.get("action", "recall_mute")),
        batch_audit_minutes=max(1, int(batch_audit.get("minutes", 10) or 10)),
        batch_audit_max_messages=max(1, min(50, int(batch_audit.get("max_messages", 20) or 20))),
        batch_audit_prompt=str(batch_audit.get("prompt", "")),
        text_mod_link_check=bool(text_mod.get("link_check", True)),
        text_mod_link_timeout=int(text_mod.get("link_timeout", 8) or 8),
        text_mod_link_max=int(text_mod.get("link_max", 2) or 2),
        text_mod_preview_chars=int(text_mod.get("preview_chars", 600) or 600),
        plugins_enabled=bool(plugins.get("enabled", False)),
        plugins_dir=(Path(str(plugins.get("dir", "plugins")))
                     if Path(str(plugins.get("dir", "plugins"))).is_absolute()
                     else ROOT / str(plugins.get("dir", "plugins"))),
    )


def load(path: str | Path | None = None) -> Config:
    """单机器人配置（兼容旧用法）。多机器人请用 load_all()。"""
    cfg_path = _cfg_path(path)
    return _from_raw(_read_toml(cfg_path), cfg_path)


_KEY_RE = re.compile(r"[^A-Za-z0-9_-]")


def load_all(path: str | Path | None = None) -> list[Config]:
    """加载全部机器人实例。

    - 未配置 [[bots]]：返回 [load(path)]（单机器人，行为与旧版一致）。
    - 配置了 [[bots]]：每个条目是一台机器人（key/name、app_id、app_secret，可选 db、
      webhook_path、panel_port、panel_password）。默认按 key 隔离：
        db          → <paths.db 所在目录>/bots/<key>/qqbot.db
        webhook_path→ <webhook.path>/<key>
        panel_port  → panel.port + 顺序号（第一台沿用全局端口）
        panel_password → 条目值，否则沿用全局 panel.password
    """
    cfg_path = _cfg_path(path)
    raw = _read_toml(cfg_path)
    bots = raw.get("bots") or []
    if not bots:
        return [_from_raw(raw, cfg_path)]
    if not isinstance(bots, list):
        raise ConfigError("[[bots]] 必须是数组表")

    base_hook = raw.get("webhook", {}) or {}
    base_panel = raw.get("panel", {}) or {}
    base_paths = raw.get("paths", {}) or {}
    base_webhook_path = str(base_hook.get("path", "/qqbot/webhook")).rstrip("/")
    base_panel_port = int(base_panel.get("port", 18901))
    base_db_rel = str(base_paths.get("db", "data/qqbot.db"))
    base_db = Path(base_db_rel) if Path(base_db_rel).is_absolute() else ROOT / base_db_rel
    base_db_dir = base_db.parent / "bots"

    out: list[Config] = []
    seen_keys: set[str] = set()
    seen_paths: set[str] = set()
    seen_ports: set[int] = set()
    for i, b in enumerate(bots):
        if not isinstance(b, dict):
            raise ConfigError(f"[[bots]] 第 {i+1} 项必须是表")
        app_id = str(b.get("app_id", "")).strip()
        if not app_id:
            raise ConfigError(f"[[bots]] 第 {i+1} 项缺少 app_id")
        key_raw = str(b.get("key") or b.get("name") or app_id).strip()
        key = _KEY_RE.sub("_", key_raw) or f"bot{i+1}"
        if key in seen_keys:
            raise ConfigError(f"[[bots]] 实例 key 重复：{key}")
        seen_keys.add(key)

        raw2 = copy.deepcopy(raw)
        raw2.pop("bots", None)
        bot_sec = dict(raw2.get("bot", {}) or {})
        for f in ("app_id", "app_secret", "sandbox", "name"):
            if f in b:
                bot_sec[f] = b[f]
        bot_sec["app_id"] = app_id
        raw2["bot"] = bot_sec

        paths = dict(raw2.get("paths", {}) or {})
        if b.get("db"):
            paths["db"] = str(b["db"])
        else:
            paths["db"] = str(base_db_dir / key / "qqbot.db")
        raw2["paths"] = paths

        hook = dict(raw2.get("webhook", {}) or {})
        hook["path"] = str(b.get("webhook_path") or f"{base_webhook_path}/{key}")
        raw2["webhook"] = hook

        panel = dict(raw2.get("panel", {}) or {})
        if b.get("panel_port") is not None:
            panel["port"] = int(b["panel_port"])
        elif i > 0:
            panel["port"] = base_panel_port + i
        if b.get("panel_password") is not None:
            panel["password"] = str(b["panel_password"])
        raw2["panel"] = panel

        cfg = _from_raw(raw2, cfg_path, env=False)
        cfg.bot_key = key
        if cfg.webhook_path in seen_paths:
            raise ConfigError(f"[[bots]] webhook_path 重复：{cfg.webhook_path}")
        seen_paths.add(cfg.webhook_path)
        if cfg.panel_port in seen_ports:
            raise ConfigError(f"[[bots]] panel_port 重复：{cfg.panel_port}")
        seen_ports.add(cfg.panel_port)
        if cfg.listen_port != int(base_hook.get("port", 18900)):
            raise ConfigError("[[bots]] 下各实例共享同一个 webhook 监听端口，不能单独改 [webhook].port")
        out.append(cfg)
    return out
