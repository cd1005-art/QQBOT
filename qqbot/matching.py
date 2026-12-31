"""规则匹配纯函数：规则引擎、对话引擎、面板测试共用。

独立成 leaf 模块（零内部依赖），避免 chat → rules → api/store/config 的反向耦合。
"""

from __future__ import annotations

import datetime as _dt
import re
import time

#: 支持的时区名 → UTC 偏移（秒）。只列常用区间，未列出的一律按 +08:00 处理
#: （本项目部署在国内，且规则时段是管理员视角的本地时间）。
TZ_OFFSETS = {
    "Asia/Shanghai": 8 * 3600,
    "Asia/Hong_Kong": 8 * 3600,
    "Asia/Macau": 8 * 3600,
    "Asia/Taipei": 8 * 3600,
    "Asia/Tokyo": 9 * 3600,
    "Asia/Seoul": 9 * 3600,
    "Asia/Singapore": 8 * 3600,
    "UTC": 0,
    "Etc/UTC": 0,
    "Europe/London": 0,
}

DEFAULT_TZ_OFFSET = 8 * 3600


def tz_offset(tz: str) -> int:
    """时区名 → UTC 偏移秒；未知时区回落 +08:00，绝不抛错。"""
    return TZ_OFFSETS.get(str(tz or "").strip(), DEFAULT_TZ_OFFSET)


def _hhmm(value: str) -> int | None:
    """'07:30' / '7:30' / '0730' → 当日分钟数；非法返回 None。"""
    s = str(value or "").strip()
    m = re.fullmatch(r"(\d{1,2})[:：]?(\d{2})", s)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh > 23 or mm > 59:
        return None
    return hh * 60 + mm


def normalize_hours(raw) -> dict:
    """把存储值（JSON 字符串或 dict）规范化为时段配置。

    返回 {"enabled": bool, "start": int|None, "end": int|None, "days": list[int],
          "tz": str, "valid": bool}。enabled=False 表示全天生效。
    非法输入一律降级为「全天」，宁可多生效也不要因为配置写错而静默停摆。
    """
    out = {"enabled": False, "start": None, "end": None,
           "days": [0, 1, 2, 3, 4, 5, 6], "tz": "Asia/Shanghai", "valid": True}
    if raw is None or raw == "" or raw == {}:
        return out
    cfg = raw
    if isinstance(cfg, str):
        s = cfg.strip()
        if not s or s in ("{}", "null"):
            return out
        try:
            import json as _json
            cfg = _json.loads(s)
        except (ValueError, TypeError):
            out["valid"] = False
            return out
    if not isinstance(cfg, dict):
        out["valid"] = False
        return out
    tz = str(cfg.get("tz") or "Asia/Shanghai").strip() or "Asia/Shanghai"
    out["tz"] = tz
    days = cfg.get("days")
    if isinstance(days, list) and days:
        norm = []
        for d in days:
            try:
                di = int(d)
            except (TypeError, ValueError):
                continue
            if 0 <= di <= 6 and di not in norm:
                norm.append(di)
        out["days"] = sorted(norm) or [0, 1, 2, 3, 4, 5, 6]
    start = _hhmm(cfg.get("start"))
    end = _hhmm(cfg.get("end"))
    if start is None or end is None:
        # 两端都非法或只填一端都视为配置有误：按全天兜底（不静默停摆），
        # 但必须标记 valid=False 让保存路径显式报错，而非默默存成全天
        out["valid"] = False
        return out
    if start == end:
        # 起止相同按「全天」理解会歧义，这里显式当作全天（管理员想表达 24 小时）
        return out
    out.update({"enabled": True, "start": start, "end": end})
    return out


def active_in_window(raw, now_ts: float | None = None) -> bool:
    """当前时刻是否落在规则生效时段内。

    - 全天（未配置 / 配置无效 / 起止相同）恒为 True。
    - 支持跨零点：如 23:00~07:00 覆盖夜间到次日清晨。
    - 按 tz 指定的本地时间判断；未知时区回落 +08:00。
    """
    cfg = normalize_hours(raw)
    if not cfg["enabled"]:
        return True
    ts = time.time() if now_ts is None else float(now_ts)
    local = _dt.datetime.fromtimestamp(ts, _dt.timezone.utc) + \
        _dt.timedelta(seconds=tz_offset(cfg["tz"]))
    minute = local.hour * 60 + local.minute
    # datetime.weekday(): 0=周一 … 6=周日，与配置里的 days 同一套编号
    if local.weekday() not in cfg["days"]:
        return False
    start, end = cfg["start"], cfg["end"]
    if start > end:
        # 跨零点：[start, 24:00) ∪ [00:00, end)
        return minute >= start or minute < end
    return start <= minute < end


def matches(rule: dict, text: str) -> bool:
    """rule 需要 match_type（contains/regex）与 pattern 两个键。"""
    pattern = rule.get("pattern") or ""
    if not pattern:
        return False
    if rule.get("match_type") == "regex":
        try:
            return re.search(pattern, text) is not None
        except re.error:
            return False
    return pattern.lower() in text.lower()
