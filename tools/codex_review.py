"""制作人调用本机 Codex CLI 做独立审核的封装（只审核、只出报告，不改真实项目/服务器）。

用法：
  python tools/codex_review.py --request R-20261227-01.md --diff ca257ae^..ca257ae
  python tools/codex_review.py --request R-20261227-01.md --dry-run   # 只生成快照并自检，不调用 Codex
  python tools/codex_review.py --selftest                            # 只跑快照安全自检（离线测试用）

约定（详见 docs/独立审核/README.md）：
- 每次在 docs/独立审核/快照/<轮次>-<时间戳>/ 生成隔离副本：当前工作树（git ls-files + 未跟踪但未忽略的源码/文档），
  排除 .git/.workbuddy/config.toml/data/promo/docs/shots/.release-test/__pycache__/*.db/*.log 等；
  快照里对部署脚本的明文默认密码做 <REDACTED> 替换，生成后强制自检不含敏感文件。
- codex exec -s read-only --skip-git-repo-check --ephemeral -C <快照> -o <临时输出>；
  不向 Codex 传任何服务器/数据库/面板凭据。
- 最终回复由 CLI 的 -o 写到临时文件，成功后原样复制到 docs/独立审核/报告/<轮次>-codex.md；
  调用日志在 docs/独立审核/日志/（不进 git 时请确认 .gitignore）。
"""

from __future__ import annotations

import argparse
import datetime
import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REVIEW_DIR = ROOT / "docs" / "独立审核"
REQUEST_DIR = REVIEW_DIR / "请求"
REPORT_DIR = REVIEW_DIR / "报告"
SNAPSHOT_DIR = REVIEW_DIR / "快照"
LOG_DIR = REVIEW_DIR / "日志"

# 不进快照的目录/文件（相对仓库根）
# 注：审核快照/日志/既有报告不进快照，避免先入为主与递归自包含
EXCLUDES = {
    ".git", ".workbuddy", ".venv-media", ".release-test", ".github", "data", "promo",
    "config.toml", "docs/shots", "docs/独立审核/快照", "docs/独立审核/日志", "docs/独立审核/报告",
    "__pycache__", ".venv", ".cache", ".idea", ".vscode",
}
EXCLUDE_SUFFIXES = (".db", ".db-wal", ".db-shm", ".log", ".pyc", ".png", ".jpg", ".jpeg", ".zip", ".tar.gz")

# 快照里需要脱敏的文件（含明文默认密码的工具脚本）
SECRET_FILES = ("tools/deploy_docker.py", "tools/deploy.py")
_SECRET_RE = re.compile(
    r'(?i)((?:pass(?:word)?|secret|token|key)\s*=\s*os\.getenv\(\s*["\'][A-Z0-9_]+["\']\s*,\s*)"[^"]{4,}"\)')
_GENERIC_SECRET_RE = re.compile(r'(?i)((?:PASS|PASSWORD|SECRET|TOKEN)\s*=\s*["\'])([^"\']{6,})(["\'])')

# 快照自检：不允许出现的敏感文件名
FORBIDDEN_NAMES = {"config.toml", ".env", "install.lock"}


def find_codex() -> str:
    env = os.getenv("CODEX_PATH", "")
    if env and Path(env).is_file():
        return env
    cands = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"OpenAI\Codex\bin\*\codex.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"OpenAI\Codex\bin\codex.exe"),
    ]
    for pat in cands:
        hits = sorted(glob.glob(pat), key=os.path.getmtime, reverse=True)
        if hits:
            return hits[0]
    return shutil.which("codex") or ""


def _excluded(rel: str) -> bool:
    parts = rel.split("/")
    for ex in EXCLUDES:
        if rel == ex or rel.startswith(ex + "/") or ex in parts:
            return True
    return rel.endswith(EXCLUDE_SUFFIXES)


def _git_files() -> list[str]:
    """当前工作树里应进快照的文件：已跟踪 + 未忽略的未跟踪文件。"""
    outs: list[str] = []
    for args in (["git", "ls-files", "-z"], ["git", "ls-files", "-z", "--others", "--exclude-standard"]):
        try:
            r = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0:
            outs += [x for x in r.stdout.decode("utf-8", "replace").split("\0") if x]
    return sorted(set(outs))


