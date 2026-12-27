"""词云统计（纯函数，无内部依赖）：把群消息文本切成词频，供面板「数据」页展示。

不引第三方分词库：用字/词面规则近似切词。
1. 先去掉 <@...> 提及、链接、[表情] 占位；
2. 英文/数字按单词计数（长度 ≥2）；
3. 中文按连续片段处理：短片段（2~4 字）整段计一次；长片段滑动切 2 字词，并过滤
   停用字（的/了/吗/…）开头结尾的词，避免「的是」「了吗」这类噪声；
4. 返回 [{word, n}] 按频次倒序，最多 limit 个。
"""

from __future__ import annotations

import re
from collections import Counter

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
MENTION_RE = re.compile(r"<@!?[0-9A-Za-z_\-]{4,64}>")
FACE_RE = re.compile(r"<faceType=[^>]*>|\[表情\]")
LATIN_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9]{1,}")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

# 停用字：作为词首/词尾时丢弃（保留中间位置）
STOP_CHARS = set("的了是吗呢啊吧么哦呀嘛和与就都也很还又及或在有没我你他她它们这那哪"
                 "个一不之其以为所而但于把被给让对从到向与等各自些样种")
# 整词停用
STOP_WORDS = {"我们", "你们", "他们", "这个", "那个", "什么", "怎么", "可以", "没有", "不是",
              "就是", "一个", "自己", "知道", "现在", "今天", "明天", "时候", "如果", "还是",
              "已经", "因为", "所以", "但是", "然后", "这样", "那样", "一样", "一下", "有点"}


def extract_words(text: str, min_len: int = 2) -> list[str]:
    """把一段文本切成候选词（保留重复，供计数）。

    中文不做词典分词，采用「短段整词 + 长段滑窗」的近似：
    - 连续中文片段 2~6 字：整段作为一个词（聊天里多为短语，效果最稳）；
    - 长于 6 字：按 3 字窗口、步长 2 切分并丢掉含停用字的窗口，避免「天天」「是的」噪声。
    """
    s = URL_RE.sub(" ", text or "")
    s = MENTION_RE.sub(" ", s)
    s = FACE_RE.sub(" ", s)
    out: list[str] = [w.lower() for w in LATIN_RE.findall(s) if len(w) >= min_len]
    for run in CJK_RUN_RE.findall(s):
        if len(run) < min_len:
            continue
        if len(run) <= 6:
            out.append(run)
            continue
        for i in range(0, len(run) - 2, 2):
            w = run[i:i + 3]
            if any(ch in STOP_CHARS for ch in w):
                continue
            out.append(w)
    return out


def word_freq(texts: list[str], limit: int = 40, min_count: int = 2) -> list[dict]:
    """汇总词频：过滤停用词与过短/过长词，返回 [{word, n}]。"""
    cnt: Counter[str] = Counter()
    for t in texts or []:
        for w in extract_words(t):
            if len(w) < 2 or w in STOP_WORDS:
                continue
            if w.isdigit():
                continue
            cnt[w] += 1
    items = [(w, n) for w, n in cnt.items() if n >= min_count]
    items.sort(key=lambda x: (-x[1], x[0]))
    return [{"word": w, "n": n} for w, n in items[:max(1, limit)]]
