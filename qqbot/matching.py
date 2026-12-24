"""规则匹配纯函数：规则引擎、对话引擎、面板测试共用。

独立成 leaf 模块（零内部依赖），避免 chat → rules → api/store/config 的反向耦合。
"""

from __future__ import annotations

import re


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
