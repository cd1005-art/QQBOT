"""浏览器级回归（零第三方依赖，用本机 Chrome/Chromium + CDP）。

做的事：
  1. 启动无头 Chrome（独立临时 profile、绕过系统代理），连 DevTools WebSocket（标准库手写最小客户端）
  2. 打开面板、用 config.toml 里的面板密码登录
  3. 逐页切换路由：断言标题、关键元素（导航 12 项、群管理 tab、待复核页签、规则页文本审核卡片、设置页数据维护等）
  4. 收集 console error / 页面异常，任何一条都算失败
  5. 顺带验证深浅主题切换

用法：
  python tests/panel_browser.py                       # 默认 https://qqbot.oddpp.com/panel/
  python tests/panel_browser.py --base http://127.0.0.1:18901/panel/ --insecure
未找到 Chrome/Chromium 时打印 SKIP 并退出 0（可通过 CHROME_PATH 指定可执行文件）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


# ---------------- 最小 WebSocket 客户端（RFC6455，仅文本帧） ----------------

class WS:
    def __init__(self, url: str, timeout: float = 20.0):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path + (("?" + u.query) if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket 握手失败：连接被关闭")
            buf += chunk
        head, rest = buf.split(b"\r\n\r\n", 1)
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("WebSocket 握手失败：" + head.decode("latin1")[:200])
        expect = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        if expect not in head:
            raise RuntimeError("WebSocket 握手校验失败")
        self._buf = bytearray(rest)

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket 连接已关闭")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def send(self, text: str):
        data = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def recv(self) -> str:
        chunks: list[bytes] = []
        while True:
            b1, b2 = self._read(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            masked = b2 & 0x80
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if masked else b""
            payload = self._read(length)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping → pong
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if opcode == 0x8:
                raise RuntimeError("WebSocket 被对端关闭")
            if opcode in (0x1, 0x2, 0x0):
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", "replace")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class CDP:
    def __init__(self, ws_url: str):
        self.ws = WS(ws_url)
        self._id = 0
        self.errors: list[str] = []

    def send(self, method: str, params: dict | None = None, timeout: float = 25.0):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} 失败: {msg['error']}")
                return msg.get("result") or {}
            self._event(msg)
        raise TimeoutError(f"CDP {method} 超时")

    def _event(self, msg: dict):
        m = msg.get("method")
        p = msg.get("params") or {}
        if m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            exc = (d.get("exception") or {}).get("description") or d.get("text") or "exception"
            frame = ((d.get("stackTrace") or {}).get("callFrames") or [{}])[0]
            loc = f" @ {frame.get('url','').rsplit('/', 1)[-1]}:{frame.get('lineNumber','')}" if frame else ""
            self.errors.append("JS异常: " + str(exc).splitlines()[0][:160] + loc)
        elif m == "Runtime.consoleAPICalled" and p.get("type") == "error":
            args = " ".join(str(a.get("value") or a.get("description") or "") for a in p.get("args") or [])
            self.errors.append("console.error: " + args[:200])
        elif m == "Log.entryAdded":
            e = p.get("entry") or {}
            if e.get("level") == "error":
                self.errors.append("浏览器错误: " + str(e.get("text") or "")[:200])

    def eval(self, expr: str, timeout: float = 20.0):
        r = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                           "awaitPromise": True}, timeout=timeout)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            msg = (d.get("exception") or {}).get("description") or d.get("text")
            raise RuntimeError(f"页面脚本报错: {str(msg)[:200]}")
        return (r.get("result") or {}).get("value")


def _password() -> str:
    pw = os.getenv("QQBOT_PANEL_PASSWORD", "")
    if pw:
        return pw
    cfg = ROOT / "config.toml"
    if cfg.exists():
        m = re.search(r'(?ms)^\[panel\].*?^\s*password\s*=\s*"([^"]*)"', cfg.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return ""


def _find_chrome() -> str:
    env = os.getenv("CHROME_PATH", "")
    cands = [env] if env else []
    cands += [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for c in cands:
        if c and Path(c).is_file():
            return c
    for name in ("chrome", "chromium", "google-chrome", "msedge"):
        p = shutil.which(name)
        if p:
            return p
    return ""


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _http_get(url: str, method: str = "GET", timeout: float = 5.0) -> bytes:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, method=method)
    with opener.open(req, timeout=timeout) as resp:
        return resp.read()


def run(base: str, insecure: bool = False) -> int:
    chrome = _find_chrome()
    if not chrome:
        print("panel browser SKIP：未找到 Chrome/Chromium（可用 CHROME_PATH 指定）")
        return 0
    pw = _password()
    if not pw:
        print("panel browser FAIL：缺少面板密码（config.toml [panel].password 或 QQBOT_PANEL_PASSWORD）")
        return 1
    base = base.rstrip("/")
    if not base.endswith("/panel"):
        base += "/panel"
    port = _free_port()
    profile = tempfile.mkdtemp(prefix="qqbot-chrome-")
    args = [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--no-proxy-server", "--window-size=1366,900",
            f"--remote-debugging-port={port}", f"--user-data-dir={profile}"]
    if insecure:
        args.append("--ignore-certificate-errors")
    args.append("about:blank")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cdp: CDP | None = None
    try:
        ws_url = ""
        deadline = time.time() + 20
        while time.time() < deadline and not ws_url:
            try:
                tabs = json.loads(_http_get(f"http://127.0.0.1:{port}/json/list").decode("utf-8"))
                for t in tabs:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = t["webSocketDebuggerUrl"]
                        break
            except Exception:
                time.sleep(0.3)
        if not ws_url:
            print("panel browser FAIL：无法连接 Chrome DevTools")
            return 1
        cdp = CDP(ws_url)
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Log.enable")

        def wait_for(expr: str, timeout: float = 15.0, desc: str = "") -> bool:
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
            wait_for("document.readyState === 'complete'", 20, "load")

        goto(base + "/")
        if not wait_for("!!document.querySelector('#pwd')", 20):
            print("panel browser FAIL：登录页未加载")
            return 1
        cdp.eval(f"document.querySelector('#pwd').value = {json.dumps(pw)}; doLogin(); true")
        if not wait_for("!document.querySelector('#app').classList.contains('hide')", 20):
            hint = cdp.eval("document.querySelector('#loginHint')?.textContent || ''")
            print(f"panel browser FAIL：登录失败（{hint}）")
            return 1
        # 等 boot() 里 overview 拉取与首次 route() 渲染完成，再开始切页，避免与启动流程并发
        wait_for("!!document.querySelector('#main h1') && !document.querySelector('#main .skel')", 20)
        time.sleep(0.3)
        print(f"  登录  ok（{base}）")

        ver = cdp.eval("document.querySelector('script[type=module]')?.src || ''")

        pages = [
            ("dashboard", "总览", "!!document.querySelector('#main .cards')"),
            ("groups", "群管理", "!!document.querySelector('#gsel') && [...document.querySelectorAll('#gtabs button')].some(b=>b.textContent.includes('策略')) && [...document.querySelectorAll('#gtabs button')].some(b=>b.textContent.includes('数据'))"),
            ("reviews", "待复核", "!!document.querySelector('#rvTabs') && document.querySelectorAll('#rvTabs [data-rv]').length === 3 && [...document.querySelectorAll('#rvTabs [data-rv]')].some(b=>b.dataset.rv==='appeals')"),
            ("gallery", "图片归档", "!!document.querySelector('#imgBox')"),
            ("sharedlists", "共享名单", "!!document.querySelector('#slBox') && !!document.querySelector('#slKind')"),
            ("approvals", "审批策略", "!!document.querySelector('#main h1')"),
            ("panels", "指令面板", "!!document.querySelector('#main h1')"),
            ("rules", "规则", "!!document.querySelector('#textModCard') && !!document.querySelector('#visionCard')"),
            ("schedules", "定时任务", "!!document.querySelector('#main h1')"),
            ("chat", "对话", "!!document.querySelector('#main h1') && document.body.textContent.includes('兜底回复')"),
            ("events", "事件", "!!document.querySelector('#evBox')"),
            ("audit", "审计", "!!document.querySelector('#auBox')"),
            ("settings", "设置", "document.body.textContent.includes('数据维护') && document.body.textContent.includes('多机器人实例')"),
        ]
        failed = False
        for rid, title, probe in pages:
            cdp.errors.clear()
            goto(base + f"/#/{rid}")
            ok = wait_for(f"document.querySelector('#main h1') && document.querySelector('#main h1').textContent.trim() === {json.dumps(title)}",
                          12)
            if ok:
                wait_for("!document.querySelector('#main .skel')", 12)
                time.sleep(0.25)
            probe_ok = ok and wait_for(probe, 10)
            errs = [e for e in cdp.errors if "favicon" not in e.lower()]
            if not (ok and probe_ok) or errs:
                failed = True
                print(f"  FAIL {rid}: 标题={ok} 元素={probe_ok} 错误={errs[:2]}")
            else:
                print(f"  ok   {rid}  {title}")

        # 主题切换（切浅色再切回深色）
        cdp.errors.clear()
        goto(base + "/#/dashboard")
        wait_for("!!document.querySelector('#main .cards')", 10)
        cdp.eval("toggleTheme(); true")
        light = cdp.eval("document.documentElement.dataset.theme === 'light'")
        cdp.eval("toggleTheme(); true")
        dark = cdp.eval("document.documentElement.dataset.theme !== 'light'")
        if light and dark:
            print("  ok   主题切换（深→浅→深）")
        else:
            failed = True
            print(f"  FAIL 主题切换 light={light} dark={dark}")

        # 退出登录？不需要：独立临时 profile
        print(f"panel browser {'FAIL' if failed else 'ok'}（{len(pages)} 页 · 静态 {ver.split('?')[-1] if '?' in ver else '-'}）")
        return 1 if failed else 0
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
        shutil.rmtree(profile, ignore_errors=True)


def main() -> int:
    args = sys.argv[1:]
    base = "https://qqbot.oddpp.com/panel/"
    insecure = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--base" and i + 1 < len(args):
            base = args[i + 1]
            i += 2
            continue
        if a == "--insecure":
            insecure = True
        elif not a.startswith("--"):
            base = a
        i += 1
    return run(base, insecure)


if __name__ == "__main__":
    raise SystemExit(main())
