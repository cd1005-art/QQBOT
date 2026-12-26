"""刷新 README 截图（docs/shots/panel.png、landing.png、docs.png）。

复用 tests/panel_browser.py 里的零依赖 Chrome/CDP 客户端。
用法：python tools/capture_shots.py [--base https://qqbot.oddpp.com]
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import panel_browser as pb  # noqa: E402

SHOTS = ROOT / "docs" / "shots"


def _capture(cdp: pb.CDP, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = cdp.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
    path.write_bytes(base64.b64decode(data["data"]))
    print(f"  截图 {path.relative_to(ROOT)}  {path.stat().st_size // 1024} KB")


def main() -> int:
    origin = "https://qqbot.oddpp.com"
    args = sys.argv[1:]
    if "--base" in args and args.index("--base") + 1 < len(args):
        origin = args[args.index("--base") + 1].rstrip("/")
    chrome = pb._find_chrome()
    if not chrome:
        print("未找到 Chrome/Chromium")
        return 1
    pw = pb._password()
    if not pw:
        print("缺少面板密码")
        return 1
    port = pb._free_port()
    profile = tempfile.mkdtemp(prefix="qqbot-shots-")
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
         "--disable-extensions", "--no-proxy-server", "--window-size=1366,900",
         f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cdp = None
    try:
        ws_url = ""
        end = time.time() + 20
        while time.time() < end and not ws_url:
            try:
                tabs = json.loads(pb._http_get(f"http://127.0.0.1:{port}/json/list").decode("utf-8"))
                for t in tabs:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = t["webSocketDebuggerUrl"]
                        break
            except Exception:
                time.sleep(0.3)
        if not ws_url:
            print("无法连接 Chrome DevTools")
            return 1
        cdp = pb.CDP(ws_url)
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Emulation.setDeviceMetricsOverride",
                 {"width": 1366, "height": 900, "deviceScaleFactor": 1, "mobile": False})

        def wait_for(expr: str, timeout: float = 20.0) -> bool:
            end = time.time() + timeout
            while time.time() < end:
                try:
                    if cdp.eval(expr):
                        return True
                except Exception:
                    pass
                time.sleep(0.25)
            return False

        def goto(url: str):
            cdp.send("Page.navigate", {"url": url})
            wait_for("document.readyState === 'complete'", 20)
            time.sleep(0.6)

        # 控制台总览（登录后）
        goto(origin + "/panel/")
        wait_for("!!document.querySelector('#pwd')", 20)
        cdp.eval(f"document.querySelector('#pwd').value = {json.dumps(pw)}; doLogin(); true")
        wait_for("!document.querySelector('#app').classList.contains('hide')", 20)
        wait_for("!!document.querySelector('#main .cards') && !document.querySelector('#main .skel')", 20)
        time.sleep(1.2)
        _capture(cdp, SHOTS / "panel.png")

        # 落地页
        goto(origin + "/landing.html")
        time.sleep(0.5)
        _capture(cdp, SHOTS / "landing.png")

        # 文档页
        goto(origin + "/docs/")
        time.sleep(0.5)
        _capture(cdp, SHOTS / "docs.png")
        print("完成")
        return 0
    finally:
        if cdp:
            try:
                cdp.send("Browser.close", timeout=2)
            except Exception:
                pass
            cdp.ws.close()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        import shutil
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