def build_snapshot(snap: Path) -> list[str]:
    """把工作树复制到 snap；返回被脱敏的文件列表。"""
    if snap.exists():
        raise SystemExit(f"快照目录已存在，请换唯一目录：{snap}")
    snap.mkdir(parents=True)
    redacted: list[str] = []
    for rel in _git_files():
        if _excluded(rel):
            continue
        src = ROOT / rel
        if not src.is_file():
            continue
        dst = snap / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if rel in SECRET_FILES:
            text = src.read_text(encoding="utf-8", errors="replace")
            new = _SECRET_RE.sub(r'\1"<REDACTED>"', text)
            new = _GENERIC_SECRET_RE.sub(r'\1<REDACTED>\3', new)
            if new != text:
                redacted.append(rel)
            dst.write_text(new, encoding="utf-8")
        else:
            shutil.copy2(src, dst)
    return redacted


def check_snapshot(snap: Path) -> list[str]:
    """快照安全自检；返回问题列表（空 = 通过）。"""
    problems: list[str] = []
    for cur, _ds, fs in os.walk(snap):
        for f in fs:
            p = Path(cur) / f
            rel = p.relative_to(snap).as_posix()
            if f in FORBIDDEN_NAMES or f.endswith((".db", ".db-wal", ".db-shm")):
                problems.append(f"敏感文件进入快照：{rel}")
            if ".workbuddy" in rel.split("/") or rel.startswith("data/"):
                problems.append(f"排除目录进入快照：{rel}")
            if rel in SECRET_FILES:
                text = p.read_text(encoding="utf-8", errors="replace")
                if _SECRET_RE.search(text) or _GENERIC_SECRET_RE.search(text):
                    problems.append(f"部署脚本仍含明文默认凭据：{rel}")
    return problems


