"""在 192.168.5.17 上更新 QQBOT（Docker + 宝塔容器编排）。

流程：拉最新镜像 → 重建容器 → 等健康检查 → 打印日志。
QQBOT 已从 192.168.5.48 迁走，那台机不再用于本项目。

用法：
  python tools/deploy_docker.py            # 更新到 latest 并重启
  python tools/deploy_docker.py --check    # 只看当前状态
  python tools/deploy_docker.py --tag v1.0.3   # 临时指定版本
  python tools/deploy_docker.py --local-build  # GHCR 拉不动时：本地归档上传，服务器基于现有镜像增量构建
  python tools/deploy_docker.py --logs     # 顺带打印最近日志
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import paramiko  # noqa: E402

HOST = os.getenv("QQBOT_DEPLOY_HOST", "192.168.5.17")
PORT = int(os.getenv("QQBOT_DEPLOY_PORT", "22"))
USER = os.getenv("QQBOT_DEPLOY_USER", "root")
PASS = os.getenv("QQBOT_DEPLOY_PASS", "cd870623")

# 宝塔「容器编排」创建的项目目录
COMPOSE_DIR = "/www/server/panel/data/compose/QQBOT"
CONTAINER = "qqbot"
PANEL_PORT = 18901
WEBHOOK_PORT = 18900
# nginx 直接吐 /panel/ 静态文件，不走容器；每次部署必须同步，否则公网看到旧版前端
SITE_ROOT_DIR = "/www/wwwroot/qqbot.oddpp.com"
SITE_PANEL_DIR = f"{SITE_ROOT_DIR}/panel"
LOCAL_PANEL_DIR = ROOT / "web" / "panel"
# 站点根目录下的页面：(本地文件, 远端相对路径)
SITE_ROOT_FILES = [
    (ROOT / "web" / "landing.html", "index.html"),
    (ROOT / "web" / "landing.html", "landing.html"),
    (ROOT / "web" / "docs.html", "docs.html"),
    (ROOT / "web" / "docs.html", "docs/index.html"),
]
# 宝塔站点默认给 js/css 加 expires 12h，会盖住面板的 no-cache；用独立扩展配置钉死
SITE_DOMAIN = "qqbot.oddpp.com"
NGINX_EXT_DIR = f"/www/server/panel/vhost/nginx/extension/{SITE_DOMAIN}"
NGINX_PANEL_CONF = f"{NGINX_EXT_DIR}/qqbot-panel.conf"
NGINX_PANEL_BODY = f"""# 由 tools/deploy_docker.py 写入：面板静态目录禁强缓存（放在宝塔扩展目录，站点配置更新不覆盖）
location ^~ /panel/ {{
    root /www/wwwroot/{SITE_DOMAIN};
    try_files $uri $uri/ /panel/index.html;
    add_header Cache-Control "no-cache, must-revalidate" always;
    add_header Strict-Transport-Security "max-age=31536000" always;
    access_log /www/wwwlogs/{SITE_DOMAIN}.panel.log;
}}
"""


def connect() -> paramiko.SSHClient:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, PORT, USER, PASS, timeout=10,
              look_for_keys=False, allow_agent=False)
    return c


def run(c, cmd: str, timeout: int = 300, quiet: bool = False) -> tuple[int, str]:
    _, out, err = c.exec_command(cmd, timeout=timeout)
    body = out.read().decode("utf-8", "replace")
    code = out.channel.recv_exit_status()
    text = (body + err.read().decode("utf-8", "replace")).strip()
    if text and not quiet:
        print(text)
    return code, text


def state(c) -> dict:
    _, img = run(c, f"docker inspect {CONTAINER} --format '{{{{.Config.Image}}}}'", quiet=True)
    _, status = run(c, f"docker inspect {CONTAINER} --format '{{{{.State.Status}}}}'", quiet=True)
    _, health = run(c, f"docker inspect {CONTAINER} --format '{{{{.State.Health.Status}}}}'", quiet=True)
    _, panel = run(c, f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{PANEL_PORT}/panel/", quiet=True)
    _, hook = run(c, f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{WEBHOOK_PORT}/qqbot/webhook", quiet=True)
    return {"image": img, "status": status, "health": health, "panel": panel, "webhook": hook}


def _panel_files():
    """web/panel 下全部文件（含 js/ 子目录），按相对路径排序。"""
    return sorted((f for f in LOCAL_PANEL_DIR.rglob("*") if f.is_file()),
                  key=lambda x: x.relative_to(LOCAL_PANEL_DIR).as_posix())


def static_status(c) -> tuple[int, int]:
    """返回 (不一致文件数, 远端文件数)。"""
    sftp = c.open_sftp()
    diff = 0
    total = 0
    try:
        for f in _panel_files():
            rel = f.relative_to(LOCAL_PANEL_DIR).as_posix()
            total += 1
            try:
                with sftp.open(f"{SITE_PANEL_DIR}/{rel}", "rb") as rf:
                    if rf.read() != f.read_bytes():
                        diff += 1
            except IOError:
                diff += 1
        for local, rel in SITE_ROOT_FILES:
            total += 1
            try:
                with sftp.open(f"{SITE_ROOT_DIR}/{rel}", "rb") as rf:
                    if rf.read() != local.read_bytes():
                        diff += 1
            except IOError:
                diff += 1
    finally:
        sftp.close()
    return diff, total


def sync_static(c) -> int:
    """把本地 web/panel/* 上传到 nginx 站点目录（先备份旧文件）。"""
    sftp = c.open_sftp()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    files = _panel_files()
    changed = 0
    try:
        def ensure_dir(path: str):
            parts = path.split("/")
            cur = ""
            for part in parts:
                if not part:
                    continue
                cur += "/" + part
                try:
                    sftp.stat(cur)
                except IOError:
                    sftp.mkdir(cur)

        ensure_dir(SITE_PANEL_DIR)
        for f in files:
            rel = f.relative_to(LOCAL_PANEL_DIR).as_posix()
            remote = f"{SITE_PANEL_DIR}/{rel}"
            parent = remote.rsplit("/", 1)[0]
            if parent != SITE_PANEL_DIR:
                ensure_dir(parent)
            local_bytes = f.read_bytes()
            same = False
            try:
                with sftp.open(remote, "rb") as rf:
                    same = rf.read() == local_bytes
            except IOError:
                same = False
            if same:
                continue
            try:
                sftp.rename(remote, f"{remote}.bak-{stamp}")
            except IOError:
                pass
            with sftp.open(remote, "wb") as rf:
                rf.write(local_bytes)
            changed += 1
        # 站点根目录页面（landing / docs）
        for local, rel in SITE_ROOT_FILES:
            remote = f"{SITE_ROOT_DIR}/{rel}"
            parent = remote.rsplit("/", 1)[0]
            ensure_dir(parent)
            local_bytes = local.read_bytes()
            same = False
            try:
                with sftp.open(remote, "rb") as rf:
                    same = rf.read() == local_bytes
            except IOError:
                same = False
            if same:
                continue
            try:
                sftp.rename(remote, f"{remote}.bak-{stamp}")
            except IOError:
                pass
            with sftp.open(remote, "wb") as rf:
                rf.write(local_bytes)
            changed += 1
        # 权限：nginx worker 为 www
        c.exec_command(f"chown -R www:www {SITE_PANEL_DIR} && find {SITE_PANEL_DIR} -type f -exec chmod 644 {{}} + && find {SITE_PANEL_DIR} -type d -exec chmod 755 {{}} +")[1].channel.recv_exit_status()
    finally:
        sftp.close()
    return changed


def panel_cache_header(c) -> str:
    """公网入口 /panel/js 的 Cache-Control。

    服务器本机直连 127.0.0.1:443 不通（防火墙），走域名回环出去反而能拿到真实响应头。
    """
    cmd = (f"curl -skI --max-time 8 https://{SITE_DOMAIN}/panel/js/views/groups.js "
           f"| tr -d '\\r' | grep -i '^cache-control:' | head -1")
    _, out = run(c, cmd, timeout=20, quiet=True)
    return out.split(":", 1)[1].strip() if ":" in out else "(无)"


def ensure_panel_nginx(c) -> bool:
    """确保面板静态目录走 no-cache（宝塔默认 js/css 12h 缓存会让用户停在旧前端）。"""
    cmd = (f"f=/tmp/qqbot_panel_nginx.conf; cat > $f <<'EOF'\n{NGINX_PANEL_BODY}EOF\n"
           f"mkdir -p {NGINX_EXT_DIR}; "
           f"if [ -f {NGINX_PANEL_CONF} ] && cmp -s $f {NGINX_PANEL_CONF}; then echo same; "
           f"else cp $f {NGINX_PANEL_CONF} && chmod 600 {NGINX_PANEL_CONF} && echo changed; fi; rm -f $f")
    _, out = run(c, cmd, timeout=30, quiet=True)
    if "changed" not in out:
        return False
    # 先校验配置再 reload，校验失败立即回滚（避免 nginx 全站 502）
    code, text = run(c, "nginx -t 2>&1", timeout=30, quiet=True)
    if code != 0:
        run(c, f"rm -f {NGINX_PANEL_CONF}; nginx -t >/dev/null 2>&1", timeout=30, quiet=True)
        print(f"  nginx 扩展配置校验失败，已回滚：{text[:200]}")
        return False
    run(c, "nginx -s reload 2>&1 || /www/server/nginx/sbin/nginx -s reload 2>&1", timeout=30, quiet=True)
    time.sleep(1)
    return True


def _local_version() -> str:
    import re
    text = (ROOT / "qqbot" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "0.0.0"


def local_build(c, base_image: str) -> tuple[int, str]:
    """不依赖 GHCR 的兜底构建：git archive 上传 → 服务器上用当前镜像做底增量 COPY。

    用途：GHCR 拉取偶发卡死（层 Download complete 后长时间不动）。
    产物内容与本仓库 HEAD 一致；与 CI 镜像层不同，但运行行为相同。
    """
    ver = _local_version()
    tmp = tempfile.NamedTemporaryFile(prefix="qqbot_src_", suffix=".tgz", delete=False)
    tmp.close()
    try:
        subprocess.run(
            ["git", "-C", str(ROOT), "archive", "--format=tar.gz", "-o", tmp.name, "HEAD",
             "qqbot", "web", "plugins", "config.example.toml", "requirements.txt", "docker"],
            check=True, capture_output=True)
        sftp = c.open_sftp()
        sftp.put(tmp.name, "/tmp/qqbot_src_local.tgz")
        sftp.close()
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass

    code, out = run(c, "rm -rf /tmp/qqbot_build && mkdir -p /tmp/qqbot_build && "
                       "tar -xzf /tmp/qqbot_src_local.tgz -C /tmp/qqbot_build && echo ok",
                    timeout=60, quiet=True)
    if code != 0:
        return code, out

    # 以当前运行镜像为底（本地已有，不联网）。
    # 但每次 --local-build 都会在底上叠 COPY 层，反复多次会超过 docker 的层数上限（max depth exceeded）；
    # 层数过高时自动拉取 CI 构建的干净镜像当底座（CI 镜像只有十几层）。
    _, layers_s = run(c, f"docker image inspect {base_image} --format '{{{{len .RootFS.Layers}}}}'",
                      timeout=30, quiet=True)
    try:
        layers = int(layers_s.strip() or "0")
    except ValueError:
        layers = 0
    if layers >= 95:
        pc, pout = run(c, "timeout 180 docker pull ghcr.io/cd1005-art/qqbot:latest",
                       timeout=200, quiet=True)
        if pc == 0:
            base_image = "ghcr.io/cd1005-art/qqbot:latest"
        else:
            return 1, (f"本地镜像层数 {layers} 过高（docker 上限约 125），且拉取远端底座失败："
                       "请先执行正常部署（python tools/deploy_docker.py）让 CI 镜像就位后再用 --local-build")
    code, _ = run(c, f"docker tag {base_image} qqbot-local-base:latest", timeout=60, quiet=True)
    if code != 0:
        return code, "无法标记本地基础镜像"
    df = ("FROM qqbot-local-base:latest\n"
          "COPY qqbot /app/qqbot\n"
          "COPY web /app/web\n"
          "COPY plugins /app/plugins\n"
          "COPY config.example.toml /app/config.example.toml\n")
    sftp = c.open_sftp()
    with sftp.open("/tmp/qqbot_build/Dockerfile.patch", "w") as f:
        f.write(df)
    sftp.close()
    cmd = (f"cd /tmp/qqbot_build && docker build --pull=false -f Dockerfile.patch "
           f"-t ghcr.io/cd1005-art/qqbot:v{ver} -t ghcr.io/cd1005-art/qqbot:latest . "
           f"2>&1 | tail -6")
    code, out = run(c, cmd, timeout=300)
    run(c, "rm -rf /tmp/qqbot_build /tmp/qqbot_src_local.tgz; echo cleaned", timeout=30, quiet=True)
    return code, out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只查看状态")
    ap.add_argument("--tag", default="", help="指定镜像标签，默认 latest")
    ap.add_argument("--logs", action="store_true", help="结束后打印日志")
    ap.add_argument("--local-build", action="store_true",
                    help="GHCR 拉取失败时的兜底：上传源码在本机增量构建镜像（内容=当前 HEAD）")
    args = ap.parse_args()

    c = connect()
    print(f"== 目标 {HOST} ==")

    if args.check:
        s = state(c)
        print(f"  镜像   {s['image']}")
        print(f"  状态   {s['status']} / {s['health']}")
        print(f"  面板   HTTP {s['panel']}")
        print(f"  回调   HTTP {s['webhook']}")
        diff, total = static_status(c)
        print(f"  静态   {total - diff}/{total} 一致" + ("" if diff == 0 else f"（{diff} 个待同步，需执行部署）"))
        cache = panel_cache_header(c)
        ok_cache = "no-cache" in cache.lower()
        print(f"  缓存   {cache}" + ("" if ok_cache else "（应为 no-cache，浏览器会缓存旧 JS；执行一次部署可修复）"))
        c.close()
        return 0

    if args.local_build:
        _, base_img = run(c, f"docker inspect {CONTAINER} --format '{{{{.Image}}}}'", quiet=True)
        if not base_img:
            base_img = "ghcr.io/cd1005-art/qqbot:latest"
        code, _ = local_build(c, base_img)
        if code != 0:
            print("本地构建失败")
            c.close()
            return 1
        code, _ = run(c, f"cd {COMPOSE_DIR} && docker compose up -d", timeout=300)
    elif not args.tag:
        # 保持编排文件里的 latest 不变，直接拉
        code, _ = run(c, f"cd {COMPOSE_DIR} && docker compose pull", timeout=600)
        if code != 0:
            print("拉取失败")
            c.close()
            return 1
        code, _ = run(c, f"cd {COMPOSE_DIR} && docker compose up -d", timeout=300)
    else:
        tag = args.tag
        code, _ = run(c, f"docker pull ghcr.io/cd1005-art/qqbot:{tag}", timeout=600)
        if code != 0:
            print("拉取失败")
            c.close()
            return 1
        # 临时改镜像标签跑起来，再改回配置由编排文件决定
        run(c, f"docker rm -f {CONTAINER} >/dev/null 2>&1 || true", quiet=True)
        code, _ = run(
            c,
            "docker run -d --name qqbot --restart unless-stopped "
            "-e TZ=Asia/Shanghai -e QQBOT_BIND=0.0.0.0 "
            "-e QQBOT_CONFIG=/app/config/config.toml "
            f"-p 127.0.0.1:{WEBHOOK_PORT}:18900 -p 127.0.0.1:{PANEL_PORT}:18901 "
            "-v /opt/qqbot/config:/app/config -v /opt/qqbot/data:/app/data "
            f"ghcr.io/cd1005-art/qqbot:{tag}",
            timeout=180)

    if code != 0:
        print("启动失败")
        c.close()
        return 1

    # 等健康检查
    ok = False
    for i in range(20):
        s = state(c)
        if s["panel"] == "200" and s["webhook"] == "200":
            ok = True
            break
        time.sleep(2)

    s = state(c)
    print()
    print(f"  镜像   {s['image']}")
    print(f"  健康   {s['health']}")
    print(f"  面板   HTTP {s['panel']}")
    print(f"  回调   HTTP {s['webhook']}")

    if args.logs or not ok:
        print()
        run(c, f"docker logs --tail 15 {CONTAINER} 2>&1")

    if not ok:
        c.close()
        print("\n未通过健康检查，可用 --logs 查看原因")
        return 1

    changed = sync_static(c)
    nginx_changed = ensure_panel_nginx(c)
    cache = panel_cache_header(c)
    c.close()
    print(f"\n静态文件同步：{changed} 个文件更新 → {SITE_PANEL_DIR}")
    if nginx_changed:
        print(f"nginx 扩展配置已更新并重载：{NGINX_PANEL_CONF}")
    print(f"面板静态缓存：{cache}")
    print("\n更新完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
