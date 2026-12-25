# QQBOT 架构与分层说明（2026-12-24）

> 对应重构提交：分层解耦（actions / star / matching / bootstrap / panel 包）。
> 契约测试：`python tests/layers.py`（任何向上依赖或循环依赖都会直接 FAIL）。

## 1. 分层模型

```
L6 入口           cli.py · __main__.py
                      │
L5 进程装配       bootstrap.py  （构造 api / 引擎 / 调度 / 面板，绑定消息分发）
                      │
L4 适配层         webhook.py          验签 + 入队 + 异步落库，不反向依赖引擎
                  panel/http.py      HTTP 路由 / 登录 Cookie / JSON，不做业务
                  panel/service.py   面板业务（查询 / 配置读写 / 调 actions·star）
                      │
L3 业务           rules.py            关键词自动处置
                  moderation.py       图片审核
                  chat.py             大模型对话
                  scheduler.py        定时任务
                  actions.py          群管理写操作（dry_run / 白名单 / 审计唯一入口）
                  star.py             Star 门槛
                  ingest.py           事件归一 + 落库 + 权限快照
                      │
L2 平台适配       api.py              QQ OpenAPI 客户端（错误码语义化）
                      │
L1 基础设施       config.py · store.py · auth.py
                      │
L0 纯函数 / 叶子  matching · textutil · llm · vision · imagegen · imagepick · imagesink · sign · cfgedit
```

规则：**只能向下依赖**。L0/L1 不得知道平台与业务；引擎不得反向依赖入口或面板。

## 2. 本轮解耦改了什么

| 之前的问题 | 现在 |
|---|---|
| `panel.py` 1219 行同时承担 HTTP 路由、业务查询、配置读写、写操作、Star 门槛 | 拆为 `panel/http.py`（路由与响应）+ `panel/service.py`（查询与配置），写操作下沉到 `actions.py`，Star 门槛下沉到 `star.py` |
| 写操作守卫（dry_run / 群白名单 / 审计）散落在面板方法里，CLI 另有一套 | 统一收敛到 `actions.py` 的 `run_group_action` / `run_strategy_action`；面板 `action()` 仅做委托，行为与旧接口兼容 |
| `chat.py` 反向依赖 `rules.Engine` 只为用一个 `matches` 纯函数 | 抽出 `matching.py`（零依赖），`rules` / `chat` / 面板规则测试共用 |
| `webhook.serve()` 里 import 了 `chat` / `moderation` / `rules` / `scheduler` / `panel` 五个模块做装配 | 装配上移到 `bootstrap.py`；`webhook.py` 只保留验签与入队 |
| 没有依赖方向约束 | `tests/layers.py` 静态 AST 契约测试：向上依赖、循环依赖、`panel.http` 直连引擎都会 FAIL |

## 3. 依赖方向（契约测试输出）

```
L0: cfgedit imagegen imagepick imagesink llm matching sign textutil vision
L1: auth config store
L2: api        → auth config
L3: actions    → api config store
    chat       → api config imagegen imagesink llm store vision
    ingest     → store textutil
    moderation → api config imagesink store vision
    rules      → api config store
    scheduler  → api config store
    star       → config store
L4: panel.http    → api auth config imagegen llm panel.service scheduler store
    panel.service → actions api auth config imagegen llm scheduler star store
    webhook       → config ingest sign store
L5: bootstrap  → api auth chat config moderation panel rules scheduler sign store webhook
L6: cli        → api auth bootstrap ingest sign store webhook | __main__ → cli
```

## 4. 刻意保留的取舍

1. **引擎不经过 `actions.py`**：`rules` / `moderation` / `scheduler` 直接调 `QQOpenAPI`，它们各自已有 dry_run 判定与去重，且要在处置线程里写 `disposals`。强行走 actions 会造成二次审计与口径分裂。
2. **`panel.http` 仍可见 `scheduler`**：只用到 `next_after` / cron 解析做表单校验，属于纯函数用途，不计为业务耦合。
3. **`panel/__init__.py` 保留 `Panel` 别名**：兼容既有导入路径与测试，内部实际是 `PanelService`。
4. **`webhook.py` 不再有 `serve()`**：启动统一走 `bootstrap.run_server`，`cli serve` 已改。

## 5. 部署相关（本轮修的真实故障）

线上 nginx 把 `/panel/` 静态文件直接指向 `/www/wwwroot/qqbot.oddpp.com/panel/`，
而容器内 `/app/web/panel/` 是另一份。此前部署只重建容器，**站点静态文件停留在 2026-11-14 旧版**，
导致公网面板看不到「审批策略」页、群概览权限徽章、公告/黑名单 tab 等新功能（接口本身已在容器里）。

修复：`tools/deploy_docker.py` 每次部署后用 SFTP 同步 `web/panel/*` 到站点目录（内容相同跳过，改动前备份 `.bak-时间戳`），
`--check` 会打印静态一致性。

## 6. 后续可继续拆的点

- `panel/service.py` 仍约 480 行，`settings` / `overview` / 各配置 save 可再按域拆（`settings_service` / `vision_service`）。
- ~~前端 `app.js` 单文件~~ → 2026-12-25 已拆为原生 ES module（`web/panel/app.js` 入口 + `js/core.js` + `js/views/*.js`），入口用 `Object.assign(window, ...)` 暴露内联 onclick 所需函数。
- `store.py` 605 行、14 张表，可拆按域 repository（groups / rules / schedules / chat），目前查询为面板直接调用。
