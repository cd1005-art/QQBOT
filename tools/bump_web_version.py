"""给面板静态资源统一打版本号，避免浏览器继续用缓存里的旧前端。

覆盖两处：
  1. web/panel/index.html 里的 app.css / app.js 版本参数
  2. web/panel 下所有 ES module 的相对导入（from "./js/core.js" → from "./js/core.js?v=...")

用法：
  python tools/bump_web_version.py 20261226a
  python tools/bump_web_version.py            # 不带参数 = 今天的日期 + a

注意：升级版本时与 qqbot/__init__.py 的 __version__ 一起改，再推送 + 部署。
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PANEL = ROOT / "web" / "panel"
IMPORT_RE = re.compile(r'(from\s+"\.{1,2}/[^"]+?\.js)(?:\?v=[^"]*)?"')


def bump(ver: str) -> int:
    changed = 0
    index = PANEL / "index.html"
    html = index.read_text(encoding="utf-8")
    new = re.sub(r'(app\.css\?v=)[^"]*', rf"\g<1>{ver}", html)
    new = re.sub(r'(app\.js\?v=)[^"]*', rf"\g<1>{ver}", new)
    if new != html:
        index.write_text(new, encoding="utf-8")
        changed += 1
    for f in sorted(PANEL.rglob("*.js")):
        src = f.read_text(encoding="utf-8")
        out = IMPORT_RE.sub(rf'\1?v={ver}"', src)
        if out != src:
            f.write_text(out, encoding="utf-8")
            changed += 1
    return changed


def main() -> int:
    if len(sys.argv) > 1:
        ver = sys.argv[1]
    else:
        # 默认：YYYYMMDD + a（当天再改可自行传 b / c）
        ver = time.strftime("%Y%m%d") + "a"
    if not re.fullmatch(r"\w+", ver):
        print("版本号只能包含字母数字下划线")
        return 1
    n = bump(ver)
    print(f"已把 {n} 个文件更新到资源版本 {ver}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