def write_diff(snap: Path, rev_range: str) -> str | None:
    """把审核范围的 git diff 写入快照 changes.diff，返回文件名。"""
    if not rev_range:
        return None
    try:
        r = subprocess.run(["git", "diff", "--stat", rev_range], cwd=ROOT, capture_output=True, timeout=60)
        d = subprocess.run(["git", "diff", rev_range], cwd=ROOT, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if d.returncode != 0 or not d.stdout:
        print("警告：git diff 为空或失败：", (r.stderr or d.stderr or b"").decode("utf-8", "replace")[:200])
        return None
    (snap / "changes.diff").write_bytes(d.stdout)
    (snap / "changes.stat").write_bytes(r.stdout if r.returncode == 0 else b"")
    return "changes.diff"


def build_prompt(request_name: str, has_diff: bool) -> str:
    diff_hint = ("- `changes.diff`（本轮改动的 git diff，先读它建立改动清单；`changes.stat` 是文件统计）\n"
                 if has_diff else "")
    return f'''你是独立审核 Agent（Codex），只做审核并汇报，不参与制作、不修改任何文件、不部署、不修复。
当前工作目录是项目只读快照，不是线上服务器；没有服务器/数据库/面板凭据，请勿尝试连接或修改任何系统。
本项目的独立审核协议：docs/独立审核/README.md

本轮审核请求：docs/独立审核/请求/{request_name}

请按以下顺序阅读：
1) docs/独立审核/README.md（职责边界、红线、报告模板、门禁）
2) docs/独立审核/请求/{request_name}（本轮范围、改动文件、硬约束、自测证据、重点）
{diff_hint}3) 对应源码文件（按需打开全部相关文件，不要只看 diff）

要求：
- 只读检查；不要改任何文件；不要执行写操作/安装/部署/数据库写/登录尝试；不打印密码或密钥。
- 逐条核对请求中的开工范围是否真正实现，再审查：安全（dry_run/allowed_groups/权限/CSRF 类）、接口与路由、参数校验、SQL/XSS、事务与幂等、异常兜底、并发与锁、测试是否真覆盖、前端模块与静态版本一致性、回归风险。
- 必须做「用户体验与产品审查」：从群主/管理员与普通群成员双视角检查入口是否闭环、有无无效开关、文案是否面向使用者（不暴露内部表名/接口路径/阶段编号）、危险操作确认与错误提示是否清楚；按高/中/低列出，无问题写「未发现明显体验问题」。
- 允许运行只读检查命令（python -m py_compile、python tests/panel_http.py、python tests/panel_frontend.py、python tests/layers.py 等），但在报告里如实写明跑了哪些、结果如何；读不到的/没跑的一律列入「未验证项」，不要臆测。
- 输出严格按 README 的报告模板：先给结论 PASS / PASS WITH WARNINGS / BLOCK；状态统计（阻断/高危/建议 + UX 建议分级）；需求覆盖表；问题清单（编号/级别/文件:行号/问题/证据或复现/修复建议）；用户体验与产品审查；未验证项；已执行的检查；最后声明未修改任何文件。
- 中文输出，报告全文直接作为你的最终回复。'''


def main() -> int:
    ap = argparse.ArgumentParser(description="Codex 独立审核封装")
    ap.add_argument("--request", default="", help="请求文件名（位于 docs/独立审核/请求/），如 R-20261227-01.md")
    ap.add_argument("--diff", default="", help="审核范围的 git 版本区间，如 ca257ae^..ca257ae（写入快照 changes.diff）")
    ap.add_argument("--timeout", type=int, default=2400, help="Codex 超时秒数，默认 2400（首轮实测 max 推理约需 30~40 分钟）")
    ap.add_argument("--model", default="", help="覆盖审核模型 slug（默认用 codex config.toml 里的 model）")
    ap.add_argument("--dry-run", action="store_true", help="只生成快照与自检，不调用 Codex")
    ap.add_argument("--selftest", action="store_true", help="对当前仓库执行一次快照生成+自检（不调用 Codex），返回 0/1")
    args = ap.parse_args()

    if args.selftest:
        tmp_snap = SNAPSHOT_DIR / ("selftest-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        redacted = build_snapshot(tmp_snap)
        probs = check_snapshot(tmp_snap)
        shutil.rmtree(tmp_snap, ignore_errors=True)
        if probs:
            print("快照自检 FAIL：", probs)
            return 1
        print(f"快照自检 ok（脱敏文件：{redacted or '无'}）")
        return 0

    req_name = args.request.strip()
    req_path = REQUEST_DIR / req_name
    if not req_name or not req_path.is_file():
        raise SystemExit(f"请求文件不存在：{req_path}")

    stem = Path(req_name).stem
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    snap = SNAPSHOT_DIR / f"{stem}-{stamp}"
    redacted = build_snapshot(snap)
    diff_name = write_diff(snap, args.diff)
    probs = check_snapshot(snap)
    if probs:
        shutil.rmtree(snap, ignore_errors=True)
        print("快照自检 FAIL，已删除快照：", probs)
        return 1
    print(f"快照已生成：{snap}")
    print(f"  脱敏文件：{', '.join(redacted) if redacted else '无'}；自检通过；diff：{diff_name or '无'}")

    if args.dry_run:
        print("dry-run：未调用 Codex。")
        return 0

    codex = find_codex()
    if not codex:
        print("未找到 Codex CLI，可用 CODEX_PATH 指定，或改由只读 Agent 审核。")
        return 2
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_tmp = LOG_DIR / f"{stem}.final.md"
    log_path = LOG_DIR / f"{stem}.log"
    for p in (out_tmp, log_path):
        if p.exists():
            p.unlink()

    prompt = build_prompt(req_name, bool(diff_name))
    # 注：config.toml 里 sandbox="elevated" 会覆盖 -s read-only（实测日志 danger-full-access），
    # 所以同时用 -c 强制 sandbox_mode=read-only 与 approval_policy=never，并禁 MCP/子代理，
    # 降低启动噪声与执行耗时；隔离仍由快照目录保证。
    cmd = [codex, "exec", "-s", "read-only",
           "-c", "sandbox_mode=\"read-only\"",
           "-c", "approval_policy=\"never\"",
           "--disable", "multi_agent",
           "--skip-git-repo-check", "--ephemeral",
           *(["-m", args.model] if args.model else []),
           "--color", "never", "-C", str(snap), "-o", str(out_tmp), prompt]
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    print(f"调用 Codex CLI：{Path(codex).name}（只读快照审核，超时 {args.timeout}s）")
    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
                                  timeout=args.timeout, env=env, cwd=str(snap))
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = -9
            logf.write("\n[TIMEOUT]\n")
    print("Codex 退出码：", rc, "日志：", log_path)
    if not out_tmp.is_file() or out_tmp.stat().st_size == 0:
        print("未生成最终报告，请查看日志。")
        return 2
    report = out_tmp.read_text(encoding="utf-8", errors="replace").strip()
    if len(report) < 40:
        print("报告内容过短，未写入正式报告目录：", out_tmp)
        return 3
    target = REPORT_DIR / f"{stem}-codex.md"
    target.write_text(report + "\n", encoding="utf-8")
    print("审核报告已生成（原样）：", target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
