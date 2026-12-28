"""Star 门槛与软提示：GitHub 仓库点星校验。

独立成模块的原因：与群管理业务无关，只是产品侧的引导能力，
从面板服务层剥离后，panel 不再承担网络重试与缓存逻辑。
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from .config import Config
from .store import Store


class StarService:
    COOLDOWN = 5  # 两次真实网络检测的最小间隔（秒）

    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self._cache: dict | None = None
        # 冷却 + 单飞锁下沉到服务层，覆盖所有检测入口（GET/POST/软提示），避免绕过守卫（R6-03）
        self._lock = threading.Lock()
        self._last_check = 0.0

    def check(self, repo: str, user: str, token: str = "") -> tuple[bool, str | None]:
        target = user.lower()
        for page in range(1, 11):  # 最多翻 1000 个 star
            url = (f"https://api.github.com/repos/{repo}/stargazers"
                   f"?per_page=100&page={page}")
            headers = {"Accept": "application/vnd.github+json",
                       "User-Agent": "qqbot-star-check"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return False, f"仓库不存在或不可访问: {repo}"
                if exc.code in (401, 403):
                    return True, "GitHub 需要鉴权（配 [about] github_token 才可校验），本次放行"
                return True, f"GitHub 返回 {exc.code}，本次放行"
            except Exception as exc:
                return True, f"无法访问 GitHub（{type(exc).__name__}），本次放行"
            if not data:
                return False, None
            if any((u.get("login") or "").lower() == target for u in data):
                return True, None
            if len(data) < 100:
                return False, None
        return False, "Star 数超过 1000，未在前 10 页找到该用户"

    def status(self, force: bool = False) -> dict:
        """只读入口：正常路径只返回缓存/占位，不触发网络；force=True 走受守卫刷新。"""
        if force:
            return self.refresh(force=True)
        return self.cached_status()

    def _fresh_cache(self, now: float) -> dict | None:
        """12 小时内的有效缓存；过期返回 None，缓存不得绕过 TTL 长期放行（R7-02）。"""
        if self._cache and now - self._cache["at"] < 12 * 3600:
            return self._cache["data"]
        return None

    def refresh(self, force: bool = False) -> dict:
        """受守卫的真实检测：非阻塞单飞 + 5 秒冷却 + 12 小时缓存；force 跳过缓存（R7-01）。"""
        c = self.cfg
        if not c.require_star:
            return self.cached_status()
        now = time.time()
        if not force:
            cached = self._fresh_cache(now)
            if cached is not None:
                return cached
        if not c.star_user:
            return self.cached_status()
        if not self._lock.acquire(blocking=False):
            return self.cached_status()
        try:
            now = time.time()
            if self._last_check and now - self._last_check < self.COOLDOWN:
                cached = self._fresh_cache(now)
                return cached if cached is not None else self.cached_status()
            self._last_check = now
            starred, error = self.check(c.repo, c.star_user, c.github_token)
            out = {"required": c.require_star, "repo": c.repo, "user": c.star_user,
                   "starred": bool(starred), "error": error, "checked_at": int(now)}
            self._cache = {"at": now, "data": out}
            return out
        finally:
            self._lock.release()

    def cached_status(self) -> dict:
        """返回有效缓存；无缓存/缓存过期返回不满足门槛的占位（starred=False, checking=True）。"""
        c = self.cfg
        if not c.require_star:
            return {"required": False, "repo": c.repo, "user": c.star_user,
                    "starred": True, "error": None, "checked_at": 0}
        if not c.star_user:
            return {"required": True, "repo": c.repo, "user": c.star_user, "starred": False,
                    "error": "未配置 GitHub 用户名（[about] star_user）", "checked_at": 0}
        cached = self._fresh_cache(time.time())
        if cached is not None:
            return cached
        # 占位不得满足门槛：starred 必须为 False，前端按 checking 显示「检测中」（R6-02/R7-02）
        return {"required": True, "repo": c.repo, "user": c.star_user, "starred": False,
                "error": "检测进行中，请稍后重试", "checked_at": 0, "checking": True}

    def is_author(self) -> bool:
        """仓库所有者本人使用本实例：GitHub 不允许自赞，用账号是否等于仓库 owner 判断。"""
        owner = (self.cfg.repo or "").split("/")[0].strip().lower()
        return bool(owner) and owner == (self.cfg.star_user or "").strip().lower()

    def checked(self) -> bool | None:
        """仅用于界面展示：True=已点星，False=未点，None=未配置或缓存过期/缺失（不触发网络）。"""
        c = self.cfg
        if not c.star_user or not c.github_token:
            return None
        cached = self._fresh_cache(time.time())
        if cached is not None:
            return bool(cached.get("starred"))
        return None

    def prompt(self) -> dict:
        """软提示：与硬门槛互斥——require_star 开着时不再弹。"""
        c = self.cfg
        last = int(self.store.get_kv("star_prompt_at", "0") or 0)
        interval = max(0, c.soft_interval_hours) * 3600
        now = int(time.time())
        if not c.soft_prompt or c.require_star or self.is_author() or self.checked() is True:
            show = False   # 作者本人或已点星，都不打扰
        elif last == 0:
            show = True
        elif interval == 0:
            show = False          # 0 = 只弹一次，点过就不再弹
        else:
            show = now - last >= interval
        return {"show": show, "repo": c.repo, "interval_hours": c.soft_interval_hours,
                "last_at": last, "next_at": (last + interval) if last and interval else 0}
