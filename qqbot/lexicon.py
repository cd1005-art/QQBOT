"""违禁词词库：批量导入解析与匹配（纯函数，L0）。

词库是「规则的快车道」：管理员把几十上百个脏话/广告词一次粘进来，
命中任意一个就按词库统一动作处置，不用为每个词各建一条规则。
"""

from __future__ import annotations

import re

MAX_WORD = 40
MAX_IMPORT = 2000
SPLIT_RE = re.compile(r"[\r\n,，、;；\t]+")

CATEGORIES = {
    "dirty": "脏话",
    "ads": "广告",
    "custom": "自定义",
}


def normalize_word(raw: str) -> str:
    """去掉首尾空白并压缩内部空白，超长截断。"""
    w = " ".join((raw or "").split())
    return w[:MAX_WORD]


def parse_import(text: str, limit: int = MAX_IMPORT) -> list[str]:
    """把多行 / 逗号 / 顿号分隔的词库文本拆成去重后的词条列表（保持输入顺序）。"""
    out: list[str] = []
    seen: set[str] = set()
    for chunk in SPLIT_RE.split(text or ""):
        w = normalize_word(chunk)
        if not w:
            continue
        key = w.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(w)
        if len(out) >= limit:
            break
    return out


def match_word(word: str, text: str) -> bool:
    """包含匹配（忽略大小写）；空词不匹配。"""
    w = (word or "").strip()
    if not w or not text:
        return False
    return w.lower() in text.lower()
