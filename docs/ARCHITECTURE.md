# QQBOT 架构与分层说明（2026-12-30 更新）

> 对应重构提交：分层解耦（actions / star / matching / bootstrap / panel 包）。
> 契约测试：`python tests/layers.py`（任何向上依赖或循环依赖都会直接 FAIL）。

## 1. 分层模型

```
L6 入口           cli.py · __main__.py
                      │
L5 进程装配       bootstrap.py  （构造 api / 引擎 / 调度 / 面板，绑定消息分发）
                      │
L4 适配层         webhook.py          验签 + 入队 + 异步落库，不反向依赖引擎
                  panel/http.py      HTTP 路由 / 登录限流 / Cookie / 请求体上限 / CSRF+Origin 校验 / 备份下载，不做业务
                  panel/service.py   面板业务（查询 / 策略 / 批量 / 备份清理 / 配置读写 / 初始化令牌 / 调 actions·star）
                      │
L3 业务           rules.py            关键词自动处置（支持按成员角色与生效时段）
                  lexicon.py          违禁词词库（面板导入 / 命中通道）
                  moderation.py       图片审核 + 文本广告 AI 审核
                  batchaudit.py       整窗批量 AI 审核
                  chat.py             大模型对话（含限流兜底回复与管理员自然语言群管）
                  group_tools.py      管理员自然语言群管的受控执行（复用 actions / warnings）
                  report.py           群内成员举报（/举报）进入待复核队列
                  appeal.py           群内处罚申诉（/申诉），受理后由面板审批撤销
                  warnings.py         警告记录与阶梯处罚累计
                  scheduler.py        定时任务 + 自动解禁 + 每日数据清理
                  actions.py          群管理写操作（dry_run / 白名单 / 权限校验 / 审计唯一入口）
                  permissions.py      管理员权限前置校验（TTL 缓存，fail-open）
                  flood.py            刷屏 / 复读检测
                  checkin.py          群内签到打卡（签到/打卡指令）
                  wordcloud.py        词云近似分词（纯函数，L0）
                  welcome.py          进退群播报（入群欢迎 / 退群播报）
                  joinflow.py         入群低风险自动审批 + 群内按钮审批通知/点击处理
                  verify.py           入群验证（数字验证码 / 按钮 / 超时移出）
                  plugins.py          插件事件管线
                  ingest.py           事件归一 + 落库 + 权限快照
                  star.py             Star 门槛
                      │
L2 平台适配       api.py              QQ OpenAPI 客户端（错误码语义化）
                      │
L1 基础设施       config.py · store.py · auth.py
                      │
L0 纯函数 / 叶子  matching · textutil · llm · vision · imagegen · imagepick · imagesink · sign · cfgedit · linkpeek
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
L0: __init__ cfgedit imagegen imagepick imagesink lexicon linkpeek llm matching sign textutil vision wordcloud
L1: auth config store
L2: api        → auth config
L3: actions    → api config ingest permissions store
    appeal     → api config store
    batchaudit → api config llm store
    chat       → api config group_tools imagegen imagesink llm store vision
    checkin    → api config store
    flood      → api config store
    group_tools→ actions api config store warnings
    ingest     → store textutil
    joinflow   → actions api config store
    moderation → api config imagesink llm store vision
    permissions→ api
    plugins    → api config ingest store
    report     → api config store
    rules      → api config lexicon store warnings
    scheduler  → api config store
    star       → config store
    verify     → actions api config store
    warnings   → api config store
    welcome    → api config store
L4: panel.http    → api auth config imagegen llm matching panel.service scheduler store
    panel.service → actions api appeal auth config imagegen imagepick ingest lexicon llm matching rules scheduler star store wordcloud
    webhook       → config ingest sign store
L5: bootstrap  → api appeal auth batchaudit chat checkin config flood joinflow moderation panel plugins report rules scheduler sign store verify webhook welcome
L6: cli        → api auth bootstrap config ingest sign store webhook | __main__ → cli
```
（以上来自 `python tests/layers.py` 实际输出，修改模块依赖后请同步本表。）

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

## 6. 面板安全与首次初始化热启动（1.31.x）

- **写接口双重校验**：`panel/http.py` 对所有非 GET 面板接口校验 `X-CSRF-Token`（登录后下发、绑定会话）与同源 `Origin`/`Referer`（协议 + 主机 + 端口，反代读 `X-Forwarded-Proto`）。
- **初始化一次性令牌**：未初始化时 `data/panel_setup_token.txt`（`0600`）保存随机令牌并打印到启动日志，`do_setup()` 在锁内常量时间比对，成功后作废并删除；写入异常包装为 `SetupWriteError` 返回 500 并保留令牌。
- **热启动 `BotRuntime.activate()`**：保存配置后按「校验凭证 → 构建 Signer → 绑定 pipeline 回调 → `_start_services()` 启动各服务与调度器 → 发布 signer 并回写 webhook 路由 → `_started = True`」执行；任一步失败调用 `_rollback_services()` 逆序 `stop()` 已启动服务并回滚回调，接口返回 `restart_required`。
- **星标守卫 `StarService`**：`status(force)` 只读缓存、`refresh(force)` 带 5 秒冷却与单飞锁、12 小时 TTL 统一由 `_fresh_cache()` 校验；错误文案不回显内部配置键。

## 7. 后续可继续拆的点

- `panel/service.py` 已约 1450 行，可按域拆（`settings_service` / `vision_service` / `inactive_service`）。
- ~~前端 `app.js` 单文件~~ → 2026-12-25 已拆为原生 ES module（`web/panel/app.js` 入口 + `js/core.js` + `js/views/*.js`），入口用 `Object.assign(window, ...)` 暴露内联 onclick 所需函数。
- `store.py` 605 行、14 张表，可拆按域 repository（groups / rules / schedules / chat），目前查询为面板直接调用。
