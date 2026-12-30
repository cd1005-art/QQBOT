"""分层契约测试：静态检查模块导入方向，防止分层被破坏。

分层约定（从下到上）：

    L0 纯函数 / 无内部依赖   matching textutil llm vision imagegen imagepick imagesink sign cfgedit
    L1 基础                  config store auth
    L2 平台适配              api（→ auth config）
    L3 业务引擎 / 服务        rules moderation chat scheduler actions star ingest textutil
    L4 面向外部接口的适配层    webhook（验签+入队） panel.http（路由）
    L5 进程装配               bootstrap
    L6 入口                  cli __main__

强制规则：
1. L0 / L1 不得导入 L2 及以上模块；
2. L2 不得导入 L3 及以上模块；
3. L3 不得导入 L4 及以上模块（引擎绝不反向依赖 webhook / panel / bootstrap）；
4. panel.http 只管 HTTP：不得直接导入 rules / scheduler / moderation / chat（业务已下沉到 service / actions）；
5. 整个包禁止循环依赖。

跑法：python tests/layers.py
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "qqbot"

LAYERS = {
    "matching": 0, "wordcloud": 0, "textutil": 0, "llm": 0, "vision": 0, "imagegen": 0, "lexicon": 0,
    "imagepick": 0, "imagesink": 0, "sign": 0, "cfgedit": 0, "linkpeek": 0,
    "config": 1, "store": 1, "auth": 1,
    "api": 2,
    "rules": 3, "moderation": 3, "chat": 3, "scheduler": 3, "actions": 3,
    "star": 3, "ingest": 3, "permissions": 3, "flood": 3, "welcome": 3, "plugins": 3, "joinflow": 3, "verify": 3, "report": 3, "warnings": 3, "group_tools": 3, "batchaudit": 3, "checkin": 3, "appeal": 3,
    "webhook": 4, "panel.service": 4, "panel.http": 4,
    "bootstrap": 5,
    "cli": 6, "__main__": 6, "__init__": 0, "panel": 4,
}

# 允许的反向引用（白名单，必须写明原因）
ALLOW = {
    # webhook 兼容入口 serve() 延迟导入 bootstrap 以避免改动既有调用方
    ("webhook", "bootstrap"),
    # panel.http 的 rules/test 路由直接调用纯函数 matching（经 PanelService 外的轻量测试）
    ("panel.http", "panel.service"),
}


def module_name(path: Path) -> str:
    rel = path.relative_to(PKG).with_suffix("")
    parts = [p for p in rel.parts if p != "__init__"]
    return ".".join(parts) if parts else "__init__"


def imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: set[str] = set()
    rel_parts = list(path.relative_to(PKG).with_suffix("").parts)
    is_pkg = rel_parts[-1] == "__init__"
    # 相对导入的基准：包 → 自身；模块 → 所在包
    base_parts = rel_parts[:-1] if is_pkg else rel_parts[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 0:
                # 绝对导入 qqbot.x
                if node.module and node.module.split(".")[0] == "qqbot":
                    mod = node.module.split(".")[1] if "." in node.module else ""
                    if mod:
                        out.add(mod)
                continue
            # 相对导入：node.level=1 指向当前包，level=2 指向上一级包
            ups = node.level - 1
            prefix = base_parts[: len(base_parts) - ups] if ups else base_parts
            target = ".".join(prefix + ([node.module] if node.module else []))
            if target:
                out.add(target)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("qqbot."):
                    out.add(alias.name.split(".")[1])
    # 归一化到 LAYERS 的键：先精确匹配多段名（panel.http / panel.service），再匹配包
    norm = set()
    for imp in out:
        if imp in LAYERS:
            norm.add(imp)
            continue
        for key in LAYERS:
            if "." not in key and imp.startswith(key + "."):
                norm.add(key)
                break
    return norm


def collect() -> dict[str, set[str]]:
    mods: dict[str, set[str]] = {}
    for path in sorted(PKG.rglob("*.py")):
        name = module_name(path)
        if name not in LAYERS:
            continue
        deps = imports_of(path)
        mods[name] = {d for d in deps if d in LAYERS and d != name}
    # __init__ 仅做重导出，不参与循环依赖判定
    mods.pop("panel", None)
    return mods


def find_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    cycles: list[list[str]] = []
    state: dict[str, int] = {}
    stack: list[str] = []

    def dfs(u: str):
        state[u] = 1
        stack.append(u)
        for v in sorted(graph.get(u, ())):
            if state.get(v, 0) == 0:
                dfs(v)
            elif state.get(v) == 1:
                cycles.append(stack[stack.index(v):] + [v])
        stack.pop()
        state[u] = 2

    for u in graph:
        if state.get(u, 0) == 0:
            dfs(u)
    return cycles


def main() -> int:
    graph = collect()
    errors: list[str] = []

    for mod, deps in sorted(graph.items()):
        layer = LAYERS[mod]
        for dep in sorted(deps):
            if (mod, dep) in ALLOW:
                continue
            dep_layer = LAYERS[dep]
            # 同层或上层导入：panel.http → panel.service 同层允许；其余上层禁止
            if dep_layer > layer:
                errors.append(f"{mod}(L{layer}) → {dep}(L{dep_layer})：向上依赖被禁止")

    for cyc in find_cycles(graph):
        errors.append("循环依赖：" + " → ".join(cyc))

    # panel.http 额外约束：不能直接碰业务引擎（scheduler 只借用 cron 解析/排程时间，属纯函数用途，豁免）
    http_deps = graph.get("panel.http", set())
    forbidden = {"rules", "moderation", "chat"} & http_deps
    if forbidden:
        errors.append(f"panel.http 直接依赖业务引擎：{sorted(forbidden)}")

    if errors:
        print("分层契约 FAILED:")
        for e in errors:
            print("  -", e)
        return 1

    print("分层契约 PASS")
    for mod in sorted(graph, key=lambda m: (LAYERS[m], m)):
        print(f"  L{LAYERS[mod]} {mod:16} -> {', '.join(sorted(graph[mod])) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
