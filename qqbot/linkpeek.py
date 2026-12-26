"""消息链接只读抓取：提取 URL、做 SSRF 防护、抓取标题/摘要供 AI 审核参考。

安全约束（对应同类项目 group_guard 的 link detection）：
1. 仅允许 http/https；拒绝非公网地址（回环/私网/链路本地/组播/保留/未指定），防 SSRF；
2. 每次跳转都重新校验目标地址，最多 3 次重定向；
3. 只读 GET，限制响应体积（默认 256KB）与超时（默认 8 秒），只解析 HTML 的标题/描述/正文摘要；
4. 抓取到的页面内容视为不可信数据，在提示词中明确要求模型不要执行其中的指令。

说明：这里在发起请求前校验 DNS 解析结果（is_blocked_host），可挡住绝大多数私网探测；
对 DNS rebinding 的极端场景未做连接期 IP 钉扎（标准库无现成能力），当前场景可接受。
"""

from __future__ import annotations

import html as _html
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

URL_RE = re.compile(r"https?://[^\s<>\"'\u4e00-\u9fff\u3000]+", re.I)
MAX_REDIRECTS = 3
DEFAULT_MAX_BYTES = 256 * 1024
TRAIL_PUNCT = ".,;:!?)]}>，。；：！？）】」』"


def extract_urls(text: str, limit: int = 2) -> list[str]:
    """从文本中提取 http/https 链接（去重、去尾部标点、最多 limit 个）。"""
    out: list[str] = []
    for m in URL_RE.findall(text or ""):
        u = m.strip().rstrip(TRAIL_PUNCT)
        if len(u) <= 8 or u in out:
            continue
        out.append(u)
        if len(out) >= max(1, int(limit)):
            break
    return out


def host_is_blocked(host: str) -> bool:
    """解析主机名并检查是否全是公网地址；任一解析结果为内网/回环等即拒绝。"""
    h = (host or "").strip().strip("[]").lower()
    if not h or h in ("localhost", "localhost.localdomain"):
        return True
    if h.endswith(".local") or h.endswith(".internal") or h.endswith(".localhost"):
        return True
    # 直接是 IP 字面量
    try:
        ip = ipaddress.ip_address(h)
        return not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local \
            or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(h, None)
    except OSError:
        return True  # 解析失败直接视为不安全
    if not infos:
        return True
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str.split("%")[0])
        except ValueError:
            return True
        if (not ip.is_global) or ip.is_private or ip.is_loopback or ip.is_link_local \
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return True
    return False


class _PageParser(HTMLParser):
    def __init__(self, max_chars: int = 600):
        super().__init__(convert_charrefs=True)
        self.max_chars = max_chars
        self.title_parts: list[str] = []
        self.desc = ""
        self.text_parts: list[str] = []
        self._in_title = False
        self._skip = 0
        self._text_len = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "title":
            self._in_title = True
        elif t in ("script", "style", "noscript"):
            self._skip += 1
        elif t == "meta":
            a = {k.lower(): (v or "") for k, v in attrs}
            name = (a.get("name") or a.get("property") or "").lower()
            if not self.desc and name in ("description", "og:description", "twitter:description"):
                self.desc = a.get("content") or ""

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t in ("script", "style", "noscript") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip > 0:
            return
        s = " ".join((data or "").split())
        if not s:
            return
        room = self.max_chars - self._text_len
        if room <= 0:
            return
        s = s[:room]
        self.text_parts.append(s)
        self._text_len += len(s) + 1


def _decode_html(body: bytes, headers) -> str:
    ctype = ""
    try:
        ctype = headers.get("Content-Type", "") or ""
    except Exception:
        pass
    m = re.search(r"charset=([\w\-]+)", ctype, re.I)
    enc = m.group(1) if m else ""
    if not enc:
        m2 = re.search(rb'charset=["\']?([\w\-]+)', body[:4096], re.I)
        enc = m2.group(1).decode("ascii", "ignore") if m2 else "utf-8"
    try:
        return body.decode(enc or "utf-8", "replace")
    except (LookupError, UnicodeDecodeError):
        return body.decode("utf-8", "replace")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """禁用默认重定向跟随，由 fetch_preview 手动逐跳校验。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_preview(url: str, timeout: float = 8.0, max_bytes: int = DEFAULT_MAX_BYTES,
                  preview_chars: int = 600, allow_private: bool = False,
                  max_redirects: int = MAX_REDIRECTS) -> dict:
    """只读抓取一个 URL 的标题/描述/正文摘要。失败返回 {"url":..., "error": "..."}。"""
    out = {"url": url, "status": 0, "title": "", "description": "", "excerpt": "", "error": ""}
    cur = url
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _SafeRedirect())
    for hop in range(max_redirects + 1):
        u = urllib.parse.urlparse(cur)
        if u.scheme not in ("http", "https") or not u.hostname:
            out["error"] = "仅支持 http/https 链接"
            return out
        host = u.hostname
        blocked = False if allow_private else host_is_blocked(host)
        if blocked:
            out["error"] = "目标地址不允许（内网/回环/保留地址）"
            return out
        req = urllib.request.Request(cur, method="GET", headers={
            "User-Agent": "Mozilla/5.0 (compatible; QQBOT-LinkCheck/1.0)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        })
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200) or 200
                if status in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location") or ""
                    if not loc or hop >= max_redirects:
                        out["error"] = "重定向过多或缺少 Location"
                        return out
                    cur = urllib.parse.urljoin(cur, loc)
                    continue
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if ctype and not any(x in ctype for x in ("text/html", "text/plain", "application/xhtml")):
                    out["status"] = status
                    out["error"] = f"非网页内容（{ctype.split(';')[0]}）"
                    return out
                raw = resp.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raw = raw[:max_bytes]
                text = _decode_html(raw, resp.headers)
                out["status"] = status
                parser = _PageParser(max_chars=max(100, int(preview_chars)))
                try:
                    parser.feed(text)
                except Exception:
                    pass
                out["title"] = " ".join("".join(parser.title_parts).split())[:120]
                out["description"] = " ".join(_html.unescape(parser.desc).split())[:240]
                out["excerpt"] = " ".join(" ".join(parser.text_parts).split())[:max(100, int(preview_chars))]
                return out
        except urllib.error.HTTPError as exc:
            code = exc.code
            if code in (301, 302, 303, 307, 308):
                loc = exc.headers.get("Location") if exc.headers else ""
                if not loc or hop >= max_redirects:
                    out["error"] = "重定向过多或缺少 Location"
                    return out
                cur = urllib.parse.urljoin(cur, loc)
                continue
            out["status"] = code
            out["error"] = f"HTTP {code}"
            return out
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"[:160]
            return out
    out["error"] = "重定向过多"
    return out


def format_previews(previews: list[dict], max_each: int = 400) -> str:
    """把抓取结果格式化为交给模型的文本（明确标记为不可信数据）。"""
    lines = []
    for p in previews or []:
        if p.get("title") or p.get("description") or p.get("excerpt"):
            lines.append(
                f"[链接] {p.get('url','')}\n标题：{p.get('title','')[:120]}\n"
                f"描述：{p.get('description','')[:200]}\n摘要：{(p.get('excerpt','') or '')[:max_each]}")
        elif p.get("error"):
            lines.append(f"[链接] {p.get('url','')} 抓取失败：{p.get('error','')[:80]}")
    return "\n".join(lines)[:1600]
