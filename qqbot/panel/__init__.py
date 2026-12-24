"""面板包：HTTP 层与业务服务层分离。

- panel.http     路由、Cookie 会话、静态文件、JSON 响应
- panel.service  数据查询与配置读写（PanelService）
- actions.py     群管理写操作（dry_run / 群白名单 / 审计）
- star.py        Star 门槛与软提示
"""

from .http import STATIC, build_server
from .service import SESSION_TTL, PanelService

# 兼容旧导入路径（qqbot.panel.Panel / build_server / STATIC）
Panel = PanelService

__all__ = ["Panel", "PanelService", "SESSION_TTL", "STATIC", "build_server"]
